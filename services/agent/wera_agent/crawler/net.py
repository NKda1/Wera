"""The crawler's request (M32, 8 Dec): a turn from the rate limiter, then `http.request`, retried politely.

`Net.getter(vendor)` is the `get` the crawler hands `ats_feeds.fetch_body`, so every vendor's fetcher
— one list, pages, a detail per posting — is paced the same way without knowing it:

* **A turn first.** Each request waits for its host's (and vendor's) token (`ratelimit`). A turn
  that doesn't come within `crawler.max_wait_seconds` raises `Throttled`, and the board waits for
  the next cycle. `Throttled` is not an `httpx.HTTPError`, so `fetch_body` doesn't count our own
  pacing against the vendor's breaker.
* **Then `http.request`**, the one outbound client, so LinkedIn and demo mode are refused here too.
  The User-Agent is `crawler.contact`: a board's operator reading a log can see who to write to.
* **Retries.** A transport error is retried after a jittered backoff; a 429 or a 5xx slows the host
  (`penalise`) and is retried after its `Retry-After` — which the limiter holds the host for, so the
  next turn waits it out — or a backoff. The last answer goes back as it is, for `raise_for_status`.
  A success creeps the host's rate back up (`reward`).

Threads, on the shared sync client: the crawler's workers are threads, and a board's requests go one
after another. `Seen` keeps what a board's requests met — the list's status, ETag and Last-Modified,
the bytes and the count — for its snapshot and `wera crawl probe`.
"""

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import cache
from typing import Any

import httpx
import logfire

from ..config import CrawlerConfig, wera
from ..http import host_of, request
from ..sources.ats_feeds import Get
from .ratelimit import RateLimiter

# Backoff between retries: this doubled per attempt, capped, times a jitter of 0.5–1.5.
BACKOFF_SECONDS = 0.5
BACKOFF_MAX_SECONDS = 10.0


class Throttled(Exception):
    """A request whose host gave it no turn within `max_wait_seconds`: the board waits a cycle."""


@dataclass
class Seen:
    """What one board's requests met. The status and validators are the first successful answer's —
    the list's, since a vendor's details come after it."""

    status: int | None = None
    etag: str | None = None
    last_modified: str | None = None
    bytes: int = 0
    requests: int = 0
    throttled: bool = False

    def note(self, response: httpx.Response) -> None:
        self.requests += 1
        self.bytes += len(response.content or b"")
        if self.status is None or not 200 <= self.status < 300:
            self.status = response.status_code
            self.etag = response.headers.get("etag")
            self.last_modified = response.headers.get("last-modified")


def retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """A `Retry-After` header in seconds — it may be a number of seconds or an HTTP date — or None."""
    if not value or not value.strip():
        return None
    text = value.strip()
    try:
        return max(float(text), 0.0)
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max((when - (now or datetime.now(UTC))).total_seconds(), 0.0)


@cache
def _requests_metric() -> Any:
    """Made on first use, after `logfire.configure()` has run (the gateway's reason, `_metrics`)."""
    return logfire.metric_counter("wera.crawler.requests", unit="1", description="Crawler requests, by host and outcome")


class Net:
    """Requests for the crawler, each after its turn. One per crawler process, shared by its threads."""

    def __init__(
        self,
        limiter: RateLimiter,
        config: CrawlerConfig | None = None,
        *,
        sleep: Callable[[float], Any] = time.sleep,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self.limiter = limiter
        self.config = config or wera().crawler
        self.sleep = sleep
        self.rand = rand

    def getter(self, vendor: str | None, seen: Seen | None = None) -> Get:
        """The `get` for one board of `vendor`: what `ats_feeds.fetch_body` sends its requests through."""

        def get(method: str, url: str, **kwargs: Any) -> httpx.Response:
            return self.send(method, url, vendor=vendor, seen=seen, **kwargs)

        return get

    def send(
        self, method: str, url: str, *, vendor: str | None = None, seen: Seen | None = None, **kwargs: Any
    ) -> httpx.Response:
        host = host_of(url)
        headers = {"user-agent": self.config.contact, **(kwargs.pop("headers", None) or {})}
        attempts = max(self.config.retries, 0) + 1
        for attempt in range(attempts):
            if not self.limiter.acquire(host, vendor):
                if seen is not None:
                    seen.throttled = True
                _requests_metric().add(1, {"host": host, "outcome": "throttled"})
                raise Throttled(f"{host} gave no turn within {self.config.max_wait_seconds:.0f}s")
            try:
                response = request(method, url, headers=headers, **kwargs)
            except httpx.TransportError as exc:
                _requests_metric().add(1, {"host": host, "outcome": type(exc).__name__})
                if attempt + 1 >= attempts:
                    raise
                self.sleep(self._backoff(attempt))
                continue
            _requests_metric().add(1, {"host": host, "outcome": str(response.status_code)})
            if seen is not None:
                seen.note(response)
            if response.status_code == 429 or response.status_code >= 500:
                after = retry_after(response.headers.get("retry-after"))
                self.limiter.penalise(host, vendor, retry_after=after)
                if attempt + 1 >= attempts:
                    return response
                # With a Retry-After the limiter holds the host until then, so the next turn waits it out.
                if after is None:
                    self.sleep(self._backoff(attempt))
                continue
            self.limiter.reward(host, vendor)
            return response
        raise AssertionError("unreachable: the last attempt returns or raises")  # pragma: no cover

    def _backoff(self, attempt: int) -> float:
        return min(BACKOFF_SECONDS * 2**attempt, BACKOFF_MAX_SECONDS) * (0.5 + self.rand())
