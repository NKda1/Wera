"""`wera` command: serve the agent, reset the database, export schemas, run the golden eval."""

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .db.models import MasterCvRow
from .db.session import owned

# `ignore_no_config` is set in pyproject.toml, but Logfire reads that from the *working
# directory* — so running `uv run --project services/agent wera …` from the repo root, which is
# the documented way to do it, finds no config and warns on every call. The warning is correct
# and useless here (a CLI run has no tracing to configure), and it printed straight through the
# eval's progress bar. Set before anything imports logfire.
os.environ.setdefault("LOGFIRE_IGNORE_NO_CONFIG", "1")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wera", description="WERA agent service")
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="run the agent API (loopback only by default)")
    serve.add_argument("--reload", action="store_true")
    serve.add_argument(
        "--workers", type=int, default=None, help="API worker processes (default: AGENT_WORKERS, else 1; 1 with --reload)"
    )
    # 4 Dec (M5): the one-time start-up steps, and the schedule in a process of its own.
    sub.add_parser("prepare", help="once before starting: migrate, seed, settle runs a dead process left running")
    sub.add_parser("scheduler", help="run the schedule in its own process (with WERA_SCHEDULER=external on the API)")
    reset = sub.add_parser("reset", help="delete this mode's database and seed it again (PRIV-05)")
    reset.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    sub.add_parser("migrate", help="apply database migrations")
    db = sub.add_parser("db", help="the Postgres database: move an SQLite install in, back it up (REL-04, REL-05)")
    db_sub = db.add_subparsers(dest="db_cmd", required=True)
    imp = db_sub.add_parser("import-sqlite", help="copy an SQLite install's rows and gate threads into Postgres")
    imp.add_argument("path", type=Path, help="the SQLite database, e.g. data/wera.db")
    imp.add_argument("--graph", type=Path, help="its gate threads (default: <path>.graph)")
    imp.add_argument("--dry-run", action="store_true", help="count what would be copied and check the target; write nothing")
    db_sub.add_parser("backup", help="pg_dump the database to data/backups/ and keep the last 14 days")
    tel = sub.add_parser("telemetry", help="the Logfire archive in Postgres: telemetry.records (OBS-01)")
    tel_sub = tel.add_subparsers(dest="telemetry_cmd", required=True)
    tel_arc = tel_sub.add_parser("archive", help="copy what Logfire holds since the last archive into Postgres")
    tel_arc.add_argument("--since", metavar="AGE", help="re-read this far back, e.g. 7d or 12h (Logfire keeps 30d)")
    tel_sub.add_parser("status", help="how much is archived, from when, and when the archive last ran")
    an = sub.add_parser("analytics", help="the read-only analytics schema (OBS-03)")
    an_sub = an.add_subparsers(dest="analytics_cmd", required=True)
    an_sub.add_parser("refresh", help="recompute analytics.fit_totals from the fit reports")
    schemas = sub.add_parser("schemas", help="export the Pydantic contracts to packages/schemas/json")
    schemas.add_argument("--check", action="store_true", help="fail if the committed files are stale")
    supabase = sub.add_parser("supabase", help="export the Postgres schema to supabase/schema.sql")
    supabase.add_argument("--check", action="store_true", help="fail if the committed file is stale")
    disc = sub.add_parser("discover", help="search the ATS vendors for boards hiring for your titles (ATS-05)")
    disc.add_argument(
        "--title", action="append", metavar="TITLE", help="search for this title; repeatable (default: your search profile's)"
    )
    disc.add_argument("--dry-run", action="store_true", help="show what would change without writing to the watchlist")
    comp = sub.add_parser("companies", help="the shared company watchlist (ATS-05)")
    comp_sub = comp.add_subparsers(dest="companies_cmd", required=True)
    comp_imp = comp_sub.add_parser(
        "import", help="restore the boards WERA knew before the shared table, each confirmed by a live fetch (A4)"
    )
    comp_imp.add_argument("--dry-run", action="store_true", help="count each source and fetch; write nothing")
    comp_imp.add_argument(
        "--git-ref",
        default=None,
        metavar="REF",
        help="also read the companies.yaml of a git commit (off by default; discovery finds boards by search)",
    )
    comp_imp.add_argument("--no-git", action="store_true", help="don't read the git commit")
    comp_imp.add_argument("--scratch-url", metavar="URL", help="a scratch database a dump was restored into (never the live one)")
    comp_imp.add_argument("--sqlite", type=Path, metavar="PATH", help="an SQLite backup, copied before it is read")
    jobs = sub.add_parser("jobs", help="look after the saved jobs")
    jobs_sub = jobs.add_subparsers(dest="jobs_cmd", required=True)
    clear = jobs_sub.add_parser("clear", help="delete every job, application and pack (SRCH-27, testing only)")
    clear.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    audit = jobs_sub.add_parser("audit-listings", help="find saved jobs that are really results pages (SRCH-21)")
    audit.add_argument("--apply", action="store_true", help="hide them (default: only list them)")
    tidy = jobs_sub.add_parser("tidy", help="apply today's date and description rules to saved jobs")
    tidy.add_argument("--apply", action="store_true", help="make the changes (default: only list them)")
    dd = jobs_sub.add_parser("dedupe", help="merge saved jobs that are one job seen on two sites (NORM-06)")
    dd.add_argument("--apply", action="store_true", help="merge them (default: only list them)")
    refilter = jobs_sub.add_parser("refilter", help="re-apply your filters to hidden jobs and bring back what they now keep")
    refilter.add_argument("--apply", action="store_true", help="bring them back (default: only list them)")
    jobs_sub.add_parser("rescore", help="re-score the shortlist's stale scores (a new CV, model or rubric)")
    jobs_sub.add_parser("reformat", help="lay out every saved job's description with today's formatter (no model calls)")
    bar = jobs_sub.add_parser("fit-bar", help="hide the shortlist's jobs scored under surface.min_fit")
    bar.add_argument("--apply", action="store_true", help="hide them (default: only list them)")
    countries = jobs_sub.add_parser("countries", help="store every saved job's country as an ISO code")
    countries.add_argument("--apply", action="store_true", help="store them (default: only count them)")
    cities = jobs_sub.add_parser(
        "cities", help="spell every saved job's city one way (London, not london), and none for Hybrid or Not stated"
    )
    cities.add_argument("--apply", action="store_true", help="store them (default: only list what would change)")
    employers = jobs_sub.add_parser(
        "employers", help="show an agency's reposts under the employer they name, and companies in capitals in ordinary case"
    )
    employers.add_argument("--apply", action="store_true", help="store them (default: only list what would change)")
    ats = jobs_sub.add_parser("ats", help="measure every drafted pack's ATS report again with today's matcher (no model calls)")
    ats.add_argument("--apply", action="store_true", help="store the new reports (default: only list the scores that move)")
    tg = sub.add_parser("targets", help="the Strategist's job discovery: Serper searches into the Redis queue (SRCH-20)")
    tg_sub = tg.add_subparsers(dest="targets_cmd", required=True)
    tg_disc = tg_sub.add_parser("discover", help="send the planned queries and queue the postings they find")
    tg_disc.add_argument(
        "--tier", type=int, action="append", metavar="N", help="tiers to send; repeatable (default: 1). 0 is the job APIs"
    )
    tg_disc.add_argument("--no-plan", action="store_true", help="don't refresh a stale Strategist plan (no model call)")
    tg_sub.add_parser("queries", help="print the planned queries without sending any")
    tg_sub.add_parser("list", help="print what is queued for the current plan")
    cvp = sub.add_parser("cv", help="the master CV")
    cv_sub = cvp.add_subparsers(dest="cv_cmd", required=True)
    cv_sum = cv_sub.add_parser("summary", help="write the general summary a CV without one gets (TAIL-07)")
    cv_sum.add_argument("--write", action="store_true", help="put it on the current CV version (default: only show it)")
    cv_fix = cv_sub.add_parser(
        "repair-skills", help="join skills split inside brackets and move spoken languages out, as a new CV version (3 Dec)"
    )
    cv_fix.add_argument("--account", help="the account's id (default: the only account in `users`)")
    cv_fix.add_argument("--dry-run", action="store_true", help="print the skills before and after, and save nothing")
    up = sub.add_parser("upskills", help="the Upskills report")
    up_sub = up.add_subparsers(dest="upskills_cmd", required=True)
    up_an = up_sub.add_parser("analyse", help="label the gap terms not labelled for this CV version yet (UPSK-08, one call)")
    up_an.add_argument("--dry-run", action="store_true", help="count the terms it would send, and send nothing")
    up_mark = up_sub.add_parser(
        "mark-import", help="count Upskills from CV version N's save on: mark it as the last import (3 Dec backfill)"
    )
    up_mark.add_argument("--version", type=int, required=True, help="the CV version that was imported")
    up_mark.add_argument("--account", help="the account's id (default: the only account in `users`)")
    up_mark.add_argument("--dry-run", action="store_true", help="print the stamp it would set, and set nothing")
    pk = sub.add_parser("packs", help="the application packs")
    pk_sub = pk.add_subparsers(dest="packs_cmd", required=True)
    pk_fs = pk_sub.add_parser("from-summary", help="list the packs drafted from a job API's summary, not the ad (MATCH-04)")
    pk_fs.add_argument(
        "--find", action="store_true", help="look for each one's full ad (one lookup each); never redrafts, the web does"
    )
    gd = sub.add_parser("providers", help="each provider's breaker, today's use and shared answers in Redis (SRCH-33)")
    gd_sub = gd.add_subparsers(dest="providers_cmd", required=True)
    gd_sub.add_parser("status", help="print them")
    gd_reset = gd_sub.add_parser("reset", help="close a provider's breaker before it closes itself")
    gd_reset.add_argument("provider")
    ev = sub.add_parser("eval", help="score the golden set and report agreement with the hand scores")
    ev.add_argument("--model", help="model id to score with (default: the configured scoring tier)")
    ev.add_argument("--cv", type=Path, help="CV to score against, as YAML or JSON (default: the seeded demo CV)")
    ev.add_argument("--out", type=Path, help="where to write the report (default: data/eval/eval-<model>.md)")
    ev.add_argument("--only", action="append", metavar="ID", help="score one golden ad; repeatable")
    ev.add_argument(
        "--packs",
        action="store_true",
        help="draft real packs instead of scoring: measures the writing tier (cv.tailor, letter.write)",
    )
    ev.add_argument("--ads", type=int, default=5, metavar="N", help="how many ads --packs drafts for (default 5)")
    ev.add_argument(
        "--set",
        action="append",
        metavar="KEY=VALUE",
        dest="overrides",
        help="for this run only, an A/B variant: TASK.reasoning|max_tokens|tier=… (fit.score.reasoning=off) "
        "or models.TIER=… (models.select=qwen/qwen3.8-27b); repeatable",
    )
    ev.add_argument(
        "--strict",
        action="store_true",
        # argparse runs help text through %-formatting, so a literal percent sign has to be doubled.
        help="exit non-zero unless every ad scored and agreement is at least 80%% (SPEC §12.2)",
    )
    args = parser.parse_args(argv)

    if args.cmd == "serve":
        return _serve(args.reload, args.workers)  # uvicorn builds the app, and `create_app` configures both

    if args.cmd == "eval":
        # Before anything reads the settings: Logfire's environment is fixed when it is configured
        # just below, and every model call tells OpenRouter which environment it came from.
        os.environ.setdefault("WERA_RUN_LABEL", "eval")

    # Every other command runs in this process, so it configures its own logging and tracing.
    # Without this `wera eval` and `wera discover` — the two commands that spend money on model
    # and Firecrawl calls — were the only ones producing no spans at all.
    from .logging import configure as configure_logging
    from .observability import configure as configure_observability

    configure_logging()
    configure_observability()
    try:
        return _dispatch(args)
    finally:
        # A CLI process can exit faster than the exporter's own batching, and the eight return
        # paths below include two non-zero ones (`--strict`, `--check`). Logfire registers an
        # atexit flush, but relying on it makes "did this run's telemetry arrive?" a race, and
        # the run that matters most is the one that just failed. Flushing here makes it a fact.
        _flush_telemetry()


