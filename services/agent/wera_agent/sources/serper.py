"""Serper: Google's results over an API, for the Strategist's discovery stage (SRCH-20, stage 2).

Discovery used to be Firecrawl search: one query per title × board, sent with the place as an
exact phrase (`"London, UK"`), and 11 of the last run's 12 came back empty. A browser can't ask
Google either — its robots.txt disallows `/search` for every agent, and WERA doesn't fetch a page
that says no. Serper answers the same question over an API, at one credit a query.

What this module does and doesn't do:

* **Asks, and returns what came back.** Classifying a result (`sources.postings`) and queueing it
  (`sources.targets`) are the caller's; nothing here reads a page.
* **Counts every query against a cap** (`max_queries`), so a run's spend is bounded however many
  tiers the 8–12 rule (SRCH-26) asks for.
* **Retries what is worth retrying** — a rate limit, a server error, a dropped connection — up to
  three tries (SRCH-07), and stops for the run on a refused key rather than paying to be told again.
* **Never returns a LinkedIn link** (SRCH-03): open queries exclude it, and a result that slips
  through is dropped here.
* **Asks Redis first** (SRCH-33, `sources.provider_guard`), when the run has one: a query any search
  answered in the last three hours is served from there free and uncounted, one being asked right
  now is waited for rather than asked twice, and a Serper that is rate-limiting or failing, or
  whose day's budget is spent, isn't asked at all.
"""

import contextvars
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

import logfire

from ..errors import ApiError
from ..http import is_denied, request
from ..logging import redact
from ..settings import get_settings
from .provider_guard import Guard, answer_key
from .provider_telemetry import Call, observed

# 15 Dec (M45): the call `search` is observing, for `_send` to tell each answer's status.
_SEEN: contextvars.ContextVar[Call | None] = contextvars.ContextVar("serper_seen", default=None)

ENDPOINT = "https://google.serper.dev/search"
# Ten results is one credit; more costs more, and a posting past the tenth result is rarely one
# the person would have wanted first.
RESULTS_PER_QUERY = 10
MAX_TRIES = 3  # SRCH-07
BACKOFF_SECONDS = (1.0, 3.0)
# Google's date filter. Three weeks matches SRCH-24; if Serper won't take the numbered form the
# month is asked for instead and the Harvester's 21-day check does the cutting.
WINDOW = "qdr:w3"
FALLBACK_WINDOW = "qdr:m"


@dataclass(frozen=True)
class Result:
    url: str
    title: str
    snippet: str
    # As Google printed it ("3 days ago", "20 Oct 2026"), when it printed one.
    date: str | None
    position: int


