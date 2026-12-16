"""15 Dec (M42): the admin routes, and `require_admin`, which every admin action goes through.

An admin action needs two things. The role (`users.role`, granted and revoked from `ADMIN_EMAILS` for a
confirmed address only, `accounts.wanted_role`). And, on hosted WERA, a second factor: the web app reads
the Supabase token's `aal` claim and passes it as `x-wera-aal`, believed here for the same reason
`x-wera-user` is (it came with the service token). Self-hosted (and the demo) there is no sign-in to
step up, and the local account acts as it always has.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from ..db.session import transaction
from ..errors import ApiError
from ..schemas.admin import AdminAccount, AdminBudgetIn, AdminOverview, AdminPlanIn
from ..services import admin as service
from ..services.accounts import ensure_account, is_admin
from ..settings import get_settings


def require_admin(request: Request) -> str:
    """The acting admin's account id, or a 403: NOT_ADMIN without the role, MFA_REQUIRED (hosted) without
    `aal2`. The account's row is brought up to date first, so a just-configured admin needn't ask twice."""
    account = request.state.account
    with transaction(account) as session:
        ensure_account(
            session,
            account,
            email=getattr(request.state, "email", None),
            email_verified=getattr(request.state, "email_verified", False),
        )
        allowed = is_admin(session)
    if not allowed:
        raise ApiError(403, "NOT_ADMIN", "Only an admin can do that.")
    if get_settings().wera_hosted and getattr(request.state, "aal", None) != "aal2":
        raise ApiError(
            403, "MFA_REQUIRED", "Admin actions need a second factor. Turn on two-step sign-in in Settings, then sign in again."
        )
    return account


Admin = Annotated[str, Depends(require_admin)]

router = APIRouter(prefix="/admin")


@router.get("/overview")
def overview(actor: Admin) -> AdminOverview:
    """Every account (role, created, last run, the week's spend), the providers' meters and breakers, and
    the latest audit rows. Read-only."""
    with transaction(actor) as session:
        return service.overview(session)


@router.post("/accounts/{account}/budget")
def set_budget(actor: Admin, account: str, body: AdminBudgetIn) -> AdminAccount:
    """An account's weekly model budget; null goes back to the platform's. Audited."""
    with transaction(actor) as session:
        return service.set_budget(session, actor, account, body.weekly_budget_usd)


@router.post("/accounts/{account}/plan")
def set_plan(actor: Admin, account: str, body: AdminPlanIn) -> AdminAccount:
    """15 Dec (M47): an account's plan (beta, standard or pro). Audited; Stripe will set it the same way."""
    with transaction(actor) as session:
        return service.set_plan(session, actor, account, body.plan)
