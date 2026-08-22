"""
Tests for duplicate-participant prevention and cleanup.

Re-parsing a race after other races created richer runner profiles for the
same names used to bind participants to different Runner records than
before, and the (race, runner) get_or_create then duplicated the rows
(observed across all pre-2026 corsa races on 2026-08-22).
"""

from datetime import date

from django.core.management import call_command
from django.test import TestCase
from io import StringIO

from races.models import Event, Race, Result, Runner
from races.services import ScrapingService


def corsa_result(name, bib, seconds, birthyear=None, gender='male'):
    return {
        'name': name,
        'bib_number': bib,
        'gender': gender,
        'gun_time_seconds': float(seconds),
        'net_time_seconds': float(seconds) - 1,
        'rank_overall': 1,
        'status': None,
        'birthyear': birthyear,
    }


class ResultDedupeTests(TestCase):
    def setUp(self):
        self.service = ScrapingService()
        self.event = Event.objects.create(
            name="RM 2024",
            date=date(2024, 8, 22),
            url="https://www.corsa.is/reykjavikur-marathon",
            source="corsa.is",
        )
        self.race = Race.objects.create(
            event=self.event,
            name="RM 2024 - 10 K",
            description="",
            race_type="10k",
            date=date(2024, 8, 22),
            location="Reykjavik",
            distance_km=10.0,
            organizer="Corsa",
            source="corsa.is",
            results_url="https://results.corsa.is/reykjavikur-marathon/309",
        )

    def test_rescrape_reuses_result_even_when_runner_matching_drifts(self):
        # First scrape: payload without birth years creates a name-only profile.
        self.service._save_result_to_db(corsa_result('Sandra Sobolewska', '13483', 4245), self.race)
        original = Result.objects.get(race=self.race)

        # Another race later creates a richer profile for the same name.
        Runner.objects.create(name='Sandra Sobolewska', birth_year=1997, gender='F', nationality='POL')

        # Re-scraping the same page must not duplicate the participant.
        self.service._save_result_to_db(corsa_result('Sandra Sobolewska', '13483', 4245), self.race)

        results = Result.objects.filter(race=self.race)
        self.assertEqual(results.count(), 1)
        self.assertEqual(results.first().id, original.id)
        self.assertEqual(results.first().runner_id, original.runner_id)

    def test_whitespace_variants_of_name_match_same_runner(self):
        self.service._save_result_to_db(corsa_result('Steinn Óskar Sigurðsson', '15099', 3955), self.race)
        self.service._save_result_to_db(corsa_result('Steinn  Óskar Sigurðsson ', '15099', 3955), self.race)

        self.assertEqual(Result.objects.filter(race=self.race).count(), 1)
        self.assertEqual(Runner.objects.filter(name__icontains='Steinn').count(), 1)
        self.assertEqual(Runner.objects.get(name='Steinn Óskar Sigurðsson').name, 'Steinn Óskar Sigurðsson')

    def test_birth_year_adopts_existing_name_only_profile(self):
        name_only = Runner.objects.create(name='Tereza Carbolova', gender='F', nationality='ISL')

        runner = self.service._get_or_create_runner('Tereza Carbolova', 1995, 'F')

        self.assertEqual(runner.id, name_only.id)
        self.assertEqual(Runner.objects.filter(name='Tereza Carbolova').count(), 1)
        self.assertEqual(runner.birth_year, 1995)

    def test_dedupe_command_keeps_oldest_result_and_prunes_orphan_runner(self):
        old_runner = Runner.objects.create(name='Einar Ragnarsson', gender='M', nationality='ISL')
        new_runner = Runner.objects.create(
            name='Einar Ragnarsson', birth_year=1985, gender='M', nationality='ISL'
        )
        kept = Result.objects.create(
            race=self.race, runner=old_runner, bib_number='12465', finish_time='0:50:59'
        )
        Result.objects.create(
            race=self.race, runner=new_runner, bib_number='12465', finish_time='0:50:59'
        )
        # An unrelated runner sharing the bib in another race must be untouched.
        other_race = Race.objects.create(
            event=self.event, name="RM 2024 - Fun Run", description="", race_type="other",
            date=date(2024, 8, 22), location="Reykjavik", distance_km=3.0,
            organizer="Corsa", source="corsa.is",
        )
        other = Result.objects.create(
            race=other_race, runner=old_runner, bib_number='12465', finish_time='0:20:00'
        )

        out = StringIO()
        call_command('dedupe_race_results', '--source', 'corsa.is', stdout=out)

        self.assertEqual(Result.objects.filter(race=self.race).count(), 1)
        self.assertTrue(Result.objects.filter(id=kept.id).exists())
        self.assertTrue(Result.objects.filter(id=other.id).exists())
        self.assertFalse(Runner.objects.filter(id=new_runner.id).exists())
        self.assertIn('Deleted 1 duplicate results', out.getvalue())

    def test_dedupe_command_dry_run_changes_nothing(self):
        r1 = Runner.objects.create(name='Dup Person', nationality='ISL')
        r2 = Runner.objects.create(name='Dup Person', birth_year=1990, nationality='ISL')
        Result.objects.create(race=self.race, runner=r1, bib_number='1', finish_time='0:40:00')
        Result.objects.create(race=self.race, runner=r2, bib_number='1', finish_time='0:40:00')

        out = StringIO()
        call_command('dedupe_race_results', '--source', 'corsa.is', '--dry-run', stdout=out)

        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)
        self.assertIn('Would delete 1 duplicate results', out.getvalue())
