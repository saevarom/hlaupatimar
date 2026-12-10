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

    def test_same_name_finishers_with_different_bibs_stay_separate(self):
        self.service._save_result_to_db(corsa_result('Anna Jónsdóttir', '101', 3000, gender='female'), self.race)
        self.service._save_result_to_db(corsa_result('Anna Jónsdóttir', '202', 3600, gender='female'), self.race)

        results = {r.bib_number: r for r in Result.objects.filter(race=self.race)}
        self.assertEqual(set(results), {'101', '202'})
        self.assertEqual(results['101'].finish_time.total_seconds(), 3000)
        self.assertEqual(results['202'].finish_time.total_seconds(), 3600)
        self.assertNotEqual(results['101'].runner_id, results['202'].runner_id)

    def test_same_name_finishers_survive_rescrape_unchanged(self):
        payloads = [
            corsa_result('Anna Jónsdóttir', '101', 3000, gender='female'),
            corsa_result('Anna Jónsdóttir', '202', 3600, gender='female'),
        ]
        for payload in payloads:
            self.service._save_result_to_db(payload, self.race)
        before = {
            r.bib_number: (r.id, r.runner_id, r.finish_time)
            for r in Result.objects.filter(race=self.race)
        }

        for payload in reversed(payloads):
            self.service._save_result_to_db(payload, self.race)

        after = {
            r.bib_number: (r.id, r.runner_id, r.finish_time)
            for r in Result.objects.filter(race=self.race)
        }
        self.assertEqual(after, before)
        self.assertEqual(Runner.objects.filter(name='Anna Jónsdóttir').count(), 2)

    def test_second_same_name_finisher_reuses_free_profile(self):
        # A same-name profile from another race is reused before creating a third.
        other = Runner.objects.create(name='Anna Jónsdóttir', birth_year=1980, gender='F', nationality='ISL')
        self.service._save_result_to_db(corsa_result('Anna Jónsdóttir', '101', 3000, gender='female'), self.race)
        self.service._save_result_to_db(corsa_result('Anna Jónsdóttir', '202', 3600, gender='female'), self.race)

        runner_ids = set(Result.objects.filter(race=self.race).values_list('runner_id', flat=True))
        self.assertEqual(len(runner_ids), 2)
        self.assertIn(other.id, runner_ids)
        self.assertEqual(Runner.objects.filter(name='Anna Jónsdóttir').count(), 2)

    def test_same_name_and_birth_year_with_different_bibs_keeps_both_results(self):
        self.service._save_result_to_db(
            corsa_result('Jón Jónsson', '11', 2400, birthyear=1990), self.race
        )
        self.service._save_result_to_db(
            corsa_result('Jón Jónsson', '22', 2700, birthyear=1990), self.race
        )

        times = sorted(
            r.finish_time.total_seconds() for r in Result.objects.filter(race=self.race)
        )
        self.assertEqual(times, [2400, 2700])

    def test_result_without_bib_still_updates_existing_row(self):
        self.service._save_result_to_db(corsa_result('Bibless Runner', '', 3000), self.race)
        self.service._save_result_to_db(corsa_result('Bibless Runner', '77', 2990), self.race)

        result = Result.objects.get(race=self.race)
        self.assertEqual(result.bib_number, '77')
        self.assertEqual(result.finish_time.total_seconds(), 2990)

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

    def _row(self, name, bib, time, year=None, status='finished', days_ago=0):
        from datetime import timedelta
        from django.utils import timezone

        runner, _ = Runner.objects.get_or_create(name=name, birth_year=year, defaults={'nationality': 'ISL'})
        row = Result.objects.create(
            race=self.race, runner=runner, bib_number=bib, finish_time=time, status=status
        )
        if days_ago:
            Result.objects.filter(id=row.id).update(created_at=timezone.now() - timedelta(days=days_ago))
        return row

    def _dedupe(self, *args):
        out = StringIO()
        call_command('dedupe_race_results', '--race-ids', str(self.race.id), *args, stdout=out)
        return out.getvalue()

    def test_respelled_name_on_same_bib_keeps_the_newest_spelling(self):
        from races.models import Split

        old = self._row('Arnar Petursson', '2522', '0:15:28', 1991, days_ago=1)
        Split.objects.create(result=old, split_name='1 km', split_time='0:03:00')
        new = self._row('Arnar Pétursson', '2522', '0:15:28', 1991)
        short = self._row('Bjarni Páll', '3065', '0:22:00', 1973, days_ago=1)
        full = self._row('Bjarni Páll Ingason', '3065', '0:22:00', 1973)

        output = self._dedupe()

        self.assertEqual(
            set(Result.objects.filter(race=self.race).values_list('id', flat=True)), {new.id, full.id}
        )
        self.assertEqual(new.splits.count(), 1)
        self.assertFalse(Runner.objects.filter(name__in=['Arnar Petursson', 'Bjarni Páll']).exists())
        self.assertIn('Deleted 2 duplicate results and 2 orphaned runner profiles', output)
        self.assertFalse(Result.objects.filter(id__in=[old.id, short.id]).exists())

    def test_respelled_name_with_a_different_time_is_left_alone(self):
        self._row('Arnar Petursson', '2522', '0:15:28', 1991, days_ago=1)
        self._row('Arnar Pétursson', '2522', '0:15:40', 1991)

        self._dedupe()

        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)

    def test_different_people_on_the_same_bib_are_left_alone(self):
        self._row('Heiðar Ingi Lýðsson', '2847', '0:22:08', 2014, days_ago=1)
        self._row('Anna Jónsdóttir', '2847', '0:22:08', 1980)

        self._dedupe()

        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)

    def test_swapped_bib_leftovers_keep_the_newest_bib(self):
        self._row('Heiðar Ingi Lýðsson', '2847', '0:22:08', 2014, days_ago=1)
        self._row('Vigdís Helgadottir', '2845', '0:29:45', 1980, days_ago=1)
        heidar = self._row('Heiðar Ingi Lýðsson', '2845', '0:22:08', 2014)
        vigdis = self._row('Vigdís Helgadottir', '2847', '0:29:45', 1980)

        output = self._dedupe()

        self.assertEqual(
            set(Result.objects.filter(race=self.race).values_list('id', flat=True)), {heidar.id, vigdis.id}
        )
        self.assertEqual(Runner.objects.filter(name__in=['Heiðar Ingi Lýðsson', 'Vigdís Helgadottir']).count(), 2)
        self.assertIn('Deleted 2 duplicate results and 0 orphaned runner profiles', output)

    def test_same_runner_with_two_bibs_and_different_times_is_left_alone(self):
        self._row('Jón Jónsson', '10', '0:20:00', 1980, days_ago=1)
        self._row('Jón Jónsson', '11', '0:25:00', 1980)
        self._row('Dnf Person', '20', '0:00:00', 1990, status='dnf', days_ago=1)
        self._row('Dnf Person', '21', '0:00:00', 1990, status='dnf')

        self._dedupe()

        self.assertEqual(Result.objects.filter(race=self.race).count(), 4)

    def test_new_rules_dry_run_changes_nothing(self):
        self._row('Arnar Petursson', '2522', '0:15:28', 1991, days_ago=1)
        self._row('Arnar Pétursson', '2522', '0:15:28', 1991)

        output = self._dedupe('--dry-run')

        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)
        self.assertEqual(Runner.objects.filter(name='Arnar Petursson').count(), 1)
        self.assertIn('Would delete 1 duplicate results and 1 orphaned runner profiles', output)

    def test_participant_listed_twice_in_one_scrape_is_left_alone(self):
        self._row('Ekkert nafn - Skráður á staðnum', '89', '2:10:00')
        self._row('Ekkert nafn - Rásnúmer 89', '89', '2:10:00')
        self._row('Sama Manneskja', '40', '0:45:00', 1980)
        self._row('Sama Manneskja', '41', '0:45:00', 1980)

        self._dedupe()

        self.assertEqual(Result.objects.filter(race=self.race).count(), 4)

    def test_placeholder_bib_is_not_an_identity(self):
        self._row('Guðmundur Sæmundsson', '0', '0:20:52', 1985, days_ago=1)
        self._row('Guðmundur Sæmundsson', '0', '0:25:40', 1993)
        self._row('Arnar Petursson', '0', '0:15:28', 1991, days_ago=1)
        self._row('Arnar Pétursson', '0', '0:15:28', 1991)

        output = self._dedupe()

        self.assertEqual(Result.objects.filter(race=self.race).count(), 4)
        self.assertIn('Deleted 0 duplicate results', output)

    def test_bib_shared_by_a_team_is_not_an_identity(self):
        self._row('Jón Jónsson', '7', '1:10:00', 1980, days_ago=1)
        self._row('Jón Jónsson', '7', '1:10:00', 1975)
        self._row('Anna Jónsdóttir', '7', '1:10:00', 1982)

        self._dedupe()

        self.assertEqual(Result.objects.filter(race=self.race).count(), 3)
