from datetime import date, timedelta
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from races.models import Event, Race, Result
from races.scraper import TimatakaScraper
from races.services import ScrapingService


FIXTURE = Path(settings.BASE_DIR) / "sample_data" / "timataka-results-with-dnf-table.html"
DNF_BIBS = {"3208", "2595", "3216"}
FINISHER_BIBS = ["2508", "3062", "2593", "2638", "2639"]


def load_fixture() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def without_second_table(html: str) -> str:
    """Drop the non-finisher table, leaving a page as Timataka normally serves it."""
    first_table_end = html.index("</table>") + len("</table>")
    second_table_start = html.index("<table", first_table_end)
    second_table_end = html.index("</table>", second_table_start) + len("</table>")
    return html[:second_table_start] + html[second_table_end:]


def results_page(finisher_rows: str, non_finisher_rows: str = "") -> str:
    second_table = ""
    if non_finisher_rows:
        second_table = f"""
        <table class="table table-striped">
          <thead><tr><th></th><th>BIB</th><th>Name</th><th>Year</th><th>Club</th><th></th></tr></thead>
          <tbody>{non_finisher_rows}</tbody>
        </table>"""
    return f"""<html><head><title>TÍMATAKA: Test</title></head><body>
        <table class="table table-striped">
          <thead><tr><th>Rank</th><th>BIB</th><th>Name</th><th>Year</th><th>Club</th>
            <th>Time</th><th>Behind</th><th>Chiptime</th><th></th></tr></thead>
          <tbody>{finisher_rows}</tbody>
        </table>{second_table}</body></html>"""


def finisher_row(rank, bib, name, time, chip=None, behind="") -> str:
    return (
        f"<tr><td>{rank}</td><td>{bib}</td><td>{name}</td><td>1990</td><td>Club</td>"
        f"<td>{time}</td><td>{behind}</td><td>{chip or time}</td><td></td></tr>"
    )


def non_finisher_row(bib, name, status) -> str:
    return f"<tr><td></td><td>{bib}</td><td>{name}</td><td>1990</td><td></td><td>{status}</td></tr>"


class TimatakaNonFinisherScraperTests(SimpleTestCase):
    def setUp(self):
        self.scraper = TimatakaScraper()

    def test_dnf_table_rows_are_returned_with_status_and_no_time(self):
        data = self.scraper.scrape_race_results(load_fixture(), race_id=1)

        non_finishers = [row for row in data["results"] if row.get("status")]
        self.assertEqual({row["bib"] for row in non_finishers}, DNF_BIBS)
        for row in non_finishers:
            self.assertEqual(row["status"], "DNF")
            self.assertIsNone(row["finish_time"])
            self.assertIsNone(row["chip_time"])
            self.assertIsNone(row["rank"])
            self.assertTrue(row["name"])
        by_bib = {row["bib"]: row for row in non_finishers}
        self.assertEqual(by_bib["2595"]["year"], 1993)
        self.assertEqual(data["results_count"], len(FINISHER_BIBS) + len(DNF_BIBS))

    def test_finishers_are_unaffected_by_the_dnf_table(self):
        with_table = self.scraper.scrape_race_results(load_fixture(), race_id=1)
        without_table = self.scraper.scrape_race_results(
            without_second_table(load_fixture()), race_id=1
        )

        finishers = [row for row in with_table["results"] if not row.get("status")]
        self.assertEqual([row["bib"] for row in finishers], FINISHER_BIBS)
        self.assertEqual(finishers, without_table["results"])
        self.assertEqual(finishers[0]["rank"], 1)
        self.assertEqual(finishers[0]["finish_time"], timedelta(minutes=15, seconds=18))

    def test_page_without_second_table_has_no_non_finishers(self):
        data = self.scraper.scrape_race_results(
            without_second_table(load_fixture()), race_id=1
        )

        self.assertEqual(data["results_count"], len(FINISHER_BIBS))
        self.assertFalse(any(row.get("status") for row in data["results"]))

    def test_dns_and_dsq_statuses_are_read(self):
        html = results_page(
            finisher_row(1, "1", "Finisher One", "00:40:00"),
            non_finisher_row("2", "No Show", "DNS")
            + non_finisher_row("3", "Cut Corner", "DSQ")
            + non_finisher_row("4", "Also Out", "dq")
            + non_finisher_row("5", "Not A Status", "Guest"),
        )

        data = self.scraper.scrape_race_results(html, race_id=1)

        statuses = {row["bib"]: row.get("status") for row in data["results"]}
        self.assertEqual(statuses, {"1": None, "2": "DNS", "3": "DSQ", "4": "DQ"})


