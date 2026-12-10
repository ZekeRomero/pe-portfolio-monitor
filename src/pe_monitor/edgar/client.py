"""HTTP access to SEC EDGAR: declared User-Agent, rate limit and disk cache.

NEVER RUN AGAINST THE LIVE SERVICE (see the package docstring). Every test
injects a fake ``opener``; no test makes a network call.

Fair-access rules this follows (from the SEC's "Accessing EDGAR Data" page):

* Automated requests must declare who is making them in the ``User-Agent``
  header, with a contact email. The value is read **only** from the
  ``SEC_USER_AGENT`` environment variable, e.g.
  ``SEC_USER_AGENT="Jane Doe jane@example.com"``. It is never hard-coded,
  never cached to disk and never written to any output file.
* The published ceiling is ten requests a second. This client defaults to
  five, half the ceiling, because a polite tool should not sit at the limit.
* Download only what is needed: responses are cached on disk (default
  ``.edgar_cache/``, gitignored) and reused for ``max_age_hours``.
"""

from __future__ import annotations

import gzip
import json
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from pe_monitor.errors import InputError

USER_AGENT_ENV = "SEC_USER_AGENT"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
DEFAULT_CACHE_DIR = Path(".edgar_cache")
#: Half the SEC's published ceiling of ten requests a second.
DEFAULT_REQUESTS_PER_SECOND = 5.0
MAX_REQUESTS_PER_SECOND = 10.0


def user_agent_from_env(environ: Mapping[str, str] | None = None) -> str:
    """The declared User-Agent from ``SEC_USER_AGENT``; refuse to run without one.

    A value without an ``@`` is rejected because the SEC asks for a contact
    email, and a request without one may be blocked.
    """
    value = (os.environ if environ is None else environ).get(USER_AGENT_ENV, "").strip()
    if "@" not in value:
        raise InputError(
            f"set {USER_AGENT_ENV} to a name and contact email, e.g. "
            f'{USER_AGENT_ENV}="Your Name you@example.com"; the SEC requires automated '
            f"requests to declare one"
        )
    return value


class RateLimiter:
    """Spaces calls at least ``1 / rate`` seconds apart.

    ``clock`` and ``sleep`` are injectable so the spacing can be tested
    without waiting.
    """

    def __init__(
        self,
        rate_per_second: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not 0 < rate_per_second <= MAX_REQUESTS_PER_SECOND:
            raise InputError(
                f"request rate must be in (0, {MAX_REQUESTS_PER_SECOND:g}] a second "
                f"(the SEC's published ceiling)"
            )
        self.interval = 1.0 / rate_per_second
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None

    def wait(self) -> None:
        """Block until the next call is allowed, then record it."""
        now = self._clock()
        if self._last is not None:
            delay = self._last + self.interval - now
            if delay > 0:
                self._sleep(delay)
                now += delay
        self._last = now


Opener = Callable[[Request], Any]


class EdgarClient:
    """Fetch JSON documents from EDGAR through a disk cache and a rate limiter."""

    def __init__(
        self,
        user_agent: str,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        limiter: RateLimiter | None = None,
        opener: Opener = urlopen,
        max_age_hours: float = 24.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._user_agent = user_agent
        self.cache_dir = cache_dir
        self._limiter = limiter or RateLimiter(DEFAULT_REQUESTS_PER_SECOND)
        self._opener = opener
        self._max_age_seconds = max_age_hours * 3600
        self._clock = clock

    def get_json(self, url: str, cache_name: str) -> Any:
        """The parsed JSON at ``url``, from cache when it is fresh enough."""
        cached = self.cache_dir / cache_name
        if cached.is_file() and self._clock() - cached.stat().st_mtime < self._max_age_seconds:
            return json.loads(cached.read_text(encoding="utf-8"))
        self._limiter.wait()
        request = Request(
            url,
            headers={"User-Agent": self._user_agent, "Accept-Encoding": "gzip"},
        )
        with self._opener(request) as response:
            body = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
        data = json.loads(body.decode("utf-8"))
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(data), encoding="utf-8")
        return data

    def company_facts(self, cik: int) -> dict[str, Any]:
        return self.get_json(COMPANY_FACTS_URL.format(cik=cik), f"companyfacts_CIK{cik:010d}.json")

    def ticker_map(self) -> dict[str, Any]:
        return self.get_json(TICKERS_URL, "company_tickers.json")


def cik_for_ticker(ticker_map: Mapping[str, Any], ticker: str) -> tuple[int, str]:
    """CIK and registered name for ``ticker`` from ``company_tickers.json``.

    That file is a mapping of row numbers to ``{"cik_str", "ticker",
    "title"}``. Tickers are matched case-insensitively; class-share tickers
    use a hyphen (``BRK-B``), so a dot is accepted as an alias.
    """
    wanted = ticker.strip().upper().replace(".", "-")
    for row in ticker_map.values():
        if str(row.get("ticker", "")).upper() == wanted:
            return int(row["cik_str"]), str(row.get("title", ""))
    raise InputError(f"ticker {ticker!r} not found in the SEC ticker file")
