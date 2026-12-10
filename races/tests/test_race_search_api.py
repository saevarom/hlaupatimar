from datetime import date, timedelta

from django.test import Client, TestCase

from races.models import Race, Result, Runner


class RaceSearchApiTests(TestCase):
    def setUp(self):
        self.client = Client()

    def _create_race_with_results(
        self,
        *,
        name: str,
        race_type: str,
        race_date: date,
        distance_km: float,
        surface_type: str,
        winner_minutes: int,
    ):
        race = Race.objects.create(
            name=name,
            description=f"{surface_type.title()} {race_type} race",
            race_type=race_type,
            date=race_date,
            location="Reykjavik",
            distance_km=distance_km,
            surface_type=surface_type,
            organizer="Tímataka",
        )

        for finisher in range(5):
            runner = Runner.objects.create(
                name=f"{name} Runner {finisher}",
                birth_year=1990 + finisher,
                gender="M",
            )
            Result.objects.create(
                race=race,
                runner=runner,
                participant_name=runner.name,
                finish_time=timedelta(minutes=winner_minutes + finisher),
                status="finished",
            )

        return race

    def test_search_races_includes_speed_index(self):
        race_ids = []
        for race_number in range(5):
            race = self._create_race_with_results(
                name=f"Vorhlaup 10k {race_number + 1}",
                race_type="10k",
                race_date=date(2025, 5, 1) + timedelta(days=race_number),
                distance_km=10.0,
                surface_type="road",
                winner_minutes=40 + race_number,
            )
            race_ids.append(race.id)

        response = self.client.get("/api/races/search", {"q": "Vorhlaup", "limit": 5})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload), 5)
        self.assertEqual({item["id"] for item in payload}, set(race_ids))
        self.assertTrue(all(item["speed_index"] is not None for item in payload))

    def test_search_races_supports_sorting_and_filters(self):
        fastest = self._create_race_with_results(
            name="Vorhlaup 10k Fastest",
            race_type="10k",
            race_date=date(2025, 5, 1),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=36,
        )
        middle = self._create_race_with_results(
            name="Vorhlaup 10k Middle",
            race_type="10k",
            race_date=date(2025, 5, 2),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=40,
        )
        self._create_race_with_results(
            name="Vorhlaup 10k Slowest",
            race_type="10k",
            race_date=date(2025, 5, 3),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=44,
        )
        self._create_race_with_results(
            name="Vorhlaup 10k Fourth",
            race_type="10k",
            race_date=date(2025, 5, 4),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=41,
        )
        self._create_race_with_results(
            name="Vorhlaup 10k Fifth",
            race_type="10k",
            race_date=date(2025, 5, 5),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=43,
        )
        Race.objects.create(
            name="Vorhlaup Trail",
            description="Trail race",
            race_type="trail",
            date=date(2025, 5, 6),
            location="Reykjavik",
            distance_km=12.0,
            surface_type="trail",
            organizer="Tímataka",
        )

        response = self.client.get(
            "/api/races/search",
            {
                "q": "Vorhlaup",
                "race_type": "10k",
                "surface_type": "road",
                "require_speed_index": "true",
                "order_by": "winning_fastest",
                "limit": 10,
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(all(item["race_type"] == "10k" for item in payload))
        self.assertTrue(all(item["surface_type"] == "road" for item in payload))
        self.assertTrue(all(item["speed_index"] is not None for item in payload))
        self.assertEqual(payload[0]["id"], fastest.id)
        self.assertEqual(payload[1]["id"], middle.id)

    def test_browse_races_supports_speed_filter_and_winning_time_sort(self):
        fastest = self._create_race_with_results(
            name="Browse 10k Fastest",
            race_type="10k",
            race_date=date(2025, 6, 1),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=35,
        )
        self._create_race_with_results(
            name="Browse 10k Slower",
            race_type="10k",
            race_date=date(2025, 6, 2),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=42,
        )
        self._create_race_with_results(
            name="Browse 10k Third",
            race_type="10k",
            race_date=date(2025, 6, 3),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=39,
        )
        self._create_race_with_results(
            name="Browse 10k Fourth",
            race_type="10k",
            race_date=date(2025, 6, 4),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=41,
        )
        self._create_race_with_results(
            name="Browse 10k Fifth",
            race_type="10k",
            race_date=date(2025, 6, 5),
            distance_km=10.0,
            surface_type="road",
            winner_minutes=43,
        )
        Race.objects.create(
            name="Browse Trail",
            description="Trail race",
            race_type="trail",
            date=date(2025, 6, 6),
            location="Reykjavik",
            distance_km=18.0,
            surface_type="trail",
            organizer="Tímataka",
        )

        response = self.client.get(
            "/api/races/browse",
            {
                "q": "Browse",
                "require_speed_index": "true",
                "order_by": "winning_fastest",
                "limit": 10,
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 5)
        self.assertEqual(payload["items"][0]["id"], fastest.id)
        self.assertTrue(all(item["speed_index"] is not None for item in payload["items"]))

    def _create_cohort(self, prefix: str, winner_minutes_list):
        return [
            self._create_race_with_results(
                name=f"{prefix} {index + 1}",
                race_type="10k",
                race_date=date(2025, 7, 1) + timedelta(days=index),
                distance_km=10.0,
                surface_type="road",
                winner_minutes=winner_minutes,
            )
            for index, winner_minutes in enumerate(winner_minutes_list)
        ]

    def _create_plain_race(self, name: str, race_date: date):
        return Race.objects.create(
            name=name,
            description="",
            race_type="trail",
            date=race_date,
            location="Reykjavik",
            distance_km=18.0,
            surface_type="trail",
            organizer="Tímataka",
        )

    def test_browse_paginates_by_date_with_stable_totals(self):
        races = [
            self._create_plain_race(f"Paged {index}", date(2024, 1, 1) + timedelta(days=index))
            for index in range(7)
        ]
        newest_first = [race.id for race in reversed(races)]

        first = self.client.get("/api/races/browse", {"limit": 3, "offset": 0}).json()
        second = self.client.get("/api/races/browse", {"limit": 3, "offset": 3}).json()
        last = self.client.get("/api/races/browse", {"limit": 3, "offset": 6}).json()

        self.assertEqual(first["total"], 7)
        self.assertEqual([item["id"] for item in first["items"]], newest_first[0:3])
        self.assertEqual([item["id"] for item in second["items"]], newest_first[3:6])
        self.assertEqual([item["id"] for item in last["items"]], newest_first[6:7])
        self.assertTrue(first["has_next"])
        self.assertFalse(first["has_previous"])
        self.assertFalse(last["has_next"])
        self.assertTrue(last["has_previous"])

        ascending = self.client.get(
            "/api/races/browse", {"limit": 3, "order_by": "date_asc"}
        ).json()
        self.assertEqual([item["id"] for item in ascending["items"]], [r.id for r in races[:3]])

    def test_browse_winning_time_sort_puts_races_without_results_last(self):
        cohort = self._create_cohort("Winning", [41, 36, 44, 39, 38])
        no_results = self._create_plain_race("Winning none", date(2025, 7, 20))

        fastest = self.client.get(
            "/api/races/browse", {"order_by": "winning_fastest", "limit": 10}
        ).json()
        slowest = self.client.get(
            "/api/races/browse", {"order_by": "winning_slowest", "limit": 10}
        ).json()

        by_minutes = sorted(zip([41, 36, 44, 39, 38], cohort), key=lambda pair: pair[0])
        expected_fastest = [race.id for _minutes, race in by_minutes] + [no_results.id]
        expected_slowest = [race.id for _minutes, race in reversed(by_minutes)] + [no_results.id]
        self.assertEqual([item["id"] for item in fastest["items"]], expected_fastest)
        self.assertEqual([item["id"] for item in slowest["items"]], expected_slowest)
        self.assertEqual(fastest["total"], 6)

    def test_browse_speed_sort_pages_through_all_races(self):
        cohort = self._create_cohort("Speed", [41, 36, 44, 39, 38])
        no_index = self._create_plain_race("Speed none", date(2025, 7, 20))

        page_one = self.client.get(
            "/api/races/browse", {"order_by": "speed_fastest", "limit": 4, "offset": 0}
        ).json()
        page_two = self.client.get(
            "/api/races/browse", {"order_by": "speed_fastest", "limit": 4, "offset": 4}
        ).json()

        items = page_one["items"] + page_two["items"]
        self.assertEqual(page_one["total"], 6)
        self.assertEqual(len(page_one["items"]), 4)
        self.assertEqual({item["id"] for item in items}, {r.id for r in cohort} | {no_index.id})
        indexed = [item["speed_index"] for item in items[:5]]
        self.assertTrue(all(value is not None for value in indexed))
        self.assertEqual(indexed, sorted(indexed))
        self.assertEqual(items[-1]["id"], no_index.id)
        self.assertIsNone(items[-1]["speed_index"])
        self.assertTrue(all(item["winning_time"] is not None for item in items[:5]))

        slowest = self.client.get(
            "/api/races/browse", {"order_by": "speed_slowest", "limit": 10}
        ).json()
        self.assertEqual(
            [item["id"] for item in slowest["items"]][:5],
            [item["id"] for item in reversed(items[:5])],
        )

    def test_speed_fields_match_python_median(self):
        # Even finisher counts exercise the interpolated median.
        race = self._create_cohort("Median", [40, 41, 42, 43, 44])[0]
        runner = Runner.objects.create(name="Median Extra", birth_year=1980, gender="M")
        Result.objects.create(
            race=race, runner=runner, finish_time=timedelta(minutes=50), status="finished"
        )

        payload = self.client.get("/api/races/search", {"q": "Median 1", "limit": 5}).json()

        item = next(entry for entry in payload if entry["id"] == race.id)
        # Finishers at 40,41,42,43,44,50 minutes: median is 42.5 minutes.
        self.assertEqual(item["finisher_count"], 6)
        self.assertEqual(item["median_finish_time"], "P0DT00H42M30S")

    def test_browse_query_count_does_not_grow_with_race_count(self):
        self._create_cohort("Count", [41, 36, 44, 39, 38])
        with self.assertNumQueries(4):
            self.client.get("/api/races/browse", {"limit": 2})

        for index in range(15):
            self._create_plain_race(f"Count extra {index}", date(2023, 1, 1) + timedelta(days=index))
        with self.assertNumQueries(4):
            self.client.get("/api/races/browse", {"limit": 2})

    def test_browse_does_not_load_cached_html(self):
        race = self._create_plain_race("Blob race", date(2024, 3, 1))
        Race.objects.filter(id=race.id).update(cached_html="<html>" + "x" * 1000 + "</html>")

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get("/api/races/browse", {"limit": 5})

        self.assertEqual(response.status_code, 200)
        self.assertFalse(any("cached_html" in query["sql"] for query in queries))

    def test_negative_limit_and_offset_do_not_error(self):
        race = self._create_cohort("Clamp", [40])[0]
        bad = {"limit": -5, "offset": -3}

        list_response = self.client.get("/api/races/", bad)
        table_response = self.client.get(f"/api/races/{race.id}/results-table", bad)
        runner_response = self.client.get("/api/races/runners/search", {"q": "Clamp", **bad})

        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(len(list_response.json()), 1)
        self.assertEqual(table_response.status_code, 200)
        self.assertEqual(len(table_response.json()), 1)
        self.assertEqual(table_response.json()[0]["position"], 1)
        self.assertEqual(runner_response.status_code, 200)
        self.assertEqual(len(runner_response.json()), 1)

    def test_list_races_caps_limit(self):
        for index in range(105):
            self._create_plain_race(f"Cap {index}", date(2024, 1, 1) + timedelta(days=index))

        response = self.client.get("/api/races/", {"limit": 100000})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 100)