def _flush_telemetry() -> None:
    """Push whatever is buffered before the process goes away. Never fails the command."""
    import logfire

    try:
        if not logfire.force_flush(timeout_millis=5_000):
            print("Telemetry didn't finish uploading before exit.", file=sys.stderr)
    except Exception:  # noqa: BLE001 — a command's exit code is about the command, not its traces
        pass


def _dispatch(args: argparse.Namespace) -> int:
    """Run the chosen command. Split from `main` so every exit path gets the flush above."""
    if args.cmd == "reset":
        return _reset(args.yes)
    if args.cmd == "prepare":
        return _prepare()
    if args.cmd == "scheduler":
        return _scheduler()
    if args.cmd == "migrate":
        from .migrate import upgrade

        upgrade()
        print("Database is up to date.")
        return 0
    if args.cmd == "db":
        return _import_sqlite(args.path, args.graph, args.dry_run) if args.db_cmd == "import-sqlite" else _backup()
    if args.cmd == "telemetry":
        return _telemetry_archive(args.since) if args.telemetry_cmd == "archive" else _telemetry_status()
    if args.cmd == "analytics":
        return _analytics_refresh()
    if args.cmd == "schemas":
        from .schema_export import stale, write

        if args.check:
            out = stale()
            if out:
                print(f"Stale schema files: {', '.join(out)}. Run `uv run wera schemas`.", file=sys.stderr)
                return 1
            print("Schemas are up to date.")
            return 0
        for p in write():
            print(f"wrote {p}")
        return 0
    if args.cmd == "supabase":
        from .supabase_export import stale, write

        if args.check:
            if stale():
                print("supabase/schema.sql is stale. Run `uv run wera supabase`.", file=sys.stderr)
                return 1
            print("Supabase schema is up to date.")
            return 0
        print(f"wrote {write()}")
        return 0
    if args.cmd == "discover":
        return _discover(args.title, args.dry_run)
    if args.cmd == "companies":
        return _companies_import(args)
    if args.cmd == "targets":
        return _targets(
            args.targets_cmd,
            tiers=args.tier if args.targets_cmd == "discover" else None,
            plan=not getattr(args, "no_plan", False),
        )
    if args.cmd == "cv":
        if args.cv_cmd == "repair-skills":
            return _cv_repair_skills(account=args.account, dry_run=args.dry_run)
        return _cv_summary(write=args.write)
    if args.cmd == "upskills":
        if args.upskills_cmd == "mark-import":
            return _upskills_mark_import(args.version, account=args.account, dry_run=args.dry_run)
        return _upskills_analyse(dry_run=args.dry_run)
    if args.cmd == "packs":
        return _packs_from_summary(find=args.find)
    if args.cmd == "providers":
        return _providers(args.providers_cmd, provider=getattr(args, "provider", None))
    if args.cmd == "jobs":
        if args.jobs_cmd == "clear":
            return _clear_jobs(args.yes)
        if args.jobs_cmd == "dedupe":
            return _dedupe(args.apply)
        if args.jobs_cmd == "tidy":
            return _tidy(args.apply)
        if args.jobs_cmd == "rescore":
            return _rescore()
        if args.jobs_cmd == "reformat":
            return _reformat()
        if args.jobs_cmd == "countries":
            return _countries(args.apply)
        if args.jobs_cmd == "cities":
            return _cities(args.apply)
        if args.jobs_cmd == "employers":
            return _employers(args.apply)
        if args.jobs_cmd == "ats":
            return _remeasure_ats(args.apply)
        if args.jobs_cmd == "fit-bar":
            return _fit_bar(args.apply)
        return _refilter(args.apply) if args.jobs_cmd == "refilter" else _audit_listings(args.apply)
    if args.cmd == "eval":
        try:
            _override(args.overrides or [])
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        if args.packs:
            return _eval_packs(args.model, args.cv, args.out, args.ads, args.strict)
        return _eval(args.model, args.cv, args.out, args.only, args.strict)
    return 2


