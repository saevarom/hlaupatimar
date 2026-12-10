import json
from datetime import date

from django.core.cache import cache
from django.test import Client, TestCase

from races.models import Race, RaceCorrectionSuggestion


class RaceCorrectionSuggestionsApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.race = Race.objects.create(
            name="Mosfellsbær 10k",
            description="Road race",
            race_type="10k",
            date=date(2025, 5, 1),
            location="Mosfellsbær",
            distance_km=10.0,
            surface_type="road",
            discipline="running",
            organizer="Tímataka",
        )

    def test_create_correction_suggestion(self):
        response = self.client.post(
            f"/api/races/{self.race.id}/correction-suggestions",
            data=json.dumps({
                "suggested_surface_type": "trail",
                "suggested_race_type": "trail",
                "comment": "Þetta er í raun utanvegahlaup.",
                "submitter_name": "Testari",
                "submitter_email": "test@example.com",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["race_id"], self.race.id)
        self.assertEqual(payload["status"], "pending")
        self.assertEqual(payload["suggested_surface_type"], "trail")
        self.assertEqual(payload["suggested_race_type"], "trail")

        suggestion = RaceCorrectionSuggestion.objects.get(id=payload["id"])
        self.assertEqual(suggestion.current_surface_type, "road")
        self.assertEqual(suggestion.current_race_type, "10k")
        self.assertEqual(suggestion.comment, "Þetta er í raun utanvegahlaup.")

    def test_create_correction_suggestion_without_distance(self):
        response = self.client.post(
            f"/api/races/{self.race.id}/correction-suggestions",
            data=json.dumps({
                "suggested_discipline": "biking",
                "comment": "Þetta er hjólreiðaviðburður.",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        suggestion = RaceCorrectionSuggestion.objects.get()
        self.assertIsNone(suggestion.suggested_distance_km)
        self.assertEqual(suggestion.suggested_discipline, "biking")

    def test_rejects_noop_correction_suggestion(self):
        response = self.client.post(
            f"/api/races/{self.race.id}/correction-suggestions",
            data=json.dumps({
                "suggested_surface_type": "road",
                "suggested_distance_km": 10.0,
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(RaceCorrectionSuggestion.objects.count(), 0)
        self.assertIn("must differ", response.json()["detail"])

    def test_accepts_suggestion_for_race_with_invalid_current_distance(self):
        self.race.distance_km = 0.0
        self.race.save(update_fields=["distance_km"])

        response = self.client.post(
            f"/api/races/{self.race.id}/correction-suggestions",
            data=json.dumps({
                "suggested_distance_km": 2,
                "comment": "Rétt vegalengd er 2 km.",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        suggestion = RaceCorrectionSuggestion.objects.get()
        self.assertEqual(suggestion.current_distance_km, 0.0)
        self.assertEqual(suggestion.suggested_distance_km, 2.0)

    def test_apply_suggestion_updates_race_and_marks_done(self):
        suggestion = RaceCorrectionSuggestion.objects.create(
            race=self.race,
            current_surface_type=self.race.surface_type,
            current_distance_km=self.race.distance_km,
            current_discipline=self.race.discipline,
            current_race_type=self.race.race_type,
            suggested_surface_type="trail",
            suggested_distance_km=12.5,
            suggested_discipline="biking",
            suggested_race_type="other",
            comment="Manual correction",
        )

        suggestion.apply_to_race()

        self.race.refresh_from_db()
        suggestion.refresh_from_db()
        self.assertEqual(self.race.surface_type, "trail")
        self.assertEqual(self.race.distance_km, 12.5)
        self.assertEqual(self.race.discipline, "biking")
        self.assertEqual(self.race.race_type, "other")
        self.assertEqual(suggestion.status, "applied")
        self.assertIsNotNone(suggestion.reviewed_at)

    def test_reject_suggestion_marks_rejected(self):
        suggestion = RaceCorrectionSuggestion.objects.create(
            race=self.race,
            current_surface_type=self.race.surface_type,
            current_distance_km=self.race.distance_km,
            current_discipline=self.race.discipline,
            current_race_type=self.race.race_type,
            suggested_discipline="biking",
            comment="Not actually biking",
        )

        suggestion.reject()

        suggestion.refresh_from_db()
        self.assertEqual(suggestion.status, "rejected")
        self.assertIsNotNone(suggestion.reviewed_at)


class RaceCorrectionSuggestionSpamLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client = Client()
        self.races = [
            Race.objects.create(
                name=f"Spam target {index}",
                description="Road race",
                race_type="10k",
                date=date(2025, 5, 1),
                location="Reykjavik",
                distance_km=10.0,
                surface_type="road",
                discipline="running",
                organizer="Tímataka",
            )
            for index in range(8)
        ]

    def _post(self, race, ip="203.0.113.10", **overrides):
        body = {"suggested_surface_type": "trail", "comment": "Utanvegahlaup."}
        body.update(overrides)
        return self.client.post(
            f"/api/races/{race.id}/correction-suggestions",
            data=json.dumps(body),
            content_type="application/json",
            HTTP_X_REAL_IP=ip,
        )

    def test_one_client_is_limited_per_hour(self):
        statuses = [self._post(race).status_code for race in self.races[:6]]

        self.assertEqual(statuses, [200, 200, 200, 200, 200, 429])
        self.assertEqual(RaceCorrectionSuggestion.objects.count(), 5)

        blocked = self._post(self.races[6])
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked["Retry-After"], "3600")
        self.assertIn("detail", blocked.json())

        # Another client is unaffected.
        self.assertEqual(self._post(self.races[6], ip="203.0.113.99").status_code, 200)

    def test_forwarded_for_header_cannot_reset_the_client_limit(self):
        for race in self.races[:5]:
            self._post(race)

        response = self.client.post(
            f"/api/races/{self.races[5].id}/correction-suggestions",
            data=json.dumps({"suggested_surface_type": "trail"}),
            content_type="application/json",
            HTTP_X_REAL_IP="203.0.113.10",
            HTTP_X_FORWARDED_FOR="198.51.100.7",
        )

        self.assertEqual(response.status_code, 429)

    def test_pending_suggestions_per_race_are_capped(self):
        race = self.races[0]
        statuses = [
            self._post(race, ip=f"203.0.113.{index}").status_code for index in range(1, 7)
        ]

        self.assertEqual(statuses, [200, 200, 200, 200, 200, 429])

        # Reviewing one frees a slot.
        RaceCorrectionSuggestion.objects.filter(race=race).first().reject("spam")
        self.assertEqual(self._post(race, ip="203.0.113.50").status_code, 200)

    def test_site_wide_hourly_cap(self):
        from races import api

        for index in range(api.SUGGESTION_MAX_PER_HOUR):
            RaceCorrectionSuggestion.objects.create(
                race=self.races[index % 6 + 2],
                current_surface_type="road",
                current_distance_km=10.0,
                current_discipline="running",
                current_race_type="10k",
                suggested_surface_type="trail",
                status="rejected",
            )

        response = self._post(self.races[0])

        self.assertEqual(response.status_code, 429)
        self.assertFalse(RaceCorrectionSuggestion.objects.filter(race=self.races[0]).exists())

    def test_overlong_comment_and_name_are_rejected(self):
        long_comment = self._post(self.races[0], comment="x" * 2001)
        long_name = self._post(self.races[0], submitter_name="n" * 121)
        at_limit = self._post(self.races[0], comment="x" * 2000, submitter_name="n" * 120)

        self.assertEqual(long_comment.status_code, 400)
        self.assertEqual(long_name.status_code, 400)
        self.assertEqual(at_limit.status_code, 200)
        self.assertEqual(RaceCorrectionSuggestion.objects.count(), 1)
