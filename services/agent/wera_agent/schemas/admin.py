"""15 Dec (M42): the `/admin` page's contracts. Read-only views of every account, the providers'
meters and breakers, and the admin audit; plus the one change an admin makes there, an account's
weekly model budget."""

from typing import Annotated, Any, Literal

from pydantic import Field

from .base import Model, Opt

# 15 Dec (M47): the plans `users.plan` can hold (`config.PLAN_NAMES`).
type PlanName = Literal["beta", "standard", "pro"]


class AdminAccount(Model):
    id: str
    email: Opt[str] = None
    role: Literal["user", "admin"]
    created_at: str
    # The account's latest search, watchlist pass or inbox read, whatever came of it.
    last_run_at: Opt[str] = None
    spent_this_week_usd: float
    weekly_budget_usd: float
    # What an admin set for this account (`POST /admin/accounts/{id}/budget`); None is the platform's.
    admin_budget_usd: Opt[float] = None
    # 15 Dec (M47): the account's plan (`users.plan`), changed with `POST /admin/accounts/{id}/plan`.
    plan: PlanName = "beta"


class AdminProvider(Model):
    """One provider's row from `wera providers status` (SRCH-33)."""

    provider: str
    # Seconds the breaker stays open; 0 when it is closed.
    open_for: int
    why: Opt[str] = None
    used_today: int
    daily: Opt[int] = None
    answers: int


class AdminAudit(Model):
    id: int
    at: str
    actor: str
    action: str
    target: Opt[str] = None
    detail: dict[str, Any]


class AdminOverview(Model):
    accounts: list[AdminAccount]
    # None when Redis can't be asked (demo mode, or no Redis): `providers_note` says why.
    providers: Opt[list[AdminProvider]] = None
    providers_note: Opt[str] = None
    audit: list[AdminAudit]


class AdminBudgetIn(Model):
    """An account's weekly model budget, set by an admin; null goes back to the platform's."""

    weekly_budget_usd: Opt[Annotated[float, Field(ge=0, le=1000)]] = None


class AdminPlanIn(Model):
    """15 Dec (M47): an account's plan, set by an admin (`plans.set_plan`, audited)."""

    plan: PlanName