def _packs_from_summary(*, find: bool) -> int:
    """23 Nov (MATCH-04): the packs drafted from a job API's 265–500-character summary, and with
    `--find` whether each one's full ad can be found now. Read only: a found ad is redrafted from
    only when the person chooses "Find the full ad" on the pack in Review, never from here."""
    from .clock import now_ms
    from .db.session import transaction
    from .services.store import Store
    from .settings import get_settings

    with transaction() as session:
        store = Store(session, now_ms())
        packs = store.summary_packs()
        if not packs:
            print("No pack was drafted from a summary.")
            return 0
        print(f"{len(packs)} pack(s) drafted from a job API's summary, not the ad:")
        found = 0
        for app, job in packs:
            where = job.via or (job.found_on.site if job.found_on else "no job API")
            print(
                f"  {app.id}  {app.status:<17} {job.title} — {job.company} ({where}, {len(job.description_md or '')} characters)"
            )
            if find:
                read = store.look_for_full_ad(job)
                found += read is not None
                print(f"      full ad: {read.apply_url}" if read is not None else "      full ad: not found")
    if find:
        if get_settings().wera_demo_mode:
            print("Demo mode makes no requests, so nothing was looked for.")
        print(f"Found {found} of {len(packs)}. Nothing was redrafted: open a pack in Review and choose “Find the full ad”.")
    return 0


def _upskills_mark_import(version: int, *, account: str | None, dry_run: bool) -> int:
    """3 Dec: set `cv_imported_at` for a CV imported before imports were stamped, so Upskills stops
    counting the jobs and near misses read for the CV before it. One account; nothing is deleted."""
    from sqlalchemy import select

    from .db.models import UserRow
    from .db.session import transaction
    from .errors import ApiError
    from .services.store import CV_IMPORTED_KEY, Store

    if account is None:
        with transaction() as session:
            ids = session.scalars(select(UserRow.id).order_by(UserRow.created_at)).all()
        if len(ids) != 1:
            print(f"Name the account with --account: there are {len(ids)} ({', '.join(ids) or 'none'}).", file=sys.stderr)
            return 2
        account = ids[0]
    with transaction(account) as session:
        try:
            stamp = Store(session).mark_cv_import(version, dry_run=dry_run)
        except ApiError as exc:
            print(exc.message, file=sys.stderr)
            return 1
    done = "would set" if dry_run else "set"
    print(f"{account}: {done} {CV_IMPORTED_KEY} = {stamp} (CV version {version}'s save).")
    return 0


def _cv_repair_skills(*, account: str | None, dry_run: bool) -> int:
    """3 Dec: the current master CV's skills re-read with the 1 Dec splitting rule (`cv_build.repair_skills`):
    fragments split inside a bracket joined back, spoken languages moved to `languages`. Saved as a
    new version through the ordinary save — an edit, not an import, so `cv_imported_at` stays and
    nothing is deleted. Jobs aren't re-scored from here; the Jobs screen offers it."""
    from sqlalchemy import select

    from .db.models import UserRow
    from .db.session import transaction
    from .domain.cv_build import repair_skills
    from .errors import ApiError
    from .services.store import Store

    if account is None:
        with transaction() as session:
            ids = session.scalars(select(UserRow.id).order_by(UserRow.created_at)).all()
        if len(ids) != 1:
            print(f"Name the account with --account: there are {len(ids)} ({', '.join(ids) or 'none'}).", file=sys.stderr)
            return 2
        account = ids[0]
    with transaction(account) as session:
        store = Store(session)
        try:
            cv = store.cv()
        except ApiError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        fixed = repair_skills(cv)
        print(f"{account}: CV version {cv.version}")
        print(f"  skills before: {json.dumps([s.name for s in cv.skills], ensure_ascii=False)}")
        print(f"  skills after:  {json.dumps([s.name for s in fixed.skills], ensure_ascii=False)}")
        print(
            f"  languages after: {json.dumps([f'{x.name} ({x.level})' if x.level else x.name for x in fixed.languages], ensure_ascii=False)}"
        )
        if (fixed.skills, fixed.languages) == (cv.skills, cv.languages):
            print("Nothing to repair.")
            return 0
        if dry_run:
            print("Dry run: nothing saved. Run again without --dry-run to save it as a new version.")
            return 0
        try:
            version = store.put_cv(fixed, rescore=False)
        except ApiError as exc:
            print(exc.message, file=sys.stderr)
            return 1
    print(f"Saved as CV version {version}. Re-score the jobs from the Jobs screen if it offers to.")
    return 0


