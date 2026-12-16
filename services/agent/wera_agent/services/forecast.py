"""15 Dec (M45): how long each paid plan lasts at the rate it is being used.

For Serper and Firecrawl (credits, against `guard.monthly`) and the models (dollars, against the OpenRouter
key's credit from the last balance check, and the platform's weekly budgets): the last seven UTC days'
use and its mean, the month to date, what is left, and the days that leaves at the mean (`days_left`).

A day's units come from `provider_calls_daily`: the larger of the day's total (the midnight snapshot of
the Redis meters, account null) and the sum of its accounts' rows (written as calls happen, so today has
them before midnight). Firecrawl's meter counts credits (`Guard.take(credits)`), Serper's queries, one
credit each. The models' dollars come from `llm_calls`.

`analytics.quota_forecast` (migration 0033) is the same arithmetic in SQL, without the plans, which live in
config/wera.yaml; this is the one `GET /admin/forecast` and the balance check read.
"""

import calendar
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import wera
from ..db.models import LlmCallRow, ProviderCallsDailyRow
from ..schemas.ops import ForecastRow

WINDOW_DAYS = 7
# The providers with a monthly plan to forecast, in the page's order.
PLANNED = ("serper", "firecrawl")


def days_to_reset(today: date) -> int:
    """Days until the first of next month (UTC), when a monthly plan starts again."""
    return calendar.monthrange(today.year, today.month)[1] - today.day + 1


def daily_units(session: Session, provider: str, since: date, until: date) -> dict[date, float]:
    """Each day's units for `provider` in [since, until]: the larger of the day's total and its accounts' sum."""
    rows = session.execute(
        select(ProviderCallsDailyRow.day, ProviderCallsDailyRow.account, ProviderCallsDailyRow.calls).where(
            ProviderCallsDailyRow.provider == provider,
            ProviderCallsDailyRow.day >= since.isoformat(),
            ProviderCallsDailyRow.day <= until.isoformat(),
        )
    ).all()
    totals: dict[str, float] = {}
    accounts: dict[str, float] = defaultdict(float)
    for day, account, calls in rows:
        if account is None:
            totals[day] = max(totals.get(day, 0.0), float(calls or 0))
        else:
            accounts[day] += float(calls or 0)
    return {date.fromisoformat(d): max(totals.get(d, 0.0), accounts.get(d, 0.0)) for d in set(totals) | set(accounts)}


def daily_spend(session: Session, since: date, until: date) -> tuple[dict[date, float], int]:
    """Each day's model spend in [since, until], every account counted, and how many accounts spent in the
    last `WINDOW_DAYS` days. The one read across every account here (`all_accounts`), behind `require_admin`
    or the scheduler."""
    day = func.substr(LlmCallRow.called_at, 1, 10)
    every = {"all_accounts": True}
    rows = session.execute(
        select(day, func.sum(LlmCallRow.cost_usd))
        .where(LlmCallRow.called_at >= since.isoformat(), LlmCallRow.called_at < (until + timedelta(days=1)).isoformat())
        .group_by(day)
        .execution_options(**every)
    ).all()
    week_start = (until - timedelta(days=WINDOW_DAYS - 1)).isoformat()
    spenders = session.scalar(
        select(func.count(func.distinct(LlmCallRow.user_id)))
        .where(LlmCallRow.called_at >= week_start, LlmCallRow.cost_usd > 0)
        .execution_options(**every)
    )
    return {date.fromisoformat(d): float(usd or 0) for d, usd in rows}, int(spenders or 0)


def _row(
    provider: str,
    unit: str,
    days: dict[date, float],
    today: date,
    *,
    plan: float | None,
    left: float | None = None,
    weekly_budget_usd: float | None = None,
) -> ForecastRow:
    week = [days.get(today - timedelta(days=n), 0.0) for n in range(WINDOW_DAYS)]
    used_7d = sum(week)
    avg = used_7d / WINDOW_DAYS
    month = sum(v for d, v in days.items() if d.year == today.year and d.month == today.month and d <= today)
    if left is None and plan is not None:
        left = max(plan - month, 0.0)
    days_left = round(left / avg, 1) if left is not None and avg > 0 else None
    cfg = wera().balances
    low = (plan is not None and plan > 0 and left is not None and left / plan < cfg.warn_below) or (
        days_left is not None and days_left < cfg.forecast_days
    )
    return ForecastRow(
        provider=provider,
        unit=unit,  # type: ignore[arg-type]
        used_7d=round(used_7d, 4),
        avg_daily_7d=round(avg, 4),
        month_to_date=round(month, 4),
        plan=plan,
        left=None if left is None else round(left, 4),
        days_left=days_left,
        days_to_reset=days_to_reset(today),
        weekly_budget_usd=weekly_budget_usd,
        low=low,
    )


def compute(session: Session, *, today: date | None = None, key: dict[str, Any] | None = None) -> list[ForecastRow]:
    """Serper's and Firecrawl's months, and the models' spend. `key` is the OpenRouter key's last balance
    (`{"left": …, "total": …}`, from `services.balances`); without it the models' row has no days left."""
    today = today or datetime.now(UTC).date()
    since = min(today.replace(day=1), today - timedelta(days=WINDOW_DAYS - 1))
    out = []
    monthly = wera().guard.monthly
    for provider in PLANNED:
        plan = monthly.get(provider)
        days = daily_units(session, provider, since, today)
        out.append(_row(provider, "credits", days, today, plan=None if plan is None else float(plan)))
    spend, spenders = daily_spend(session, since, today)
    key = key or {}
    total, left = key.get("total"), key.get("left")
    out.append(
        _row(
            "llm",
            "usd",
            spend,
            today,
            plan=None if total is None else float(total),
            left=None if left is None else float(left),
            weekly_budget_usd=round(wera().weekly_budget_usd * max(spenders, 1), 2),
        )
    )
    return out
