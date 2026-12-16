"""15 Dec (M45): the `/admin` page's operations contracts — the quota forecast, the last balance check, and
the kill switches (with the one change an admin makes to them, `POST /admin/kill`)."""

from typing import Literal

from .base import Model


class ForecastRow(Model):
    """One provider's month: Serper and Firecrawl in credits (against `guard.monthly`), the models in
    dollars (against the OpenRouter key's credit, from the last balance check)."""

    provider: str
    unit: Literal["credits", "usd"]
    # The last seven UTC days, today included, and their mean.
    used_7d: float
    avg_daily_7d: float
    month_to_date: float
    # The plan's month (credits), or the key's limit (dollars); None when none is known.
    plan: float | None = None
    left: float | None = None
    # `left` over `avg_daily_7d`; None with nothing used, or nothing known left.
    days_left: float | None = None
    days_to_reset: int
    # The models only: the platform's weekly budget, times the accounts that spent this week.
    weekly_budget_usd: float | None = None
    # Below `balances.warn_below` of the plan, or fewer than `balances.forecast_days` left.
    low: bool


class BalanceRow(Model):
    """One balance from the six-hourly check (`services.balances`)."""

    name: Literal["openrouter", "firecrawl", "serper", "database"]
    unit: Literal["usd", "credits", "mb"]
    # Whether the check got an answer; `note` says why not.
    ok: bool
    left: float | None = None
    total: float | None = None
    fraction_left: float | None = None
    # The forecast's days left at this week's rate (`ForecastRow.days_left`); None for the database.
    days_left: float | None = None
    low: bool
    note: str | None = None


class AdminBalances(Model):
    checked_at: str
    rows: list[BalanceRow]
    # The balances an email went out for on that check (at most one per balance per six hours).
    alerted: list[str]


class AdminForecast(Model):
    rows: list[ForecastRow]
    # None until the first balance check has run.
    balances: AdminBalances | None = None


class KillSwitches(Model):
    """The switches in force: config/wera.yaml's, with an admin's override over them (`services.kill`)."""

    crawler: bool
    scoring: bool
    harvest: bool
    search: bool
    providers_off: list[str]
    # The providers that can be switched off.
    providers: list[str]
    # When an admin last set the override, and who; None when the file's switches stand alone.
    set_at: str | None = None
    set_by: str | None = None


class KillIn(Model):
    """The switches to change; one left out keeps what it was. `providers_off`, when given, replaces the list."""

    crawler: bool | None = None
    scoring: bool | None = None
    harvest: bool | None = None
    search: bool | None = None
    providers_off: list[str] | None = None