def _upskills_analyse(*, dry_run: bool) -> int:
    """UPSK-08 for a backfill: the analyst's one call over the current report, as a search runs it."""
    from .clock import now_ms
    from .db.session import transaction
    from .services import upskills_analyst
    from .services.store import Store

    with transaction() as session:
        cv = Store(session).cv()
    got = upskills_analyst.analyse(cv, now=now_ms(), dry_run=dry_run)
    if got.summary_asked and not got.error:
        # 23 Nov: the report's written summary, due when the report moved since the last one.
        print("The summary is due and would be written." if dry_run else f"Summary: {got.summary or '(none held to the report)'}")
    if not got.pending:
        print(f"Every gap term is labelled for CV version {cv.version}. Nothing to send.")
        return 0
    if dry_run:
        print(f"{got.pending} gap term(s) unlabelled for CV version {cv.version}; one call would send {got.sent}:")
        for term in got.terms:
            print(f"  {term}")
        return 0
    if got.error:
        print(f"No notes this time ({got.error}). Nothing was kept.", file=sys.stderr)
        return 1
    print(f"Labelled {got.labelled} of {got.sent} sent ({got.merged} merged); {got.pending - got.labelled} still unlabelled.")
    return 0


def _cv_summary(*, write: bool) -> int:
    """TAIL-07's general summary for the CV saved now, which came without one.

    `--write` puts it on the **current** version rather than saving a new one: with
    starting fresh on a new CV, a new version would clear every job and pack, and adding a summary
    WERA wrote from the same lines is not a new CV. Fit scores stay valid — they judged the same
    roles and lines.
    """
    from .db.session import transaction
    from .nodes.tailor import compose_master_summary
    from .services.store import Store

    with transaction() as session:
        store = Store(session)
        cv = store.cv()
        if cv.summary and cv.summary.text.strip():
            print(f"CV version {cv.version} already has a summary{' (written by WERA)' if cv.summary.generated else ''}:")
            print(f"  {cv.summary.text}")
            return 0
        summary = compose_master_summary(session, cv)
        if summary is None:
            print("Couldn't write a summary the CV's own lines back. Nothing changed.", file=sys.stderr)
            return 1
        print(f"Summary for CV version {cv.version}:\n  {summary.text}")
        if not write:
            print("Run again with --write to put it on the CV. You can edit or remove it on the CV screen.")
            return 0
        row = owned(session, MasterCvRow, cv.version)
        row.data = cv.model_copy(update={"summary": summary}).model_dump(mode="json")
        print(f"Written to CV version {cv.version}, marked as WERA's.")
    return 0


def _override(items: list[str]) -> None:
    """`wera eval --set`: one config value changed in this process, for comparing variants on the
    same golden set. The file on disk is never touched, so the variant the report measured is
    what a person then chooses to write into config/wera.yaml."""
    from pydantic import ValidationError

    from .config import wera

    cfg = wera()
    for item in items:
        target, _, value = item.partition("=")
        if not value:
            raise ValueError(f"--set {item!r}: expected KEY=VALUE")
        if target.startswith("models."):
            tier = target.removeprefix("models.")
            if tier not in type(cfg.models).model_fields:
                raise ValueError(f"--set {item!r}: no tier {tier!r}")
            setattr(cfg.models, tier, value)
            continue
        task, _, field = target.rpartition(".")
        if task not in cfg.tasks or field not in ("reasoning", "max_tokens", "tier"):
            raise ValueError(f"--set {item!r}: expected TASK.reasoning|max_tokens|tier, with TASK one of the configured tasks")
        current = cfg.tasks[task]
        try:
            cfg.tasks[task] = current.model_validate(
                current.model_dump() | {field: int(value) if field == "max_tokens" else value}
            )
        except ValidationError as exc:
            raise ValueError(f"--set {item!r}: {exc.errors()[0]['msg']}") from None
    for item in items:
        print(f"Variant: {item}")


def _providers(cmd: str, *, provider: str | None) -> int:
    from .errors import ApiError
    from .sources import provider_guard as guard
    from .sources import targets

    try:
        client = targets.connect()
    except ApiError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    if cmd == "reset":
        if provider not in guard.PROVIDERS:
            print(f"Unknown provider {provider!r}; one of {', '.join(guard.PROVIDERS)}.", file=sys.stderr)
            return 1
        guard.Guard(client, provider).reset()
        print(f"{provider}'s breaker is closed.")
        return 0
    from .sources import feeds

    for row in guard.status(client):
        breaker = f"open {row['open_for']}s ({row['why']})" if row["open_for"] else "closed"
        used = f"{row['used_today']}" + (f" of {row['daily']}" if row["daily"] else "")
        print(f"  {row['provider']:10} breaker {breaker:30} used today {used:12} {row['answers']} shared answer(s)")
        if row["provider"] in feeds.FEEDS:
            cfg = feeds.config(row["provider"])
            gate = (
                "off"
                if not cfg.enabled
                else f"terms reviewed {cfg.terms_reviewed_on}"
                if cfg.terms_reviewed_on
                else "terms not reviewed"
            )
            keys = feeds.missing_key(row["provider"])
            print(f"  {'':10} {gate}; {'keys set' if not keys else keys + ' not set'}")
    return 0


def _targets(cmd: str, *, tiers: list[int] | None, plan: bool) -> int:
    """SRCH-20's first two stages on demand: what the Strategist would search for, sending it, and
    what is waiting for the Harvester. `queries` spends nothing; `discover` spends Serper queries
    (capped by `max_serper_queries`) and no Firecrawl credits."""
    from .clock import now_ms
    from .config import sites, wera
    from .db.session import transaction
    from .errors import ApiError
    from .nodes import strategist
    from .services.store import Store
    from .sources import provider_guard, serper, targets

    try:
        with transaction() as session:
            store = Store(session, now_ms())
            # Robots verdicts are asked for even when listing: free, and what a search would send.
            planned, matrix = store.search_queries(refresh=plan and cmd == "discover", probe=cmd != "list")
            profile = store.get_profile()
            known = store.known_apply_urls()
            key = store.plan_key()
            pool, reader = store.pool_key(), store.reader_key()
    except ApiError as exc:
        print(exc.message, file=sys.stderr)
        return 1

    if cmd == "queries":
        for q in planned:
            print(f"  tier {q.tier}  {q.source:5}  gl={q.gl or '-'} hl={q.hl}  {q.q}")
        print(
            f"\n{len(planned)} planned quer{'y' if len(planned) == 1 else 'ies'} for plan {key}"
            f"{'' if matrix else ' (no Strategist plan: built from the CV and profile alone)'}."
        )
        return 0

    try:
        queue = targets.TargetQueue(targets.connect(), key, pool=pool, reader=reader)
    except ApiError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    if cmd == "list":
        for t in queue.peek(100):
            print(f"  #{t.rank:<3} {t.source:5} {t.title[:50]:50} {t.url}")
        print(f"\n{queue.size()} posting(s) queued for plan {key}.")
        return 0

    queue.retire_others()
    try:
        client = serper.Serper(max_queries=wera().max_serper_queries, guard=provider_guard.Guard(queue.r, "serper"))
    except ApiError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    chosen = sorted(set(tiers or [1]))
    if 0 in chosen:
        resource = serper.Serper(
            max_queries=wera().lookups_per_search,
            window=strategist.RESOURCE_WINDOW,
            guard=provider_guard.Guard(queue.r, "serper"),
            lookups=True,
        )
        asked = strategist.discover_feeds(
            planned, profile, queue=queue, known_urls=known, sites=sites(), now=now_ms(), redis=queue.r, resource=resource
        )
        for feed_id, stats in asked.by_feed.items():
            if stats.get("skipped"):
                print(f"  {feed_id:10} skipped: {stats['skipped']}")
            else:
                print(
                    f"  {feed_id:10} {stats['searches']} search(es) {dict(stats['how'])}, {stats['leads']} lead(s), "
                    f"{stats['queued']} queued"
                    + (f", {stats['no_original']} without an original found" if stats.get("no_original") else "")
                )
        print(
            f"Job APIs: {asked.queued} queued; {resource.sent} Serper quer(ies) to find originals, {resource.cached} from Redis."
        )
        chosen = [t for t in chosen if t != 0]
        if not chosen:
            print(f"{queue.size()} waiting for the Harvester.")
            return 0
    print(
        f"Plan {key}: sending tier(s) {chosen} — {sum(1 for q in planned if q.tier in chosen)} queries, "
        f"at most {client.max_queries}."
    )
    found = strategist.discover(planned, chosen, serper=client, queue=queue, known_urls=known, sites=sites(), profile=profile)
    kinds = ", ".join(f"{n} {k}" for k, n in found.kinds.most_common()) or "nothing"
    print(
        f"Serper:   {client.sent} sent, {client.answered} answered, {client.cached + client.coalesced} from Redis, "
        f"window {client.window}{f' — stopped: {client.stopped}' if client.stopped else ''}"
    )
    print(f"Results:  {found.results} ({kinds})")
    refused = f", refused by {', '.join(sorted(found.refused))}" if found.refused else ""
    print(f"Listings: {found.listings_read} read for links, {found.listing_links} posting links found{refused}")
    print(f"Skipped:  {found.known} already saved, {found.excluded} excluded by your profile, {found.blocked} on declined boards")
    print(f"Queued:   {found.queued} new — {queue.size()} waiting for the Harvester")
    for message in found.errors:
        print(f"  ! {message}", file=sys.stderr)
    return 0


