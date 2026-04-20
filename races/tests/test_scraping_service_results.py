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
