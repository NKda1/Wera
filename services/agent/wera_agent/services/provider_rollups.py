"""Phase 6: what each provider was asked, and refused, per day (`provider_calls_daily`).

Two kinds of row, both keyed by (day, provider, account):

* **An account's row**, written at each count by `provider_guard` (`record`): the calls that account
  made, and the refusals it had, as they happen.
* **The day's total**, with `account` null, written at midnight UTC for the day before
  (`snapshot`): the Redis meters' figures, which every account is counted in. The analytics view
  reads these for the totals and joins `llm_calls` spend beside them (migration 0022).

Nothing here is allowed to fail a call: a write that errors is logged and dropped, because the
rollup is a record of what happened, not a gate on it.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import logfire
from sqlalchemy import select

from ..db.models import ProviderCallsDailyRow
from ..db.session import transaction


def record(provider: str, account: str, day: str, *, calls: int = 0, refusals: int = 0) -> None:
    """Add `calls` and `refusals` to this account's row for `day`. Negative `calls` un-counts a refund."""
    if not calls and not refusals:
        return
    try:
        with transaction(account) as session:
            row = session.scalars(
                select(ProviderCallsDailyRow).where(
                    ProviderCallsDailyRow.day == day,
                    ProviderCallsDailyRow.provider == provider,
                    ProviderCallsDailyRow.account == account,
                )
            ).first()
            if row is None:
                row = ProviderCallsDailyRow(day=day, provider=provider, account=account, calls=0, refusals=0)
                session.add(row)
            row.calls = max(row.calls + calls, 0)
            row.refusals += refusals
    except Exception:  # noqa: BLE001 — a rollup that can't be written is a missing number, never a failed call
        logfire.warn("Couldn't write the provider rollup for {provider} on {day}", provider=provider, day=day)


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
            row = session.scalars(
                select(ProviderCallsDailyRow).where(
                    ProviderCallsDailyRow.day == day,
                    ProviderCallsDailyRow.provider == provider,
                    ProviderCallsDailyRow.account.is_(None),
                )
            ).first()
            if row is None:
                row = ProviderCallsDailyRow(day=day, provider=provider, account=None, calls=0, refusals=0)
                session.add(row)
            row.calls, row.refusals = calls, refusals
    except Exception:  # noqa: BLE001
        logfire.warn("Couldn't write the day's provider total for {provider} on {day}", provider=provider, day=day)


def yesterday_utc() -> str:
    """The UTC day that has just ended: what the midnight snapshot writes."""
    return (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
