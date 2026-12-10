"""
Tests for replacing estimated corsa.is race dates with real ones.

corsa.is lists events without dates, so discovery stores an estimate. Older
results pages embed the real start time of the race category; newer ones only
say when the results were generated.
"""

from datetime import date
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from races.models import Event, Race
from races.services import ScrapingService


def old_format_page(categories):
    """A www.corsa.is style page: escaped JSON with category start times."""
    edges = ",".join(
        '{\\"__typename\\":\\"CategoryNode\\",\\"node\\":{\\"__typename\\":\\"Category\\",'
        f'\\"id\\":{category_id},\\"name\\":\\"{name}\\",\\"dateFrom\\":{epoch_ms}}}}}'
        for category_id, name, epoch_ms in categories
    )
    return (
        '<html><script>self.__next_f.push([1,"{\\"slug\\":\\"hamingjuhlaupid\\",'
        '\\"dateFrom\\":1663459200000,\\"dateTo\\":1747483200000,'
        f'\\"categories\\":{{\\"edges\\":[{edges}]}}}}"])</script></html>'
    )


def new_format_page(generated_at):
    """A results.corsa.is style page: no race date, only generatedAt."""
    return (
        '<html><script>self.__next_f.push([1,"{\\"rowCount\\":172,'
        f'\\"generatedAt\\":\\"$D{generated_at}\\",\\"cachedAt\\":\\"$D2026-07-09T22:11:12.893Z\\"}}"])'
        '</script></html>'
    )


# 2025-05-17 11:00 UTC and 2025-05-18 09:00 UTC
MAY_17 = 1747479600000
MAY_18 = 1747558800000


class CorsaRaceDateTests(TestCase):
    def setUp(self):
        self.service = ScrapingService()
        self.addCleanup(self.service.corsa_scraper.close)
        self.event = Event.objects.create(
            name="Happiness Run 2025",
            date=date(2025, 6, 15),
            url="https://results.corsa.is/hamingjuhlaupid/401",
            source="corsa.is",
        )

    def _race(self, name, category_id, race_date=date(2025, 6, 15), html=""):
        return Race.objects.create(
            event=self.event,
            name=name,
            description="",
            race_type="other",
            date=race_date,
            location="Reykjavik",
            distance_km=7.8,
            organizer="Corsa",
            source="corsa.is",
            results_url=f"https://www.corsa.is/hamingjuhlaupid/results/{category_id}",
            cached_html=html,
        )

    def test_real_date_is_read_from_the_matching_category(self):
        scraper = self.service.corsa_scraper
        html = old_format_page([(401, "7.8 KM", MAY_17), (402, "Fun Run", MAY_18)])

        self.assertEqual(
            scraper.extract_race_date_from_html(html, "https://www.corsa.is/hamingjuhlaupid/results/401"),
            date(2025, 5, 17),
        )
        self.assertEqual(
            scraper.extract_race_date_from_html(html, "https://results.corsa.is/hamingjuhlaupid/402/overall"),
            date(2025, 5, 18),
        )

    def test_ambiguous_page_without_matching_category_gives_no_date(self):
        scraper = self.service.corsa_scraper
        html = old_format_page([(401, "7.8 KM", MAY_17), (402, "Fun Run", MAY_18)])

        self.assertIsNone(
            scraper.extract_race_date_from_html(html, "https://www.corsa.is/hamingjuhlaupid/results/999")
        )
        self.assertIsNone(scraper.extract_race_date_from_html(new_format_page("2025-05-17T14:00:00.000Z"), ""))
        self.assertIsNone(scraper.extract_race_date_from_html("", ""))

    def test_estimated_date_is_replaced_and_event_follows(self):
        race = self._race("Happiness Run 2025 - 7.8 KM", 401)

        new_date = self.service.update_corsa_race_date_from_html(
            race, old_format_page([(401, "7.8 KM", MAY_17)])
        )

        race.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(new_date, date(2025, 5, 17))
        self.assertEqual(race.date, date(2025, 5, 17))
        self.assertEqual(self.event.date, date(2025, 5, 17))

    def test_generated_date_only_pulls_back_a_later_stored_date(self):
        too_late = self._race("Happiness Run 2025 - 7.8 KM", 401)
        plausible = self._race("Happiness Run 2025 - Fun Run", 402, race_date=date(2025, 5, 10))
        page = new_format_page("2025-05-17T14:00:00.000Z")

        self.assertEqual(
            self.service.update_corsa_race_date_from_html(too_late, page), date(2025, 5, 17)
        )
        self.assertIsNone(self.service.update_corsa_race_date_from_html(plausible, page))

        plausible.refresh_from_db()
        self.assertEqual(plausible.date, date(2025, 5, 10))

    def test_non_corsa_races_are_never_changed(self):
        race = self._race("Timataka race", 401)
        Race.objects.filter(id=race.id).update(source="timataka.net")
        race.refresh_from_db()

        self.assertIsNone(
            self.service.update_corsa_race_date_from_html(
                race, old_format_page([(401, "7.8 KM", MAY_17)])
            )
        )

    def test_processing_results_corrects_the_date(self):
        race = self._race("Happiness Run 2025 - 7.8 KM", 401)

        self.service.scrape_and_save_race_results(
            old_format_page([(401, "7.8 KM", MAY_17)]), race.id, skip_existing_check=True
        )

        race.refresh_from_db()
        self.assertEqual(race.date, date(2025, 5, 17))

    def test_rediscovery_with_overwrite_keeps_corrected_dates(self):
        race = self._race("Happiness Run 2025 - 7.8 KM", 401, race_date=date(2025, 5, 17))
        Event.objects.filter(id=self.event.id).update(date=date(2025, 5, 17))
        self.event.refresh_from_db()

        self.service._create_or_update_corsa_race(
            self.event,
            {
                "name": "7.8 KM",
                "url": race.results_url,
                "race_type": "other",
                "distance_km": 7.8,
            },
            overwrite=True,
        )

        race.refresh_from_db()
        self.assertEqual(race.date, date(2025, 5, 17))
        self.assertEqual(Race.objects.filter(event=self.event).count(), 1)

    def test_backfill_command_uses_cached_pages(self):
        fixed = self._race(
            "Happiness Run 2025 - 7.8 KM", 401, html=old_format_page([(401, "7.8 KM", MAY_17)])
        )
        no_cache = self._race("Happiness Run 2025 - Fun Run", 402)

        dry = StringIO()
        call_command("corsa_backfill_dates", "--dry-run", stdout=dry)
        fixed.refresh_from_db()
        self.assertEqual(fixed.date, date(2025, 6, 15))
        self.assertIn("Would correct 1 of 1", dry.getvalue())

        out = StringIO()
        call_command("corsa_backfill_dates", stdout=out)
        fixed.refresh_from_db()
        no_cache.refresh_from_db()
        self.assertEqual(fixed.date, date(2025, 5, 17))
        self.assertEqual(no_cache.date, date(2025, 6, 15))
        self.assertIn("Corrected 1 of 1", out.getvalue())
