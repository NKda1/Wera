"""15 Dec (M45): the admin page's operations routes — the quota forecast with the last balance check, and the
kill switches. Each goes through `api.admin.require_admin` (the role, and hosted a second factor); setting
the switches writes an `admin_audit` row in the same unit of work."""

from fastapi import APIRouter

from ..clock import iso, now_ms
from ..db.session import transaction
from ..errors import ApiError
from ..schemas.ops import AdminForecast, KillIn, KillSwitches
from ..services import balances, kill
from ..sources.provider_guard import PROVIDERS
from .admin import Admin

router = APIRouter(prefix="/admin")


def _switches(found: kill.Switches) -> KillSwitches:
    return KillSwitches(
        **found.kill,
        providers_off=found.providers_off,
        providers=list(PROVIDERS),
        set_at=found.override.get("at"),
        set_by=found.override.get("by"),
    )


@router.get("/forecast")
def forecast(actor: Admin) -> AdminForecast:  # noqa: ARG001 — the dependency is the check
    """Serper's, Firecrawl's and the models' days left at this week's rate, and the last balance check."""
    last = balances.last()
    key = balances.key_balance(last)
    return AdminForecast(rows=balances.forecast_rows(key), balances=last)


@router.get("/kill")
def kill_switches(actor: Admin) -> KillSwitches:  # noqa: ARG001
    kill.forget()
    return _switches(kill.current())


@router.post("/kill")
def set_kill(actor: Admin, body: KillIn) -> KillSwitches:
    """Throw or reset kill switches, or set the providers switched off. Audited (`kill.set`); in force on every
    process within `kill.CACHE_SECONDS`."""
    changes = {name: getattr(body, name) for name in kill.SWITCHES if getattr(body, name) is not None}
    unknown = sorted({p.strip().lower() for p in body.providers_off or []} - set(PROVIDERS))
    if unknown:
        raise ApiError(422, "VALIDATION", f"There is no provider called {', '.join(unknown)}.")
    with transaction(actor) as session:
        found = kill.set_override(session, actor, kill=changes, providers_off=body.providers_off, at=iso(now_ms()))
    kill.forget()
    return _switches(found)
