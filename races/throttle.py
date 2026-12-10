"""
Rate limiting for outbound scraping requests.

Every request the scrapers make to a source site goes through one shared
throttle, which keeps a minimum gap between requests to the same site. The
gap is set with SCRAPE_MIN_INTERVAL_SECONDS (default 1 second; 0 disables it).
"""

import logging
import threading
import time
from typing import Callable, Dict, Optional
from urllib.parse import urlsplit

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

DEFAULT_MIN_INTERVAL_SECONDS = 1.0


def site_key(url: str) -> str:
    """
    Group a URL by site so sub-domains share one budget
    (www.corsa.is and results.corsa.is are the same site).
    """
    host = (urlsplit(url).hostname or '').lower()
    labels = host.split('.')
    if len(labels) > 2 and not host.replace('.', '').isdigit():
        return '.'.join(labels[-2:])
    return host


class SiteThrottle:
    """Keeps at least `min_interval` seconds between requests to one site."""

    def __init__(
        self,
        min_interval: Optional[float] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_allowed: Dict[str, float] = {}

    @property
    def min_interval(self) -> float:
        if self._min_interval is not None:
            return max(0.0, float(self._min_interval))
        return max(
            0.0,
            float(getattr(settings, 'SCRAPE_MIN_INTERVAL_SECONDS', DEFAULT_MIN_INTERVAL_SECONDS)),
        )

    def wait(self, url: str) -> float:
        """
        Block until a request to this URL's site is allowed.

        Returns the number of seconds waited. The slot is reserved under the
        lock, so concurrent callers queue up instead of bursting together.
        """
        interval = self.min_interval
        if interval <= 0:
            return 0.0

        key = site_key(url)
        if not key:
            return 0.0

        with self._lock:
            now = self._clock()
            start_at = max(now, self._next_allowed.get(key, now))
            self._next_allowed[key] = start_at + interval
            delay = start_at - now

        if delay > 0:
            logger.debug("Throttling request to %s for %.2fs", key, delay)
            self._sleep(delay)
        return delay

    def reset(self) -> None:
        with self._lock:
            self._next_allowed.clear()


scrape_throttle = SiteThrottle()


def throttled_get(url: str, **kwargs):
    """requests.get, after waiting for this site's rate limit."""
    scrape_throttle.wait(url)
    return requests.get(url, **kwargs)
