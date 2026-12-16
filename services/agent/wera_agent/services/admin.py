"""15 Dec (M42): what an admin sees and does — every account at a glance, the providers' meters, and
the audit every admin action writes (`admin_audit`, migration 0031).

Who is an admin is `accounts.wanted_role`; who may act as one on this request is `api.admin.require_admin`
(the role, and on hosted WERA a second factor). This module only reads and writes the rows.
"""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..clock import iso, now_ms
from ..config import wera
from ..db.models import AdminAuditRow, IntakeRunRow, LlmCallRow, SettingsRow, UserRow
from ..errors import ApiError
from ..schemas.admin import AdminAccount, AdminAudit, AdminOverview, AdminProvider

WEEK_MS = 7 * 24 * 60 * 60 * 1000
# The page lists the newest accounts and audit rows; at 10k accounts a full list is a report, not a page.
ACCOUNTS_SHOWN = 500
AUDIT_SHOWN = 100


def audit(session: Session, actor: str, action: str, *, target: str | None = None, detail: dict[str, Any] | None = None) -> None:
    """One admin action, in the same unit of work as the action itself: rolled back with it, if it fails."""
    session.add(AdminAuditRow(at=iso(now_ms()), actor=actor, action=action, target=target, detail=detail or {}))


def recent_audit(session: Session, limit: int = AUDIT_SHOWN) -> list[AdminAudit]:
    rows = session.scalars(select(AdminAuditRow).order_by(AdminAuditRow.id.desc()).limit(limit))
    return [AdminAudit(id=r.id, at=r.at, actor=r.actor, action=r.action, target=r.target, detail=r.detail or {}) for r in rows]


def accounts(session: Session, now: int, *, only: str | None = None) -> list[AdminAccount]:
    """Every account (newest first, up to `ACCOUNTS_SHOWN`), with its last run and the week's spend.
    Three grouped reads across every account — the one place outside the scheduler that opts out of the
    account scope (`all_accounts`), behind `require_admin`."""
    every = {"all_accounts": True}
    query = select(UserRow).order_by(UserRow.created_at.desc()).limit(ACCOUNTS_SHOWN)
    users = session.scalars(query if only is None else query.where(UserRow.id == only)).all()
    ids = [u.id for u in users]
    last_run = dict(
        session.execute(
            select(IntakeRunRow.user_id, func.max(IntakeRunRow.started_at))
            .where(IntakeRunRow.user_id.in_(ids))
            .group_by(IntakeRunRow.user_id)
            .execution_options(**every)
        ).all()
    )
    spent = dict(
        session.execute(
            select(LlmCallRow.user_id, func.sum(LlmCallRow.cost_usd))
            .where(LlmCallRow.user_id.in_(ids), LlmCallRow.called_at >= iso(now - WEEK_MS))
            .group_by(LlmCallRow.user_id)
            .execution_options(**every)
        ).all()
    )
    saved = {
        row.user_id: row.data or {}
        for row in session.scalars(select(SettingsRow).where(SettingsRow.user_id.in_(ids)).execution_options(**every))
    }
    out = []
    for u in users:
        data = saved.get(u.id, {})
        override = data.get("adminWeeklyBudgetUsd")
        out.append(
            AdminAccount(
                id=u.id,
                email=u.email,
                role="admin" if u.role == "admin" else "user",
                created_at=u.created_at,
                last_run_at=last_run.get(u.id),
                spent_this_week_usd=round(float(spent.get(u.id) or 0), 4),
                weekly_budget_usd=float(data.get("weeklyBudgetUsd", wera().weekly_budget_usd)),
                admin_budget_usd=None if override is None else float(override),
                plan=u.plan if u.plan in wera().plans else wera().default_plan,  # 15 Dec (M47)
            )
        )
    return out


def providers() -> tuple[list[AdminProvider] | None, str | None]:
    """`wera providers status`, read-only: each provider's breaker and today's use, from Redis. None, and
    why, when Redis can't be asked (demo mode makes no requests; a local install may have no Redis)."""
    from ..sources import provider_guard as guard
    from ..sources import targets

    try:
        client = targets.connect()
        rows = guard.status(client)
    except ApiError as exc:
        return None, exc.message
    except Exception as exc:  # noqa: BLE001 — the page still shows the accounts and the audit
        return None, f"Redis didn't answer ({type(exc).__name__})."
    return [AdminProvider.model_validate(row) for row in rows], None


def overview(session: Session) -> AdminOverview:
    found, note = providers()
    return AdminOverview(accounts=accounts(session, now_ms()), providers=found, providers_note=note, audit=recent_audit(session))


def set_budget(session: Session, actor: str, account: str, budget: float | None) -> AdminAccount:
    """An account's weekly model budget, set by an admin (hosted, a person can't raise their own past
    the platform's, `gateway.weekly_limit`). None goes back to the platform's. Audited."""
    row = session.scalars(select(SettingsRow).where(SettingsRow.user_id == account).execution_options(all_accounts=True)).first()
    if row is None or session.get(UserRow, account) is None:
        raise ApiError(404, "NOT_FOUND", "No account has that id.")
    data = dict(row.data or {})
    before = data.get("adminWeeklyBudgetUsd")
    if budget is None:
        data.pop("adminWeeklyBudgetUsd", None)
        # 15 Dec (M47): back to the account's plan's budget, at most.
        plan_budget = wera().plan(session.get(UserRow, account).plan).weekly_budget_usd
        data["weeklyBudgetUsd"] = min(float(data.get("weeklyBudgetUsd", plan_budget)), plan_budget)
    else:
        data["adminWeeklyBudgetUsd"] = budget
        data["weeklyBudgetUsd"] = budget
    row.data = data
    audit(session, actor, "budget.set", target=account, detail={"from": before, "to": budget})
    session.flush()
    return accounts(session, now_ms(), only=account)[0]


def set_plan(session: Session, actor: str, account: str, plan: str) -> AdminAccount:
    """15 Dec (M47): an account's plan, set by an admin: `plans.set_plan` (the function Stripe's webhook will
    call too), audited as `plan.set`."""
    from .plans import set_plan as change

    change(session, account, plan, "admin", actor=actor)
    return accounts(session, now_ms(), only=account)[0]