def _clear_jobs(yes: bool) -> int:
    """SRCH-27 from the command line: the same operation as Settings' "Clear jobs"."""
    from .db.session import transaction
    from .errors import ApiError
    from .services.store import Store

    try:
        with transaction() as session:
            preview = Store(session).clear_preview()
    except ApiError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    what = f"{preview.jobs} job(s), {preview.applications} application(s) and {preview.documents} document(s)"
    if not yes:
        answer = input(f"This deletes {what}. Your CV, profile and settings stay. Type 'clear' to continue: ")
        if answer.strip() != "clear":
            print("Cancelled.")
            return 1
    with transaction() as session:
        cleared = Store(session).clear_jobs()
    print(f"Cleared {cleared.jobs} job(s), {cleared.applications} application(s) and {cleared.documents} document(s).")
    return 0


def _rescore() -> int:
    """Re-score what is stale (MATCH-04, COST-04): the same run a CV upload starts, run here and
    waited for. Within the day's scoring cap and the week's budget, like any other run."""
    from .db.session import transaction
    from .graphs.intake import rescore
    from .services.store import Store

    with transaction() as session:
        store = Store(session)
        waiting = len(store.jobs_needing_score(cv_version=store.cv().version, model=store.scoring_model()))
        run_id = store.start_rescore_if_idle()
    if run_id is None:
        print(f"Nothing re-scored: {waiting} job(s) need it, but a run is active, the budget is spent, or none do.")
        return 0
    summary = rescore(run_id)
    print(f"Re-scored {summary['scored']} of {waiting} job(s).")
    for code, message in summary["errors"]:
        print(f"  {code}: {message}")
    return 0


def _refilter(apply: bool) -> int:
    """MATCH-01 over the hidden jobs. Lists by default; `--apply` brings them back, unscored."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        brought = Store(session).refilter_hidden(apply=apply)
    for job in brought:
        print(f"  {job.title[:52]:52} {job.company[:28]:28} {job.location.raw[:40]}")
    verb = "brought back" if apply else "would come back"
    print(f'\n{len(brought)} hidden job(s) {verb}. They join the backlog that "Find more" scores first.')
    if not apply and brought:
        print("Run again with --apply to bring them back.")
    return 0


def _dedupe(apply: bool) -> int:
    """NORM-06 across sites over the jobs already saved. Lists by default; `--apply` merges them."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        found = Store(session).dedupe_saved(apply=apply)
    for item in found:
        print(f"  {item['action']:34} {item['title'][:40]:40} {item['company'][:20]:20}")
        print(f"      keep  {item['keep_url']}\n      copy  {item['copies']}")
    print(f"\n{len(found)} saved job(s) seen on more than one site.")
    if not apply and found:
        print("Run again with --apply to merge them. The copy is hidden, not deleted; the job kept has every source.")
    return 0


def _tidy(apply: bool) -> int:
    """Future dates and page-text menus on saved jobs. Lists by default; `--apply` changes them."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        found = Store(session).tidy_saved(apply=apply)
    for item in found:
        print(f"  {item['title'][:44]:44} {item['company'][:22]:22} {item['change']}")
    print(f"\n{len(found)} saved job(s) {'tidied' if apply else 'to tidy'}.")
    if not apply and found:
        print("Run again with --apply to change them. Statuses and scores are kept.")
    return 0


def _reformat() -> int:
    """Stores the description view of every saved job (18 Nov). Free, and safe to run again."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        changed, total = Store(session).reformat_saved()
    print(f"Laid out {changed} of {total} saved job(s); the rest were already current.")
    return 0


def _fit_bar(apply: bool) -> int:
    """The fit bar over today's shortlist (19 Nov). Lists by default; `--apply` hides them."""
    from .config import wera
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        under = Store(session).apply_fit_bar(apply=apply)
    for job, total in sorted(under, key=lambda x: x[1]):
        print(f"  {total:4.1f}  {job.title[:44]:44} {job.company[:24]}")
    print(f"\n{len(under)} job(s) under {wera().surface.min_fit:g} {'hidden' if apply else 'to hide'}.")
    if not apply and under:
        print("Run again with --apply to hide them. Each keeps its score, and Unhide brings it back.")
    return 0


def _countries(apply: bool) -> int:
    """Each saved job's country as an ISO code (19 Nov). Counts by default; `--apply` stores them."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        by_code, changed = Store(session).recode_countries(apply=apply)
    for code, n in by_code.most_common():
        print(f"  {code or "(can't tell)":14} {n}")
    print(f"\n{changed} of {sum(by_code.values())} saved job(s) {'changed' if apply else 'to change'}.")
    if not apply and changed:
        print("Run again with --apply to store them. Nothing else about the jobs changes.")
    return 0


def _cities(apply: bool) -> int:
    """Each saved job's city in one spelling (19 Nov), and no city where the words name no place —
    "Hybrid", "Remote", "Not stated", "London or Manchester" (20 Nov), which the Where filter listed
    as cities. Lists by default; `--apply` stores them."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        moves, total = Store(session).respell_cities(apply=apply)
    for (old, new), n in moves.most_common():
        print(f"  {old!r:28} -> {new!r:28} {n}")
    changed = sum(moves.values())
    print(f"\n{changed} of {total} saved job(s) {'changed' if apply else 'to change'}.")
    if not apply and changed:
        print("Run again with --apply to store them. Nothing else about the jobs changes.")
    return 0


