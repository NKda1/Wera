"""15 Dec (M45): one paid or rate-limited provider call, as the trace, the metrics and the rollup see it.

Every provider call — a job API (`feeds.call`), a Serper query (`serper.Serper.search`), a Firecrawl
scrape or search (`firecrawl_search._retrying`) — runs inside `observed`, which:

* **sets the span's attributes**: `provider`, `endpoint` (host and path: no query, so no key, through
  `observability.clean_url`), `status` (the HTTP status, or the outcome when nothing was sent: `cached`,
  `refused`, `breaker_open`, an exception's name), `latency_ms`, `breaker_state` (open or closed),
  `quota_left` (the searches' share left today, from the guard) and `account_hash` — the first 12 hex
  characters of the account id's SHA-256, so a trace can be grouped by account without naming it;
* **records two metrics**: `provider.calls` (a counter) and `provider.latency` (a histogram, in ms, for the
  calls sent), each by provider and outcome (`ok`, `cached`, `refused`, `rate_limited`, `failed`);
* **adds to the day's rollup** (`provider_calls_daily`) the failures, the 429s and the latency of a call
  that was sent. The call itself was counted by `Guard.take` before it went, and the breaker's openings
  by `Guard.trip`.

A shared answer reads no meter (it is the hot path, and a hit means the breaker let it through). Nothing
here raises into the call it watches: telemetry that fails is a missing number.
"""

import contextlib
import hashlib
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from functools import cache
from typing import TYPE_CHECKING, Any

import logfire

from ..observability import clean_url

if TYPE_CHECKING:
    from .provider_guard import Guard

OUTCOMES = ("ok", "cached", "refused", "rate_limited", "failed")


@cache
def _metrics() -> tuple[Any, Any]:
    """Built on first use, after `logfire.configure()` (as `llm.gateway._metrics`)."""
    return (
        logfire.metric_counter("provider.calls", unit="1", description="Provider calls, by provider and outcome"),
        logfire.metric_histogram("provider.latency", unit="ms", description="Provider call latency, by provider and outcome"),
    )


def account_hash(account: str) -> str:
    """The first 12 hex characters of the account id's SHA-256: groupable, not readable."""
    return hashlib.sha256(account.encode()).hexdigest()[:12]


def endpoint_of(url: str) -> str:
    """Host and path, nothing after: `clean_url` masks the keys, and the query is dropped too."""
    return clean_url(url).split("?", 1)[0]


def outcome_of(status: int | str | None) -> str:
    """What a status means, for the metrics: an HTTP status by its class, an outcome by its kind."""
    if isinstance(status, int):
        if 200 <= status < 300:
            return "ok"
        return "rate_limited" if status == 429 else "failed"
    if status in ("cached", "coalesced"):
        return "cached"
    if status in ("refused", "breaker_open", "off", "throttled"):
        return "refused"
    return "failed"


class Call:
    """What the call inside `observed` learnt: set `status` (an HTTP status or an outcome) as it goes, and
    `sent()` once a request has gone out, so its latency counts."""

    def __init__(self) -> None:
        self.status: int | str | None = None
        self.span: Any = None  # the call's span, for a call site's own attributes
        # "open" when this call opened the breaker (a 429, a refusal of WERA, the last failure in the window).
        self.breaker: str | None = None
        self.went = False
        self.rate_limited = False

    def sent(self, status: int | str) -> None:
        self.went = True
        self.status = status
        if status == 429:
            self.rate_limited = True


@contextlib.contextmanager
def observed(
    provider: str,
    url: str,
    *,
    guard: "Guard | None" = None,
    span_name: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    call: Call | None = None,
    **attributes: Any,
) -> Iterator[Call]:
    """The span, metrics and rollup of one provider call (see the module's docstring). `span_name` keeps a
    call site's own span name ("provider {feed}"); `call` is one the call site made already (a fetch that
    closes over it); `attributes` go on the span as given."""
    call = call or Call()
    started = clock()
    with logfire.span(span_name or "provider {provider}", provider=provider, **attributes) as span:
        call.span = span
        try:
            yield call
        except BaseException as exc:
            if call.status is None or isinstance(call.status, int) and call.status < 300:
                call.status = type(exc).__name__
            raise
        finally:
            latency = max(int((clock() - started) * 1000), 0)
            _finish(span, provider, url, call, latency, guard)


def _finish(span: Any, provider: str, url: str, call: Call, latency: int, guard: "Guard | None") -> None:
    status = call.status if call.status is not None else "failed"
    outcome = outcome_of(status)
    try:
        account = _account(guard)
        attributes: dict[str, Any] = {
            "provider": provider,
            "endpoint": endpoint_of(url),
            "status": str(status),
            "latency_ms": latency,
            "account_hash": account_hash(account),
        }
        # The breaker's state is known without asking Redis: the guard checked it before the call (an open one
        # is the `breaker_open` status), and the call site says when this call opened it. Asking would be a
        # command on every call, which 9 Dec's round trips (M35) took out.
        attributes["breaker_state"] = call.breaker or ("open" if status == "breaker_open" else "closed")
        # The quota left is one more read, so only for a call that was sent and a provider with a day.
        if guard is not None and call.went and guard.daily is not None:
            left = guard.left_today()
            if left is not None:
                attributes["quota_left"] = left[0]
        span.set_attributes(attributes)
    except Exception:  # noqa: BLE001 — a span without its attributes is still the span
        account = None
    try:
        calls, histogram = _metrics()
        tags = {"provider": provider, "outcome": outcome}
        calls.add(1, tags)
        if call.went:
            histogram.record(latency, tags)
    except Exception:  # noqa: BLE001 — metrics that can't be recorded are a missing number
        pass
    if not call.went or account is None:
        return
    from ..services import provider_rollups

    day = guard.today() if guard is not None else datetime.now(UTC).date().isoformat()
    provider_rollups.record(
        provider,
        account,
        day,
        failures=1 if outcome == "failed" else 0,
        rate_limited=1 if call.rate_limited else 0,
        latency_ms=latency,
    )


def _account(guard: "Guard | None") -> str:
    if guard is not None:
        return guard._owner()  # noqa: SLF001 — the account the guard counts for
    from ..tenancy import current_user

    return current_user()
