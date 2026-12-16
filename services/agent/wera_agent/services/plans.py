"""15 Dec (M47): plans — what one account may use, and the one place that says so.

Every account has a plan (`users.plan`, migration 0035): `beta` during the beta, and later `standard` or
`pro`, set by Stripe's webhook through `set_plan` (the admin page uses the same function). A plan's
limits are `plans:` in config/wera.yaml. `plan_limits` is what the gates read:

* the day's scores (`Store.score_allowance`), the week's model budget (`gateway.weekly_limit`), the
  week's Firecrawl credits (`Store.firecrawl_week_cap`), the day's searches (`Store._start_runs`) and the
  month's Serper queries (`provider_guard`, through `provider_caps`);
* in that order of precedence: the plan's values, then an admin's per-account override (the weekly
  budget set on /admin, `adminWeeklyBudgetUsd`, M42);
* self-hosted, or for the local account, no plan applies: the platform values in config/wera.yaml, as
  before plans existed, and no searches-a-day or Serper-a-month cap.
"""

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import iso, now_ms, parse_ms
from ..config import PLAN_NAMES, wera
from ..db.models import IntakeRunRow, SettingsRow, UserRow
from ..db.session import account_of
from ..errors import ApiError
from ..settings import get_settings
from ..tenancy import LOCAL

if TYPE_CHECKING:
    from ..schemas.plans import PlanUsage
    from .store import Store

DAY_MS = 24 * 60 * 60 * 1000
# Where a plan change came from, in its audit row: an admin on /admin, Stripe's webhook, or a CLI.
SOURCES = ("admin", "stripe", "cli")


@dataclass(frozen=True)
class Limits:
    """An account's effective limits. `applies` is False self-hosted and for the local account: then the
    values are the platform's and the searches and Serper caps are None (none)."""

    plan: str
    applies: bool
    scores_per_day: int
    weekly_budget_usd: float
    searches_per_day: int | None
    serper_per_month: int | None
    firecrawl_per_week: int
    # What an admin set for this account on /admin, which wins over the plan's budget. None: the plan's.
    admin_budget_usd: float | None = None


def _saved(session: Session, account: str) -> dict[str, Any]:
    row = session.scalars(select(SettingsRow).where(SettingsRow.user_id == account).execution_options(all_accounts=True)).first()
    return dict(row.data or {}) if row is not None else {}


def plan_of(session: Session, account: str | None = None) -> str:
    """The account's plan as `plans:` knows it: one the config no longer lists reads as the default."""
    row = session.get(UserRow, account or account_of(session))
    name = row.plan if row is not None else None
    return name if name in wera().plans else wera().default_plan


def plan_limits(session: Session, account: str | None = None, *, saved: dict[str, Any] | None = None) -> Limits:
    """The account's effective limits (the session's account unless `account` names another). `saved`
    is its settings blob, when the caller already holds it."""
    account = account or account_of(session)
    plan = plan_of(session, account)
    cfg = wera()
    if not get_settings().wera_hosted or account == LOCAL:
        # Self-hosted behaviour, unchanged: the platform's values, and no plan caps.
        return Limits(
            plan=plan,
            applies=False,
            scores_per_day=cfg.max_scored_per_day,
            weekly_budget_usd=cfg.weekly_budget_usd,
            searches_per_day=None,
            serper_per_month=None,
            firecrawl_per_week=cfg.max_credits_per_week,
        )
    limits = cfg.plan(plan)
    data = saved if saved is not None else _saved(session, account)
    override = data.get("adminWeeklyBudgetUsd")
    admin_budget = None if override is None else float(override)
    return Limits(
        plan=plan,
        applies=True,
        scores_per_day=limits.scores_per_day,
        weekly_budget_usd=limits.weekly_budget_usd if admin_budget is None else admin_budget,
        searches_per_day=limits.searches_per_day,
        serper_per_month=limits.serper_per_month,
        firecrawl_per_week=limits.firecrawl_per_week,
        admin_budget_usd=admin_budget,
    )


# ---- searches a day ----


def searches_today(session: Session, now: int) -> list[str]:
    """When each board search of the last 24 hours started, oldest first: scheduled and manual alike."""
    since = iso(now - DAY_MS)
    return list(
        session.scalars(
            select(IntakeRunRow.started_at)
            .where(IntakeRunRow.channel == "board_search", IntakeRunRow.started_at >= since)
            .order_by(IntakeRunRow.started_at)
        )
    )


