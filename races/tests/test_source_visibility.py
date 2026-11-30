from datetime import date, timedelta

from django.test import Client, TestCase

from races.models import Event, Race, Result, Runner, SourceVisibility


class SourceVisibilityTests(TestCase):
    def setUp(self):
        self.client = Client()

        self.timataka_event = Event.objects.create(
            name="Vorhlaup Reykjavíkur",
            date=date(2025, 5, 1),
            url="https://timataka.net/vorhlaup/",
            source="timataka.net",
        )
        self.timataka_race = Race.objects.create(
            event=self.timataka_event,
            name="Vorhlaup Reykjavíkur 10k",
            race_type="10k",
            date=self.timataka_event.date,
            location="Reykjavik",
            distance_km=10.0,
            surface_type="road",
            source="timataka.net",
        )

        self.corsa_event = Event.objects.create(
            name="Hausthlaup Corsa",
            date=date(2025, 9, 1),
            url="https://corsa.is/hausthlaup/",
            source="corsa.is",
        )
        self.corsa_race = Race.objects.create(
            event=self.corsa_event,
            name="Hausthlaup Corsa 10k",
            race_type="10k",
            date=self.corsa_event.date,
            location="Reykjavik",
            distance_km=10.0,
            surface_type="road",
            source="corsa.is",
        )

        self.mixed_runner = Runner.objects.create(
            name="Bæði Bæðisdóttir", birth_year=1990, gender="F"
        )
        self.corsa_only_runner = Runner.objects.create(
            name="Korsa Korsudóttir", birth_year=1992, gender="F"
        )
        self._create_result(self.timataka_race, self.mixed_runner, 41)
        self._create_result(self.corsa_race, self.mixed_runner, 43)
        self._create_result(self.corsa_race, self.corsa_only_runner, 45)

    def _create_result(self, race: Race, runner: Runner, minutes: int) -> Result:
        return Result.objects.create(
            race=race,
            runner=runner,
            participant_name=runner.name,
            finish_time=timedelta(minutes=minutes),
            status="finished",
        )

    def test_corsa_hidden_by_default_via_migration(self):
        row = SourceVisibility.objects.get(source="corsa.is")
        self.assertFalse(row.is_public)

    def test_public_managers_exclude_hidden_source(self):
        self.assertEqual(
            list(Race.public.values_list("id", flat=True)),
            [self.timataka_race.id],
        )
        self.assertEqual(
            list(Event.public.values_list("id", flat=True)),
            [self.timataka_event.id],
        )

    def test_public_managers_include_source_when_made_visible(self):
        SourceVisibility.objects.filter(source="corsa.is").update(is_public=True)
        self.assertCountEqual(
            list(Race.public.values_list("id", flat=True)),
            [self.timataka_race.id, self.corsa_race.id],
        )
        self.assertCountEqual(
            list(Event.public.values_list("id", flat=True)),
            [self.timataka_event.id, self.corsa_event.id],
        )

    def test_source_without_row_is_visible(self):
        SourceVisibility.objects.filter(source="corsa.is").delete()
        self.assertCountEqual(
            list(Race.public.values_list("id", flat=True)),
            [self.timataka_race.id, self.corsa_race.id],
        )

    def test_latest_events_exclude_hidden_source(self):
        response = self.client.get("/api/races/events/latest", {"limit": 10})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([item["id"] for item in payload], [self.timataka_event.id])

    def test_race_detail_of_hidden_source_is_404(self):
        response = self.client.get(f"/api/races/{self.corsa_race.id}")
        self.assertEqual(response.status_code, 404)
        response = self.client.get(f"/api/races/{self.timataka_race.id}")
        self.assertEqual(response.status_code, 200)

    def test_runner_detail_excludes_hidden_source_results(self):
        response = self.client.get(f"/api/races/runners/{self.mixed_runner.id}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total_races"], 1)
        race_ids = [row["race_id"] for row in payload["race_history"]]
        self.assertEqual(race_ids, [self.timataka_race.id])

    def test_runner_search_excludes_hidden_source_only_runners(self):
        response = self.client.get(
            "/api/races/runners/search", {"q": "Korsudóttir", "limit": 10}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

        response = self.client.get(
            "/api/races/runners/search", {"q": "Bæðisdóttir", "limit": 10}
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([row["id"] for row in payload], [self.mixed_runner.id])
        self.assertEqual(payload[0]["total_races"], 1)

    def test_runner_search_includes_runners_when_source_made_visible(self):
        SourceVisibility.objects.filter(source="corsa.is").update(is_public=True)
        response = self.client.get(
            "/api/races/runners/search", {"q": "Korsudóttir", "limit": 10}
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([row["id"] for row in payload], [self.corsa_only_runner.id])
