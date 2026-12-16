"""15 Dec (M47): an account's plan and what it has used of it (`GET /account/plan`), for Settings."""

from .admin import PlanName
from .base import Model, Opt


class PlanUsage(Model):
    """The account's plan, its effective limits (`services.plans.plan_limits`) and what it has used.
    `applies` is false self-hosted (and for the local account): then the limits are the platform's, and
    the searches and Serper caps are None (none)."""

    plan: PlanName
    applies: bool
    scores_per_day: int
    scores_today: int
    searches_per_day: Opt[int] = None
    searches_today: int
    serper_per_month: Opt[int] = None
    # None when Redis can't be asked (demo mode, no Redis).
    serper_this_month: Opt[int] = None
    weekly_budget_usd: float
    spent_this_week_usd: float
    firecrawl_per_week: int
    firecrawl_this_week: int
    # True when an admin set this account's weekly budget, which wins over the plan's.
    admin_budget: bool = False
    # When the plan last changed; None if it never has.
    changed_at: Opt[str] = None
