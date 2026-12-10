from datetime import date, timedelta

from django.test import TestCase

from races.models import Event, Race, Result
from races.services import ScrapingService


class ScrapingServiceResultRefreshTests(TestCase):
    def setUp(self):
        self.service = ScrapingService()
        self.event = Event.objects.create(
            name="Live Event",
            date=date(2026, 4, 20),
            url="https://timataka.net/live-event/",
        )
        self.race = Race.objects.create(
            event=self.event,
            name="Live 10K",
            description="",
            race_type="10k",
            date=date(2026, 4, 20),
            location="Reykjavik",
            distance_km=10.0,
            organizer="Timataka",
            source="timataka.net",
            results_url="https://timataka.net/live-event/urslit/?race=1&cat=overall",
        )

    def test_existing_result_is_updated_when_race_is_rescraped(self):
        initial = {
            "name": "Runner One",
            "year": 1990,
            "bib": "17",
            "club": "Club A",
            "finish_time": timedelta(minutes=48),
            "chip_time": timedelta(minutes=47, seconds=30),
            "time_behind": timedelta(minutes=3),
        }
        refreshed = {
            "name": "Runner One",
            "year": 1990,
            "bib": "17",
            "club": "Club A",
            "finish_time": timedelta(minutes=47, seconds=10),
            "chip_time": timedelta(minutes=46, seconds=45),
            "time_behind": timedelta(minutes=2, seconds=10),
        }

        self.service._save_result_to_db(initial, self.race, gender="male")
        self.service._save_result_to_db(refreshed, self.race, gender="male")

        result = Result.objects.get(race=self.race)
        self.assertEqual(result.finish_time, timedelta(minutes=47, seconds=10))
        self.assertEqual(result.chip_time, timedelta(minutes=46, seconds=45))
        self.assertEqual(result.time_behind, timedelta(minutes=2, seconds=10))


class PartialFailureIsolationTests(TestCase):
    """
    A database error on one item used to poison the surrounding transaction:
    later items failed too and everything rolled back, while the counters
    still reported the earlier items as saved.
    """

    def setUp(self):
        self.service = ScrapingService()
        self.event = Event.objects.create(
            name="Isolation Event",
            date=date(2026, 4, 20),
            url="https://timataka.net/isolation-event/",
        )
        self.race = Race.objects.create(
            event=self.event,
            name="Isolation 10K",
            description="",
            race_type="10k",
            date=date(2026, 4, 20),
            location="Reykjavik",
            distance_km=10.0,
            organizer="Timataka",
            source="timataka.net",
            results_url="https://timataka.net/isolation-event/urslit/?race=1&cat=overall",
        )

    @staticmethod
    def _result(name, bib, minutes):
        return {
            "name": name,
            "year": 1990,
            "bib": bib,
            "club": "",
            "finish_time": timedelta(minutes=minutes),
        }

    def test_one_failing_result_does_not_roll_back_the_others(self):
        from unittest.mock import patch

        results = [
            self._result("First Runner", "1", 40),
            # bib_number is varchar(20): this row fails in the database.
            self._result("Broken Runner", "9" * 40, 41),
            self._result("Third Runner", "3", 42),
        ]
        with patch.object(
            self.service.timataka_scraper,
            "scrape_race_results",
            return_value={"results_count": len(results), "results": results},
        ):
            stats = self.service.scrape_and_save_race_results("<html></html>", self.race.id)

        self.assertEqual(stats["saved"], 2)
        self.assertEqual(stats["errors"], 1)
        self.assertEqual(
            set(Result.objects.filter(race=self.race).values_list("bib_number", flat=True)),
            {"1", "3"},
        )

    def test_one_failing_race_does_not_roll_back_the_event(self):
        from unittest.mock import patch

        from django.db import connection

        def race_data(name, race_number):
            return {
                "name": name,
                "description": "",
                "race_type": "10k",
                "date": date(2026, 4, 20),
                "location": "Reykjavik",
                "distance_km": 10.0,
                "organizer": "Tímataka",
                "source_url": f"https://timataka.net/isolation-event/urslit/?race={race_number}",
                "results_url": f"https://timataka.net/isolation-event/urslit/?race={race_number}",
            }

        original = self.service._create_race_from_event_data

        def create_or_fail(data, event):
            if data["name"] == "Broken":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1/0")
            return original(data, event)

        races_data = [race_data("Good A", 11), race_data("Broken", 12), race_data("Good B", 13)]
        with patch.object(
            self.service.timataka_scraper, "scrape_races_from_event_url", return_value=races_data
        ), patch.object(self.service, "_create_race_from_event_data", side_effect=create_or_fail):
            stats = self.service.process_events_and_extract_races(event_ids=[self.event.id])

        self.event.refresh_from_db()
        self.assertEqual(stats["errors"], 1)
        self.assertEqual(stats["races_created"], 2)
        self.assertEqual(self.event.status, "processed")
        self.assertEqual(
            set(Race.objects.filter(event=self.event).values_list("name", flat=True)),
            {"Isolation 10K", "Good A", "Good B"},
        )