def _employers(apply: bool) -> int:
    """Saved jobs under their employer's name (20 Nov): an agency's repost naming its employer is
    shown as the employer's, posted by the agency; companies in capitals read in ordinary case.
    Lists by default; `--apply` stores them."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        moves = Store(session).name_employers(apply=apply)
    for (old, new), n in moves.most_common():
        print(f"  {old!r:32} -> {new!r:32} {n}")
    changed = sum(moves.values())
    print(f"\n{changed} saved job(s) {'changed' if apply else 'to change'}.")
    if not apply and changed:
        print("Run again with --apply to store them. Nothing else about the jobs changes.")
    return 0


def _remeasure_ats(apply: bool) -> int:
    """Each drafted pack's ATS report measured again (20 Nov), so a report taken before the matcher
    learned a spelling counts what the Job vs CV tab shows. Lists by default; `--apply` stores."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        moved = Store(session).remeasure_ats(apply=apply)
    for app_id, company, old, new in moved:
        print(f"  {app_id:24} {company[:28]:28} {old:>5.0f} -> {new:>5.0f}")
    print(f"\n{len(moved)} report(s) {'measured again' if apply else 'would change'}.")
    if not apply and moved:
        print("Run again with --apply to store them. The CV, letter and answers don't change.")
    return 0


def _audit_listings(apply: bool) -> int:
    """SRCH-21 over the jobs already saved. Lists by default; `--apply` hides them."""
    from .db.session import transaction
    from .services.store import Store

    with transaction() as session:
        found = Store(session).audit_listings(apply=apply)
    for item in found:
        print(f"  {item['kind']:8} {item['action']:28} {item['title'][:48]:48} {item['url']}")
    hidden = sum(1 for item in found if item["action"] in ("hidden", "would hide"))
    flagged = sum(1 for item in found if item["action"].startswith("flagged"))
    print(f"\n{len(found)} saved job(s) aren't postings: {hidden} {'hidden' if apply else 'to hide'}, {flagged} flagged.")
    if not apply and hidden:
        print("Run again with --apply to hide them. Nothing is deleted; each can be unhidden from the Jobs screen.")
    return 0


DIDNT_ANSWER = "didn't answer"


def _companies_import(args: argparse.Namespace) -> int:
    """A4: restore the boards WERA knew before the shared table. A dry run fetches and writes nothing."""
    from .clock import now_ms
    from .services import companies as watchlist
    from .services import company_import
    from .settings import get_settings
    from .sources import ats_feeds

    if get_settings().wera_demo_mode:
        print("Demo mode makes no outbound requests (DEMO-02). Set WERA_DEMO_MODE=false to import.", file=sys.stderr)
        return 1
    try:
        report = company_import.run(
            dry_run=args.dry_run,
            git_ref=None if args.no_git else args.git_ref,
            scratch_url=args.scratch_url,
            sqlite_path=args.sqlite,
            today=watchlist.today_of(now_ms()),
            redis=ats_feeds.shared_redis(),
        )
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"Couldn't import: {exc}", file=sys.stderr)
        return 1

    print("Sources:")
    for count in report.sources:
        print(f"  {count.label:52} {count.entries:5} read, {count.boards:5} usable board(s)")
    print(f"Distinct boards: {report.distinct} ({report.demo_left_out} demo board(s) left out)")
    states = Counter(o.state for o in report.outcomes)
    fetched = sum(states[k] for k in ("answered", "no jobs", "didn't answer", "paused"))
    print(f"  in service already, not fetched: {states['in service']}")
    print(
        f"  fetched live: {fetched} · answered with open jobs: {states['answered']} · answered with none: {states['no jobs']} · "
        f"didn't answer: {states[DIDNT_ANSWER]} · paused by a vendor breaker: {states['paused']}"
    )
    first_hits = Counter(o.candidate.sources[0] for o in report.outcomes if o.state == "answered" and o.candidate.sources)
    if first_hits:
        print("  answered, by the first source that named the board:")
        for label, n in first_hits.most_common():
            print(f"    {label:52} {n:5}")
    if report.dry_run:
        print(f"\nDry run: nothing was written. A real run would enable {states['answered']} board(s).")
    else:
        print(f"\nEnabled {report.written} board(s). Boards already in service were not touched.")
    return 0


def _discover(titles: list[str] | None, dry_run: bool) -> int:
    """ATS-05 on demand. The scheduled pass runs weekly; this is for setting up, and for
    seeing what a change to your titles would actually find before committing to it."""
    from .clock import iso, now_ms
    from .config import companies_file, wera
    from .db.session import transaction
    from .errors import ApiError
    from .graphs.intake import watch_titles
    from .services import companies as watchlist
    from .settings import get_settings
    from .sources import ats_discovery, firecrawl_search

    env = get_settings()
    if env.wera_demo_mode:
        print("Demo mode makes no outbound requests (DEMO-02). Set WERA_DEMO_MODE=false to search.", file=sys.stderr)
        return 1
    if env.firecrawl_api_key is None:
        print("Board discovery needs FIRECRAWL_API_KEY in .env.local.", file=sys.stderr)
        return 1

    now = now_ms()
    today = watchlist.today_of(now)
    file = companies_file()
    try:
        with transaction() as session:
            from .services.store import Store

            profile = Store(session, now).get_profile()
            known = watchlist.enabled_boards(session)
    except ApiError as exc:
        print(f"Couldn't read your search profile: {exc.message}", file=sys.stderr)
        return 1

    wanted = [t for t in (titles or watch_titles(profile)) if t.strip()]
    if not wanted:
        print("No titles to search for. Add target titles to your search profile.", file=sys.stderr)
        return 1

    # 3 Dec: all nine vendors whose feeds WERA reads, in two searches a title (`ats_discovery.search_plan`).
    print(f"Searching the nine ATS vendors' boards for: {', '.join(wanted)}")
    found, outcome = ats_discovery.discover(
        wanted,
        profile.locations,
        known,
        max_queries=wera().discovery_max_queries,
        credits_per_search=firecrawl_search.SEARCH_CREDITS,
        today=today,
    )

    for company in found:
        print(f"  + {company.vendor:10} {company.token:28} {company.name}  (matched {company.matched!r})")
    if not found:
        print("  nothing new")

    print(
        f"\n{outcome.queries} search(es) · {outcome.credits_used} Firecrawl credits · "
        f"{outcome.checked} board(s) checked, {outcome.rejected} rejected"
    )
    print(f"Watchlist: {len(known)} → {len(known) + len(found)} board(s) in service")
    for message in outcome.errors:
        print(f"  ! {message}", file=sys.stderr)

    if dry_run:
        print("\nDry run: the watchlist was not written.")
        return 0
    with transaction() as session:
        from .services.store import Store

        watchlist.upsert_found(session, found, titles=wanted, countries=profile.countries, today=today)
        watchlist.add_watches(session, found, cap=file.max_companies, source=watchlist.SOURCE_DISCOVERY, today=today)
        Store(session, now).set_ats_discovered_at(iso(now))
    print(f"wrote {len(found)} board(s) to the shared watchlist")
    # 3 Dec: and the boards saved jobs' apply links name, as the weekly pass does (`intake.run_discovery`).
    from .services import company_import
    from .sources import ats_feeds

    adopted = company_import.adopt_saved(today=today, redis=ats_feeds.shared_redis())
    print(f"wrote {adopted.written} board(s) named by saved jobs ({adopted.held_back} held back for the next pass)")
    try:
        with transaction() as session:
            watchlist.classify_pending(session)
    except Exception:  # noqa: BLE001 — the boards are kept even when the tags aren't
        print("  ! Couldn't tag companies by industry", file=sys.stderr)
    return 0


