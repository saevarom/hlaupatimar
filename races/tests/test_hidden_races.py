from datetime import date, timedelta

from django.test import Client, TestCase

from races.models import Event, Race, Result, Runner


class HiddenRaceTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.event = Event.objects.create(
            name="Reykjavíkurmaraþon 2014",
            date=date(2014, 8, 23),
            url="https://example.test/rm2014/",
            discipline="running",
        )
        self.visible_race = self._create_race("Reykjavíkurmaraþon 2014 - 10 km", "10k", 10.0)
        self.hidden_race = self._create_race(
            "Reykjavíkurmaraþon 2014 - 21 km", "half_marathon", 21.0, is_hidden=True
        )
        self.runner = Runner.objects.create(name="Hlaupari Hlauparason", birth_year=1985, gender="M")
        self.hidden_only_runner = Runner.objects.create(
            name="Falin Falinsdóttir", birth_year=1990, gender="F"
        )
        self._create_result(self.visible_race, self.runner, 45)
        self._create_result(self.hidden_race, self.runner, 33)
        self._create_result(self.hidden_race, self.hidden_only_runner, 35)

    def _create_race(self, name, race_type, distance_km, is_hidden=False) -> Race:
        return Race.objects.create(
            event=self.event,
            name=name,
            race_type=race_type,
            date=self.event.date,
            location="Reykjavik",
            distance_km=distance_km,
            discipline="running",
            surface_type="road",
            is_hidden=is_hidden,
        )

    def _create_result(self, race, runner, minutes) -> Result:
        return Result.objects.create(
            race=race,
            runner=runner,
            participant_name=runner.name,
            finish_time=timedelta(minutes=minutes),
            status="finished",
        )

    def test_public_manager_excludes_hidden_race(self):
        self.assertEqual(list(Race.public.values_list("id", flat=True)), [self.visible_race.id])
        self.assertEqual(Race.objects.count(), 2)

    def test_hidden_race_detail_and_results_return_404(self):
        self.assertEqual(self.client.get(f"/api/races/{self.hidden_race.id}").status_code, 404)
        self.assertEqual(
            self.client.get(f"/api/races/{self.hidden_race.id}/results-table").status_code, 404
        )
        self.assertEqual(self.client.get(f"/api/races/{self.visible_race.id}").status_code, 200)

    def test_search_and_event_races_omit_hidden_race(self):
        search_ids = [
            row["id"]
            for row in self.client.get("/api/races/search", {"q": "Reykjavíkurmaraþon"}).json()
        ]
        self.assertEqual(search_ids, [self.visible_race.id])

        event_race_ids = [
            row["id"]
            for row in self.client.get(f"/api/races/{self.visible_race.id}/event-races").json()
        ]
        self.assertNotIn(self.hidden_race.id, event_race_ids)

    def test_runner_history_omits_hidden_race(self):
        payload = self.client.get(f"/api/races/runners/{self.runner.id}").json()
        self.assertEqual(
            [entry["race_id"] for entry in payload["race_history"]],
            [self.visible_race.id],
        )

    def test_runner_search_omits_runner_with_only_hidden_results(self):
        names = [
            row["name"]
            for row in self.client.get("/api/races/runners/search", {"q": "Fal"}).json()
        ]
        self.assertNotIn(self.hidden_only_runner.name, names)

    def test_latest_events_count_only_visible_races(self):
        events = self.client.get("/api/races/events/latest").json()
        row = next(item for item in events if item["id"] == self.event.id)
        self.assertEqual(row["race_count"], 1)
        self.assertEqual(row["result_count"], 1)


class HideSplitTimeRacesMigrationTests(TestCase):
    def test_hides_races_and_restores_names_and_distances(self):
        from importlib import import_module

        from django.apps import apps

        migration = import_module("races.migrations.0023_hide_reykjavikurmarathon_split_times")

        # timataka.net titles the 2015 page "2014"; one race had its distance
        # "corrected" to 10 km to fit the split times.
        event = Event.objects.create(
            name="Reykjavíkurmaraþon 2014",
            date=date(2015, 8, 22),
            url="https://www.timataka.net/reykjavikurmarathon2015/urslit/",
            discipline="running",
        )
        race = Race.objects.create(
            event=event,
            name="Reykjavíkurmaraþon 2014 - 21 km",
            race_type="10k",
            date=event.date,
            location="Reykjavik",
            distance_km=10.0,
            discipline="running",
        )
        other_event = Event.objects.create(
            name="Reykjavíkurmaraþon Íslandsbanka 2023",
            date=date(2023, 8, 19),
            url="https://timataka.net/reykjavikurmarathon2023",
            discipline="running",
        )
        other_race = Race.objects.create(
            event=other_event,
            name="Reykjavíkurmaraþon Íslandsbanka 2023 - 21 km",
            race_type="half_marathon",
            date=other_event.date,
            location="Reykjavik",
            distance_km=21.0,
            discipline="running",
        )

        migration.hide_split_time_races(apps, None)

        event.refresh_from_db()
        race.refresh_from_db()
        other_race.refresh_from_db()
        self.assertEqual(event.name, "Reykjavíkurmaraþon 2015")
        self.assertEqual(race.name, "Reykjavíkurmaraþon 2015 - 21 km")
        self.assertTrue(race.is_hidden)
        self.assertEqual((race.distance_km, race.race_type), (21.0, "half_marathon"))
        self.assertFalse(other_race.is_hidden)
