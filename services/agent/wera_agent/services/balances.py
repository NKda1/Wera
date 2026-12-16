"""15 Dec (M45): the six-hourly balance check, and the email to the admins when something runs low.

Every six hours (UTC, `api.scheduler`, tracked as `balance-check`) four balances are read:

* **OpenRouter** — the key's credit left against its limit (`/key`; a key with no limit has nothing to run
  out of). Its spend's forecast is the models' row of `services.forecast`.
* **Firecrawl** — the credits left against the plan's (`/v2/team/credit-usage`), and the forecast of the
  platform meter against `guard.monthly`.
* **Serper** — no balance endpoint, so the month to date of the platform meter against `guard.monthly`.
* **The database** — `pg_database_size` against `balances.db_size_limit_mb` (Postgres only; Supabase is
  where the data grows).

A balance is low below `balances.warn_below` (20%) of its total, or when its forecast says fewer than
`balances.forecast_days` (7) days are left. Each low balance emails the admins (`job_runs.admin_recipients`,
through Resend), at most once per balance per six hours (`job_runs._first_alert`'s Redis key, or this
process's memory). The result is kept in `kv` (`providerBalances`, the platform's) for the admin page.

Nothing here raises into the scheduler: a provider that doesn't answer is a row with `ok` false.
"""

from datetime import UTC, datetime
from typing import Any

import logfire

from ..clock import iso, now_ms
from ..config import wera
from ..schemas.ops import AdminBalances, BalanceRow, ForecastRow

KEY = "providerBalances"
# Each balance's row in the forecast.
FORECAST_OF = {"openrouter": "llm", "firecrawl": "firecrawl", "serper": "serper"}
# The alert's key in `job_runs`'s rate limit: one per balance per six hours.
ALERT_JOB = "balance:{name}"


def _fraction(left: float | None, total: float | None) -> float | None:
    if left is None or not total:
        return None
    return round(max(left, 0.0) / total, 4)


def _low(fraction: float | None, forecast: ForecastRow | None = None) -> bool:
    cfg = wera().balances
    if fraction is not None and fraction < cfg.warn_below:
        return True
    return bool(forecast and forecast.days_left is not None and forecast.days_left < cfg.forecast_days)


def _openrouter(env: Any) -> BalanceRow:
    """The key's credit; whether it is low is decided with the models' forecast, which needs this balance."""
    from .providers import llm_key_balance

    if env.llm_api_key is None:
        return BalanceRow(name="openrouter", unit="usd", ok=False, low=False, note="No LLM_API_KEY set.")
    try:
        left, total = llm_key_balance(env)
    except ValueError as exc:
        return BalanceRow(name="openrouter", unit="usd", ok=False, low=False, note=str(exc))
    except Exception as exc:  # noqa: BLE001 — a provider that doesn't answer is a row, never a failed job
        return BalanceRow(name="openrouter", unit="usd", ok=False, low=False, note=f"No answer ({type(exc).__name__}).")
    if total is None:
        return BalanceRow(name="openrouter", unit="usd", ok=True, low=False, note="The key has no spending limit.")
    fraction = _fraction(left, total)
    return BalanceRow(name="openrouter", unit="usd", ok=True, left=left, total=total, fraction_left=fraction, low=_low(fraction))


def _firecrawl(env: Any, forecast: ForecastRow | None) -> BalanceRow:
    from .providers import firecrawl_balance

    if env.firecrawl_api_key is None:
        return BalanceRow(name="firecrawl", unit="credits", ok=False, low=False, note="No FIRECRAWL_API_KEY set.")
    try:
        left, total = firecrawl_balance(env)
    except Exception as exc:  # noqa: BLE001
        return BalanceRow(name="firecrawl", unit="credits", ok=False, low=False, note=f"No answer ({type(exc).__name__}).")
    fraction = _fraction(left, total)
    return BalanceRow(
        name="firecrawl", unit="credits", ok=True, left=left, total=total, fraction_left=fraction, low=_low(fraction, forecast)
    )


def _serper(forecast: ForecastRow | None) -> BalanceRow:
    if forecast is None or forecast.plan is None:
        return BalanceRow(name="serper", unit="credits", ok=False, low=False, note="No guard.monthly.serper to measure against.")
    fraction = _fraction(forecast.left, forecast.plan)
    return BalanceRow(
        name="serper",
        unit="credits",
        ok=True,
        left=forecast.left,
        total=forecast.plan,
        fraction_left=fraction,
        low=_low(fraction, forecast),
        note="This month's use of the platform meter, against guard.monthly.",
    )


def _database() -> BalanceRow:
    from sqlalchemy import text

    from ..db.session import transaction
    from ..tenancy import LOCAL

    limit_mb = float(wera().balances.db_size_limit_mb)
    try:
        with transaction(LOCAL) as session:
            if session.get_bind().dialect.name != "postgresql":
                return BalanceRow(name="database", unit="mb", ok=False, low=False, note="Measured on Postgres only.")
            size = session.scalar(text("select pg_database_size(current_database())"))
    except Exception as exc:  # noqa: BLE001
        return BalanceRow(name="database", unit="mb", ok=False, low=False, note=f"No answer ({type(exc).__name__}).")
    used_mb = round(float(size or 0) / (1024 * 1024), 1)
    left = max(limit_mb - used_mb, 0.0)
    fraction = _fraction(left, limit_mb)
    return BalanceRow(
        name="database",
        unit="mb",
        ok=True,
        left=round(left, 1),
        total=limit_mb,
        fraction_left=fraction,
        low=_low(fraction),
        note=f"{used_mb:,.0f} MB used.",
    )