def _eval_packs(model: str | None, cv: Path | None, out: Path | None, ads: int, strict: bool) -> int:
    """SCH-05 for the writing tier. Drafts real packs and reports what came back whole.

    There is no agreement figure here and there shouldn't be: nobody hand-scores prose. What is
    checkable is whether the call returned the right shape, whether it selected anything, and
    whether its citations hold — which covers every writing-tier failure that has reached a
    person so far.
    """
    from . import evaluate
    from .config import wera
    from .errors import ApiError

    try:
        report = evaluate.run_packs(model=model, cv_path=cv, ads=ads)
    except ApiError as exc:
        print(f"Couldn't run the pack eval: {exc.message}", file=sys.stderr)
        return 1
    except (ValueError, FileNotFoundError) as exc:
        print(f"Couldn't run the pack eval: {exc}", file=sys.stderr)
        return 1

    path = out or evaluate.packs_out(report.model)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(evaluate.packs_as_markdown(report), encoding="utf-8")
    data = path.with_suffix(".json")
    data.write_text(json.dumps(report.as_dict(), indent=2), encoding="utf-8")

    print(f"Writing model:   {report.model}")
    print(f"CV:              version {report.cv_version} — {report.cv_source}")
    print(f"Packs:           {len(report.rows)} attempted, {len(report.completed)} complete")
    print(f"Success rate:    {report.success_rate:.0f}%  (every pack must come back whole)")
    print(f"Guard pass:      {report.guard_pass_rate:.0f}%")
    print(f"Bullets/pack:    {report.mean_bullets:.1f}   ATS coverage: {report.mean_coverage:.0%}")
    print(f"Backed coverage: {report.mean_backed_coverage:.0%}  (must reach the {wera().ats_threshold:.0%} ATS threshold)")
    print(f"ATS score:       {report.mean_ats_score:.1f} of 100  (best this CV could reach: {report.mean_best_score:.1f})")
    print(f"Cost:            ${report.cost_usd:.4f} over {report.calls} call(s)")
    print(f"Report:          {path}")
    print(f"                 {data}")
    for code, count in sorted(report.failures.items(), key=lambda kv: -kv[1]):
        print(f"  {code} × {count}", file=sys.stderr)
    if strict and not report.passed:
        return 1
    return 0


def _eval(model: str | None, cv: Path | None, out: Path | None, only: list[str] | None, strict: bool) -> int:
    """Score the golden set, write the report, and print the three numbers that matter."""
    from . import evaluate
    from .errors import ApiError

    try:
        report = evaluate.run(model=model, cv_path=cv, only=only)
    except ApiError as exc:
        # A bad --cv file comes back as the same error the CV page would show. On a command line
        # that should read as one line, not a traceback.
        print(f"Couldn't run the eval: {exc.message}", file=sys.stderr)
        return 1
    except (ValueError, FileNotFoundError) as exc:
        print(f"Couldn't run the eval: {exc}", file=sys.stderr)
        return 1

    path, data = evaluate.write_report(report, out or evaluate.default_out(report.model))
    PASS_RECALL = evaluate.PASS_RECALL
    agreement = "—" if report.agreement is None else f"{report.agreement:.1f}%"
    recall = "—" if report.keyword_recall is None else f"{report.keyword_recall * 100:.1f}%"
    print(f"Model:           {report.model}{' (demo responders, no network)' if report.demo_mode else ''}")
    print(f"CV:              version {report.cv_version} — {report.cv_source}")
    print(f"Ads:             {len(report.rows)} ({len(report.compared)} hand-scored, {len(report.unscored)} awaiting a score)")
    print(f"Agreement ±1.5:  {agreement} (SPEC §12.2 wants ≥80%)")
    print(f"Keyword recall:  {recall} (live runs must reach {PASS_RECALL:.0%})")
    print(f"Cost:            ${report.cost_usd:.4f} over {report.calls} call(s)")
    print(f"Report:          {path}")
    print(f"                 {data}")

    for row in report.failed:
        print(f"Couldn't score {row.id}: {row.error}", file=sys.stderr)
    if report.unscored and not report.compared:
        print(
            "Nothing is hand-scored yet, so there is no agreement figure. "
            "Fill in fixtures/golden/hand_scores.yaml and run this again.",
            file=sys.stderr,
        )
    if strict and not report.passes:
        print("Eval did not pass (SPEC §12.2).", file=sys.stderr)
        return 1
    return 0


def _serve(reload: bool, workers: int | None = None) -> int:
    import uvicorn

    from .settings import get_settings

    s = get_settings()
    if s.agent_token is None:
        print("AGENT_TOKEN isn't set. Start WERA with `pnpm dev`, which sets it for both processes.", file=sys.stderr)
        return 1
    # 4 Dec (M5): several workers, so a page load doesn't queue behind a search. uvicorn can't reload
    # and run workers at once, so `--reload` means one. Each worker runs `create_app` and its lifespan.
    count = max(1, workers if workers is not None else s.agent_workers)
    if reload and count > 1:
        print(f"--reload runs one worker, not {count}.", file=sys.stderr)
        count = 1
    if count > 1 and not (s.wera_prepared and s.wera_scheduler.strip().lower() == "external"):
        print(
            "Several workers without `wera prepare` (WERA_PREPARED=1) and `wera scheduler` (WERA_SCHEDULER=external)"
            " would each migrate, settle runs and run the schedule. Start WERA with `pnpm dev` or the container.",
            file=sys.stderr,
        )
        return 1
    uvicorn.run(
        "wera_agent.main:create_app",
        factory=True,
        host=s.agent_host,
        port=s.agent_port,
        reload=reload,
        workers=count,
        log_level="warning",
    )
    return 0


def _prepare() -> int:
    """`wera prepare` (4 Dec, M5): migrate, seed, settle orphaned runs and secure the tables, once,
    before the API workers and the scheduler start with WERA_PREPARED=1."""
    from .main import prepare

    settled = prepare()
    print(f"Database is ready{f'; {settled} interrupted run(s) marked failed' if settled else ''}.")
    return 0


def _scheduler() -> int:
    """`wera scheduler` (4 Dec, M5): the schedule alone, until stopped."""
    import asyncio

    from .api import scheduler

    asyncio.run(scheduler.run_process())
    return 0


