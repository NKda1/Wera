"""SRCH-33: what WERA's Redis remembers in front of a paid or rate-limited provider.

Many searches at once must not mean many calls to the same provider. People's CVs differ but the
questions they ask don't much ("Graduate Software Engineer" in London), so four things are kept
per provider, in the Redis every process shares:

* **The answer to a query**, for `cache_minutes`, keyed on the query alone — no person, no plan.
  Two hundred people asking the same question make one call, and the next one hundred and
  ninety-nine are served from here at no cost.
* **Who is asking it right now** (a lock, `SET NX`). When twenty ask an unanswered question in the
  same moment, one fetches and the rest wait for its answer instead of each paying for it. A
  caller that waits `lock_seconds` without an answer asks itself: a lock only ever saves money,
  it never stops a search.
* **A breaker.** A provider that rate-limits WERA (429), or fails `failures` times inside a minute,
  is left alone by every caller for `open_seconds`. A search stops asking it at once and serves
  what it already has, rather than each caller learning the same thing at the cost of a timeout.
* **A meter of the day's use** (UTC days), every run and person counted. A search stops asking at
  `stop_at` of `daily`, leaving the rest for the scheduled runs. 23 Nov: for Serper the rest is
  the lookups' reserve — a lookup (a lead's original, an aggregator's copy, a preview read) may go
  on to the whole of `daily` (`spent(lookups=True)`), so with 250 a day the searches stop at 200
  and the last 50 are kept for lookups. One meter counts both.

The rules `crawl_cache` keeps hold here too. **An answer from here is never counted against a
cap** (SRCH-06): caps bound an invoice, and free work doesn't belong in them. **A Redis failure is
never a run failure:** every read and write swallows its own error, and without Redis the guard
does nothing, so the worst a broken Redis can do is make a search cost what it did before.

The answers and locks live under `wera:`, so "Clear jobs" (SRCH-27) clears them with the queues.
The breakers and meters live under `wera-meter:`, which it leaves alone: what bounds an invoice or
protects a provider mustn't reset because someone started their job hunt over.
"""

import contextlib
import contextvars
import hashlib
import json
import random
import secrets
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import logfire

from ..config import GuardConfig, wera

ANSWERS = "wera:answer:"
LOCKS = "wera:lock:"
METER = "wera-meter:"
# Upstash bills per command, so a waiter polls rarely: a half second at first, backing off to two.
POLL_SECONDS = 0.5
# A waiter backs off from POLL_SECONDS to this, with jitter, so many waiters don't poll Redis in step.
POLL_MAX_SECONDS = 2.0

# The day's check and count, in one Redis command (31 Nov). Two runs that each read "one left" and
# then each count a call used to both pass a cap; here the check and the increment are one step.
# KEYS: day meter, account meter, active accounts, refusals of the day.
# ARGV: n, the daily ceiling (-1: no daily limit), the account ceiling (-1: no split), the account
# floor, the owner, the expiry in seconds, the provider.
# Returns 0 taken, 1 refused for the day, 2 refused for the account's share. A refusal counts itself
# in the refusals hash, which is what a run's summary reads back.
TAKE = """
local n = tonumber(ARGV[1])
local ceiling = tonumber(ARGV[2])
local account_ceiling = tonumber(ARGV[3])
local floor = tonumber(ARGV[4])
local owner = ARGV[5]
local ttl = tonumber(ARGV[6])
local provider = ARGV[7]
if ceiling >= 0 and tonumber(redis.call('GET', KEYS[1]) or '0') + n > ceiling then
  redis.call('HINCRBY', KEYS[4], provider .. '|' .. owner .. '|daily', 1)
  redis.call('EXPIRE', KEYS[4], ttl)
  return 1
end
if account_ceiling >= 0 then
  local callers = redis.call('SCARD', KEYS[3])
  if redis.call('SISMEMBER', KEYS[3], owner) == 0 then callers = callers + 1 end
  local share = math.max(floor, math.floor(account_ceiling / callers))
  if tonumber(redis.call('GET', KEYS[2]) or '0') + n > share then
    redis.call('HINCRBY', KEYS[4], provider .. '|' .. owner .. '|account', 1)
    redis.call('EXPIRE', KEYS[4], ttl)
    return 2
  end
end
redis.call('INCRBY', KEYS[1], n)
redis.call('EXPIRE', KEYS[1], ttl)
redis.call('INCRBY', KEYS[2], n)
redis.call('EXPIRE', KEYS[2], ttl)
redis.call('SADD', KEYS[3], owner)
redis.call('EXPIRE', KEYS[3], ttl)
return 0
"""

