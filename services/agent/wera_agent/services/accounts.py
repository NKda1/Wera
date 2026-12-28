"""Accounts (Phase 3 M2): who a request acts for, and the rows a new account starts with.

The web app is the only place that checks who is signed in. It names the account in the
`x-wera-user` header, and this service believes that header only because it came with the service
token (`main.require_token`). Self-hosted, a request with no header is the local account, so an
install keeps working exactly as it did.
"""

import re
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..clock import iso, now_ms
from ..db.models import ContactRow, SettingsRow, UserRow
from ..db.session import account_of
from ..errors import ApiError
from ..settings import get_settings
from ..tenancy import LOCAL, PLATFORM

# A short, URL-safe id: what the web app puts in the header (a Supabase user id is a UUID).
ACCOUNT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def checked_account(raw: str) -> str:
    """The account a header names, if it is a valid id and not one WERA keeps for itself."""
    if not ACCOUNT_ID.match(raw) or raw == PLATFORM:
        raise ApiError(400, "BAD_ACCOUNT", "The account in the request is not a valid id.")
    return raw


def ensure_account(session: Session, account: str, *, email: str | None = None, email_verified: bool = False) -> UserRow:
    """The account's row, created the first time it is seen.

    A new account gets an empty contact row and default settings, so its screens load; it has no
    CV or search profile until it imports one (onboarding is a later milestone). The local account
    is provisioned by the seed, so it only gets its `users` row here.
    """
    row = session.get(UserRow, account)
    if row is None:
        local = account == LOCAL
        from ..config import wera

        # 15 Dec (M47): every new account starts on the default plan (`beta` during the beta).
        row = UserRow(
            id=account,
            email=email,
            is_admin=local,
            role="admin" if local else "user",
            created_at=iso(now_ms()),
            plan=wera().default_plan,
        )
        # 19 Dec: an account's first requests can arrive together, each finding no row. The one that
        # loses the insert carries on with the winner's row rather than failing the request.
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
        except IntegrityError:
            row = session.get(UserRow, account, populate_existing=True)
            if row is None:
                raise
            created = False
        else:
            created = True
        if created and account != LOCAL:
            _provision(session, account)
            # 15 Dec (M46): the funnel's first step, sent once this row commits.
            from ..analytics_events import capture

            capture("signup", account=account, session=session)
    # The sign-in's address, kept current (5 Dec): an email change confirmed in Supabase arrives here as
    # the new address, and the new-jobs email goes to `users.email`.
    if email and row.email != email:
        row.email = email
    # 15 Dec (M42): the configured admins are admins, and only while they are configured — and only on
    # an address the sign-in says is confirmed (`x-wera-email-verified`), so an account that merely
    # typed an admin's address at sign-up gets nothing. A request with no address (the email's off
    # switch) leaves the role as it was.
    if email:
        row.email_verified = email_verified
        set_role(session, row, wanted_role(row), via="sign-in")
        # 19 Dec: the welcome email moved to onboarding's end (`email_welcome.after_onboarding`).
    return row


# Which accounts the welcome email is for (`email_welcome`): those made since it shipped (15 Dec, M48),
# so the older ones aren't welcomed at their next profile save. 19 Dec: a fixed date, not the week-old
# window it was, now the welcome waits for onboarding to end — a slow onboarder still gets it.
WELCOME_SINCE = "2026-12-15T00:00:00Z"


def _is_new(row: UserRow) -> bool:
    from ..clock import parse_ms

    try:
        return parse_ms(row.created_at) >= parse_ms(WELCOME_SINCE)
    except (TypeError, ValueError):
        return False


def wanted_role(row: UserRow) -> str:
    """What `ADMIN_EMAILS` says an account is. The local account is always the admin of its install."""
    if row.id == LOCAL:
        return "admin"
    admin = bool(row.email_verified and row.email and row.email.strip().lower() in admin_emails())
    return "admin" if admin else "user"


