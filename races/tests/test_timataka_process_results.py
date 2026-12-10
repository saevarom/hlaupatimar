from datetime import date, timedelta

from django.test import TestCase
from django.utils import timezone

from races.management.commands.timataka_process_results import Command
from races.models import Event, Race, Result, Runner
from races.services import ScrapingService


class TimatakaProcessResultsCommandTests(TestCase):
    def setUp(self):
        self.command = Command()
        self.command.verbosity = 0
        self.command.overwrite = False
        self.command.include_server_errors = False
        self.command.refresh_recent_days = 1
        self.command.service = ScrapingService()

    def _create_race(self, *, name: str, race_date: date, has_server_error: bool = False, results_url: str = ""):
        event = Event.objects.create(
            name=f"{name} Event",
            date=race_date,
            url=f"https://timataka.net/{name.lower().replace(' ', '-')}/",
        )
        return Race.objects.create(
            event=event,
            name=name,
            description="",
            race_type="other",
            date=race_date,
            location="Reykjavik",
            distance_km=10.0,
            organizer="Tímataka",
            results_url=results_url,
            has_server_error=has_server_error,
        )

    def test_get_races_to_process_prioritizes_recent_pending_races(self):
        oldest = self._create_race(name="Oldest", race_date=date(2024, 1, 1))
        middle = self._create_race(name="Middle", race_date=date(2025, 6, 1))
        newest = self._create_race(name="Newest", race_date=date(2026, 3, 12))
        self._create_race(
            name="Skipped Server Error",
            race_date=date(2026, 3, 13),
            has_server_error=True,
        )

        races = self.command._get_races_to_process({"limit": 2})

        self.assertEqual(list(races.values_list("id", flat=True)), [newest.id, middle.id])
        self.assertNotIn(oldest.id, list(races.values_list("id", flat=True)))

    def test_build_results_url_normalizes_start_list_urls(self):
        race = self._create_race(
            name="Powerade",
            race_date=date(2026, 3, 12),
            results_url="https://timataka.net/vetrarhlaup-2026-03-12/raslisti/?race=1&cat=overall",
        )

        self.assertEqual(
            self.command._build_results_url(race),
            "https://timataka.net/vetrarhlaup-2026-03-12/urslit/?race=1&cat=overall",
        )

    def test_get_races_to_process_revisits_recent_races_with_existing_results(self):
        today = timezone.localdate()
        recent = self._create_race(name="Recent", race_date=today)
        old = self._create_race(name="Old", race_date=today.replace(year=today.year - 1))

        runner = Runner.objects.create(name="Recent Runner", birth_year=1990, nationality="ISL")
        Result.objects.create(
            race=recent,
            runner=runner,
            finish_time=timedelta(minutes=45),
            status="finished",
        )

        old_runner = Runner.objects.create(name="Old Runner", birth_year=1985, nationality="ISL")
        Result.objects.create(
            race=old,
            runner=old_runner,
            finish_time=timedelta(minutes=50),
            status="finished",
        )

        races = self.command._get_races_to_process({})

        self.assertIn(recent.id, list(races.values_list("id", flat=True)))
        self.assertNotIn(old.id, list(races.values_list("id", flat=True)))

    def test_upcoming_races_are_not_queued(self):
        today = timezone.localdate()
        past = self._create_race(name="Past", race_date=today - timedelta(days=30))
        today_race = self._create_race(name="Today", race_date=today)
        upcoming = self._create_race(name="Upcoming", race_date=today + timedelta(days=14))
        far_upcoming = self._create_race(name="Far Upcoming", race_date=today + timedelta(days=400))

        race_ids = list(self.command._get_races_to_process({}).values_list("id", flat=True))

        self.assertEqual(race_ids, [today_race.id, past.id])
        self.assertNotIn(upcoming.id, race_ids)
        self.assertNotIn(far_upcoming.id, race_ids)

    def test_upcoming_races_do_not_use_up_the_limit(self):
        today = timezone.localdate()
        for index in range(5):
            self._create_race(name=f"Upcoming {index}", race_date=today + timedelta(days=index + 1))
        newer = self._create_race(name="Newer", race_date=today - timedelta(days=2))
        older = self._create_race(name="Older", race_date=today - timedelta(days=20))

        race_ids = list(
            self.command._get_races_to_process({"limit": 2}).values_list("id", flat=True)
        )

        self.assertEqual(race_ids, [newer.id, older.id])

    def test_unknown_date_races_are_kept_but_sorted_last(self):
        today = timezone.localdate()
        unknown = self._create_race(name="Unknown Date", race_date=date(2099, 12, 31))
        past = self._create_race(name="Past", race_date=today - timedelta(days=30))

        race_ids = list(self.command._get_races_to_process({}).values_list("id", flat=True))

        self.assertEqual(race_ids, [past.id, unknown.id])

    def test_unknown_date_race_with_results_is_not_refetched_every_run(self):
        unknown = self._create_race(name="Unknown With Results", race_date=date(2099, 12, 31))
        runner = Runner.objects.create(name="Placeholder Runner", birth_year=1990, nationality="ISL")
        Result.objects.create(
            race=unknown, runner=runner, finish_time=timedelta(minutes=45), status="finished"
        )

        race_ids = list(self.command._get_races_to_process({}).values_list("id", flat=True))

        self.assertNotIn(unknown.id, race_ids)

    def test_corsa_race_with_estimated_future_date_is_still_queued(self):
        today = timezone.localdate()
        corsa = self._create_race(name="Corsa Estimated", race_date=today + timedelta(days=60))
        Race.objects.filter(id=corsa.id).update(source="corsa.is")

        race_ids = list(self.command._get_races_to_process({}).values_list("id", flat=True))

        self.assertIn(corsa.id, race_ids)

    def test_explicit_race_ids_bypass_the_upcoming_filter(self):
        today = timezone.localdate()
        upcoming = self._create_race(name="Upcoming Explicit", race_date=today + timedelta(days=14))

        race_ids = list(
            self.command._get_races_to_process({"race_ids": [upcoming.id]}).values_list("id", flat=True)
        )

        self.assertEqual(race_ids, [upcoming.id])
