"""The agent's FastAPI app. It listens on loopback and only answers the web app, which
proves itself with a shared bearer token (AGENT_TOKEN)."""

import asyncio
import secrets
import sys
from contextlib import asynccontextmanager

import logfire
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import errors, tasks, watchdog
from .api import scheduler
from .api.routes import router
from .clock import now_ms
from .code_version import code_version
from .db.session import transaction
from .errors import ApiError
from .logging import configure as configure_logging
from .observability import configure as configure_observability
from .services.accounts import admin_emails, checked_account
from .services.seed import is_seeded, seed
from .settings import get_settings
from .tenancy import LOCAL, acting_for


def ensure_database() -> None:
    """Migrate to the latest schema and seed an empty database."""
    from .migrate import upgrade

    upgrade()
    with transaction() as session:
        if not is_seeded(session):
            seed(session, now_ms())


def _sweep_if_due() -> None:
    """SRCH-13: ask whether the shortlist's jobs still exist, if nobody has lately.

    **The sweep was only ever scheduled for 07:00** (`api/scheduler.py`), which is fine for a
    service that stays up and useless for one somebody starts when they sit down: on a real
    database it had never run once, and every job on the shortlist had `lastCheckedAt` of null.
    Stale postings were the visible symptom, and the cause was simply that nothing ever asked.

    So it also runs on startup when it is due — `recheck.due` already keeps that to once every
    twenty hours, so starting WERA four times in a morning sweeps once. Deferred rather than
    awaited: it is minutes of HTTP against other people's boards and the app must come up now.
    It spends no credits and no model calls, so there is no budget question to put to anyone.
    """
    from .api.scheduler import stored_intake_enabled
    from .graphs import recheck

    if not stored_intake_enabled():
        return  # SCH-05: off unless the person turned the daily jobs on; "Recheck" still works
    with transaction() as session:
        from .services.store import Store

        if not recheck.due(Store(session, now_ms()).rechecked_at(), now_ms()):
            return
    logfire.info("Lifecycle sweep is due; checking which postings are still open")
    tasks.spawn(recheck.run_async(), name="recheck:startup")


SWITCH_INTERVAL_S = 0.0005


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 0.5 ms, not CPython's 5: the request loop gives up the GIL on every socket call and then
    # waits up to the interval to get it back from whichever worker thread is busy (scoring,
    # filtering a feed, encoding spans). Hundreds of hand-backs a pass made a 4–7 s freeze (14
    # Nov). Here rather than in `wera serve`, which with `--reload` isn't the serving process.
    sys.setswitchinterval(SWITCH_INTERVAL_S)
    ensure_database()
    tasks.bind(asyncio.get_running_loop())
    # REL-03: a thread that stopped mid-draft because the process went away is picked up here.
    # One waiting at a gate is left alone — that one is waiting for a person, not for WERA.
    from .graphs.application import resume_unfinished

    resumed = await resume_unfinished()
    if resumed:
        logfire.info("Resumed {count} unfinished application thread(s) after restart", count=resumed)
    # SCH-01: boards in the morning, the inbox through the day. Off in demo mode.
    scheduler.start()
    _sweep_if_due()
    # A.9: evidence for the next stall, if there is one. Live only — demo mode makes no slow calls.
    stop_watchdog = None if get_settings().wera_demo_mode else watchdog.start(asyncio.get_running_loop())
    yield
    if stop_watchdog is not None:
        stop_watchdog.set()
    scheduler.stop()
    # The default, which is sized to a pack's measured drafting time. See `tasks.adrain`.
    await tasks.adrain()


def create_app(*, manage_database: bool = True) -> FastAPI:
    configure_logging()
    # SET-08 (23 Nov): the source this process started with, for the web app's dev handshake.
    started_with = code_version()
    app = FastAPI(
        title="WERA agent", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan if manage_database else None
    )
    errors.install(app)
    configure_observability(app)

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if request.url.path == "/healthz":
            return await call_next(request)
        expected = get_settings().agent_token
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if expected is None or not secrets.compare_digest(given.encode(), expected.get_secret_value().encode()):
            return JSONResponse(errors.error_body("UNAUTHORIZED", "This service only answers the WERA web app."), status_code=401)
        # The account the web app names (M2). Believed only here, behind the service token. Hosted,
        # a request must name one; self-hosted, none means the local account.
        named = request.headers.get("x-wera-user")
        if named is None and get_settings().wera_hosted:
            return JSONResponse(errors.error_body("NO_ACCOUNT", "This request does not say whose account it is."), status_code=401)
        try:
            account = LOCAL if named is None else checked_account(named)
        except ApiError as refused:
            return JSONResponse(errors.error_body(refused.code, refused.message), status_code=refused.status)
        email = request.headers.get("x-wera-email")
        # An admin's sign-in is the local account: the one a self-hosted install already has its data in.
        # Without this, the admin's Supabase id would open an empty account and the data would look gone.
        if email and email.strip().lower() in admin_emails():
            account = LOCAL
        request.state.account = account
        request.state.email = email
        with acting_for(account):
            return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True, "demoMode": get_settings().wera_demo_mode, "codeVersion": started_with}

    app.include_router(router)
    return app
