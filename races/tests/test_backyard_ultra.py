from datetime import date, timedelta
from importlib import import_module

from django.apps import apps
from django.test import Client, SimpleTestCase, TestCase

from races.models import BACKYARD_LAP_KM, Event, Race, Result, Runner
from races.scraper import TimatakaScraper
from races.services import ScrapingService


# (place, bib, name, club, gender, yob, laps, miles, race time)
ROWS = [
    ("1", "2", "Anna Sigurvegari", "", "F", "1987", "39", "162", "38:53:55"),
    ("DNF", "67", "Bjarni Annar", "Stjarnan", "M", "2004", "38", "158", "37:56:25"),
    ("DNF", "12", "Dagur Miðja", "", "M", "1990", "22", "91", "21:54:23"),
    ("DNF", "15", "Erla Jöfn", "", "F", "1992", "22", "91", "21:50:10"),
    ("DNF", "163", "Finnur Stuttur", "", "M", "1985", "1", "4", "00:51:38"),
    ("DNF", "170", "Gunnar Enginn", "", "M", "1980", "0", "0", ""),
]


def backyard_page(rows=ROWS) -> str:
    """A results page shaped like Timataka's backyard ultra table."""
    body = "".join(
        f'<tr><td class="hidden-xs">{place}</td><td>{bib}</td>'
        f'<td><a href="keppandi?race=1&cid={bib}">{name}</a></td>'
        f'<td class="hidden-xs">{club}</td><td class="hidden-xs">IS</td>'
        f'<td class="hidden-xs">{gender}</td><td class="hidden-xs">{yob}</td>'
        f"<td>53:55</td><td>(1) 46:51</td><td>(3) 55:06</td><td>51:31</td>"
        f"<td>{laps}</td><td>{miles}</td><td>{race_time}</td></tr>"
        for place, bib, name, club, gender, yob, laps, miles, race_time in rows
    )
    return f"""<html><head><title>TÍMATAKA: Bakgarður</title></head><body>
        <table class="table table-striped">
          <thead><tr><th class="hidden-xs">Place</th><th>BIB</th><th>Name</th>
            <th class="hidden-xs">Club</th><th class="hidden-xs">NAT</th>
            <th class="hidden-xs">Gender</th><th class="hidden-xs">YOB</th>
            <th>Last</th><th>Fastest</th><th>Slowest</th><th>AVG</th>
            <th>Laps</th><th>Miles</th><th>Race time</th></tr></thead>
          <tbody>{body}</tbody>
        </table></body></html>"""


class BackyardScraperTests(SimpleTestCase):
    def setUp(self):
        self.scraper = TimatakaScraper()

    def test_backyard_table_is_recognised_and_every_row_is_kept(self):
        data = self.scraper.scrape_race_results(backyard_page(), race_id=1)

        self.assertEqual(data["format"], "backyard")
        self.assertEqual(data["results_count"], len(ROWS))

        winner = data["results"][0]
        self.assertEqual(winner["name"], "Anna Sigurvegari")
        self.assertEqual(winner["laps"], 39)
        self.assertEqual(winner["year"], 1987)
        self.assertEqual(winner["rank"], 1)
        self.assertEqual(winner["finish_time"], timedelta(hours=38, minutes=53, seconds=55))

        # Marked DNF at the source, but still a row with laps and a time.
        runner_up = data["results"][1]
        self.assertIsNone(runner_up["rank"])
        self.assertEqual(runner_up["laps"], 38)
        self.assertNotIn("status", runner_up)

        # No lap completed: no time, kept because of the lap count.
        self.assertEqual(data["results"][-1]["laps"], 0)
        self.assertIsNone(data["results"][-1]["finish_time"])

    def test_ordinary_table_keeps_the_standard_format(self):
        html = """<html><body><table class="table table-striped">
            <thead><tr><th>Rank</th><th>BIB</th><th>Name</th><th>Year</th><th>Club</th><th>Time</th></tr></thead>
            <tbody><tr><td>1</td><td>5</td><td>Hlaupari</td><td>1990</td><td></td><td>00:40:00</td></tr></tbody>
            </table></body></html>"""
        data = self.scraper.scrape_race_results(html, race_id=1)

        self.assertEqual(data["format"], "standard")
        self.assertNotIn("laps", data["results"][0])

    def test_times_past_one_hundred_hours_are_parsed(self):
        self.assertEqual(
            self.scraper._parse_time("101:02:03"),
            timedelta(hours=101, minutes=2, seconds=3),
        )

    def test_race_type_comes_from_the_name(self):
        for name in ("Bakgarður 101", "Bakgarðshlaupið á Reyðarfirði", "Backyard Ultra 2021"):
            self.assertEqual(self.scraper._determine_race_type_from_name(name), "backyard")
        self.assertEqual(self.scraper._determine_race_type_from_name("Hengill Ultra"), "ultra")


class BackyardImportTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.event = Event.objects.create(
            name="Náttúruhlaup í Heiðmörk",
            date=date(2026, 9, 19),
            url="https://timataka.net/natturuhlaup-heidmork-2026/",
            discipline="running",
        )
        # Stored the way the event page yields it: no distance, no format.
        self.race = Race.objects.create(
            event=self.event,
            name="Náttúruhlaup í Heiðmörk",
            race_type="other",
            date=date(2026, 9, 19),
            location="Heiðmörk",
            distance_km=0.0,
            discipline="running",
            results_url="https://timataka.net/natturuhlaup-heidmork-2026/urslit/?race=1&cat=overall",
        )
        self.service = ScrapingService()
        self.outcome = self.service.scrape_and_save_race_results(backyard_page(), self.race.id)
        self.race.refresh_from_db()

    def result_for(self, name) -> Result:
        return Result.objects.get(race=self.race, runner__name=name)

    def test_race_becomes_a_backyard_with_the_lap_as_distance(self):
        self.assertEqual(self.outcome["saved"], len(ROWS))
        self.assertEqual(self.outcome["errors"], 0)
        self.assertEqual(self.race.race_type, "backyard")
        self.assertAlmostEqual(self.race.distance_km, BACKYARD_LAP_KM)
        self.assertEqual(self.race.discipline, "running")

    def test_results_carry_laps_distance_gender_and_birth_year(self):
        winner = self.result_for("Anna Sigurvegari")
        self.assertEqual(winner.laps, 39)
        self.assertAlmostEqual(winner.distance_km, 261.5)
        self.assertEqual(winner.finish_time, timedelta(hours=38, minutes=53, seconds=55))
        self.assertEqual(winner.runner.gender, "F")
        self.assertEqual(winner.runner.birth_year, 1987)

    def test_only_the_last_runner_standing_finishes(self):
        self.assertEqual(self.result_for("Anna Sigurvegari").status, "finished")

        # Everyone else is a DNF by tradition, but keeps laps and time.
        runner_up = self.result_for("Bjarni Annar")
        self.assertEqual(runner_up.status, "dnf")
        self.assertEqual(runner_up.laps, 38)
        self.assertEqual(runner_up.finish_time, timedelta(hours=37, minutes=56, seconds=25))
        self.assertEqual(self.result_for("Finnur Stuttur").status, "dnf")

        no_lap = self.result_for("Gunnar Enginn")
        self.assertEqual(no_lap.status, "dnf")
        self.assertEqual(no_lap.laps, 0)
        self.assertEqual(no_lap.finish_time, timedelta(0))

    def test_rescrape_updates_laps_without_duplicating(self):
        rows = list(ROWS)
        rows[4] = ("DNF", "163", "Finnur Stuttur", "", "M", "1985", "3", "12", "02:51:38")
        self.service.scrape_and_save_race_results(
            backyard_page(rows), self.race.id, skip_existing_check=True
        )

        self.assertEqual(Result.objects.filter(race=self.race).count(), len(ROWS))
        updated = self.result_for("Finnur Stuttur")
        self.assertEqual(updated.laps, 3)
        self.assertAlmostEqual(updated.distance_km, 20.1)

    def test_event_reprocessing_keeps_the_backyard_type(self):
        self.service._create_race_from_event_data(
            {
                "name": self.race.name,
                "race_type": "other",
                "date": self.race.date,
                "location": "Heiðmörk",
                "distance_km": 0.0,
                "source_url": self.event.url,
                "results_url": self.race.results_url,
            },
            self.event,
        )
        self.race.refresh_from_db()

        self.assertEqual(self.race.race_type, "backyard")
        self.assertAlmostEqual(self.race.distance_km, BACKYARD_LAP_KM)

    def test_results_table_ranks_by_laps_then_time(self):
        rows = self.client.get(f"/api/races/{self.race.id}/results-table").json()

        self.assertEqual(
            [row["runner_name"] for row in rows],
            [
                "Anna Sigurvegari",
                "Bjarni Annar",
                "Erla Jöfn",  # same laps as Dagur, shorter time
                "Dagur Miðja",
                "Finnur Stuttur",
                "Gunnar Enginn",
            ],
        )
        self.assertEqual([row["position"] for row in rows], [1, 2, 3, 4, 5, None])
        self.assertEqual(
            [row["status"] for row in rows],
            ["finished", "dnf", "dnf", "dnf", "dnf", "dnf"],
        )
        self.assertEqual(rows[1]["finish_time"], "P1DT13H56M25S")
        self.assertEqual(rows[0]["laps"], 39)
        self.assertAlmostEqual(rows[0]["distance_km"], 261.5)

    def test_race_lists_report_the_winner_not_the_first_to_stop(self):
        rows = self.client.get("/api/races/search", {"q": "Heiðmörk"}).json()
        race_row = next(row for row in rows if row["id"] == self.race.id)

        self.assertEqual(race_row["race_type"], "backyard")
        self.assertEqual(race_row["winning_laps"], 39)
        self.assertEqual(race_row["winning_time"], "P1DT14H53M55S")
        self.assertIsNone(race_row["speed_index"])

    def test_stats_are_built_on_laps(self):
        stats = self.client.get(f"/api/races/{self.race.id}/stats").json()

        self.assertEqual(stats["finished"], 1)
        self.assertEqual(stats["dnf"], 5)
        self.assertEqual(stats["lap_stats"]["runners"], 5)
        self.assertEqual(stats["time_stats"]["winner"], "P1DT14H53M55S")
        self.assertIsNone(stats["comparison"])

        self.assertEqual(stats["lap_stats"]["winner"], 39)
        self.assertAlmostEqual(stats["lap_stats"]["winner_distance_km"], 261.5)
        self.assertAlmostEqual(stats["lap_stats"]["lap_km"], BACKYARD_LAP_KM)
        self.assertEqual(stats["lap_stats"]["median"], 22.0)
        self.assertEqual(stats["lap_stats"]["average"], 24.4)

        self.assertEqual(
            [(bucket["label"], bucket["count"]) for bucket in stats["sub_x_buckets"]],
            [
                ("1–6 hringir", 1),
                ("7–12 hringir", 0),
                ("13–18 hringir", 0),
                ("19–24 hringir", 2),
                ("25+ hringir", 2),
            ],
        )

    def test_series_comparison_is_not_offered(self):
        stats = self.client.get(
            f"/api/races/{self.race.id}/stats", {"compare_to": "series"}
        ).json()
        self.assertIsNone(stats["comparison"])

    def test_runner_history_shows_the_distance_the_runner_covered(self):
        runner = Runner.objects.get(name="Bjarni Annar")
        payload = self.client.get(f"/api/races/runners/{runner.id}").json()
        entry = payload["race_history"][0]

        self.assertEqual(entry["race_type"], "backyard")
        self.assertEqual(entry["laps"], 38)
        self.assertAlmostEqual(entry["distance_km"], 254.8)