class TimatakaNonFinisherServiceTests(TestCase):
    def setUp(self):
        self.service = ScrapingService()
        self.event = Event.objects.create(
            name="Status Event",
            date=date(2026, 4, 23),
            url="https://timataka.net/status-event/",
        )
        self.race = Race.objects.create(
            event=self.event,
            name="Status 5K",
            description="",
            race_type="5k",
            date=date(2026, 4, 23),
            location="Reykjavik",
            distance_km=5.0,
            organizer="Timataka",
            source="timataka.net",
            results_url="https://timataka.net/status-event/urslit/?race=1&cat=overall",
        )

    def _scrape(self, html, gender=None):
        return self.service.scrape_and_save_race_results(
            html, self.race.id, gender=gender, skip_existing_check=True
        )

    def test_normalize_maps_timataka_statuses(self):
        expected = {"DNF": "dnf", "DNS": "dns", "DSQ": "dq", "DQ": "dq", None: "finished"}
        for raw, status in expected.items():
            normalized = self.service._normalize_result_data(
                {"name": "A", "bib": "1", "finish_time": timedelta(minutes=20), "status": raw},
                "timataka.net",
            )
            self.assertEqual(normalized["status"], status)
            if status == "finished":
                self.assertEqual(normalized["finish_time"], timedelta(minutes=20))
            else:
                self.assertEqual(normalized["finish_time"], timedelta(0))
                self.assertIsNone(normalized["chip_time"])

    def test_page_with_dnf_table_stores_dnf_results(self):
        stats = self._scrape(load_fixture())

        self.assertEqual(stats["errors"], 0)
        self.assertEqual(stats["saved"], len(FINISHER_BIBS) + len(DNF_BIBS))
        dnf = Result.objects.filter(race=self.race, status="dnf")
        self.assertEqual(set(dnf.values_list("bib_number", flat=True)), DNF_BIBS)
        for result in dnf:
            self.assertEqual(result.finish_time, timedelta(0))
            self.assertIsNone(result.chip_time)
        finished = Result.objects.filter(race=self.race, status="finished")
        self.assertEqual(finished.count(), len(FINISHER_BIBS))
        self.assertFalse(finished.filter(finish_time=timedelta(0)).exists())

    def test_finisher_reclassified_as_dnf_keeps_one_row_with_dnf_status(self):
        live = results_page(
            finisher_row(1, "10", "Steady Runner", "00:20:00")
            + finisher_row(2, "11", "Later Dnf", "00:21:00", chip="00:20:50", behind="+01:00")
        )
        final = results_page(
            finisher_row(1, "10", "Steady Runner", "00:20:00"),
            non_finisher_row("11", "Later Dnf", "DNF"),
        )

        for gender in (None, "male"):
            self._scrape(live, gender=gender)
        for gender in (None, "male"):
            self._scrape(final, gender=gender)

        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)
        reclassified = Result.objects.get(race=self.race, bib_number="11")
        self.assertEqual(reclassified.status, "dnf")
        self.assertEqual(reclassified.finish_time, timedelta(0))
        self.assertIsNone(reclassified.chip_time)
        self.assertIsNone(reclassified.time_behind)

        steady = Result.objects.get(race=self.race, bib_number="10")
        self.assertEqual(steady.status, "finished")
        self.assertEqual(steady.finish_time, timedelta(minutes=20))

    def test_dnf_reinstated_as_finisher_gets_time_back(self):
        self._scrape(results_page(
            finisher_row(1, "10", "Steady Runner", "00:20:00"),
            non_finisher_row("11", "Back Again", "DNF"),
        ))
        self._scrape(results_page(
            finisher_row(1, "10", "Steady Runner", "00:20:00")
            + finisher_row(2, "11", "Back Again", "00:22:00")
        ))

        result = Result.objects.get(race=self.race, bib_number="11")
        self.assertEqual(result.status, "finished")
        self.assertEqual(result.finish_time, timedelta(minutes=22))
        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)

    def test_page_without_second_table_saves_only_finishers(self):
        stats = self._scrape(without_second_table(load_fixture()))

        self.assertEqual(stats["saved"], len(FINISHER_BIBS))
        self.assertEqual(
            set(Result.objects.filter(race=self.race).values_list("status", flat=True)),
            {"finished"},
        )

    def test_results_table_gives_non_finishers_no_position(self):
        self._scrape(load_fixture())

        response = self.client.get(f"/api/races/{self.race.id}/results-table")

        self.assertEqual(response.status_code, 200)
        rows = response.json()
        self.assertEqual(len(rows), len(FINISHER_BIBS) + len(DNF_BIBS))
        finishers = rows[: len(FINISHER_BIBS)]
        self.assertEqual([row["position"] for row in finishers], [1, 2, 3, 4, 5])
        self.assertEqual([row["bib_number"] for row in finishers], FINISHER_BIBS)
        for row in rows[len(FINISHER_BIBS):]:
            self.assertEqual(row["status"], "dnf")
            self.assertIsNone(row["position"])

    def test_race_stats_do_not_count_non_finishers_as_finishers(self):
        self._scrape(load_fixture())

        response = self.client.get(f"/api/races/{self.race.id}/stats")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["finished"], len(FINISHER_BIBS))
        self.assertEqual(body["dnf"], len(DNF_BIBS))
