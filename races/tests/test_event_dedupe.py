"""
Tests for matching a discovered Timataka event to the stored one.

Discovery stores `/slug/urslit/` while an event page has no race links and
the bare `/slug` once it has them. Matching on the exact URL created a second
event when the page changed between discoveries.
"""

from datetime import date, timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from races.models import Event, Race, Result, Runner
from races.services import ScrapingService

BASE = "https://timataka.net/vetrarhlaup-2026-12-10"
RESULTS = f"{BASE}/urslit/?race=1&cat=overall"


class TimatakaEventKeyTests(TestCase):
    def test_event_page_and_results_page_share_a_key(self):
        key = ScrapingService.timataka_event_key
        expected = "timataka.net/vetrarhlaup-2026-12-10"

        for url in (
            BASE,
            f"{BASE}/",
            f"{BASE}/urslit/",
            f"{BASE}/urslit",
            f"{BASE}/raslisti/",
            "http://www.timataka.net/Vetrarhlaup-2026-12-10/urslit/",
            f"{BASE}/urslit/?cat=overall",
        ):
            self.assertEqual(key(url), expected, url)

    def test_race_specific_links_and_other_events_stay_distinct(self):
        key = ScrapingService.timataka_event_key

        self.assertEqual(key(f"{BASE}/urslit/?race=1&cat=overall"), key(f"{BASE}/raslisti/?race=1"))
        self.assertNotEqual(key(f"{BASE}/urslit/?race=1"), key(f"{BASE}/urslit/?race=2"))
        self.assertNotEqual(key(f"{BASE}/urslit/?race=1"), key(BASE))
        self.assertNotEqual(key(BASE), key("https://timataka.net/vetrarhlaup-2026-12-1"))


class EventDiscoveryMatchingTests(TestCase):
    def setUp(self):
        self.service = ScrapingService()
        self.addCleanup(self.service.corsa_scraper.close)

    def _discover(self, url):
        discovered = [{"name": "3. Powerade vetrarhlaupið", "date": date(2026, 12, 10), "url": url}]
        with patch.object(
            self.service.timataka_scraper, "discover_races_from_homepage", return_value=discovered
        ), patch.object(self.service, "_normalize_event_url", side_effect=lambda value: value):
            return self.service.discover_and_save_events()

    def test_event_stored_as_results_page_is_found_by_event_page_link(self):
        Event.objects.create(name="3. Powerade", date=date(2026, 12, 10), url=f"{BASE}/urslit/")

        result = self._discover(BASE)

        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(result["new"], 0)
        self.assertEqual(result["errors"], 0)

    def test_event_stored_as_event_page_is_found_by_results_page_link(self):
        Event.objects.create(name="3. Powerade", date=date(2026, 12, 10), url=BASE)

        self._discover(f"{BASE}/urslit/")

        self.assertEqual(Event.objects.count(), 1)

    def test_similar_slug_is_a_different_event(self):
        Event.objects.create(
            name="Other", date=date(2026, 12, 1), url="https://timataka.net/vetrarhlaup-2026-12-1/urslit/"
        )

        result = self._discover(BASE)

        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(result["new"], 1)


class DedupeEventsCommandTests(TestCase):
    def _event_with_race(self, url, results, name="Powerade nr. 3", results_url=RESULTS):
        event = Event.objects.create(name="3. Powerade", date=date(2026, 12, 10), url=url)
        race = Race.objects.create(
            event=event, name=name, description="", race_type="10k", date=date(2026, 12, 10),
            location="Reykjavik", distance_km=10.0, organizer="Tímataka", results_url=results_url,
        )
        for index in range(results):
            runner, _ = Runner.objects.get_or_create(name=f"Runner {index}", birth_year=1980 + index)
            Result.objects.create(
                race=race, runner=runner, bib_number=str(index + 1),
                finish_time=timedelta(minutes=40 + index), status="finished",
            )
        return event

    def test_redundant_duplicate_is_removed_and_event_page_is_kept(self):
        older = self._event_with_race(f"{BASE}/urslit/", results=3, name="Powerade nr. 3 - Úrslit / Results")
        newer = self._event_with_race(BASE, results=3)
        unrelated = self._event_with_race(
            "https://timataka.net/annad-hlaup/urslit/", results=2,
            results_url="https://timataka.net/annad-hlaup/urslit/?race=1&cat=overall",
        )

        dry = StringIO()
        call_command("dedupe_events", "--dry-run", stdout=dry)
        self.assertEqual(Event.objects.count(), 3)
        self.assertIn("Would delete 1 duplicate events (3 duplicate results)", dry.getvalue())

        out = StringIO()
        call_command("dedupe_events", stdout=out)

        self.assertFalse(Event.objects.filter(id=older.id).exists())
        self.assertTrue(Event.objects.filter(id=newer.id).exists())
        self.assertTrue(Event.objects.filter(id=unrelated.id).exists())
        self.assertEqual(Result.objects.filter(race__event=newer).count(), 3)
        self.assertEqual(Runner.objects.count(), 3)
        self.assertIn("Deleted 1 duplicate events", out.getvalue())

    def test_event_with_more_results_is_kept(self):
        fuller = self._event_with_race(f"{BASE}/urslit/", results=4)
        thinner = self._event_with_race(BASE, results=2)

        call_command("dedupe_events", stdout=StringIO())

        self.assertTrue(Event.objects.filter(id=fuller.id).exists())
        self.assertFalse(Event.objects.filter(id=thinner.id).exists())

    def test_duplicate_with_a_race_the_kept_event_lacks_is_left_alone(self):
        kept = self._event_with_race(BASE, results=3)
        different = self._event_with_race(
            f"{BASE}/urslit/", results=1, results_url=f"{BASE}/urslit/?race=2&cat=overall"
        )

        out = StringIO()
        call_command("dedupe_events", stdout=out)

        self.assertTrue(Event.objects.filter(id=kept.id).exists())
        self.assertTrue(Event.objects.filter(id=different.id).exists())
        self.assertIn("skipping event", out.getvalue())
        self.assertIn("skipped 1", out.getvalue())