class OrdinaryRaceUnaffectedTests(TestCase):
    def test_fastest_time_still_wins_and_ranks_first(self):
        race = Race.objects.create(
            name="Venjulegt 10 km",
            race_type="10k",
            date=date(2026, 6, 1),
            location="Reykjavík",
            distance_km=10.0,
            discipline="running",
        )
        slow = Runner.objects.create(name="Hægur", birth_year=1990)
        fast = Runner.objects.create(name="Hraður", birth_year=1991)
        Result.objects.create(race=race, runner=slow, finish_time=timedelta(minutes=50))
        Result.objects.create(race=race, runner=fast, finish_time=timedelta(minutes=35))

        client = Client()
        rows = client.get(f"/api/races/{race.id}/results-table").json()
        self.assertEqual([row["runner_name"] for row in rows], ["Hraður", "Hægur"])
        self.assertIsNone(rows[0]["laps"])

        race_row = next(
            row for row in client.get("/api/races/search", {"q": "Venjulegt"}).json()
            if row["id"] == race.id
        )
        self.assertEqual(race_row["winning_time"], "P0DT00H35M00S")
        self.assertIsNone(race_row["winning_laps"])
        self.assertEqual(race_row["distance_km"], 10.0)


ORDINARY_PAGE = """<html><body><table class="table table-striped">
    <thead><tr><th>Rank</th><th>BIB</th><th>Name</th><th>Year</th><th>Club</th><th>Time</th></tr></thead>
    <tbody>
      <tr><td>1</td><td>5</td><td>Hraður Hringur</td><td>1990</td><td></td><td>00:31:00</td></tr>
      <tr><td>2</td><td>6</td><td>Hægur Hringur</td><td>1991</td><td></td><td>00:40:00</td></tr>
    </tbody></table></body></html>"""


