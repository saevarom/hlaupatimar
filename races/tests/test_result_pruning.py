"""
Tests for removing stored results the source no longer lists.

Timataka removes, renumbers and renames participants after a race. A complete
re-scrape should leave the race matching the source instead of keeping the
rows it dropped.
"""

from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from races.models import Event, Race, Result, Runner, RunnerAlias
from races.services import ScrapingService


class ResultPruningTests(TestCase):
    def setUp(self):
        self.service = ScrapingService()
        self.addCleanup(self.service.corsa_scraper.close)
        event = Event.objects.create(
            name="Víðavangshlaup", date=date(2020, 4, 23), url="https://timataka.net/vidavangshlaup2020/"
        )
        self.race = Race.objects.create(
            event=event, name="5 km", description="", race_type="5k", date=date(2020, 4, 23),
            location="Reykjavik", distance_km=5.0, organizer="Tímataka", source="timataka.net",
            results_url="https://timataka.net/vidavangshlaup2020/urslit/?race=1&cat=overall",
        )

    def _row(self, name, bib, time="0:20:00", year=None):
        runner, _ = Runner.objects.get_or_create(name=name, birth_year=year, defaults={"nationality": "ISL"})
        return Result.objects.create(race=self.race, runner=runner, bib_number=bib, finish_time=time)

    def _many(self, count):
        return [self._row(f"Runner {index}", str(100 + index), year=1970 + index) for index in range(count)]

    def test_row_missing_from_the_scrape_is_removed_with_its_orphaned_runner(self):
        seen = self._many(10)
        stale = self._row("Vala Valþórsdóttir", "2731", "0:25:00", 1986)

        outcome = self.service.prune_results_missing_from_source(self.race, [row.id for row in seen])

        self.assertEqual(outcome["pruned"], 1)
        self.assertFalse(Result.objects.filter(id=stale.id).exists())
        self.assertFalse(Runner.objects.filter(name="Vala Valþórsdóttir").exists())
        self.assertEqual(Result.objects.filter(race=self.race).count(), 10)

    def test_runner_with_other_results_or_aliases_is_kept(self):
        seen = self._many(10)
        stale = self._row("Vala Valþórsdóttir", "2731", "0:25:00", 1986)
        other_race = Race.objects.create(
            event=self.race.event, name="10 km", description="", race_type="10k", date=date(2020, 4, 23),
            location="Reykjavik", distance_km=10.0, organizer="Tímataka", source="timataka.net",
        )
        Result.objects.create(race=other_race, runner=stale.runner, bib_number="5", finish_time="0:50:00")
        aliased = self._row("Alias Person", "2732", "0:26:00", 1987)
        RunnerAlias.objects.create(source_runner=aliased.runner, canonical_runner=seen[0].runner)

        self.service.prune_results_missing_from_source(self.race, [row.id for row in seen])

        self.assertEqual(Result.objects.filter(race=self.race).count(), 10)
        self.assertTrue(Runner.objects.filter(name="Vala Valþórsdóttir").exists())
        self.assertTrue(Runner.objects.filter(name="Alias Person").exists())

    def test_nothing_is_removed_when_too_many_rows_are_missing(self):
        rows = self._many(20)

        outcome = self.service.prune_results_missing_from_source(self.race, [row.id for row in rows[:10]])

        self.assertEqual(outcome["refused"], 10)
        self.assertEqual(outcome["pruned"], 0)
        self.assertEqual(Result.objects.filter(race=self.race).count(), 20)

    def test_nothing_is_removed_without_any_seen_rows(self):
        self._many(3)

        outcome = self.service.prune_results_missing_from_source(self.race, [])

        self.assertEqual(outcome, {"stale": 0, "pruned": 0, "kept": 0, "refused": 0})
        self.assertEqual(Result.objects.filter(race=self.race).count(), 3)

    def test_row_still_on_the_full_listing_is_kept(self):
        seen = self._many(10)
        ungendered = self._row("Kynlaus Keppandi", "900", "0:30:00", 1990)
        gone = self._row("Vala Valþórsdóttir", "2731", "0:25:00", 1986)
        listing = [{"bib": row.bib_number, "name": row.runner.name} for row in seen]
        listing.append({"bib": "900", "name": "Kynlaus Keppandi"})

        outcome = self.service.prune_results_missing_from_source(
            self.race, [row.id for row in seen], source_rows=listing
        )

        self.assertEqual((outcome["kept"], outcome["pruned"]), (1, 1))
        self.assertTrue(Result.objects.filter(id=ungendered.id).exists())
        self.assertFalse(Result.objects.filter(id=gone.id).exists())

    def test_respelled_and_renumbered_leftovers_are_removed(self):
        seen = self._many(10)
        current_spelling = self._row("Arnar Pétursson", "2522", "0:15:28", 1991)
        old_spelling = self._row("Arnar Petursson", "2522", "0:15:28", 1992)
        heidar_now = self._row("Heiðar Ingi Lýðsson", "2845", "0:22:08", 2014)
        vigdis_now = self._row("Vigdís Helgadottir", "2847", "0:29:45", 1980)
        heidar_before = Result.objects.create(
            race=self.race, runner=heidar_now.runner, bib_number="2847", finish_time="0:22:08"
        )
        current = seen + [current_spelling, heidar_now, vigdis_now]
        listing = [{"bib": row.bib_number, "name": row.runner.name} for row in current]

        outcome = self.service.prune_results_missing_from_source(
            self.race, [row.id for row in current], source_rows=listing
        )

        self.assertEqual(outcome["pruned"], 2)
        self.assertFalse(Result.objects.filter(id__in=[old_spelling.id, heidar_before.id]).exists())
        self.assertTrue(Runner.objects.filter(id=heidar_now.runner_id).exists())
        self.assertEqual(Result.objects.filter(race=self.race).count(), 13)

    def test_dry_run_counts_without_deleting(self):
        seen = self._many(10)
        self._row("Vala Valþórsdóttir", "2731", "0:25:00", 1986)

        outcome = self.service.prune_results_missing_from_source(
            self.race, [row.id for row in seen], dry_run=True
        )

        self.assertEqual(outcome["pruned"], 1)
        self.assertEqual(Result.objects.filter(race=self.race).count(), 11)