def search_refusal(session: Session, now: int) -> ApiError | None:
    """PLAN_LIMIT (429) when the account's searches for the last 24 hours are used, saying when the next
    one frees; None while one is left, or when no plan applies."""
    limit = plan_limits(session).searches_per_day
    if limit is None:
        return None
    started = searches_today(session, now)
    if len(started) < limit:
        return None
    from .store import _hhmm

    # The oldest search in the window ages out 24 hours after it started: that is when the next is allowed.
    frees = iso(parse_ms(started[-limit]) + DAY_MS) if started else iso(now)
    plural = "search" if limit == 1 else "searches"
    return ApiError(
        429,
        "PLAN_LIMIT",
        f"Your plan allows {limit} {plural} in 24 hours, and they're used. The next one frees at {_hhmm(frees)}. "
        "Your saved jobs, the watchlist and scoring still work.",
    )


# ---- the Serper month, through the provider guard ----


@contextlib.contextmanager
def provider_caps(session: Session | None = None) -> Iterator[Limits | None]:
    """The work inside counts the account's Serper queries against its plan's month (`provider_guard`).
    With no `session`, one short transaction reads the plan. Without a plan cap (self-hosted, the local
    account) nothing is set. A plan that can't be read never stops a search: the work goes ahead uncapped."""
    from ..sources import provider_guard

    limits: Limits | None = None
    try:
        if session is not None:
            limits = plan_limits(session)
        else:
            from ..db.session import transaction

            with transaction() as own:
                limits = plan_limits(own)
    except Exception:  # noqa: BLE001 — a plan that can't be read must not fail a search
        limits = None
    caps = {"serper": limits.serper_per_month} if limits is not None and limits.serper_per_month is not None else {}
    with provider_guard.month_caps(caps):
        yield limits


def serper_this_month(account: str, *, redis: Any | None = None) -> int | None:
    """The account's Serper queries this calendar month (UTC); None when Redis can't be asked."""
    from ..sources import provider_guard, targets

    if get_settings().wera_demo_mode:
        return None
    try:
        client = redis if redis is not None else targets.connect()
    except ApiError:
        return None
    return provider_guard.Guard(client, "serper", account=account).used_this_month()


# ---- changing a plan ----


def set_plan(session: Session, account: str, plan: str, source: str, *, actor: str | None = None) -> UserRow:
    """The one way an account's plan changes: the admin page now, Stripe's webhook next. Audited (who, from
    and to, and where it came from). An account whose saved weekly budget was its old plan's moves to the
    new plan's; one the person lowered themselves keeps theirs. 404 for no such account, 422 for no such
    plan or source."""
    from .admin import audit

    if plan not in PLAN_NAMES or plan not in wera().plans:
        raise ApiError(422, "VALIDATION", f"There's no {plan!r} plan. The plans are {', '.join(wera().plans)}.")
    if source not in SOURCES:
        raise ApiError(422, "VALIDATION", f"A plan change comes from {', '.join(SOURCES)}, not {source!r}.")
    row = session.get(UserRow, account)
    if row is None:
        raise ApiError(404, "NOT_FOUND", "No account has that id.")
    before = row.plan
    if before == plan:
        return row
    settings = session.scalars(
        select(SettingsRow).where(SettingsRow.user_id == account).execution_options(all_accounts=True)
    ).first()
    if settings is not None:
        data = dict(settings.data or {})
        old = wera().plan(before).weekly_budget_usd
        if "adminWeeklyBudgetUsd" not in data and float(data.get("weeklyBudgetUsd", old)) == old:
            data["weeklyBudgetUsd"] = wera().plans[plan].weekly_budget_usd
            settings.data = data
    row.plan = plan
    row.plan_changed_at = iso(now_ms())
    audit(session, actor or source, "plan.set", target=account, detail={"from": before, "to": plan, "source": source})
    session.flush()
    return row


# ---- what Settings shows ----


def usage(store: "Store") -> "PlanUsage":
    """The account's plan, its limits and what it has used of each (`GET /account/plan`)."""
    from ..llm.gateway import weekly_limit
    from ..llm.pricing import spent_this_week_usd
    from ..schemas.plans import PlanUsage

    session, now = store.s, store.now
    saved = store._settings()
    limits = plan_limits(session, saved=saved)
    row = session.get(UserRow, account_of(session))
    return PlanUsage(
        plan=limits.plan,
        applies=limits.applies,
        scores_per_day=limits.scores_per_day,
        scores_today=store.scored_today(),
        searches_per_day=limits.searches_per_day,
        searches_today=len(searches_today(session, now)),
        serper_per_month=limits.serper_per_month,
        serper_this_month=serper_this_month(account_of(session)) if limits.applies else None,
        weekly_budget_usd=weekly_limit(session, saved),
        spent_this_week_usd=round(spent_this_week_usd(session, now), 4),
        firecrawl_per_week=limits.firecrawl_per_week,
        firecrawl_this_week=store.credits_this_week(),
        admin_budget=limits.admin_budget_usd is not None,
        changed_at=row.plan_changed_at if row is not None else None,
    )
