"""
Tests for extracting races from a Timataka event page.

An event page without per-race result links has one results page and is one
race. Every distinct "N km" in the page text used to become its own race, all
sharing that one results URL.
"""

from django.test import SimpleTestCase

from races.scraper import TimatakaScraper

EVENT_URL = "https://timataka.net/fjallahlaup2025/"


def page(title: str, body: str) -> str:
    return f"<html><head><title>TÍMATAKA: {title}</title></head><body>{body}</body></html>"


class EventPageRaceExtractionTests(SimpleTestCase):
    def setUp(self):
        self.scraper = TimatakaScraper()

    def test_distances_in_page_text_do_not_create_extra_races(self):
        html = page(
            "Fjallahlaup 2025",
            "<p>Hlaupið er 22 km. Drykkjarstöð eftir 8 km og 15 km. "
            "Rásmark er 3 km frá bænum.</p>",
        )

        races = self.scraper.scrape_race_data_from_event_page(html, EVENT_URL)

        self.assertEqual(len(races), 1)
        self.assertEqual(races[0]["name"], "Fjallahlaup 2025")
        # Several distances are mentioned, so none of them is trusted.
        self.assertEqual(races[0]["distance_km"], 0.0)

    def test_single_distance_in_page_text_sets_the_race_distance(self):
        html = page("Vorhlaup 2025", "<p>Hlaupin er 10 km leið um bæinn.</p>")

        races = self.scraper.scrape_race_data_from_event_page(html, EVENT_URL)

        self.assertEqual(len(races), 1)
        self.assertEqual(races[0]["name"], "Vorhlaup 2025")
        self.assertEqual(races[0]["distance_km"], 10.0)
        self.assertEqual(
            races[0]["race_type"], self.scraper._determine_race_type_from_distance(10.0)
        )

    def test_distance_in_event_name_wins_over_page_text(self):
        html = page("Bæjarhlaup 5 km 2025", "<p>Einnig er boðið upp á 2 km skemmtiskokk.</p>")

        races = self.scraper.scrape_race_data_from_event_page(html, EVENT_URL)

        self.assertEqual(len(races), 1)
        self.assertEqual(races[0]["distance_km"], 5.0)

    def test_page_without_distance_is_a_single_race(self):
        html = page("Gamlárshlaup 2025", "<p>Velkomin í hlaupið.</p>")

        races = self.scraper.scrape_race_data_from_event_page(html, EVENT_URL)

        self.assertEqual(len(races), 1)
        self.assertEqual(races[0]["distance_km"], 0.0)

    def test_result_links_still_produce_one_race_per_link(self):
        html = page(
            "Tindahlaup 2025",
            "<h3>7 tindar 37 km</h3><a href='urslit/?race=1&cat=overall'>Úrslit</a>"
            "<h3>3 tindar 19 km</h3><a href='urslit/?race=2&cat=overall'>Úrslit</a>"
            "<p>Drykkjarstöð eftir 8 km.</p>",
        )

        races = self.scraper.scrape_race_data_from_event_page(html, EVENT_URL)

        self.assertEqual(len(races), 2)
        self.assertEqual(sorted(race["distance_km"] for race in races), [19.0, 37.0])
        self.assertEqual(len({race["results_url"] for race in races}), 2)