def set_role(session: Session, row: UserRow, role: str, *, via: str, actor: str = "system") -> bool:
    """Grant or revoke, keeping `is_admin` in step, and audit a change. True when something changed."""
    if row.role == role and row.is_admin == (role == "admin"):
        return False
    before = row.role
    row.role, row.is_admin = role, role == "admin"
    if before != role:
        from .admin import audit

        audit(
            session,
            actor,
            "role.grant" if role == "admin" else "role.revoke",
            target=row.id,
            detail={"from": before, "to": role, "via": via},
        )
    return True


def sync_admin_roles() -> int:
    """15 Dec (M42): on start, every account's role from `ADMIN_EMAILS` — granted *and revoked*, so an
    address taken out of the list stops being an admin at the next start rather than never. Returns how
    many roles changed."""
    from sqlalchemy import select

    from ..db.session import transaction

    changed = 0
    with transaction(LOCAL) as session:
        for row in session.scalars(select(UserRow)):
            changed += set_role(session, row, wanted_role(row), via="start")
    return changed


def admin_emails() -> set[str]:
    """The addresses named in `ADMIN_EMAILS`, lowercased."""
    return {part.strip().lower() for part in get_settings().admin_emails.split(",") if part.strip()}


def starting_settings(now: int, *, demo: bool) -> dict[str, Any]:
    """The settings a new account starts with: the same keys the seed writes, so no screen can tell
    an account from the local one by a missing field. `demo` is the seeded demo's numbers."""
    from ..config import wera
    from ..settings import get_settings

    cfg = wera()
    env = get_settings()
    minute = 60_000
    return {
        "redactContact": True,
        "weeklyBudgetUsd": cfg.weekly_budget_usd,
        # The demo's week, as a share of the budget (8 Dec): $1.84 was 37% of the old $5, and over
        # the $1.50 budget it would have opened every demo with the budget used up.
        "spentThisWeekUsd": round(cfg.weekly_budget_usd * 0.37, 2) if demo else 0,
        "cvPages": cfg.cv_pages,
        "baseUrl": env.llm_base_url,
        "models": cfg.models.model_dump(),
        "weights": cfg.weights.model_dump(),
        "inbox": {
            "label": env.alerts_imap_user or "[your-alerts-mailbox]",
            "folder": env.alerts_folder,
            "lastCheckedAt": iso(now - 10 * minute) if demo else None,
            "emailsThisWeek": 23 if demo else 0,
            "senders": ["LinkedIn job alerts", "Indeed", "Bright Network", "Gradcracker"],
        },
    }


def _provision(session: Session, account: str) -> None:
    session.add(ContactRow(user_id=account, email="", phone=None, address=None))
    session.add(SettingsRow(user_id=account, data=starting_settings(now_ms(), demo=False)))
    session.flush()


def account_ids() -> list[str]:
    """Every account, for the work that runs for each of them (the scheduler, a restart)."""
    from sqlalchemy import select

    from ..db.session import transaction

    with transaction(LOCAL) as session:
        return list(session.scalars(select(UserRow.id).execution_options(all_accounts=True)))


def scheduled_for(account: str, key: str) -> bool:
    """Whether an account switched a scheduled pass on: `scheduledIntake` for the daily passes, or
    the search schedule's `enabled`. An account whose settings can't be read is not scheduled."""
    from ..db import state
    from ..db.session import transaction

    try:
        with transaction(account) as session:
            data = state.settings_data(session)
    except ApiError:
        return False
    if key == "searchSchedule":
        return bool((data.get("searchSchedule") or {}).get("enabled"))
    return bool(data.get(key, False))


def is_admin(session: Session) -> bool:
    """Whether the session's account may do what only an admin may (clearing jobs). 15 Dec (M42): the
    role, which the start-up sync can revoke; `is_admin` only follows it."""
    row: Any = session.get(UserRow, account_of(session))
    return bool(row is not None and row.role == "admin")