TAKEN, REFUSED_DAILY, REFUSED_ACCOUNT = 0, 1, 2
# 15 Dec (M45): a provider an admin switched off (`services.kill`): open this long, for this reason.
OFF_SECONDS = 3600
OFF_HOW = "switched off by an admin"
# How a refusal reads in a run's summary (`refusal_text`), by the reason the script recorded.
REFUSAL_WORDS = {
    "daily": "today's daily budget is spent",
    "account": "your share of the day is used",
    # 15 Dec (M47): the account's plan's month (`month_caps`).
    "month": "your plan's searches for this month are used",
}

# 31 Nov: a scheduled search may use the whole of its share of the day; an interactive one stops short
# of `scheduled_reserve` of it, so a person clicking through can't take the scheduled runs' part.
_scheduled: contextvars.ContextVar[bool] = contextvars.ContextVar("wera_scheduled_run", default=False)


@contextlib.contextmanager
def scheduled_run() -> Iterator[None]:
    """The work inside is a scheduled run, and its guards keep the scheduled share (`Guard.scheduled`)."""
    token = _scheduled.set(True)
    try:
        yield
    finally:
        _scheduled.reset(token)


def is_scheduled() -> bool:
    return _scheduled.get()


# 15 Dec (M47): the account's plan's month, per provider (only Serper so far): how many calls the account in
# context may make in a calendar month (UTC). Set around a run by `services.plans.provider_caps`; unset
# (self-hosted, the local account, a pooled run) there is no monthly cap.
_month_caps: contextvars.ContextVar[dict[str, int] | None] = contextvars.ContextVar("wera_month_caps", default=None)
# A month's count outlives its month by a few days, like a day's.
MONTH_TTL_SECONDS = 35 * 24 * 60 * 60
# The month's check and count, in one command. KEYS: the account's month meter, the refusals of the day.
# ARGV: n, the cap, the refusal's field, the month meter's expiry, the refusals' expiry. 0 taken, 1 refused.
MONTH_TAKE = """
local n = tonumber(ARGV[1])
if tonumber(redis.call('GET', KEYS[1]) or '0') + n > tonumber(ARGV[2]) then
  redis.call('HINCRBY', KEYS[2], ARGV[3], 1)
  redis.call('EXPIRE', KEYS[2], tonumber(ARGV[5]))
  return 1
end
redis.call('INCRBY', KEYS[1], n)
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[4]))
return 0
"""


@contextlib.contextmanager
def month_caps(caps: dict[str, int]) -> Iterator[None]:
    """The work inside counts the account's calls to each named provider against a month's cap."""
    token = _month_caps.set(dict(caps) or None)
    try:
        yield
    finally:
        _month_caps.reset(token)


# A day's count is kept a little past its day, so yesterday's can still be read in the morning.
METER_TTL_SECONDS = 3 * 24 * 60 * 60
# The smallest share an account gets of a provider's day, however many accounts are calling it.
ACCOUNT_FLOOR = 5
# The providers a guard exists for, in the order `wera providers status` shows them.
PROVIDERS = ("serper", "firecrawl", "reed", "usajobs", "reliefweb", "himalayas", "arbeitnow", "adzuna", "careerjet", "jooble")


# A company's board answer (A5). Not under `wera:`, so "Clear jobs" leaves a shared fact alone. Kept under 24
# hours: a daily watchlist run that comes a day later must fetch again.
BOARDS = "ats:"
BOARD_TTL_SECONDS = 20 * 60 * 60
# One request a second per host, the most a public board should be asked (1–2 a second, SPEC 11.3). The waits
# are short and polled; a longer one gives up waiting and goes ahead.
PACE_MS = 1000
PACE_RETRY_SECONDS = 0.25
PACE_MAX_WAIT_SECONDS = 5.0


