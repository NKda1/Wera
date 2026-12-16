"""Phase 6: what each provider was asked, and refused, per day (`provider_calls_daily`).

Two kinds of row, both keyed by (day, provider, account):

* **An account's row**, written at each count by `provider_guard` (`record`): the calls that account
  made, and the refusals it had, as they happen.
* **The day's total**, with `account` null, written at midnight UTC for the day before
  (`snapshot`): the Redis meters' figures, which every account is counted in. The analytics view
  reads these for the totals and joins `llm_calls` spend beside them (migration 0022).

15 Dec (M45): each is one `INSERT … ON CONFLICT DO UPDATE` on the row's key (migration 0033's unique
index), so there is one row per (day, provider, account) however many calls land at once; and a row
carries failures, 429s, the sent calls' latency and the breaker's openings too (`sources.provider_telemetry`).

Nothing here is allowed to fail a call: a write that errors is logged and dropped, because the
rollup is a record of what happened, not a gate on it.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import logfire
from sqlalchemy import func, literal_column

from ..db.models import ProviderCallsDailyRow
from ..db.session import transaction

# 15 Dec (M45): the figures a row adds up. `calls` never drops below 0 (a refund un-counts a call).
FIGURES = ("calls", "refusals", "failures", "rate_limited", "latency_ms_sum", "breaker_trips")


def record(
    provider: str,
    account: str,
    day: str,
    *,
    calls: int = 0,
    refusals: int = 0,
    failures: int = 0,
    rate_limited: int = 0,
    latency_ms: int = 0,
    breaker_trips: int = 0,
) -> None:
    """Add to this account's row for `day`. Negative `calls` un-counts a refund.

    15 Dec (M45): one statement, `INSERT … ON CONFLICT DO UPDATE` on the row's key (migration 0033), so
    two calls at the same moment add to one row instead of each adding a row; and the new figures —
    failures, 429s, the latency of a call sent, the breaker's openings — beside the calls and refusals."""
    added = {
        "calls": calls,
        "refusals": refusals,
        "failures": failures,
        "rate_limited": rate_limited,
        "latency_ms_sum": max(int(latency_ms), 0),
        "breaker_trips": breaker_trips,
    }
    if not any(added.values()):
        return
    try:
        with transaction(account) as session:
            _upsert(session, day, provider, account, {k: v for k, v in added.items() if v}, add=True)
    except Exception:  # noqa: BLE001 — a rollup that can't be written is a missing number, never a failed call
        logfire.warn("Couldn't write the provider rollup for {provider} on {day}", provider=provider, day=day)


def _upsert(session: Any, day: str, provider: str, account: str | None, figures: dict[str, int], *, add: bool) -> None:
    """15 Dec (M45): the row for (day, provider, account), inserted or, when it is there, added to (`add`)
    or set. Dialect-aware: SQLite's and Postgres's own `insert().on_conflict_do_update`, on the expression
    index `uq_provider_calls_daily_key`."""
    table = ProviderCallsDailyRow.__table__
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    values = {"day": day, "provider": provider, "account": account, **dict.fromkeys(FIGURES, 0)}
    values.update({k: max(v, 0) if k == "calls" else v for k, v in figures.items()})
    statement = insert(table).values(**values)
    if add:
        changes = {k: table.c[k] + statement.excluded[k] for k in figures}
        if "calls" in figures:
            # A refund is added as given (the inserted figure was clamped at 0), and never takes the row below 0.
            larger = func.greatest if dialect == "postgresql" else func.max
            changes["calls"] = larger(table.c.calls + figures["calls"], 0)
    else:
        changes = {k: statement.excluded[k] for k in figures}
    target = [table.c.day, table.c.provider, literal_column("coalesce(account, '')")]
    session.execute(statement.on_conflict_do_update(index_elements=target, set_=changes))


def snapshot(redis: Any, day: str) -> int:
    """Write `day`'s Redis meters as the account-less totals, one row per provider that was used or
    refused that day. Idempotent: a rerun sets the same figures. Returns the rows written."""
    from ..sources.provider_guard import METER, PROVIDERS

    if redis is None:
        return 0
    try:
        refused_raw = redis.hgetall(f"{METER}refused:{day}") or {}
    except Exception:  # noqa: BLE001 — no Redis, no snapshot; the account rows already hold the day
        logfire.warn("Couldn't read the refusals for {day} for the midnight snapshot", day=day)
        return 0
    refused: dict[str, int] = {}
    for field_, count in refused_raw.items():
        provider = str(field_).split("|", 1)[0]
        refused[provider] = refused.get(provider, 0) + int(count)
    written = 0
    for provider in PROVIDERS:
        try:
            used = int(redis.get(f"{METER}used:{provider}:{day}") or 0)
        except Exception:  # noqa: BLE001
            used = 0
        if not used and not refused.get(provider):
            continue
        _set_total(provider, day, calls=used, refusals=refused.get(provider, 0))
        written += 1
    return written


def _set_total(provider: str, day: str, *, calls: int, refusals: int) -> None:
    try:
        with transaction() as session:
            # 15 Dec (M45): one upsert on the row's key, its figures set rather than added (a rerun sets the same).
            _upsert(session, day, provider, None, {"calls": calls, "refusals": refusals}, add=False)
    except Exception:  # noqa: BLE001
        logfire.warn("Couldn't write the day's provider total for {provider} on {day}", provider=provider, day=day)


def yesterday_utc() -> str:
    """The UTC day that has just ended: what the midnight snapshot writes."""
    return (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
