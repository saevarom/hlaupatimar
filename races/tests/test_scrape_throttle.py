"""Tests for the shared rate limit on outbound scraping requests."""

from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from races import throttle
from races.throttle import SiteThrottle, site_key


class FakeTime:
    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 6))
        self.now += seconds


class SiteThrottleTests(SimpleTestCase):
    def _throttle(self, interval):
        fake = FakeTime()
        return SiteThrottle(min_interval=interval, clock=fake.clock, sleep=fake.sleep), fake

    def test_first_request_is_not_delayed(self):
        limiter, fake = self._throttle(2.0)

        self.assertEqual(limiter.wait("https://timataka.net/a/"), 0.0)
        self.assertEqual(fake.sleeps, [])

    def test_back_to_back_requests_are_spaced_by_the_interval(self):
        limiter, fake = self._throttle(2.0)

        for path in ("a", "b", "c"):
            limiter.wait(f"https://timataka.net/{path}/")

        self.assertEqual(fake.sleeps, [2.0, 2.0])

    def test_time_already_spent_counts_towards_the_interval(self):
        limiter, fake = self._throttle(2.0)

        limiter.wait("https://timataka.net/a/")
        fake.now += 1.5  # the request and parsing took a while
        limiter.wait("https://timataka.net/b/")
        fake.now += 5.0
        limiter.wait("https://timataka.net/c/")

        self.assertEqual(fake.sleeps, [0.5])

    def test_sites_are_limited_independently(self):
        limiter, fake = self._throttle(2.0)

        limiter.wait("https://timataka.net/a/")
        limiter.wait("https://results.corsa.is/x/1/overall")

        self.assertEqual(fake.sleeps, [])

    def test_subdomains_share_one_budget(self):
        limiter, fake = self._throttle(2.0)

        limiter.wait("https://www.corsa.is/x/results/1")
        limiter.wait("https://results.corsa.is/x/1/overall")

        self.assertEqual(fake.sleeps, [2.0])
        self.assertEqual(site_key("https://results.corsa.is/x"), "corsa.is")
        self.assertEqual(site_key("https://timataka.net/x"), "timataka.net")

    def test_zero_interval_disables_the_limit(self):
        limiter, fake = self._throttle(0)

        limiter.wait("https://timataka.net/a/")
        limiter.wait("https://timataka.net/b/")

        self.assertEqual(fake.sleeps, [])

    def test_interval_comes_from_settings_by_default(self):
        fake = FakeTime()
        limiter = SiteThrottle(clock=fake.clock, sleep=fake.sleep)

        with override_settings(SCRAPE_MIN_INTERVAL_SECONDS=3.0):
            limiter.wait("https://timataka.net/a/")
            limiter.wait("https://timataka.net/b/")

        self.assertEqual(fake.sleeps, [3.0])

    def test_throttled_get_waits_before_requesting(self):
        calls = []
        with patch.object(
            throttle.scrape_throttle, "wait", side_effect=lambda url: calls.append(("wait", url))
        ), patch.object(
            throttle.requests, "get", side_effect=lambda url, **kw: calls.append(("get", url, kw))
        ):
            throttle.throttled_get("https://timataka.net/a/", timeout=30)

        self.assertEqual(
            calls,
            [("wait", "https://timataka.net/a/"), ("get", "https://timataka.net/a/", {"timeout": 30})],
        )

    def test_scrapers_do_not_call_requests_get_directly(self):
        import pathlib

        races_dir = pathlib.Path(throttle.__file__).parent
        offenders = [
            str(path.relative_to(races_dir))
            for path in races_dir.rglob("*.py")
            if "tests" not in path.parts
            and path.name != "throttle.py"
            and "requests.get(" in path.read_text()
        ]
        self.assertEqual(offenders, [])