@dataclass
class Serper:
    """One run's Serper client: the key, the cap, and what has been spent against it."""

    max_queries: int
    window: str = WINDOW
    sleep: Callable[[float], None] = time.sleep
    # SRCH-33: shared answers, the lock, the breaker and the day's meter. None asks Serper every time.
    guard: Guard | None = None
    # 23 Nov: a lookup client (a lead's original, an aggregator's copy, a preview read) may use the
    # whole Serper day; a search's client stops at `stop_at` of it, keeping the rest for lookups.
    lookups: bool = False
    sent: int = 0
    answered: int = 0
    # Queries answered from Redis: by an earlier search, or by one asking the same thing at once.
    cached: int = 0
    coalesced: int = 0
    errors: list[str] = field(default_factory=list)
    # Why the client stopped asking: "cap" once `max_queries` is reached, "breaker" while Serper
    # is being left alone, "daily_budget" when today's share is spent, "account_share" when this
    # account's part of it is (31 Nov), or an error code when Serper refused the key. A stopped
    # client answers every later query with None.
    stopped: str | None = None
    # 21 Nov (H4): a search's lookups go four at a time on one client, so the cap's check and the
    # count it checks are one step — two threads can't both take the last query. 3 Dec: and a
    # tier's searches (`strategist.SEARCHES_AT_ONCE`), so the other tallies are counted under it too.
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    # 3 Dec: `search` may be called from several threads at once (`strategist.discover`).
    thread_safe = True

    def __post_init__(self) -> None:
        key = get_settings().serper_api_key
        if key is None or not key.get_secret_value().strip():
            raise ApiError(424, "SERPER_KEY_MISSING", "Add SERPER_API_KEY to .env.local to search for jobs.")
        self._key = key.get_secret_value().strip()

    @property
    def credits_used(self) -> int:
        """Serper charges for queries it answered; a refused or failed one costs nothing."""
        return self.answered

    def search(self, q: str, *, gl: str, hl: str, page: int = 1) -> list[Result] | None:
        """One query's results, or None when the cap, the key or the network said no."""
        if self.stopped is not None:
            return None
        body: dict[str, object] = {"q": q, "gl": gl, "hl": hl, "num": RESULTS_PER_QUERY}
        if self.window:  # "" asks without a date filter (finding a lead's original, SRCH-32)
            body["tbs"] = self.window
        if page > 1:
            body["page"] = page
        guard = self.guard
        key = answer_key("serper", body)
        if guard is not None and (known := _from_cache(guard.answer(key))) is not None:
            with self._lock:
                self.cached += 1
            return known
        if self.sent >= self.max_queries:
            self.stopped = "cap"
            return None
        if guard is not None and (why := self._held_back(guard)) is not None:
            self.stopped = why
            return None
        token = guard.lead(key) if guard is not None else None
        if guard is not None and token is None:
            if (waited := _from_cache(guard.wait_for(key))) is not None:
                with self._lock:
                    self.coalesced += 1
                return waited
            token = guard.lead(key)  # the caller asking it gave up without an answer: ask ourselves
        try:
            with self._lock:
                if self.sent >= self.max_queries:
                    self.stopped = "cap"
                    return None
                # 31 Nov: the day's check and this query's count are one atomic step (`Guard.take`), so
                # two runs can't both take the last of the day's share. Refused, nothing is sent.
                verdict = guard.take(lookups=self.lookups) if guard is not None else "ok"
                if verdict != "ok":
                    self.stopped = verdict
                    return None
                self.sent += 1
            try:
                # 15 Dec (M45): the span's provider attributes, the metrics and the day's rollup (`provider_telemetry`).
                with observed("serper", ENDPOINT, guard=guard, span_name="provider serper", lookup=self.lookups) as seen:
                    told = _SEEN.set(seen)
                    try:
                        results = self._send(q, body, key)
                    finally:
                        _SEEN.reset(told)
            except BaseException:
                if guard is not None:
                    guard.give_back()  # taken, never charged: a call that raised was not answered
                raise
            if results is None and guard is not None:
                guard.give_back()  # Serper didn't answer, so it charged nothing (see `credits_used`)
            return results
        finally:
            if guard is not None and token is not None:
                guard.release(key, token)

    def _held_back(self, guard: Guard) -> str | None:
        if seconds := guard.open_for():
            logfire.warn("Serper is being left alone for {seconds}s: {why}", seconds=seconds, why=guard.why_open())
            return "breaker"
        if guard.spent(lookups=self.lookups):
            logfire.warn(
                "Today's Serper budget is spent: {used} of {daily}",
                used=guard.used_today(),
                daily=guard.daily,
                lookups=self.lookups,
            )
            return "daily_budget"
        return None

    def _send(self, q: str, body: dict[str, object], key: str) -> list[Result] | None:
        """The query to Serper, its place under the cap already taken (`search`). 15 Dec (M45): each answer's
        status goes to the call's span (`_SEEN`)."""
        guard = self.guard
        seen = _SEEN.get() or Call()
        for attempt in range(MAX_TRIES):
            try:
                response = request("POST", ENDPOINT, json=body, headers={"X-API-KEY": self._key})
            except ApiError:
                raise  # demo mode or a refused host: a fact about WERA's gates, not the network
            except Exception as exc:  # noqa: BLE001 — a dropped connection is worth another try
                seen.sent(type(exc).__name__)
                if attempt == MAX_TRIES - 1:
                    return self._failed(q, type(exc).__name__, count=True)
                self.sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
                continue
            status = response.status_code
            seen.sent(status)
            if status == 200:
                with self._lock:
                    self.answered += 1
                results = _results(response.json())
                if guard is not None:
                    guard.remember(key, [asdict(r) for r in results])
                return results
            if status == 400 and body.get("tbs") and body["tbs"] != FALLBACK_WINDOW:
                # The one 400 worth a second try: a date filter Serper doesn't accept. Asked again
                # with the month, and the month kept for the rest of the run.
                logfire.warn("Serper refused the {window} window; using a month instead", window=body["tbs"])
                self.window = body["tbs"] = FALLBACK_WINDOW
                continue
            if status in (401, 403):
                self.stopped = "SERPER_AUTH"
                return self._failed(q, f"Serper refused the key (HTTP {status})")
            if status == 429 and attempt == MAX_TRIES - 1 and guard is not None:
                # Still rate-limited after backing off: every caller leaves Serper alone for a while.
                guard.trip("HTTP 429", _retry_after(response))
                seen.breaker = "open"
                self.stopped = "breaker"
                return self._failed(q, "HTTP 429")
            if status == 429 or status >= 500:
                if attempt == MAX_TRIES - 1:
                    return self._failed(q, f"HTTP {status}", count=True)
                self.sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
                continue
            return self._failed(q, f"HTTP {status}: {redact(response.text[:160])}")
        return self._failed(q, "no answer")

    def _failed(self, q: str, why: str, *, count: bool = False) -> None:
        """`count`: a failure of Serper's (not of the query), counted towards the breaker."""
        logfire.warn("Serper query failed: {why}", why=why, query=q)
        self.errors.append(f"search {q!r}: {why}")
        if count and self.guard is not None and self.guard.failed(why):
            self.stopped = "breaker"
            if (seen := _SEEN.get()) is not None:  # 15 Dec (M45): for the span's `breaker_state`
                seen.breaker = "open"
        return None


def _retry_after(response: object) -> int | None:
    """Seconds from a Retry-After header, when it gives them; else the breaker's own default."""
    try:
        return min(int(response.headers.get("retry-after", "")), 600)  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return None


def _from_cache(rows: object) -> list[Result] | None:
    """A remembered answer, or None when there is none — or one this version can't read, which is
    asked again rather than trusted."""
    if not isinstance(rows, list):
        return None
    try:
        return [Result(**row) for row in rows]
    except TypeError:
        return None


def _results(data: object) -> list[Result]:
    """The organic results, LinkedIn removed. Anything malformed is skipped, not raised."""
    organic = data.get("organic") if isinstance(data, dict) else None
    out: list[Result] = []
    for item in organic if isinstance(organic, list) else []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("link") or "").strip()
        if not url.startswith(("http://", "https://")) or is_denied(url):
            continue
        out.append(
            Result(
                url=url,
                title=str(item.get("title") or "").strip(),
                snippet=str(item.get("snippet") or "").strip(),
                date=str(item["date"]).strip() if item.get("date") else None,
                position=int(item.get("position") or len(out) + 1),
            )
        )
    return out