def board_cache_key(vendor: str, token: str) -> str:
    """`ats:{vendor}:{token}`: one employer's board, however many accounts watch it."""
    return f"{BOARDS}{vendor}:{token}"


def canonical_query(value: Any) -> Any:
    """A question as a search engine reads it (8 Dec, M31): text casefolded and its whitespace
    collapsed, at any depth. Every API WERA asks matches words without regard to case, and the
    same title came in as "Graduate Software Engineer" from one profile and "graduate software
    engineer" from another — two keys, two paid calls for one answer. Only the key is folded: the
    request goes out as it was written."""
    if isinstance(value, str):
        return " ".join(value.casefold().split())
    if isinstance(value, dict):
        return {canonical_query(k): canonical_query(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [canonical_query(v) for v in value]
    return value


def answer_key(provider: str, *parts: Any) -> str:
    """One query, as the provider would be asked it. Equal queries get equal keys, whoever asks —
    and queries that differ only in case or spacing are equal (`canonical_query`)."""
    blob = json.dumps([provider, *canonical_query(list(parts))], sort_keys=True, default=str, separators=(",", ":"))
    return f"{provider}:{hashlib.sha256(blob.encode()).hexdigest()[:24]}"


# A lock is ours to delete only if it still holds our token, checked and deleted in one step
# (8 Dec, M31): a GET then a DEL could delete a lock that expired in between and passed to another.
RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""

# 9 Dec (M35): a shared answer's first step in one command — the breaker (when asked), the answer, and the
# right to fetch it. It was three (TTL, GET, SET NX), and Upstash bills each; at 10,000 accounts most of a
# job API's traffic is this step. The lock is taken only on a miss, so a hit holds nothing to give back.
# KEYS: the answer, the lock, the breaker. ARGV: the token, the lock's seconds, '1' to check the breaker.
# Returns {'open', seconds} | {'hit', answer} | {'led', ''} | {'held', ''}.
CONSULT = """
if ARGV[3] == '1' then
  local ttl = redis.call('TTL', KEYS[3])
  if ttl > 0 then return {'open', tostring(ttl)} end
end
local found = redis.call('GET', KEYS[1])
if found then return {'hit', found} end
if redis.call('SET', KEYS[2], ARGV[1], 'NX', 'EX', tonumber(ARGV[2])) then return {'led', ''} end
return {'held', ''}
"""

# 9 Dec (M35): the answer kept and the lock let go in one step, in that order. `shared` used to let go first
# and remember after, so a waiter polling in between saw no lock and no answer, and paid for the call too.
# KEYS: the answer, the lock. ARGV: the token ('' when this caller holds none), the answer, its seconds.
KEEP = """
redis.call('SET', KEYS[1], ARGV[2], 'EX', tonumber(ARGV[3]))
if ARGV[1] ~= '' and redis.call('GET', KEYS[2]) == ARGV[1] then redis.call('DEL', KEYS[2]) end
return 1
"""

# 9 Dec (M35): a waiter's look, in one command: the answer if it has landed, else whether anyone still
# fetches it. Answer and lock are read together, so "no lock, no answer" means none is coming.
# KEYS: the answer, the lock. Returns {'hit', answer} | {'wait', '1'} | {'wait', '0'}.
POLL = """
local found = redis.call('GET', KEYS[1])
if found then return {'hit', found} end
return {'wait', tostring(redis.call('EXISTS', KEYS[2]))}
"""
_SCRIPTS: dict[tuple[int, str], Any] = {}


def _script(redis: Any, source: str) -> Any:
    """A Lua script registered once per Redis client, not on every call."""
    key = (id(redis), source)
    if key not in _SCRIPTS:
        _SCRIPTS[key] = redis.register_script(source)
    return _SCRIPTS[key]


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def _text(value: Any) -> str:
    """A script's reply as text, from a client that decodes replies or one that doesn't."""
    return value.decode() if isinstance(value, bytes) else str(value)


@dataclass
class Guard:
    """One provider's answers, lock, breaker and meter. `redis` is anything speaking redis-py
    (tests use fakeredis); None makes every method a no-op that says "go ahead"."""

    redis: Any | None
    provider: str
    config: GuardConfig = field(default_factory=lambda: wera().guard)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    today: Callable[[], str] = _today
    # The account this guard counts for. None means the one in context (30 Nov, fair share).
    account: str | None = None
    # A scheduled run's guard (31 Nov): it may use the whole of a searches' share, not the part kept back.
    scheduled: bool = field(default_factory=is_scheduled)
    # 9 Dec (M35): work done once for every account — the job-API harvest and the nightly pre-warm. Its calls
    # count on the day's meter, up to the ceiling its run has, but never as one account's share: split
    # with the accounts it would get a 1/(accounts + 1) part, five calls a day at 10,000 accounts. Nor is it
    # counted among the active accounts, so it never shrinks theirs.
    pooled: bool = False

    # -- answers, and the caller fetching one ---------------------------------------------------

    def answer(self, key: str) -> Any | None:
        raw = self._call("get", f"{ANSWERS}{key}")
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def remember(self, key: str, value: Any) -> None:
        self._call("set", f"{ANSWERS}{key}", json.dumps(value), ex=self._answer_seconds())

    def _answer_seconds(self) -> int:
        return self.config.cache_minutes_by.get(self.provider, self.config.cache_minutes) * 60

    def lead(self, key: str) -> str | None:
        """Take the right to fetch `key`. A token while it's held; None when another caller has it.
        Without Redis there is nobody else to wait for, so the caller always leads."""
        token = secrets.token_hex(8)
        if self.redis is None:
            return token
        taken = self._call("set", f"{LOCKS}{key}", token, nx=True, ex=self.config.lock_seconds, default=True)
        return token if taken else None

    def release(self, key: str, token: str) -> None:
        """Give it up, if it is still ours: a lock that expired may have passed to someone else."""
        if self.redis is None:
            return
        try:
            _script(self.redis, RELEASE)(keys=[f"{LOCKS}{key}"], args=[token])
        except Exception:  # noqa: BLE001 — an unreleased lock expires on its own after `lock_seconds`
            return

    def wait_for(self, key: str) -> Any | None:
        """The answer another caller is fetching, once it lands. None if it lets go without one
        (its call failed) or holds on past `lock_seconds` — then the waiter asks for itself."""
        deadline = self.clock() + self.config.lock_seconds
        delay = POLL_SECONDS
        while self.clock() < deadline:
            landed, found = self._poll(key)
            if landed:
                return found
            if found is None:
                return None  # no lock and no answer: the caller fetching it let go without one
            # Never sleep past the deadline: the lock's wait is what the waiter agreed to, and a longer one would
            # let a search overrun it.
            self.sleep(min(delay * random.uniform(0.8, 1.2), max(deadline - self.clock(), 0)))
            delay = min(delay * 1.5, POLL_MAX_SECONDS)
        return None

    def _poll(self, key: str) -> tuple[bool, Any | None]:
        """(True, the answer) once it has landed; else (False, True) while someone still fetches it and
        (False, None) when nobody does. One command (`POLL`, 9 Dec, M35); two, as before, on a Redis that
        can't run scripts."""
        if self.redis is None:
            return False, None
        try:
            state, value = _script(self.redis, POLL)(keys=[f"{ANSWERS}{key}", f"{LOCKS}{key}"])
        except Exception:  # noqa: BLE001 — the same look, a command at a time, each swallowing its own error
            if (found := self.answer(key)) is not None:
                return True, found
            if not self._call("exists", f"{LOCKS}{key}"):
                found = self.answer(key)
                return (True, found) if found is not None else (False, None)
            return False, True
        if _text(state) == "hit":
            try:
                return True, json.loads(value)
            except ValueError:
                return False, None  # an answer nobody can read: ask for it again
        return False, (True if _text(value) == "1" else None)

    def shared(self, key: str, fetch: Callable[[], Any | None], *, breaker: bool = False) -> tuple[Any | None, str]:
        """The answer to `key`: remembered, waited for while another caller fetches it, or fetched.
        Returns it with how: "cached", "coalesced", "fetched", or "failed" when `fetch` gave None.
        Only an answer is remembered; a failure is never cached (SRCH-10's rule).

        9 Dec (M35): a miss is three Redis commands, not six — the answer and the lock in one step
        (`CONSULT`), the meter's (`take`, inside `fetch`), and the answer kept with the lock let go in
        one more (`KEEP`); a hit is one. With `breaker`, an open breaker is checked in the first step
        too and answers (None, "breaker open Ns") — `feeds.call`'s check, without a command of its own.
        15 Dec (M45): and a provider an admin switched off (`off`) answers (None, "switched off by an admin")
        before anything, a shared answer included."""
        if breaker and self.off():
            return None, OFF_HOW
        state, held = self._consult(key, breaker=breaker)
        if state == "open":
            return None, f"breaker open {held}s"
        if state == "hit":
            return held, "cached"
        token: str | None = held if state == "led" else None
        if state == "held":
            if (waited := self.wait_for(key)) is not None:
                return waited, "coalesced"
            token = self.lead(key)
        try:
            value = fetch()
        except BaseException:
            if token is not None:
                self.release(key, token)
            raise
        if value is None:
            if token is not None:
                self.release(key, token)
            return None, "failed"
        self._keep(key, value, token)
        return value, "fetched"

    def _consult(self, key: str, *, breaker: bool) -> tuple[str, Any]:
        """("open", seconds), ("hit", answer), ("led", token) or ("held", None), in one command. Without
        Redis there is nobody else to wait for, so the caller leads; on one that can't run the script,
        the same steps a command at a time."""
        token = secrets.token_hex(8)
        if self.redis is None:
            return "led", token
        try:
            state, value = _script(self.redis, CONSULT)(
                keys=[f"{ANSWERS}{key}", f"{LOCKS}{key}", f"{METER}breaker:{self.provider}"],
                args=[token, self.config.lock_seconds, "1" if breaker else "0"],
            )
        except Exception:  # noqa: BLE001 — each step below swallows its own error, as before 9 Dec
            if breaker and (seconds := self.open_for()):
                return "open", seconds
            if (known := self.answer(key)) is not None:
                return "hit", known
            led = self.lead(key)
            return ("led", led) if led else ("held", None)
        state = _text(state)
        if state == "open":
            return "open", int(_text(value))
        if state == "hit":
            try:
                return "hit", json.loads(value)
            except ValueError:  # an answer nobody can read is no answer: fetch it, as `answer` would
                led = self.lead(key)
                return ("led", led) if led else ("held", None)
        return ("led", token) if state == "led" else ("held", None)

    def _keep(self, key: str, value: Any, token: str | None) -> None:
        """The answer remembered, then the lock (when `token` holds it) let go: one command."""
        if self.redis is None:
            return
        try:
            _script(self.redis, KEEP)(
                keys=[f"{ANSWERS}{key}", f"{LOCKS}{key}"], args=[token or "", json.dumps(value), self._answer_seconds()]
            )
        except Exception:  # noqa: BLE001 — remembered and let go one at a time, each swallowing its own error
            self.remember(key, value)
            if token is not None:
                self.release(key, token)

    # -- a company's board, shared by every account that watches it (A5, 30 Nov) ---------------

    def board_answer(self, vendor: str, token: str) -> Any | None:
        """A board's raw answer as an account fetched it within `BOARD_TTL_SECONDS`, or None."""
        raw = self._call("get", board_cache_key(vendor, token))
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def remember_board(self, vendor: str, token: str, body: Any) -> None:
        """Keeps a board's answer for everyone asking. Only an answer is kept, never a failure."""
        self._call("set", board_cache_key(vendor, token), json.dumps(body), ex=BOARD_TTL_SECONDS)

    def pace(self, host: str) -> None:
        """Waits until this host's next request is due: at most one a `PACE_MS` per host, shared by every
        process through Redis. A wait that runs past `PACE_MAX_WAIT_SECONDS` goes ahead anyway, so the
        throttle can slow a fetch but never stop one."""
        if not host or PACE_MS <= 0:
            return
        key = f"{METER}pace:{host}"
        waited = 0.0
        # SET NX answers None when the slot is held, and True (the default) when there is no Redis to ask.
        while not self._call("set", key, "1", nx=True, px=PACE_MS, default=True):
            if waited >= PACE_MAX_WAIT_SECONDS:
                return
            self.sleep(PACE_RETRY_SECONDS)
            waited += PACE_RETRY_SECONDS

    # -- the breaker ----------------------------------------------------------------------------

    def off(self) -> bool:
        """15 Dec (M45): whether an admin switched this provider off (`providers_off`, `services.kill`). It
        reads as a breaker that stays open (`open_for`), and `take` refuses it, with or without Redis."""
        from ..services import kill

        return kill.provider_off(self.provider)

    def open_for(self) -> int:
        """Seconds until the breaker closes; 0 when it's closed. A provider switched off reads as open for
        `OFF_SECONDS` (15 Dec, M45)."""
        if self.off():
            return OFF_SECONDS
        ttl = self._call("ttl", f"{METER}breaker:{self.provider}", default=-2)
        return max(int(ttl), 0) if isinstance(ttl, int) else 0

    def why_open(self) -> str | None:
        if self.off():
            return OFF_HOW
        return self._call("get", f"{METER}breaker:{self.provider}")

    def trip(self, why: str, seconds: int | None = None) -> None:
        seconds = max(int(seconds or self.config.breaker.open_seconds), 1)
        self._call("set", f"{METER}breaker:{self.provider}", why, ex=seconds)
        self._call("delete", f"{METER}fails:{self.provider}")
        logfire.warn("{provider} breaker open for {seconds}s: {why}", provider=self.provider, seconds=seconds, why=why)
        # 15 Dec (M45): the opening counted on the day's rollup (`breaker_trips`).
        self._rollup(breaker_trips=1)

    def failed(self, why: str) -> bool:
        """One more failure inside the window. True when it opened the breaker."""
        key = f"{METER}fails:{self.provider}"
        count = self._call("incr", key, default=0)
        if count == 1:
            self._call("expire", key, self.config.breaker.window_seconds)
        if isinstance(count, int) and count >= self.config.breaker.failures:
            self.trip(f"{count} failures in {self.config.breaker.window_seconds}s, the last {why}")
            return True
        return False

    def reset(self) -> None:
        self._call("delete", f"{METER}breaker:{self.provider}", f"{METER}fails:{self.provider}")

    # -- the day's meter ------------------------------------------------------------------------

    def count(self, n: int = 1) -> None:
        """Count `n` calls already made, without a check. `take` is the call that checks first."""
        if n <= 0:
            return
        key = f"{METER}used:{self.provider}:{self.today()}"
        self._call("incrby", key, n)
        self._call("expire", key, METER_TTL_SECONDS)
        # Fair share (30 Nov): the same call counted for the account that made it, and the account noted as
        # active today, which is what splits the day's share between accounts.
        mine = self._account_meter(self.account)
        self._call("incrby", mine, n)
        self._call("expire", mine, METER_TTL_SECONDS)
        active = self._active_set()
        self._call("sadd", active, self._owner())
        self._call("expire", active, METER_TTL_SECONDS)
        if self._month_cap() is not None:  # 15 Dec (M47): and against the plan's month
            self._call("incrby", self._month_meter(), n)
            self._call("expire", self._month_meter(), MONTH_TTL_SECONDS)
        self._rollup(calls=n)

    def take(self, n: int = 1, *, lookups: bool = False) -> str:
        """Check the day and the account's share, and count `n` calls if both allow, in one atomic step
        (31 Nov). Returns "ok", "daily_budget", "account_share" or (M47) "plan_month" — the refusal's reason, for a
        summary. A lookup may use the whole of `daily`, and is not split between accounts. Without
        Redis, or on a Redis that can't run the script, the call goes ahead: the guard never stops
        a search by failing. 15 Dec (M45): a provider an admin switched off is refused first ("provider_off"),
        Redis or not."""
        if self.off():
            self._rollup(refusals=1)
            return "provider_off"
        if self.redis is None:
            return "ok"
        daily = self.daily
        today, owner = self.today(), self._owner()
        ceiling = -1 if daily is None else (daily if lookups else self._search_ceiling())
        # A pooled guard's calls are everyone's (9 Dec, M35): the day's ceiling bounds them, no account's share.
        account_ceiling = -1 if daily is None or lookups or self.pooled else ceiling
        # 15 Dec (M47): the account's plan's month first ("plan_month"); refused there, the day isn't asked.
        month = self._month_cap()
        if month is not None and not self._take_month(n, month):
            return "plan_month"
        try:
            script = _script(self.redis, TAKE)
            verdict = int(
                script(
                    keys=[
                        f"{METER}used:{self.provider}:{today}",
                        self._account_meter(self.account),
                        self._active_set(),
                        f"{METER}refused:{today}",
                    ],
                    args=[n, ceiling, account_ceiling, ACCOUNT_FLOOR, owner, METER_TTL_SECONDS, self.provider],
                )
            )
        except Exception:  # noqa: BLE001 — a Redis that can't run the check never stops a search
            return "ok"
        if verdict == TAKEN:
            self._rollup(calls=n)
            return "ok"
        if month is not None:  # refused for the day: never sent, so not the month's either
            self._call("decrby", self._month_meter(), n)
        if verdict == REFUSED_DAILY:
            self._rollup(refusals=1)
            logfire.warn(
                "{provider} day's budget is spent: {used} of {daily}", provider=self.provider, used=self.used_today(), daily=daily
            )
            return "daily_budget"
        self._rollup(refusals=1)
        logfire.warn("{provider} share of the day is used by {owner}", provider=self.provider, owner=owner)
        return "account_share"

    def give_back(self, n: int = 1) -> None:
        """Un-count `n` calls that were taken but never charged (a refused key, a network error)."""
        if n <= 0 or self.redis is None:
            return
        self._call("decrby", f"{METER}used:{self.provider}:{self.today()}", n)
        self._call("decrby", self._account_meter(self.account), n)
        if self._month_cap() is not None:
            self._call("decrby", self._month_meter(), n)
        self._rollup(calls=-n)

    # -- the plan's month (15 Dec, M47) ---------------------------------------------------------

    def _month_cap(self) -> int | None:
        """The account's monthly cap for this provider (`month_caps`), or None: no plan cap set, or a pooled
        or platform guard, whose calls are no account's."""
        from ..tenancy import PLATFORM

        caps = _month_caps.get()
        if not caps or self.pooled or self._owner() == PLATFORM:
            return None
        return caps.get(self.provider)

    def _month_meter(self, account: str | None = None) -> str:
        return f"{METER}month:{self.provider}:{self.today()[:7]}:{account or self._owner()}"

    def _take_month(self, n: int, cap: int) -> bool:
        """Check the month and count `n` against it, in one step. False, recorded as a "month" refusal, when it
        would pass the cap. A Redis that can't run the check lets the call go, as `take` does."""
        try:
            refused = int(
                _script(self.redis, MONTH_TAKE)(
                    keys=[self._month_meter(), f"{METER}refused:{self.today()}"],
                    args=[n, cap, f"{self.provider}|{self._owner()}|month", MONTH_TTL_SECONDS, METER_TTL_SECONDS],
                )
            )
        except Exception:  # noqa: BLE001 — a Redis that can't run the check never stops a search
            return True
        if refused:
            self._rollup(refusals=1)
            logfire.warn(
                "{provider}: the plan's {cap} a month are used by {owner}", provider=self.provider, cap=cap, owner=self._owner()
            )
            return False
        return True

    def used_this_month(self, account: str | None = None) -> int:
        """The account's calls this calendar month (UTC), counted while a plan's cap applied."""
        raw = self._call("get", self._month_meter(account))
        try:
            return int(raw or 0)
        except ValueError:
            return 0

    def refusals_today(self, account: str | None = None) -> dict[str, int]:
        """This account's refusals today, by provider and reason: `{"serper|daily": 3}`. A run reads
        it before and after, and the difference is what the run's summary says it was refused."""
        raw = self._call("hgetall", f"{METER}refused:{self.today()}", default={}) or {}
        owner = account or self._owner()
        out: dict[str, int] = {}
        for field_, count in raw.items():
            provider, who, reason = str(field_).rsplit("|", 2)
            if who == owner:
                out[f"{provider}|{reason}"] = int(count)
        return out

    def _rollup(self, **figures: int) -> None:
        """Written at each count (31 Nov, Phase 6): this account's row for the day, in `provider_calls_daily`.
        A failure to write it is never a failed call. 15 Dec (M45): any of `provider_rollups.record`'s
        figures (`breaker_trips` from `trip`)."""
        from ..services import provider_rollups

        provider_rollups.record(self.provider, self._owner(), self.today(), **figures)

    def _owner(self) -> str:
        from ..tenancy import current_user

        return self.account or current_user()

    def _account_meter(self, account: str | None = None) -> str:
        return f"{METER}account:{self.provider}:{self.today()}:{account or self._owner()}"

    def _active_set(self) -> str:
        # A pooled guard is noted apart (9 Dec, M35), so the harvest never counts as an account sharing the day.
        kind = "pooled" if self.pooled else "active"
        return f"{METER}{kind}:{self.provider}:{self.today()}"

    def account_share(self) -> int | None:
        """This account's part of the day's share: the provider's `stop_at` share, split between the
        accounts that have called it today, never below `ACCOUNT_FLOOR`. None when the provider has no daily
        limit."""
        if self.daily is None:
            return None
        # The account asking is active too, even before its first call: a share is split with it in mind.
        callers = set(self._call("smembers", self._active_set()) or ())
        callers.add(self._owner())
        return max(ACCOUNT_FLOOR, int(self._search_ceiling() / len(callers)))

    def account_spent(self, account: str | None = None) -> bool:
        """Whether this account has used its share of the day for this provider."""
        share = self.account_share()
        if share is None:
            return False
        raw = self._call("get", self._account_meter(account))
        try:
            return int(raw or 0) >= share
        except ValueError:
            return False

    def used_today(self) -> int:
        raw = self._call("get", f"{METER}used:{self.provider}:{self.today()}")
        try:
            return int(raw or 0)
        except ValueError:
            return 0

    @property
    def daily(self) -> int | None:
        return self.config.daily.get(self.provider)

    def _search_ceiling(self) -> int:
        """Where searches stop today: `stop_at` of `daily`. A search that isn't scheduled stops short of
        `scheduled_reserve` of that, so the rest is there for the scheduled runs (31 Nov)."""
        if self.daily is None:
            return 0
        share = self.config.stop_at if self.scheduled else self.config.stop_at * (1 - self.config.scheduled_reserve)
        return int(self.daily * share)

    def spent(self, *, lookups: bool = False) -> bool:
        """The day's share for searches is used up: `stop_at` of `daily`. For a lookup (23 Nov),
        the whole of `daily`: what searches leave is the lookups' reserve."""
        if self.daily is None:
            return False
        return self.used_today() >= (self.daily if lookups else self._search_ceiling())

    def left_today(self) -> tuple[int, int] | None:
        """What a search may still use today, and of how much: (left, share), or None when the
        provider has no daily limit. The share is `stop_at` of `daily` — where `spent` stops a
        search — not the account's whole day, so "88 of 120 left" is what searches can really
        use (H4, 21 Nov). Read-only, like `used_today`; without Redis it reads as all of it."""
        if self.daily is None:
            return None
        share = self._search_ceiling()
        return max(share - self.used_today(), 0), share

    def lookups_left_today(self) -> tuple[int, int] | None:
        """The lookups' reserve still unused, and of how much: (left, reserve) — the part of
        `daily` past the searches' share (23 Nov: 50 of 250). Lookups made while searches still
        could draw on the shared day, so this is the least left for them. None with no daily
        limit, or no reserve (`stop_at` 1)."""
        if self.daily is None:
            return None
        reserve = self.daily - int(self.daily * self.config.stop_at)
        if reserve <= 0:
            return None
        return max(min(reserve, self.daily - self.used_today()), 0), reserve

    # -------------------------------------------------------------------------------------------

    def _call(self, method: str, *args: Any, default: Any = None, **kwargs: Any) -> Any:
        if self.redis is None:
            return default
        try:
            return getattr(self.redis, method)(*args, **kwargs)
        except Exception:  # noqa: BLE001 — a Redis that won't answer is a guard that does nothing
            return default


def status(redis: Any) -> list[dict[str, Any]]:
    """Each provider's breaker and today's use, for `wera providers status`."""
    rows = []
    for provider in PROVIDERS:
        guard = Guard(redis, provider)
        rows.append(
            {
                "provider": provider,
                "open_for": guard.open_for(),
                "why": guard.why_open(),
                "used_today": guard.used_today(),
                "daily": guard.daily,
                "answers": sum(1 for _ in redis.scan_iter(match=f"{ANSWERS}{provider}:*")),
            }
        )
    return rows
