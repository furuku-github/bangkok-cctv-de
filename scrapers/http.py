"""Polite HTTP: shared session, fixed delay between calls, retry with exponential backoff."""
from __future__ import annotations

import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "DSDE-2110531 student project (Chulalongkorn University)"


def session(retries: int = 5, backoff: float = 1.0, status_forcelist=(429, 500, 502, 503, 504),
            respect_retry_after: bool = True) -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    retry = Retry(total=retries, backoff_factor=backoff, status_forcelist=status_forcelist,
                  allowed_methods=("GET",), respect_retry_after_header=respect_retry_after)
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    return s


class Throttle:
    """Ensure at least `delay` seconds between consecutive calls."""

    def __init__(self, delay: float):
        self.delay = delay
        self._last = 0.0

    def wait(self) -> None:
        gap = time.monotonic() - self._last
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last = time.monotonic()
