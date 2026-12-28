"""The agent's FastAPI app. It listens on loopback and only answers the web app, which
proves itself with a shared bearer token (AGENT_TOKEN)."""

import asyncio
import secrets
import sys
from contextlib import asynccontextmanager

import logfire
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import errors, ratelimit, tasks, watchdog
from .api import scheduler
from .api.admin import router as admin_router
from .api.admin_ops import router as admin_ops_router
from .api.feedback import router as feedback_router
from .api.routes import router
from .clock import now_ms
from .code_version import code_version
from .db.session import transaction
from .errors import ApiError
from .logging import configure as configure_logging
from .observability import configure as configure_observability
from .services.accounts import admin_emails, checked_account, sync_admin_roles
from .services.seed import is_seeded, seed
from .settings import get_settings
from .tenancy import LOCAL, acting_for


def ensure_database() -> int:
    """Migrate to the latest schema, seed an empty database and settle orphaned runs. Returns how many
    runs were settled."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import OperationalError

    from .migrate import upgrade

    try:
        upgrade()
    except OperationalError as err:
        # Said plainly, because the alternative is a page of psycopg traceback (1 Dec).
        host = make_url(get_settings().db_url).host or "the database"
        raise SystemExit(f"Can't reach the database at {host}. Is a VPN on, or the password out of date? ({err.orig})") from err
    with transaction() as session:
        if not is_seeded(session):
            seed(session, now_ms())
    # 15 Dec (M42): admin roles from ADMIN_EMAILS, granted and revoked, so a removed address stops being
    # an admin at this start.
    changed = sync_admin_roles()
    if changed:
        logfire.info("Admin roles brought in line with ADMIN_EMAILS: {count} changed", count=changed)
    return settle_orphaned_runs()


def settle_orphaned_runs() -> int:
    """Fail every run left `running` by the last process, for every account (2 Dec).

    A run's work lives in this process, so one still marked running at start-up has nothing behind
    it. Left alone it said "Scoring 1 of 1" for ever, and since a new search is refused while one
    runs, the account couldn't search again until someone cancelled it by hand. Demo runs are
    simulated on a timer (`Store.settle`) and are left to it.
    """
    from sqlalchemy import select

    from .db.models import IntakeRunRow

    if get_settings().wera_demo_mode:
        return 0
    with transaction() as session:
        rows = session.scalars(
            select(IntakeRunRow).where(IntakeRunRow.status == "running").execution_options(all_accounts=True)
        ).all()
        for row in rows:
            row.errors = [
                *(row.errors or []),
                {"code": "INTERRUPTED", "message": "WERA restarted while this was running, so it stopped here. Start it again."},
            ]
            row.phase, row.detail, row.settled, row.status = "done", None, True, "failed"
            row.finish(now_ms())
    if rows:
        logfire.warn("Settled {count} run(s) left running by the last process", count=len(rows))
    return len(rows)


def prepare() -> int:
    """`wera prepare` (4 Dec, M5): the start-up steps that must run once, not once per API worker —
    migrate, seed an empty database, settle runs a dead process left `running`, secure the tables.
    Returns how many runs were settled."""
    settled = ensure_database()
    asyncio.run(secure_database())
    return settled


async def secure_database() -> None:
    """Close the app's tables to Supabase's API roles, after the checkpointer has made its own."""
    from .db.session import engine
    from .graphs.checkpointer import checkpointer
    from .migrate import secure_public_schema

    if engine().dialect.name != "postgresql":
        return
    async with checkpointer():
        pass  # `setup()` makes LangGraph's tables, so they exist to be secured
    with engine().begin() as conn:
        secured = secure_public_schema(conn)
    if secured:
        logfire.info("Row-level security switched on for {count} table(s): {tables}", count=len(secured), tables=secured)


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
    # 4 Dec (M5): `wera prepare` has already migrated, seeded, settled orphaned runs and secured the
    # tables when WERA_PREPARED is set. With several workers each would otherwise do it again — and
    # settling would mark the other workers' live runs as failed.
    if not get_settings().wera_prepared:
        ensure_database()
        await secure_database()
    tasks.bind(asyncio.get_running_loop())
    # 4 Dec (M5): with the schedule in its own process (`wera scheduler`), the resume and the start-up
    # sweep go with it (`scheduler._start_up_work`), so N workers don't resume each draft N times.
    if not scheduler.external():
        # REL-03: a thread that stopped mid-draft because the process went away is picked up here.
        # One waiting at a gate is left alone — that one is waiting for a person, not for WERA.
        from .graphs.application import resume_unfinished

        resumed = await resume_unfinished()
        if resumed:
            logfire.info("Resumed {count} unfinished application thread(s) after restart", count=resumed)
    # SCH-01: boards in the morning, the inbox through the day. Off in demo mode, and not started
    # here when it runs in its own process (M5).
    scheduler.start()
    if not scheduler.external():
        _sweep_if_due()
    # A.9: evidence for the next stall, if there is one. Live only — demo mode makes no slow calls.
    stop_watchdog = None if get_settings().wera_demo_mode else watchdog.start(asyncio.get_running_loop())
    if not get_settings().wera_demo_mode:
        # 7 Dec (M27): the embedding model loaded in the background as the worker starts, not inside
        # the first request that needs it — a profile save on 4 Dec waited for the load.
        from .nodes import prefilter

        asyncio.get_running_loop().run_in_executor(None, prefilter.embedder, False)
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
        # 15 Dec (M45): `/readyz` too — an uptime pinger has no token, and it answers only true/false and ages.
        if request.url.path in ("/healthz", "/readyz"):
            return await call_next(request)
        expected = get_settings().agent_token
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if expected is None or not secrets.compare_digest(given.encode(), expected.get_secret_value().encode()):
            return JSONResponse(errors.error_body("UNAUTHORIZED", "This service only answers the WERA web app."), status_code=401)
        # The account the web app names (M2). Believed only here, behind the service token. Hosted,
        # a request must name one; self-hosted, none means the local account.
        named = request.headers.get("x-wera-user")
        if named is None and get_settings().wera_hosted:
            return JSONResponse(
                errors.error_body("NO_ACCOUNT", "This request does not say whose account it is."), status_code=401
            )
        try:
            account = LOCAL if named is None else checked_account(named)
        except ApiError as refused:
            return JSONResponse(errors.error_body(refused.code, refused.message), status_code=refused.status)
        email = request.headers.get("x-wera-email")
        # 15 Dec (M42): whether the sign-in says the address is confirmed, and the session's assurance level
        # (`aal2` after a second factor). Believed for the same reason as the account: the service token.
        verified = request.headers.get("x-wera-email-verified", "").strip().lower() == "true"
        # An admin's sign-in can open the local account, where a self-hosted install already has its data.
        # Only when asked (`WERA_ADMIN_LOCAL_ACCOUNT`): on Supabase the admin's data is under their own id (1 Dec).
        # 15 Dec (M42): and only for a confirmed address.
        if get_settings().wera_admin_local_account and verified and email and email.strip().lower() in admin_emails():
            account = LOCAL
        # 15 Dec (M42): a per-account limit behind the web app's (`ratelimit`); passes when Redis can't count.
        # 21 Dec (page speed): in a worker thread. A blocking Redis call here froze the event loop, so a
        # page's calls queued behind each other's check.
        wait = await run_in_threadpool(ratelimit.check, account)
        if wait is not None:
            return JSONResponse(
                errors.error_body("RATE_LIMITED", "Too many requests just now. Try again in a minute."),
                status_code=429,
                headers={"Retry-After": str(wait)},
            )
        request.state.account = account
        request.state.email = email
        request.state.email_verified = verified
        request.state.aal = request.headers.get("x-wera-aal")
        with acting_for(account):
            return await call_next(request)

    @app.get("/healthz", response_model=None)
    def healthz(deep: bool = False) -> dict | JSONResponse:
        if not deep:
            return {"ok": True, "demoMode": get_settings().wera_demo_mode, "codeVersion": started_with}
        # 15 Dec (M44): `?deep=1` adds the database, Redis and the scheduler's heartbeat, and answers 503
        # when any fails. Plain `/healthz` stays as it was: the container's check is "the process is up".
        from .services.job_runs import deep_health

        ok, checks = deep_health()
        body = {"ok": ok, "demoMode": get_settings().wera_demo_mode, "codeVersion": started_with, "checks": checks}
        return body if ok else JSONResponse(body, status_code=503)

    @app.get("/readyz", response_model=None)
    def readyz() -> JSONResponse:
        """15 Dec (M45): ready to serve — the database answers `select 1`, Redis a ping, and the scheduler's
        heartbeat is fresh (`job_runs.deep_health`). 200 or 503, for an uptime pinger (docs/wiki/Runbooks.md).
        No token, like `/healthz`."""
        from .services.job_runs import deep_health

        ok, checks = deep_health()
        return JSONResponse({"ok": ok, "checks": checks}, status_code=200 if ok else 503)

    app.include_router(router)
    app.include_router(admin_router)
    # 15 Dec (M45): the admin page's forecast and kill switches.
    app.include_router(admin_ops_router)
    # 15 Dec (M46): the Feedback button, and the admin page's list of it.
    app.include_router(feedback_router)
    return app
