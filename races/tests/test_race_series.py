from datetime import date, timedelta
from io import StringIO

from django.core.management import call_command
from django.test import Client, TestCase

from races.models import Race, RaceSeries, Result, Runner


class RaceSeriesTestBase(TestCase):
    def setUp(self):
        self.client = Client()
        self.series = RaceSeries.objects.create(name="Testhlaupið - 10 km")
        self.editions = {}
        for year in (2023, 2024, 2025):
            race = Race.objects.create(
                name=f"Testhlaupið {year} - 10 km",
                race_type="10k",
                date=date(year, 6, 1),
                location="Reykjavík",
                distance_km=10.0,
                discipline="running",
                series=self.series,
            )
            self.editions[year] = race
            # Editions get slower by a minute each year so metrics are deterministic.
            base_minutes = 40 + (year - 2023)
            for index in range(5):
                runner = Runner.objects.create(
                    name=f"Hlaupari {year}-{index}",
                    birth_year=1980 + index,
                    gender="M" if index % 2 == 0 else "F",
                )
                Result.objects.create(
                    race=race,
                    runner=runner,
                    participant_name=runner.name,
                    finish_time=timedelta(minutes=base_minutes + index * 5),
                    status="finished",
                )


class SeriesRacesEndpointTests(RaceSeriesTestBase):
    def test_lists_other_editions_newest_first(self):
        response = self.client.get(f"/api/races/{self.editions[2024].id}/series-races")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(
            [row["id"] for row in payload],
            [self.editions[2025].id, self.editions[2023].id],
        )
        self.assertEqual(payload[0]["series_id"], self.series.id)
        self.assertEqual(payload[0]["series_name"], self.series.name)

    def test_race_without_series_returns_empty_list(self):
        lone_race = Race.objects.create(
            name="Stakt hlaup 2025 - 5 km",
            race_type="5k",
            date=date(2025, 5, 1),
            location="Akureyri",
            distance_km=5.0,
            discipline="running",
        )
        response = self.client.get(f"/api/races/{lone_race.id}/series-races")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_browse_exposes_series_fields(self):
        # browse builds its paginated response manually, which re-validates
        # RaceSchema instances — the resolver must survive that round trip.
        response = self.client.get("/api/races/browse", {"q": "Testhlaupið"})
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertTrue(items)
        for item in items:
            self.assertEqual(item["series_id"], self.series.id)
            self.assertEqual(item["series_name"], self.series.name)

    def test_race_detail_exposes_series_fields(self):
        response = self.client.get(f"/api/races/{self.editions[2023].id}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["series_id"], self.series.id)
        self.assertEqual(payload["series_name"], self.series.name)


class SeriesComparisonTests(RaceSeriesTestBase):
    def test_stats_with_series_scope_compares_against_other_editions(self):
        response = self.client.get(
            f"/api/races/{self.editions[2024].id}/stats",
            {"compare_to": "series"},
        )
        self.assertEqual(response.status_code, 200)
        comparison = response.json()["comparison"]
        self.assertIsNotNone(comparison)
        self.assertEqual(comparison["scope"], "series")
        self.assertEqual(comparison["cohort_label"], self.series.name)
        self.assertEqual(comparison["cohort_race_count"], 3)
        # 2024 medians sit between 2023 (faster) and 2025 (slower): rank 2 of 3.
        self.assertEqual(comparison["median"]["rank"], 2)
        self.assertEqual(comparison["winner"]["rank"], 2)

    def test_series_scope_adds_average_race_distribution_to_buckets(self):
        response = self.client.get(
            f"/api/races/{self.editions[2024].id}/stats",
            {"compare_to": "series"},
        )
        self.assertEqual(response.status_code, 200)
        buckets = response.json()["sub_x_buckets"]
        # 10k buckets: <40, 40-45, 45-50, 50-60, 60+.
        # 2023 finishes at 40,45,50,55,60 -> 0/20/20/40/20 %.
        # 2025 finishes at 42,47,52,57,62 -> 0/20/20/40/20 %.
        self.assertEqual(
            [bucket["average_percentage"] for bucket in buckets],
            [0.0, 20.0, 20.0, 40.0, 20.0],
        )
        # The race itself (41,46,51,56,61) is not part of its own average.
        self.assertEqual(
            [bucket["percentage"] for bucket in buckets],
            [0.0, 20.0, 20.0, 40.0, 20.0],
        )

    def test_average_race_weights_each_race_equally(self):
        # A big, fast extra edition must count as one race, not as 20 runners.
        big_race = Race.objects.create(
            name="Testhlaupið 2022 - 10 km",
            race_type="10k",
            date=date(2022, 6, 1),
            location="Reykjavík",
            distance_km=10.0,
            discipline="running",
            series=self.series,
        )
        for index in range(20):
            runner = Runner.objects.create(name=f"Hraður {index}", birth_year=1990, gender="M")
            Result.objects.create(
                race=big_race,
                runner=runner,
                participant_name=runner.name,
                finish_time=timedelta(minutes=35),
                status="finished",
            )
        response = self.client.get(
            f"/api/races/{self.editions[2024].id}/stats",
            {"compare_to": "series"},
        )
        buckets = response.json()["sub_x_buckets"]
        # Mean of 100 %, 0 % and 0 % under 40 minutes across the three peer races.
        self.assertEqual(buckets[0]["average_percentage"], 33.3)
        self.assertAlmostEqual(
            sum(bucket["average_percentage"] for bucket in buckets), 100.0, delta=0.2
        )

    def test_buckets_have_no_average_without_comparison(self):
        response = self.client.get(f"/api/races/{self.editions[2024].id}/stats")
        self.assertEqual(response.status_code, 200)
        for bucket in response.json()["sub_x_buckets"]:
            self.assertIsNone(bucket["average_percentage"])

    def test_series_scope_without_series_returns_no_comparison(self):
        lone_race = Race.objects.create(
            name="Stakt hlaup 2025 - 10 km",
            race_type="10k",
            date=date(2025, 5, 1),
            location="Akureyri",
            distance_km=10.0,
            discipline="running",
        )
        runner = Runner.objects.create(name="Stakur Hlaupari", birth_year=1990)
        Result.objects.create(
            race=lone_race,
            runner=runner,
            participant_name=runner.name,
            finish_time=timedelta(minutes=45),
            status="finished",
        )
        response = self.client.get(
            f"/api/races/{lone_race.id}/stats",
            {"compare_to": "series"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["comparison"])

    def test_default_scope_is_unchanged_similar_cohort(self):
        response = self.client.get(f"/api/races/{self.editions[2024].id}/stats")
        self.assertEqual(response.status_code, 200)
        comparison = response.json()["comparison"]
        # Only 3 similar races exist, below the similar-cohort minimum of 5.
        self.assertIsNone(comparison)


class BuildRaceSeriesCommandTests(TestCase):
    def _create_race(self, name, year, distance_km=5.0, race_type="5k"):
        return Race.objects.create(
            name=name,
            race_type=race_type,
            date=date(year, 5, 1),
            location="Reykjavík",
            distance_km=distance_km,
            discipline="running",
        )

    def test_groups_recurring_names_and_skips_singletons(self):
        recurring_a = self._create_race("Vorhlaup 2023 - 5 km", 2023)
        recurring_b = self._create_race("Vorhlaup 2024 - 5 km hlaup", 2024)
        singleton = self._create_race("Sumarhlaup 2024 - 7 km", 2024, distance_km=7.0, race_type="other")

        out = StringIO()
        call_command("build_race_series", stdout=out)

        recurring_a.refresh_from_db()
        recurring_b.refresh_from_db()
        singleton.refresh_from_db()

        self.assertIsNotNone(recurring_a.series_id)
        self.assertEqual(recurring_a.series_id, recurring_b.series_id)
        self.assertIsNone(singleton.series_id)
        self.assertEqual(RaceSeries.objects.count(), 1)
        self.assertEqual(recurring_a.series.name, "Vorhlaup - 5 km hlaup")

    def test_command_is_idempotent_and_respects_manual_assignment(self):
        recurring_a = self._create_race("Vorhlaup 2023 - 5 km", 2023)
        recurring_b = self._create_race("Vorhlaup 2024 - 5 km", 2024)
        call_command("build_race_series", stdout=StringIO())
        call_command("build_race_series", stdout=StringIO())
        self.assertEqual(RaceSeries.objects.count(), 1)

        manual_series = RaceSeries.objects.create(name="Handvirk röð")
        Race.objects.filter(id=recurring_a.id).update(series=manual_series)
        call_command("build_race_series", stdout=StringIO())
        recurring_a.refresh_from_db()
        self.assertEqual(recurring_a.series_id, manual_series.id)

    def test_dry_run_saves_nothing(self):
        self._create_race("Vorhlaup 2023 - 5 km", 2023)
        self._create_race("Vorhlaup 2024 - 5 km", 2024)
        out = StringIO()
        call_command("build_race_series", "--dry-run", stdout=out)
        self.assertEqual(RaceSeries.objects.count(), 0)
        self.assertIn("Dry run", out.getvalue())


class SeriesKeyNormalizationTests(TestCase):
    def test_build_key_strips_years_case_and_decimal_commas(self):
        self.assertEqual(
            RaceSeries.build_key("STJÖRNUHLAUPIÐ 2018 - 2 KM"),
            RaceSeries.build_key("Stjörnuhlaupið 2022 - 2 km hlaup"),
        )
        self.assertEqual(
            RaceSeries.build_key("Neshlaupið 2022 - 7.5 KM hlaup"),
            RaceSeries.build_key("Neshlaupið 2025 - 7,5 km"),
        )

    def test_strip_year_keeps_name_tidy(self):
        self.assertEqual(
            RaceSeries.strip_year("Gamlárshlaup ÍR 2024 - 10 km hlaup"),
            "Gamlárshlaup ÍR - 10 km hlaup",
        )