def _import_sqlite(path: Path, graph: Path | None, dry_run: bool) -> int:
    """REL-04: an SQLite install's data, into the configured Postgres. Read-only on the source."""
    from sqlalchemy.engine import make_url

    from .db.import_sqlite import ImportRefused, run
    from .settings import get_settings

    target = get_settings().db_url
    shown = make_url(target).render_as_string(hide_password=True)
    try:
        report = run(path, target, graph=graph, dry_run=dry_run)
    except ImportRefused as refused:
        print(str(refused), file=sys.stderr)
        return 1
    print(f"{'Would copy' if dry_run else 'Copied'} into {shown}:")
    for table, count in report.rows.items():
        print(f"  {table:16} {count:7} rows")
    print(f"  {'gate threads':16} {report.threads:7} ({report.checkpoints} checkpoints, {report.writes} pending writes)")
    if dry_run:
        print("\nThe target is empty and the source is current. Run again without --dry-run to copy.")
        return 0
    print(f"\nCompared {report.compared_jobs} sampled jobs, {report.compared_applications} applications and every thread.")
    if report.problems:
        print(f"{len(report.problems)} problem(s):", file=sys.stderr)
        for problem in report.problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"Everything matches. {path} is untouched; keep it until you're happy, then delete it yourself.")
    return 0


def _backup() -> int:
    from .db.backup import BackupFailed, backup

    try:
        out = backup()
    except BackupFailed as failed:
        print(str(failed), file=sys.stderr)
        return 1
    print(f"Backed up to {out} ({out.stat().st_size:,} bytes).")
    return 0


def _age(text: str) -> timedelta:
    """`7d`, `12h` or `30m`, for `--since`."""
    units = {"d": "days", "h": "hours", "m": "minutes"}
    number, unit = text[:-1], text[-1:].lower()
    if unit not in units or not number.isdigit():
        raise ValueError(f"{text!r} isn't an age: use a number and d, h or m, like 7d.")
    return timedelta(**{units[unit]: int(number)})


def _utc(at: datetime | None) -> str:
    """Postgres hands timestamps back in the session's zone; these lines say UTC, so convert."""
    return f"{at.astimezone(UTC):%Y-%m-%d %H:%M}" if at else "never"


def _telemetry_archive(since: str | None) -> int:
    from .services import telemetry_archive

    try:
        report = telemetry_archive.archive(since=_age(since) if since else None)
    except (telemetry_archive.ArchiveRefused, ValueError) as refused:
        print(str(refused), file=sys.stderr)
        return 1
    queries = f"{report.queries} quer{'y' if report.queries == 1 else 'ies'}"
    print(f"Read Logfire from {_utc(report.since)} to {_utc(report.until)} UTC in {queries}.")
    print(f"{report.fetched:,} records read, {report.added:,} new.")
    if report.truncated:
        print(f"{len(report.truncated)} one-second window(s) held more than a page; see the warning in Logfire.", file=sys.stderr)
    return 0


def _openrouter_status() -> None:
    """OBS-06: what OpenRouter itself billed this month, from its records in the archive."""
    from datetime import UTC, datetime

    from .services.analytics import openrouter_usage

    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    usage = openrouter_usage(start)
    if usage is None:
        return
    if not usage.calls:
        print("OpenRouter: no calls in the archive this month yet (its Broadcast to Logfire: SPEC OBS-06).")
        return
    split = ", ".join(f"{env} {_usd(usd)}" for env, usd in sorted(usage.by_environment.items(), key=lambda kv: -kv[1]))
    print(f"OpenRouter this month: {usage.calls:,} calls, {_usd(usage.cost_usd)} ({split}); last {_utc(usage.last)} UTC.")


def _usd(amount: float) -> str:
    """Cents once it's worth cents. A single call costs a fraction of one, and "$0.00" read as free."""
    return f"${amount:,.2f}" if amount >= 1 else f"${amount:.4f}" if amount >= 0.0001 else f"${amount:.7f}"


def _telemetry_status() -> int:
    from .services import telemetry_archive

    if telemetry_archive.telemetry_engine().dialect.name != "postgresql":
        print("The archive is kept in Postgres; TELEMETRY_DATABASE_URL isn't one.", file=sys.stderr)
        return 1
    st = telemetry_archive.status()
    if not st.records:
        print("Nothing archived yet. Run `wera telemetry archive`.")
    else:
        print(f"{st.records:,} records ({st.size}), from {_utc(st.first)} to {_utc(st.last)} UTC.")
        for service, count in st.by_service.items():
            print(f"  {service:24} {count:9,}")
    if st.last_run_at:
        print(f"Last archive {_utc(st.last_run_at)} UTC added {st.last_added:,}; complete up to {_utc(st.archived_until)} UTC.")
    _openrouter_status()
    reason = telemetry_archive.refusal()
    if reason:
        print(f"The archive can't run here: {reason}", file=sys.stderr)
    return 0


def _analytics_refresh() -> int:
    from .db.session import transaction
    from .services.analytics import refresh_fit_totals

    with transaction() as session:
        if session.get_bind().dialect.name != "postgresql":
            print("The analytics schema is in Postgres; DATABASE_URL isn't one.", file=sys.stderr)
            return 1
        count = refresh_fit_totals(session)
    print(f"analytics.fit_totals: {count} scored job(s).")
    return 0


def _reset(yes: bool) -> int:
    from sqlalchemy.engine import make_url

    from .db.models import Base
    from .db.session import engine, reset_caches
    from .main import ensure_database
    from .settings import get_settings

    s = get_settings()
    url = make_url(s.db_url)
    label = "demo" if s.wera_demo_mode else "your real"
    if not yes and not s.wera_demo_mode:
        answer = input(
            f"This deletes everything in {label} database ({url.render_as_string(hide_password=True)}) apart from the "
            "telemetry archive. Type 'reset' to continue: "
        )
        if answer.strip() != "reset":
            print("Cancelled.")
            return 1
    if engine().dialect.name == "postgresql":
        from .migrate import empty_analytics

        # Derived from the tables about to go, and in the way of dropping them. `telemetry` stays:
        # it is the archive of what Logfire holds (OBS-01), not data this command manages.
        with engine().begin() as conn:
            empty_analytics(conn)
    Base.metadata.drop_all(engine())
    with engine().begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    _drop_checkpoints()
    reset_caches()
    ensure_database()
    print(f"Reset {label} database and seeded it.")
    return 0


def _drop_checkpoints() -> None:
    """Gate threads belong to the data that was just deleted, so they go with it."""
    from pathlib import Path

    from .graphs.checkpointer import checkpoint_target

    kind, target = checkpoint_target()
    if kind == "sqlite" and target != ":memory:":
        for suffix in ("", "-wal", "-shm"):
            Path(f"{target}{suffix}").unlink(missing_ok=True)
    elif kind == "postgres":
        from .db.session import engine

        # LangGraph's own tables, beside WERA's in the same database. `setup()` makes them again
        # on the next start, migrations table included, so dropping all four is a clean slate.
        with engine().begin() as conn:
            for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints", "checkpoint_migrations"):
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")


if __name__ == "__main__":
    sys.exit(main())
