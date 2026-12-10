from datetime import date, timedelta
from io import StringIO

from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase

from races.models import Race, RaceSeries, Result, Runner
from races.series_matching import cluster_races, describe_race, event_key, same_event, split_name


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

    def test_merges_fragmented_automatic_series(self):
        old_a = self._create_race("Jökulsárhlaup 2015 - 13 km", 2015, distance_km=13.0)
        old_b = self._create_race("Jökulsárhlaup 2016 - 13 km", 2016, distance_km=13.0)
        new_a = self._create_race("Jökulsárhlaup 2017 - 13 KM: HLJÓÐAKLETTAR - ÁSBYRGI", 2017, distance_km=13.0)
        new_b = self._create_race("Jökulsárhlaup 2018 - 13 KM: HLJÓÐAKLETTAR - ÁSBYRGI", 2018, distance_km=13.0)
        new_c = self._create_race("Jökulsárhlaup 2019 - 13 KM: HLJÓÐAKLETTAR - ÁSBYRGI", 2019, distance_km=13.0)
        small = RaceSeries.objects.create(name="Jökulsárhlaup - 13 km", key="jokulsarhlaup 13 km")
        big = RaceSeries.objects.create(name="Jökulsárhlaup - 13 KM: HLJÓÐAKLETTAR - ÁSBYRGI", key="jokulsarhlaup 13 km h a")
        Race.objects.filter(id__in=[old_a.id, old_b.id]).update(series=small)
        new_d = self._create_race("Jökulsárhlaup 2020 - 13 KM: HLJÓÐAKLETTAR - ÁSBYRGI", 2020, distance_km=13.0)
        Race.objects.filter(id__in=[new_a.id, new_b.id, new_c.id]).update(series=big)

        call_command("build_race_series", stdout=StringIO())

        self.assertEqual(
            set(Race.objects.filter(series=big).values_list("id", flat=True)),
            {old_a.id, old_b.id, new_a.id, new_b.id, new_c.id, new_d.id},
        )
        self.assertFalse(RaceSeries.objects.filter(id=small.id).exists())

    def test_manual_series_is_not_merged_and_attracts_matching_names(self):
        auto_a = self._create_race("Sumarhlaupið 2021 - 5 km", 2021)
        auto_b = self._create_race("Sumarhlaupið 2022 - 5 km", 2022)
        manual_a = self._create_race("Sumarhlaupið Olís 2023 - 5 km hlaup", 2023)
        manual_b = self._create_race("Sumarhlaupið Olís 2024 - 5 km hlaup", 2024)
        newcomer = self._create_race("Sumarhlaupið Olís 2025 - 5 km hlaup", 2025)
        auto = RaceSeries.objects.create(name="Sumarhlaupið - 5 km", key="sumarhlaupið 5 km")
        manual = RaceSeries.objects.create(name="Handvirk röð")
        Race.objects.filter(id__in=[auto_a.id, auto_b.id]).update(series=auto)
        Race.objects.filter(id__in=[manual_a.id, manual_b.id]).update(series=manual)

        out = StringIO()
        call_command("build_race_series", stdout=out)

        newcomer.refresh_from_db()
        self.assertEqual(newcomer.series_id, manual.id)
        self.assertEqual(Race.objects.filter(series=auto).count(), 2)
        self.assertEqual(Race.objects.filter(series=manual).count(), 3)
        self.assertIn("manually curated", out.getvalue())

        call_command("build_race_series", "--overwrite", stdout=StringIO())
        self.assertEqual(Race.objects.filter(series=manual).count(), 5)
        self.assertFalse(RaceSeries.objects.filter(id=auto.id).exists())

    def test_new_edition_joins_series_that_absorbed_its_wording(self):
        # An admin merged two automatic series; a later edition with either wording follows.
        first = self._create_race("Reykjavíkurmaraþon Íslandsbanka 2022 - 10 km", 2022, distance_km=10.0, race_type="10k")
        second = self._create_race("Islandsbanki Reykjavik Marathon 2023 - 10 K", 2023, distance_km=10.0, race_type="10k")
        third = self._create_race("Islandsbanki Reykjavik Marathon 2024 - 10 K", 2024, distance_km=10.0, race_type="10k")
        merged = RaceSeries.objects.create(name="Reykjavíkurmaraþon - 10 km", key="reykjavikurmaraþon islandsbanka 10 km")
        Race.objects.filter(id__in=[first.id, second.id]).update(series=merged)

        call_command("build_race_series", stdout=StringIO())

        third.refresh_from_db()
        self.assertEqual(third.series_id, merged.id)
        self.assertEqual(RaceSeries.objects.count(), 1)

    def test_reports_groups_with_several_races_in_one_year(self):
        self._create_race("Vorhlaup 2023 - 5 km", 2023)
        self._create_race("Vorhlaup 2023 - 5 km", 2023)
        self._create_race("Vorhlaup 2024 - 5 km", 2024)
        out = StringIO()
        call_command("build_race_series", "--dry-run", stdout=out)
        self.assertIn("several races from the same year", out.getvalue())