def last() -> AdminBalances | None:
    """The last check's result, or None before the first."""
    from ..db.session import transaction
    from ..tenancy import LOCAL
    from .store import get_kv

    with transaction(LOCAL) as session:
        value = get_kv(session, KEY)
    return AdminBalances.model_validate(value) if isinstance(value, dict) else None


def key_balance(found: AdminBalances | None) -> dict[str, Any] | None:
    """The OpenRouter key's last balance, for the models' forecast."""
    row = next((r for r in (found.rows if found else []) if r.name == "openrouter" and r.ok), None)
    return None if row is None or row.total is None else {"left": row.left, "total": row.total}


def forecast_rows(key: dict[str, Any] | None = None) -> list[ForecastRow]:
    from ..db.session import transaction
    from ..tenancy import LOCAL
    from . import forecast

    with transaction(LOCAL) as session:
        return forecast.compute(session, today=datetime.fromtimestamp(now_ms() / 1000, tz=UTC).date(), key=key)


def check() -> AdminBalances:
    """Read every balance, keep the result, and email the admins about the low ones. Never raises."""
    from ..db.session import transaction
    from ..settings import get_settings
    from ..tenancy import LOCAL
    from . import job_runs
    from .store import set_kv

    env = get_settings()
    if env.wera_demo_mode:
        if (run := job_runs.current()) is not None:
            run.skip("demo mode asks no provider")
        return AdminBalances(checked_at=iso(now_ms()), rows=[], alerted=[])
    openrouter = _openrouter(env)
    key = {"left": openrouter.left, "total": openrouter.total} if openrouter.ok and openrouter.total is not None else None
    try:
        forecasts = {r.provider: r for r in forecast_rows(key)}
    except Exception:  # noqa: BLE001 — the balances still count without the forecast
        logfire.exception("Couldn't work out the quota forecast for the balance check")
        forecasts = {}
    if openrouter.ok:
        openrouter.low = _low(openrouter.fraction_left, forecasts.get("llm"))
    rows = [openrouter, _firecrawl(env, forecasts.get("firecrawl")), _serper(forecasts.get("serper")), _database()]
    for row in rows:
        if (forecast := forecasts.get(FORECAST_OF.get(row.name, ""))) is not None:
            row.days_left = forecast.days_left
    alerted = [row.name for row in rows if row.low and _alert(row)]
    result = AdminBalances(checked_at=iso(now_ms()), rows=rows, alerted=alerted)
    try:
        with transaction(LOCAL) as session:
            set_kv(session, KEY, result.model_dump(mode="json", by_alias=False))
    except Exception:  # noqa: BLE001 — the emails still went
        logfire.exception("Couldn't keep the balance check's result")
    if (run := job_runs.current()) is not None:
        run.detail.update(
            {"low": [r.name for r in rows if r.low], "alerted": alerted, "unanswered": [r.name for r in rows if not r.ok]}
        )
    return result


def _amount(row: BalanceRow, value: float) -> str:
    return f"${value:,.2f}" if row.unit == "usd" else f"{value:,.0f} {'MB' if row.unit == 'mb' else 'credits'}"


def _describe(row: BalanceRow) -> str:
    parts = []
    if row.left is not None and row.total is not None:
        parts.append(f"{_amount(row, row.left)} left of {_amount(row, row.total)}")
    if row.fraction_left is not None:
        parts.append(f"{row.fraction_left:.0%}")
    if row.days_left is not None:
        parts.append(f"about {row.days_left:g} days left at this week's rate")
    return ", ".join(parts) or "low"


def _alert(row: BalanceRow) -> bool:
    """Email the admins that `row` is low: at most once per balance per six hours. True when it went."""
    from . import email, job_runs

    try:
        if not job_runs._first_alert(ALERT_JOB.format(name=row.name)):  # noqa: SLF001 — the same six-hour limit
            return False
        recipients = job_runs.admin_recipients()
        if not recipients:
            logfire.warn("No admin to tell that {name} is low: set ADMIN_EMAILS", name=row.name)
            return False
        subject = f"WERA: {row.name} is running low"
        lines = [
            f"{row.name}: {_describe(row)} at {iso(now_ms())}.",
            row.note or "",
            "The admin page's Forecast shows the days left at this week's rate. "
            'Runbook: docs/wiki/Runbooks.md, "A provider balance is low".',
            "You won't get another alert for this balance for six hours.",
        ]
        text = "\n\n".join(line for line in lines if line)
        html = "".join(f"<p>{job_runs._escape(line)}</p>" for line in lines if line)  # noqa: SLF001
        sent = [to for to in recipients if email.send(to, subject, html, text)]
        logfire.warn("Alerted {count} admin(s): {name} is low", count=len(sent), name=row.name)
        return bool(sent)
    except Exception:  # noqa: BLE001
        logfire.exception("Couldn't send the low-balance alert for {name}", name=row.name)
        return False
