"""
Tests for corsa.is payload extraction during and after live races.

During a race, corsa serves the same participants payload with only the
splits each runner has passed so far and no status field. The scraper must
not treat those checkpoint times as finish times (see the 2026 Reykjavik
Marathon incident where every runner was stored with their start-mat
offset as a finish time).
"""

import json

from django.test import SimpleTestCase

from races.corsa_scraper import CorsaScraper


def build_payload(participants, splits=None):
    """Wrap participants (and optional race-level splits) like a corsa Next.js page."""
    html = '<script>self.__next_f.push([1,"data"])</script>'
    body = '"participants":' + json.dumps(participants)
    if splits is not None:
        body += ',"stats":[],"splits":' + json.dumps(splits)
    return html + '{' + body + ',"ranked":true}'


MARATHON_SPLITS = [
    {"id": 287, "label": "Start"},
    {"id": 288, "label": "5 km"},
    {"id": 289, "label": "Finish"},
]


class CorsaLiveResultsTests(SimpleTestCase):
    def setUp(self):
        self.scraper = CorsaScraper()

    def test_mid_race_snapshot_skips_runners_still_on_course(self):
        participants = [
            # Only crossed the start mat: gunTime holds the start offset in ms.
            {"id": 1, "name": "Still Running", "bib": "4204", "gender": "male",
             "rankOverall": 1, "gunTime": [227], "chipTime": [0]},
            # Passed 5 km but not the finish.
            {"id": 2, "name": "Halfway There", "bib": "4234", "gender": "female",
             "rankOverall": 2, "gunTime": [547, 1500000], "chipTime": [0, 1499453]},
        ]
        results = self.scraper._extract_results_from_participants_payload(
            build_payload(participants, MARATHON_SPLITS)
        )
        self.assertEqual(results, [])

    def test_finishers_with_full_split_arrays_are_kept(self):
        participants = [
            {"id": 1, "name": "Winner Person", "bib": "1", "gender": "male",
             "rankOverall": 1,
             "gunTime": [0, 900000, 7800000], "chipTime": [0, 900000, 7800000]},
            {"id": 2, "name": "Still Running", "bib": "2", "gender": "female",
             "rankOverall": 2, "gunTime": [227], "chipTime": [0]},
        ]
        results = self.scraper._extract_results_from_participants_payload(
            build_payload(participants, MARATHON_SPLITS)
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'Winner Person')
        self.assertEqual(results[0]['gun_time_seconds'], 7800.0)
        self.assertEqual(results[0]['net_time_seconds'], 7800.0)

    def test_payload_without_splits_metadata_keeps_previous_behavior(self):
        participants = [
            {"id": 1, "name": "Some Runner", "bib": "1", "gender": "male",
             "rankOverall": 1, "gunTime": [0, 7800000], "chipTime": [0, 7800000]},
        ]
        results = self.scraper._extract_results_from_participants_payload(
            build_payload(participants)
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['gun_time_seconds'], 7800.0)

    def test_legacy_single_int_times_are_unaffected(self):
        participants = [
            {"id": 1, "name": "Legacy Runner", "bib": "1", "gender": "male",
             "rankOverall": 1, "gunTime": 7800000, "chipTime": 7795000},
        ]
        results = self.scraper._extract_results_from_participants_payload(
            build_payload(participants, MARATHON_SPLITS)
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['gun_time_seconds'], 7800.0)
        self.assertEqual(results[0]['net_time_seconds'], 7795.0)

    def test_explicit_dnf_still_stored_without_times(self):
        participants = [
            {"id": 1, "name": "Dropped Out", "bib": "9", "gender": "male",
             "rankOverall": 0, "status": "DidNotFinish",
             "gunTime": [0, 900000], "chipTime": [0, 900000]},
        ]
        results = self.scraper._extract_results_from_participants_payload(
            build_payload(participants, MARATHON_SPLITS)
        )
        self.assertEqual(len(results), 1)
        self.assertIsNone(results[0]['gun_time_seconds'])
        self.assertIsNone(results[0]['net_time_seconds'])

    def test_fractional_seconds_round_up_like_official_results(self):
        # Corsa displays 44:02 (43:49 chip) for 2641043/2628749 ms; storing
        # truncated values showed runners one second faster than official.
        from races.services import ScrapingService
        normalized = ScrapingService()._normalize_result_data(
            {
                'name': 'Magnus K',
                'bib_number': '1639',
                'gender': 'male',
                'gun_time_seconds': 2641.043,
                'net_time_seconds': 2628.749,
                'rank_overall': 128,
                'status': None,
            },
            'corsa.is',
        )
        self.assertEqual(normalized['finish_time'], '00:44:02')
        self.assertEqual(normalized['chip_time'], '00:43:49')

    def test_exact_second_times_do_not_round_up(self):
        from races.services import ScrapingService
        normalized = ScrapingService()._normalize_result_data(
            {
                'name': 'Exact Runner',
                'bib_number': '1',
                'gender': 'female',
                'gun_time_seconds': 2641.0,
                'net_time_seconds': 2628.0,
                'rank_overall': 1,
                'status': None,
            },
            'corsa.is',
        )
        self.assertEqual(normalized['finish_time'], '00:44:01')
        self.assertEqual(normalized['chip_time'], '00:43:48')

    def test_dns_rows_still_skipped(self):
        participants = [
            {"id": 1, "name": "No Show", "bib": "9", "gender": "male",
             "rankOverall": 0, "status": "DidNotStart",
             "gunTime": [], "chipTime": []},
        ]
        results = self.scraper._extract_results_from_participants_payload(
            build_payload(participants, MARATHON_SPLITS)
        )
        self.assertEqual(results, [])
