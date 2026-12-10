"""
Tests for event processing status handling.

Events were marked with an undeclared 'processing' status before their races
were extracted. When the cron wrapper killed the command on timeout, the event
in flight stayed 'processing' and was never retried, because only 'discovered'
events are selected.
"""

from datetime import date
from unittest.mock import patch

from django.test import TestCase

from races.models import Event, Race
from races.services import ScrapingService


class ProcessEventsStatusTests(TestCase):
    def setUp(self):
        self.service = ScrapingService()
        self.event = Event.objects.create(
            name="Vorhlaup 2025",
            date=date(2025, 5, 1),
            url="https://timataka.net/vorhlaup2025/",
            source="timataka.net",
        )

    def _race_data(self):
        return [{
            'name': 'Vorhlaup 2025 - 10 km',
            'description': '',
            'race_type': '10k',
            'date': date(2025, 5, 1),
            'location': 'Reykjavik',
            'distance_km': 10.0,
            'organizer': 'Tímataka',
            'source_url': 'https://timataka.net/vorhlaup2025/urslit/?race=1',
            'results_url': 'https://timataka.net/vorhlaup2025/urslit/?race=1',
        }]

    def test_interrupted_run_leaves_event_queued_for_retry(self):
        # KeyboardInterrupt stands in for the process being killed: like a
        # signal, it is not caught by the per-event `except Exception`.
        with patch.object(
            self.service.timataka_scraper,
            'scrape_races_from_event_url',
            side_effect=KeyboardInterrupt,
        ):
            with self.assertRaises(KeyboardInterrupt):
                self.service.process_events_and_extract_races()

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, 'discovered')

        with patch.object(
            self.service.timataka_scraper,
            'scrape_races_from_event_url',
            return_value=self._race_data(),
        ):
            result = self.service.process_events_and_extract_races()

        self.event.refresh_from_db()
        self.assertEqual(result['processed'], 1)
        self.assertEqual(self.event.status, 'processed')
        self.assertIsNotNone(self.event.last_processed)
        self.assertEqual(Race.objects.filter(event=self.event).count(), 1)

    def test_status_is_always_a_declared_choice(self):
        declared = {value for value, _label in Event.STATUS_CHOICES}
        seen = []

        def record_status(*args, **kwargs):
            seen.append(Event.objects.get(id=self.event.id).status)
            return self._race_data()

        with patch.object(
            self.service.timataka_scraper,
            'scrape_races_from_event_url',
            side_effect=record_status,
        ):
            self.service.process_events_and_extract_races()

        self.assertEqual(seen, ['discovered'])
        self.assertIn(Event.objects.get(id=self.event.id).status, declared)

    def test_failed_event_records_error_and_time(self):
        with patch.object(
            self.service.timataka_scraper,
            'scrape_races_from_event_url',
            side_effect=RuntimeError("boom"),
        ):
            result = self.service.process_events_and_extract_races()

        self.event.refresh_from_db()
        self.assertEqual(result['errors'], 1)
        self.assertEqual(self.event.status, 'error')
        self.assertEqual(self.event.processing_error, 'boom')
        self.assertIsNotNone(self.event.last_processed)

    def test_reprocessing_clears_previous_error(self):
        self.event.status = 'error'
        self.event.processing_error = 'old failure'
        self.event.save()

        with patch.object(
            self.service.timataka_scraper,
            'scrape_races_from_event_url',
            return_value=self._race_data(),
        ):
            self.service.process_events_and_extract_races(event_ids=[self.event.id])

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, 'processed')
        self.assertEqual(self.event.processing_error, '')