def _info(name, year, distance_km, month=6, day=15):
    return describe_race(name, name, date(year, month, day), distance_km)


def _clusters(*races):
    return {frozenset(race.ref for race in cluster) for cluster in cluster_races(races)}


class SeriesMatchingTests(SimpleTestCase):
    def assertSameSeries(self, *races):
        self.assertIn(frozenset(race.ref for race in races), _clusters(*races))

    def assertSeparate(self, *races):
        self.assertEqual(_clusters(*races), {frozenset({race.ref}) for race in races})

    def test_route_detail_added_to_race_part(self):
        self.assertSameSeries(
            _info("Jökulsárhlaup 2016 - 13 km", 2016, 13),
            _info("Jökulsárhlaup 2017 - 13 KM: HLJÓÐAKLETTAR - ÁSBYRGI", 2017, 13),
        )

    def test_sponsor_added_and_dropped(self):
        self.assertSameSeries(
            _info("Fjölnishlaupið 2019 - 10 KM hlaup", 2019, 10),
            _info("Fjölnishlaup Olís 2020 - 10 KM hlaup", 2020, 10),
            _info("Fjölnishlaupið 2025 - 10 km", 2025, 10),
        )

    def test_article_spacing_and_typos_in_event_name(self):
        self.assertSameSeries(
            _info("Hjartadagshlaup 2016 - 5 km", 2016, 5),
            _info("Hjartadagshlaupið 2017 - 5 KM hlaup", 2017, 5),
        )
        self.assertSameSeries(
            _info("Fjögurra skóga hlaupið 2016 - 17.6 km", 2016, 17.6),
            _info("Fjögurraskóga hlaupið 2017 - 17,6 km (Illugastaðir)", 2017, 17.6),
        )
        self.assertSameSeries(
            _info("106. Víðavangshlaup ÍR 2021 - Víðavangshlapu ÍR - 5 km", 2021, 5),
            _info("Víðavangshlaup ÍR 2025 - 5 km", 2025, 5),
        )

    def test_event_name_repeated_in_race_part(self):
        self.assertSameSeries(
            _info("Snæfellsjökulshlaupið 2018 - 22 km", 2018, 22),
            _info("Snæfellsjökulshlaupið 2019 - Snæfellsjökulshlaupið (22 km)", 2019, 22),
        )

    def test_marathon_distance_spellings(self):
        self.assertSameSeries(
            _info("Haustmaraþon 2016 - 42.2 km", 2016, 42.2),
            _info("Haustmaraþon 2017 - 42.195 km", 2017, 42.195),
            _info("Haustmaraþon 2018 - Maraþon (42,2 KM)", 2018, 42.2),
        )

    def test_small_distance_change(self):
        self.assertSameSeries(
            _info("Dyrfjallahlaup 2019 - Dyrfjallahlaup (23 KM)", 2019, 23),
            _info("Dyrfjallahlaup COROS 2021 - Dyrfjallahlaup (24 KM)", 2021, 24),
        )

    def test_same_class_with_changed_distance(self):
        self.assertSameSeries(
            _info("Víðavangshlaup Íslands 2022 - Karlar og Konur 20 ára og eldri - 8 km", 2022, 8),
            _info("Víðavangshlaup Íslands 2023 - Karlar og Konur 20 ára og eldri - 9 km", 2023, 9),
        )

    def test_different_distances_stay_apart(self):
        self.assertSeparate(
            _info("Akureyrarhlaup 2023 - 5 km hlaup", 2023, 5),
            _info("Akureyrarhlaup 2024 - 10 km hlaup", 2024, 10),
        )

    def test_different_events_stay_apart(self):
        self.assertSeparate(
            _info("Víðavangshlaup ÍR 2023 - 5 km", 2023, 5),
            _info("Víðavangshlaup Íslands 2024 - 5 km", 2024, 5),
        )
        self.assertSeparate(
            _info("Miðnæturhlaup goHusky 2023 - 5 km", 2023, 5),
            _info("Miðnæturhlaup Suzuki 2024 - 5 km", 2024, 5),
        )

    def test_numbered_rounds_stay_apart(self):
        round_one = _info("Powerade vetrarhlaupin - nr. 1 2023 - Powerade vetrarhlaup - nr. 1", 2023, 10, month=10, day=12)
        round_two = _info("Powerade vetrarhlaupin - nr. 2 2023 - Powerade vetrarhlaup - nr. 2", 2023, 10, month=11, day=9)
        later_one = _info("Powerade vetrarhlaupin 2025-2026 nr. 1", 2025, 10, month=10, day=9)
        self.assertEqual(
            _clusters(round_one, round_two, later_one),
            {frozenset({round_one.ref, later_one.ref}), frozenset({round_two.ref})},
        )

    def test_age_classes_stay_apart(self):
        self.assertSeparate(
            _info("Víðavangshlaup Íslands 2022 - Piltar og Stúlkur 13-14 ára - 2 km", 2022, 2),
            _info("Víðavangshlaup Íslands 2023 - Piltar og Stúlkur 15-17 ára - 3 km", 2023, 3),
        )

    def test_ambiguous_match_is_left_alone(self):
        plain = _info("Vorhlaup VMA 2017 - 5 km", 2017, 5)
        open_class = _info("Vorhlaup VMA 2018 - 5 KM (opinn flokkur)", 2018, 5)
        students = _info("Vorhlaup VMA 2018 - 5 KM (grunnskólanemar)", 2018, 5)
        self.assertSeparate(plain, open_class, students)

    def test_different_time_of_year_stays_apart(self):
        self.assertSeparate(
            _info("Vetrarhlaup 2023 - 10 km", 2023, 10, month=1, day=15),
            _info("Vetrarhlaup Olís 2024 - 10 km", 2024, 10, month=4, day=15),
        )
        self.assertSameSeries(
            _info("Vetrarhlaup 2023 - 10 km", 2023, 10, month=1, day=15),
            _info("Vetrarhlaup 2024 - 10 km", 2024, 10, month=4, day=15),
        )

    def test_same_year_is_never_merged_across_wordings(self):
        self.assertSeparate(
            _info("Akureyrarhlaup 2020 - 10 km hlaup", 2020, 10),
            _info("Akureyrarhlaup 2020 - Boðhlaup: 10 km", 2020, 10),
        )

    def test_split_name_and_event_key(self):
        self.assertEqual(
            split_name("Lífssporið - styrktarhlaup 2024 - 5 km hlaup"),
            ("Lífssporið - styrktarhlaup ", " - 5 km hlaup"),
        )
        self.assertEqual(event_key("105. Víðavangshlaup ÍR"), event_key("VÍÐAVANGSHLAUP ÍR"))
        self.assertTrue(same_event(event_key("Volcano Trail Run"), event_key("Þórsgata Volcano Trail Run")))
        self.assertFalse(same_event(event_key("Castelli Classic RR"), event_key("Castelli Classic TT")))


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