class BackyardNameOnlyTests(TestCase):
    """A backyard name is a guess; the results table settles the format."""

    def setUp(self):
        self.service = ScrapingService()
        self.event = Event.objects.create(
            name="Bakgarður Náttúruhlaupa 2020",
            date=date(2020, 9, 19),
            url="https://timataka.net/bakgardur2020/",
        )
        self.race = Race.objects.create(
            event=self.event,
            name="Bakgarður Náttúruhlaupa 2020 - Einn hringur",
            race_type="backyard",
            date=date(2020, 9, 19),
            location="Heiðmörk",
            distance_km=0.0,
            results_url="https://timataka.net/bakgardur2020/urslit/?race=2&cat=overall",
        )

    def test_ordinary_results_table_overrules_the_name(self):
        self.service.scrape_and_save_race_results(ORDINARY_PAGE, self.race.id)
        self.race.refresh_from_db()

        self.assertEqual(self.race.race_type, "other")
        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)

    def test_event_reprocessing_does_not_bring_the_name_guess_back(self):
        self.service.scrape_and_save_race_results(ORDINARY_PAGE, self.race.id)
        self.race.refresh_from_db()
        self.service._create_race_from_event_data(
            {
                "name": self.race.name,
                "race_type": "backyard",
                "date": self.race.date,
                "location": "Heiðmörk",
                "distance_km": 0.0,
                "source_url": self.event.url,
                "results_url": self.race.results_url,
            },
            self.event,
        )
        self.race.refresh_from_db()

        self.assertEqual(self.race.race_type, "other")

    def test_empty_results_page_leaves_the_guess_alone(self):
        empty = ORDINARY_PAGE.split("<tbody>")[0] + "<tbody></tbody></table></body></html>"
        self.service.scrape_and_save_race_results(empty, self.race.id)
        self.race.refresh_from_db()

        self.assertEqual(self.race.race_type, "backyard")


