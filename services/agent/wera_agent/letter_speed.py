"""`evaluate letters-master`: how much time the master cover letter takes off a letter (7 Dec, M28).

Since 6 Dec an account with a master letter gets every pack's letter adapted from it
(`letter_adapt.from_master`, one `letter.adapt` call and the claim check) instead of written
paragraph by paragraph from the CV (`letters.mode: paragraphs`, four calls). The telemetry had the
paragraph letters only — p50 3.6 s, mean 4.9 s, worst 24.6 s — because no account had saved a
master letter yet. This writes each job's letter both ways, from the same tailored CV, analysis
and evidence, and reports per mode:

* **seconds per letter**, median, 95th percentile and mean — for `master`, the fallback to
  paragraphs included when the adaptation fails twice, because that is what the person waits for;
* **model calls and cost**, the claim check and repairs included;
* **how often the adaptation fell back**, and the checks a kept letter still fails;
* **words**, and each letter's text, to read side by side.

The account is read from `--source` (the live database) without writing anything there; the
letters are written in the eval database (`DATABASE_URL`, an `*_eval` one), so the person's own
packs are never touched. Live model calls only, as every eval here that measures a model.
"""

import time
from dataclasses import dataclass, field
from typing import Any

# Every task a letter may call, in either mode: what a letter's calls and cost are summed over.
LETTER_TASKS = ("letter.adapt", "letter.write", "letter.paragraph", "guard.claims", "guard.repair")
MODES = ("paragraphs", "master")


@dataclass
class Snapshot:
    """What the letters are written from, read from one account."""

    cv: Any  # MasterCV
    master: Any  # MasterLetter
    profile: Any | None  # SearchProfile
    models: dict[str, str]
    cv_pages: int
    # (job, evidence, analysis): the jobs being acted on, newest first, one per company.
    jobs: list[tuple[Any, Any, Any | None]]


@dataclass
class LetterTimed:
    job_id: str
    title: str
    company: str
    mode: str
    seconds: float = 0.0
    calls: int = 0
    cost_usd: float = 0.0
    words: int = 0
    # Master mode only: whether the adaptation was kept (False means it fell back to paragraphs).
    adapted: bool | None = None
    guard_pass: bool = False
    violations: list[str] = field(default_factory=list)
    error: str | None = None
    text: str = ""


@dataclass
class MasterLetterReport:
    ran_at: str
    writing_model: str
    master_paragraphs: int
    rows: list[LetterTimed] = field(default_factory=list)
    setup_cost_usd: float = 0.0  # tailoring and analysis, shared by both modes

    def of(self, mode: str) -> list[LetterTimed]:
        return [r for r in self.rows if r.mode == mode and r.error is None]

    def seconds(self, mode: str) -> dict[str, float] | None:
        """Median, 95th percentile and mean seconds per letter."""
        timed = sorted(r.seconds for r in self.of(mode))
        if not timed:
            return None
        return {
            "p50": _percentile(timed, 0.5),
            "p95": _percentile(timed, 0.95),
            "mean": round(sum(timed) / len(timed), 1),
        }


def _percentile(ordered: list[float], q: float) -> float:
    """Linear interpolation between the closest ranks, as Postgres's `percentile_cont`."""
    at = (len(ordered) - 1) * q
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return round(ordered[low] + (ordered[high] - ordered[low]) * (at - low), 1)