def results_page(rows):
    body = "".join(
        f"<tr><td>{rank}</td><td>{bib}</td><td>{name}</td><td>{year}</td><td></td><td>{time}</td></tr>"
        for rank, (bib, name, year, time) in enumerate(rows, start=1)
    )
    return (
        "<html><body><table class='table table-striped'><thead><tr>"
        "<th>Rank</th><th>BIB</th><th>Name</th><th>Year</th><th>Club</th><th>Time</th>"
        f"</tr></thead><tbody>{body}</tbody></table></body></html>"
    )


class RescrapePrunesStaleRowsTests(TestCase):
    """End to end through the command, with the three Timataka pages stubbed."""

    def setUp(self):
        event = Event.objects.create(
            name="Víðavangshlaup", date=date(2020, 4, 23), url="https://timataka.net/vidavangshlaup2020/"
        )
        self.race = Race.objects.create(
            event=event, name="5 km", description="", race_type="5k", date=date(2020, 4, 23),
            location="Reykjavik", distance_km=5.0, organizer="Tímataka", source="timataka.net",
            results_url="https://timataka.net/vidavangshlaup2020/urslit/?race=1&cat=overall",
        )
        self.men = [(str(10 + i), f"Karl {i}", 1980 + i, f"00:2{i}:00") for i in range(6)]
        self.women = [(str(30 + i), f"Kona {i}", 1980 + i, f"00:3{i}:00") for i in range(6)]

    def _rescrape(self, men, women, overall=None):
        pages = {"cat=m": results_page(men), "cat=f": results_page(women)}
        overall_page = results_page(overall if overall is not None else men + women)

        def fake_fetch(command, url, race=None, force_refresh=None):
            for marker, html in pages.items():
                if marker in url:
                    return html
            return overall_page

        out = StringIO()
        with patch(
            "races.management.commands.timataka_process_results.Command._fetch_results_page", fake_fetch
        ):
            call_command(
                "timataka_process_results", "--race-ids", str(self.race.id), "--verbosity", "2", stdout=out
            )
        return out.getvalue()

    def test_participant_removed_by_the_source_disappears_on_rescrape(self):
        self._rescrape(self.men, self.women)
        self.assertEqual(Result.objects.filter(race=self.race).count(), 12)

        output = self._rescrape(self.men[:-1], self.women)

        self.assertEqual(Result.objects.filter(race=self.race).count(), 11)
        self.assertFalse(Result.objects.filter(race=self.race, bib_number="15").exists())
        self.assertIn("Stale results removed: 1", output)

    def test_participant_only_on_the_overall_page_is_kept(self):
        self._rescrape(self.men, self.women)
        runner = Runner.objects.create(name="Kynlaus Keppandi", birth_year=1990, nationality="ISL")
        Result.objects.create(race=self.race, runner=runner, bib_number="900", finish_time="0:40:00")

        output = self._rescrape(
            self.men, self.women, overall=self.men + self.women + [("900", "Kynlaus Keppandi", 1990, "00:40:00")]
        )

        self.assertTrue(Result.objects.filter(race=self.race, bib_number="900").exists())
        self.assertIn("Stale results removed: 0", output)

    def test_empty_gender_page_does_not_wipe_the_race(self):
        self._rescrape(self.men, self.women)

        self._rescrape(self.men, [], overall=self.men)

        self.assertEqual(Result.objects.filter(race=self.race).count(), 12)