class BackyardDisciplineTests(TestCase):
    def test_backyard_table_makes_race_and_event_public(self):
        event = Event.objects.create(
            name="Bakgarður 101 - 2026",
            date=date(2026, 5, 9),
            url="https://timataka.net/bakgardur101-2026/",
        )
        Event.objects.filter(id=event.id).update(discipline="unknown")
        race = Race.objects.create(
            event=event,
            name="Bakgarður 101 - 2026",
            race_type="other",
            date=date(2026, 5, 9),
            location="Reykjavík",
            distance_km=0.0,
        )
        Race.objects.filter(id=race.id).update(discipline="unknown")

        ScrapingService().scrape_and_save_race_results(backyard_page(), race.id)

        self.assertTrue(Race.public.filter(id=race.id).exists())
        self.assertTrue(Event.public.filter(id=event.id).exists())

    def test_repair_migration_fixes_discipline_and_mistyped_races(self):
        event = Event.objects.create(
            name="Viðburður 101", date=date(2025, 5, 10), url="https://timataka.net/v101-2025/"
        )
        Event.objects.filter(id=event.id).update(discipline="unknown")
        hidden = Race.objects.create(
            event=event, name="Garður 101", race_type="backyard",
            date=date(2025, 5, 10), location="Reykjavík", distance_km=1.0,
        )
        Race.objects.filter(id=hidden.id).update(discipline="unknown")

        mistyped = Race.objects.create(
            name="Einn hringur", race_type="backyard",
            date=date(2020, 9, 19), location="Heiðmörk", distance_km=1.0,
        )
        Result.objects.create(
            race=mistyped,
            runner=Runner.objects.create(name="Einn", birth_year=1990),
            finish_time=timedelta(minutes=31),
        )
        real = Race.objects.create(
            name="Alvöru", race_type="backyard",
            date=date(2024, 9, 21), location="Heiðmörk", distance_km=1.0,
        )
        Result.objects.create(
            race=real,
            runner=Runner.objects.create(name="Tveir", birth_year=1991),
            finish_time=timedelta(hours=5),
            laps=5,
        )

        migration = import_module("races.migrations.0025_backyard_discipline_and_mistyped_races")
        migration.fix_backyard_races(apps, None)

        hidden.refresh_from_db()
        event.refresh_from_db()
        mistyped.refresh_from_db()
        real.refresh_from_db()
        self.assertEqual(hidden.discipline, "running")
        self.assertEqual(event.discipline, "running")
        self.assertEqual(mistyped.race_type, "other")
        self.assertEqual(real.race_type, "backyard")


class BackyardDnfConventionTests(TestCase):
    def test_race_without_a_winner_still_ranks_and_reports_the_leader(self):
        race = Race.objects.create(
            name="Bakgarður án sigurvegara", race_type="other",
            date=date(2025, 9, 20), location="Heiðmörk", distance_km=0.0, discipline="running",
        )
        # The last two both failed the same lap: nobody has a place.
        rows = [
            ("DNF", "1", "Fyrri Jafn", "", "M", "1990", "30", "125", "29:50:00"),
            ("DNF", "2", "Seinni Jafn", "", "F", "1991", "30", "125", "29:55:00"),
            ("DNF", "3", "Þriðji", "", "M", "1992", "10", "42", "09:55:00"),
        ]
        ScrapingService().scrape_and_save_race_results(backyard_page(rows), race.id)

        self.assertFalse(Result.objects.filter(race=race, status="finished").exists())

        client = Client()
        table = client.get(f"/api/races/{race.id}/results-table").json()
        self.assertEqual([row["position"] for row in table], [1, 2, 3])
        self.assertEqual(table[0]["runner_name"], "Fyrri Jafn")

        race_row = next(
            row for row in client.get("/api/races/search", {"q": "sigurvegara"}).json()
            if row["id"] == race.id
        )
        self.assertEqual(race_row["winning_laps"], 30)
        self.assertEqual(race_row["winning_time"], "P1DT05H50M00S")

    def test_migration_leaves_one_finisher_per_race(self):
        def make_race(name, laps_by_runner):
            race = Race.objects.create(
                name=name, race_type="backyard",
                date=date(2024, 9, 21), location="Heiðmörk", distance_km=1.0,
            )
            for runner_name, laps in laps_by_runner.items():
                Result.objects.create(
                    race=race,
                    runner=Runner.objects.create(name=runner_name, birth_year=1990),
                    finish_time=timedelta(hours=laps),
                    laps=laps,
                    status="finished" if laps else "dnf",
                )
            return race

        won = make_race("Með sigurvegara", {"A": 20, "B": 19, "C": 3, "D": 0})
        tied = make_race("Jafnt", {"E": 12, "F": 12, "G": 4})

        migration = import_module("races.migrations.0026_backyard_dnf_convention")
        migration.apply_backyard_dnf_convention(apps, None)

        def statuses(race):
            return dict(race.results.values_list("runner__name", "status"))

        self.assertEqual(statuses(won), {"A": "finished", "B": "dnf", "C": "dnf", "D": "dnf"})
        self.assertEqual(statuses(tied), {"E": "dnf", "F": "dnf", "G": "dnf"})
