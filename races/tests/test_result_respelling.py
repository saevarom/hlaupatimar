"""
Tests for keeping one result row per participant when the source edits them.

Timataka corrects results after a race: a name gains its diacritics or a
missing surname, or two participants have their bibs swapped. A re-scrape
used to add a second row for the same person each time.
"""

from datetime import date, timedelta

from django.test import TestCase

from races.models import Event, Race, Result, Runner
from races.services import ScrapingService


class ResultRespellingTests(TestCase):
    def setUp(self):
        self.service = ScrapingService()
        self.addCleanup(self.service.corsa_scraper.close)
        event = Event.objects.create(
            name="Víðavangshlaup", date=date(2026, 4, 23), url="https://timataka.net/vidavangshlaup2026/"
        )
        self.race = Race.objects.create(
            event=event, name="5 km", description="", race_type="5k", date=date(2026, 4, 23),
            location="Reykjavik", distance_km=5.0, organizer="Tímataka", source="timataka.net",
        )

    def _save(self, name, bib, time="00:20:00", year=None, **extra):
        data = {"name": name, "bib": bib, "finish_time": time, "year": year, **extra}
        return self.service._save_result_to_db(data, self.race)

    def test_is_respelling_rules(self):
        same = ScrapingService._is_respelling

        self.assertTrue(same("Arnar Petursson", 1991, "Arnar Pétursson", 1991))
        self.assertTrue(same("Jon Trausti Gudmundsson", None, "Jón Trausti Guðmundsson", None))
        self.assertTrue(same("Alexander", 2001, "Alexander Einarsson Olsen", 2001))
        self.assertTrue(same("Guðný Jóns", 1980, "Guðný Jónsdóttir", 1980))
        self.assertTrue(same("Unnur Aldís", None, "Unnur Aldís Kristinsdóttir", None))
        self.assertTrue(same("Rosa Gudmnundsdottir", 1975, "Rósa Ruth Guðmundsdóttir", 1975))

        self.assertFalse(same("Heiðar Ingi Lýðsson", 2014, "Vigdís Helgadottir", 1980))
        self.assertFalse(same("Alexander", 2001, "Alexander Einarsson Olsen", 1999))
        self.assertFalse(same("Alexander", None, "Alexander Einarsson Olsen", None))
        self.assertFalse(same("Jón Jónsson", 1980, "Anna Jónsdóttir", 1980))
        self.assertFalse(same("Rosa Gudmnundsdottir", None, "Rósa Ruth Guðmundsdóttir", None))

    def test_corrected_diacritics_reuse_the_row_and_follow_the_new_spelling(self):
        established = Runner.objects.create(name="Arnar Pétursson", birth_year=1991)
        first = self._save("Arnar Petursson", "2522", "00:15:28", 1991)

        second = self._save("Arnar Pétursson", "2522", "00:15:28", 1991)

        self.assertEqual(second.id, first.id)
        self.assertEqual(Result.objects.filter(race=self.race).count(), 1)
        self.assertEqual(Result.objects.get(id=first.id).runner_id, established.id)

    def test_completed_name_reuses_the_row(self):
        first = self._save("Bjarni Páll", "3065", "00:22:00", 1973)

        second = self._save("Bjarni Páll Ingason", "3065", "00:22:00", 1973)

        self.assertEqual(second.id, first.id)
        self.assertEqual(Result.objects.get(id=first.id).runner.name, "Bjarni Páll Ingason")

    def test_bib_given_to_a_different_person_gets_a_new_row(self):
        self._save("Heiðar Ingi Lýðsson", "2847", "00:22:08", 2014)

        self._save("Anna Jónsdóttir", "2847", "00:31:00", 1980)

        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)

    def test_swapped_bibs_move_the_rows_instead_of_adding_rows(self):
        heidar = self._save("Heiðar Ingi Lýðsson", "2847", "00:22:08", 2014)
        vigdis = self._save("Vigdís Helgadottir", "2845", "00:29:45", 1980)

        self._save("Heiðar Ingi Lýðsson", "2845", "00:22:08", 2014)
        self._save("Vigdís Helgadottir", "2847", "00:29:45", 1980)

        self.assertEqual(Result.objects.filter(race=self.race).count(), 2)
        self.assertEqual(Result.objects.get(id=heidar.id).bib_number, "2845")
        self.assertEqual(Result.objects.get(id=vigdis.id).bib_number, "2847")

    def test_namesakes_with_different_bibs_and_times_stay_separate(self):
        self._save("Jón Jónsson", "10", "00:20:00")
        self._save("Jón Jónsson", "11", "00:25:00")

        rows = Result.objects.filter(race=self.race)
        self.assertEqual(rows.count(), 2)
        self.assertEqual(rows.values("runner_id").distinct().count(), 2)
        self.assertEqual(
            sorted(rows.values_list("bib_number", "finish_time")),
            [("10", timedelta(minutes=20)), ("11", timedelta(minutes=25))],
        )