def read_account(source_url: str, user_id: str, *, n: int = 10) -> Snapshot:
    """The account's CV, master letter, search profile and models, and up to `n` jobs it is acting
    on (shortlisted, in an application, or with a pack), each with its fit evidence and its
    analysis when a pack has one. Read in one read-only transaction."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from .db.session import make_engine
    from .schemas.cv import MasterCV
    from .schemas.jobs import FitEvidence, Job
    from .schemas.letter import MasterLetter
    from .schemas.pack import JobAnalysis
    from .schemas.profile import SearchProfile
    from .services.store import current_view

    who = {"u": user_id}
    source = make_engine(source_url)
    try:
        with Session(source) as live:
            live.execute(text("SET TRANSACTION READ ONLY"))
            cv = live.execute(text("SELECT data FROM master_cv WHERE user_id = :u ORDER BY version DESC LIMIT 1"), who).scalar()
            master = live.execute(text("SELECT data FROM master_letter WHERE user_id = :u"), who).scalar()
            if cv is None or master is None:
                raise SystemExit(f"Account {user_id} has no {'CV' if cv is None else 'master letter'} to write from.")
            settings = live.execute(text("SELECT data FROM settings WHERE user_id = :u"), who).scalar() or {}
            profile = live.execute(text("SELECT data FROM search_profile WHERE user_id = :u"), who).scalar()
            analyses = dict(
                live.execute(
                    text(
                        "SELECT a.job_id, d.content FROM documents d JOIN applications a "
                        "ON a.user_id = d.user_id AND a.id = d.application_id "
                        "WHERE d.user_id = :u AND d.kind = 'analysis' ORDER BY d.version"
                    ),
                    who,
                ).all()
            )
            rows = live.execute(
                text(
                    "SELECT j.data, f.evidence FROM jobs j JOIN fit_reports f ON f.user_id = j.user_id AND f.job_id = j.id "
                    "WHERE j.user_id = :u AND length(j.data->>'descriptionMd') > 800 AND ("
                    "j.status IN ('shortlisted', 'in_application') OR j.id IN "
                    "(SELECT job_id FROM applications WHERE user_id = :u AND status <> 'discarded')) "
                    "ORDER BY j.first_seen DESC"
                ),
                who,
            ).all()
            live.rollback()
    finally:
        source.dispose()

    jobs: list[tuple[Any, Any, Any | None]] = []
    companies: set[str] = set()
    for data, evidence in rows:
        job = current_view(Job.model_validate(data))
        if job.company.casefold() in companies:
            continue
        companies.add(job.company.casefold())
        found = analyses.get(job.id)
        jobs.append((job, FitEvidence.model_validate(evidence), JobAnalysis.model_validate(found) if found else None))
        if len(jobs) == n:
            break
    return Snapshot(
        cv=MasterCV.model_validate(cv),
        master=MasterLetter.model_validate(master),
        profile=SearchProfile.model_validate(profile) if profile else None,
        models=settings.get("models") or {},
        cv_pages=int(settings.get("cvPages") or 1),
        jobs=jobs,
    )


def run(snapshot: Snapshot, *, demo_ok: bool = False) -> MasterLetterReport:
    """Each job's letter in both modes, in the eval database. `demo_ok` is for the tests: a demo
    run proves the harness, and says nothing about the time a model takes."""
    from dataclasses import replace

    import logfire
    from sqlalchemy.engine import make_url

    from .clock import iso, now_ms
    from .db import state
    from .db.session import transaction
    from .errors import ApiError
    from .llm import gateway
    from .llm.demo import PackInput
    from .main import ensure_database
    from .nodes import fit
    from .nodes.analyse import analyse
    from .nodes.letter_adapt import adapt_letter
    from .nodes.tailor import tailor, write_letter
    from .settings import get_settings

    target = make_url(get_settings().db_url)
    # The test database (`*_test`) is as throwaway as an eval one; anything else may be someone's.
    if target.get_backend_name() != "sqlite" and not (target.database or "").endswith(("_eval", "_test")):
        raise SystemExit(f"Refusing to run: DATABASE_URL must name an *_eval database, not {target.database!r}.")
    if get_settings().wera_demo_mode and not demo_ok:
        raise SystemExit("Demo mode answers from the demo responders; run this with WERA_DEMO_MODE=false.")
    ensure_database()
    now = now_ms()

    # Every call this process makes, as the gateway records it — the eval database may be shared,
    # so its `llm_calls` table can't say which calls were these (as `evaluate.run_letters`).
    seen: list[dict[str, Any]] = []
    publish = gateway._publish

    def keep(row: dict[str, Any]) -> None:
        seen.append(row)
        publish(row)

    gateway._publish = keep  # type: ignore[assignment]
    try:
        with transaction() as session:
            data = state.settings_data(session)
            if snapshot.models:
                data["models"] = {**data["models"], **snapshot.models}
                state.save_settings_data(session, data)
            writing = data["models"]["writing"]

        report = MasterLetterReport(ran_at=iso(now), writing_model=writing, master_paragraphs=len(snapshot.master.paragraphs))
        for index, (job, evidence, analysis) in enumerate(snapshot.jobs):
            _tick(index, len(snapshot.jobs), f"{job.title} — {job.company}")
            before = len(seen)
            try:
                with transaction() as session:
                    ev = fit.with_posted_keywords(evidence, job)
                    if analysis is None:
                        try:
                            analysis = analyse(session, job, ev)
                        except ApiError:
                            analysis = None  # a letter is written without one, as `drafting._analyse` allows
                    inp = PackInput(
                        job=job, evidence=ev, questions=[], cv=snapshot.cv, cv_pages=snapshot.cv_pages,
                        profile=snapshot.profile, analysis=analysis,
                    )  # fmt: skip
                    doc = tailor(session, inp)
            except ApiError as exc:
                report.rows += [LetterTimed(job.id, job.title, job.company, mode, error=exc.code) for mode in MODES]
                continue
            report.setup_cost_usd += sum(r["cost_usd"] or 0 for r in seen[before:])
            inp = replace(inp, doc=doc)
            for mode in MODES:
                row = LetterTimed(job.id, job.title, job.company, mode)
                mark = len(seen)
                started = time.monotonic()
                try:
                    with transaction() as session:
                        if mode == "master":
                            # What `write_letter` does with a master letter saved: adapt it, and write
                            # paragraphs when the adaptation fails its checks twice.
                            made, _stats = adapt_letter(session, inp, snapshot.master, doc)
                            row.adapted = made is not None
                            if made is None:
                                made, _stats = write_letter(session, inp, doc, mode="paragraphs")
                        else:
                            made, _stats = write_letter(session, inp, doc, mode="paragraphs")
                    row.words = made.word_count
                    row.guard_pass = made.guard.pass_
                    row.violations = [f"{v.location} {v.rule}: {v.detail}" for v in made.guard.violations]
                    row.text = "\n\n".join([made.greeting, *(p.text for p in made.paragraphs), made.signoff])
                except ApiError as exc:
                    row.error = exc.code
                except Exception as exc:  # noqa: BLE001 — one bad letter must not end the eval
                    row.error = type(exc).__name__
                    logfire.warn("Master-letter eval {id} raised {kind}", id=job.id, kind=type(exc).__name__)
                row.seconds = round(time.monotonic() - started, 1)
                calls = [r for r in seen[mark:] if r["task"] in LETTER_TASKS]
                row.calls = len(calls)
                row.cost_usd = sum(r["cost_usd"] or 0 for r in calls)
                report.rows.append(row)
            _tick(index + 1, len(snapshot.jobs), f"{job.title} — {job.company}")
    finally:
        gateway._publish = publish  # type: ignore[assignment]
        gateway.flush_unrecorded()
    return report


def _tick(done: int, total: int, label: str) -> None:
    from .evaluate import _tick as tick

    tick(done, total, label)


def as_markdown(report: MasterLetterReport) -> str:
    def n(value: float | None, suffix: str = "") -> str:
        return "—" if value is None else f"{value:.1f}{suffix}"

    lines = [
        "# Master cover letter — time per letter",
        "",
        f"{report.ran_at} · writing tier `{report.writing_model}` · master letter of {report.master_paragraphs} paragraphs",
        "",
        "| Mode | Letters | p50 s | p95 s | mean s | calls / letter | cost / letter | fell back | guard passed | words |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode in MODES:
        rows = report.of(mode)
        s = report.seconds(mode) or {}
        k = len(rows) or 1
        fell = "—" if mode != "master" else f"{sum(1 for r in rows if r.adapted is False)} of {len(rows)}"
        lines.append(
            f"| `{mode}` | {len(rows)} | {n(s.get('p50'))} | {n(s.get('p95'))} | {n(s.get('mean'))} "
            f"| {sum(r.calls for r in rows) / k:.1f} | ${sum(r.cost_usd for r in rows) / k:.4f} | {fell} "
            f"| {sum(1 for r in rows if r.guard_pass)} of {len(rows)} | {sum(r.words for r in rows) / k:.0f} |"
        )
    para, master = report.seconds("paragraphs"), report.seconds("master")
    if para and master:
        lines += [
            "",
            f"**Saved per letter:** {para['p50'] - master['p50']:+.1f} s at the median, "
            f"{para['p95'] - master['p95']:+.1f} s at p95, {para['mean'] - master['mean']:+.1f} s on average "
            "(positive means the master letter is faster).",
        ]
    failed = [r for r in report.rows if r.error]
    if failed:
        lines += ["", "## Failed", ""] + [f"- `{r.mode}` {r.title} — {r.company}: {r.error}" for r in failed]
    lines += ["", f"Tailoring and analysis, shared by both modes: ${report.setup_cost_usd:.4f}.", "", "## Letters", ""]
    by_job: dict[str, list[LetterTimed]] = {}
    for row in report.rows:
        by_job.setdefault(row.job_id, []).append(row)
    for rows in by_job.values():
        lines += [f"### {rows[0].title} — {rows[0].company}", ""]
        for row in rows:
            if row.error:
                continue
            kept = "" if row.adapted is None else (" · adapted" if row.adapted else " · **fell back to paragraphs**")
            lines += [f"**`{row.mode}`** — {row.seconds:.1f} s, {row.calls} calls, {row.words} words{kept}", ""]
            lines += [f"> {p}" if p else ">" for p in row.text.split("\n")]
            lines += [""] + [f"- guard: {v}" for v in row.violations] + ([""] if row.violations else [])
    return "\n".join(lines)
