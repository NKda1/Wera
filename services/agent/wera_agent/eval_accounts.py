"""Per-account evals (20 Dec, Phase 4): each account's own decisions as labels for the scoring model.

The golden set (`evaluate.py`) checks the model against one person's hand scores on 20 fixed ads. With many
accounts "is the model good" has to mean good for each account and each role family, so the labels here
are what each person decided, on the ad they decided it on (`decisions.ad`, migration 0036):

* **positive** — an approval at either gate;
* **negative** — a reject coded `not_my_field` or `wrong_level`: the job was wrong for the person.

A reject for place (`wrong_location`), pay (`pay_too_low`) or having applied elsewhere says nothing about
fit, and a decision without its ad can't be scored again: both are left out. One label per job, the latest
decision. Reports carry ids, families, counts and scores only — never CV or job text.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db.models import DecisionRow
from .db.session import account_of
from .domain.role_family import OTHER, family_of

POSITIVE = frozenset({"approve"})
NEGATIVE_CODES = frozenset({"not_my_field", "wrong_level"})
# AUC means nothing over a handful of negatives (the 16 Dec plan, user's decision).
MIN_NEGATIVES = 5


@dataclass(frozen=True)
class Labelled:
    account: str
    job_id: str
    family: str
    title: str | None  # to build the job it was decided on; never reported
    positive: bool
    ad: str
    fit_total: float | None


def _label(row: DecisionRow) -> bool | None:
    if row.decision in POSITIVE:
        return True
    if row.decision == "reject" and row.reason_code in NEGATIVE_CODES:
        return False
    return None


def labels(session: Session) -> list[Labelled]:
    """The account's usable labels (the session's account), one per job: its latest decision."""
    latest: dict[str, DecisionRow] = {}
    for row in session.scalars(select(DecisionRow).order_by(DecisionRow.id)):
        latest[row.job_id] = row
    out: list[Labelled] = []
    for job_id, row in latest.items():
        positive = _label(row)
        if positive is None or not row.ad:
            continue
        title = (row.features or {}).get("title") if isinstance(row.features, dict) else None
        out.append(
            Labelled(
                account=account_of(session),
                job_id=job_id,
                family=family_of(title) if title else OTHER,
                title=title,
                positive=positive,
                ad=row.ad,
                fit_total=row.fit_total,
            )
        )
    return out


def auc(pos: Sequence[float], neg: Sequence[float]) -> float | None:
    """Mann–Whitney AUC: the chance a positive outscores a negative, a tie counting half. None below
    `MIN_NEGATIVES` negatives or with no positives."""
    if len(neg) < MIN_NEGATIVES or not pos:
        return None
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def agreement(rows: Iterable[tuple[bool, float | None]], *, bar: float) -> float | None:
    """The share of scored labels the fit bar agrees with: a positive at or over it, a negative under it."""
    scored = [(positive, total) for positive, total in rows if total is not None]
    if not scored:
        return None
    return sum(1 for positive, total in scored if (total >= bar) == positive) / len(scored)


# ---- Scoring, the report and the gate (Phase 4, Task 2) ----

import time  # noqa: E402
from collections import defaultdict  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402
from contextlib import contextmanager  # noqa: E402

from sqlalchemy import text  # noqa: E402

# Under this many usable labels an account's numbers are noise, so it says so (the 16 Dec plan).
MIN_USABLE = 15
# A role family may not lose more than this many points of agreement under a change.
MAX_FAMILY_DROP = 0.05


@dataclass(frozen=True)
class Scored:
    """One label scored again: the fit total the model gives now and the CV-match similarity."""

    account: str
    family: str
    positive: bool
    fit: float | None
    match: float | None


@dataclass
class FamilyReport:
    family: str
    n: int
    agreement: float | None
    auc_fit: float | None
    auc_match: float | None


@dataclass
class AccountReport:
    account: str
    usable: int
    status: str  # "ok" or "not enough data"
    agreement: float | None
    auc_fit: float | None
    auc_match: float | None
    families: list[FamilyReport]


@dataclass
class AccountsReport:
    model: str
    bar: float
    accounts: list[AccountReport]
    families: list[FamilyReport]  # pooled across accounts, what the gate compares
    agreement: float | None  # pooled
    cost_usd: float
    stopped_by_budget: bool = False
    seconds: float = 0.0


@dataclass
class GateResult:
    passed: bool
    reasons: list[str]


def _metrics(rows: list[Scored], bar: float) -> tuple[float | None, float | None, float | None]:
    pos_fit = [r.fit for r in rows if r.positive and r.fit is not None]
    neg_fit = [r.fit for r in rows if not r.positive and r.fit is not None]
    pos_match = [r.match for r in rows if r.positive and r.match is not None]
    neg_match = [r.match for r in rows if not r.positive and r.match is not None]
    return agreement(((r.positive, r.fit) for r in rows), bar=bar), auc(pos_fit, neg_fit), auc(pos_match, neg_match)


def _families(rows: list[Scored], bar: float) -> list[FamilyReport]:
    by: dict[str, list[Scored]] = defaultdict(list)
    for r in rows:
        by[r.family].append(r)
    return [FamilyReport(family, len(group), *_metrics(group, bar)) for family, group in sorted(by.items())]


def summarise(
    rows: list[Scored], *, model: str, bar: float, cost_usd: float, stopped: bool = False, seconds: float = 0.0
) -> AccountsReport:
    """The report over scored labels: per account (with "not enough data" under `MIN_USABLE`), per role
    family within each, and pooled per family for the gate."""
    by_account: dict[str, list[Scored]] = defaultdict(list)
    for r in rows:
        by_account[r.account].append(r)
    accounts = []
    for account, group in sorted(by_account.items()):
        agree, auc_fit, auc_match = _metrics(group, bar)
        accounts.append(
            AccountReport(
                account=account,
                usable=len(group),
                status="ok" if len(group) >= MIN_USABLE else "not enough data",
                agreement=agree,
                auc_fit=auc_fit,
                auc_match=auc_match,
                families=_families(group, bar),
            )
        )
    return AccountsReport(
        model=model,
        bar=bar,
        accounts=accounts,
        families=_families(rows, bar),
        agreement=_metrics(rows, bar)[0],
        cost_usd=round(cost_usd, 4),
        stopped_by_budget=stopped,
        seconds=round(seconds, 1),
    )


def gate(
    baseline: AccountsReport, candidate: AccountsReport, *, golden_base: float | None, golden_new: float | None
) -> GateResult:
    """Whether a change (model, prompt, rubric) may ship (the 16 Dec plan): overall agreement must not fall,
    no role family may lose more than `MAX_FAMILY_DROP`, and the golden set's agreement must not fall."""
    reasons: list[str] = []
    if baseline.agreement is not None and candidate.agreement is not None and candidate.agreement < baseline.agreement:
        reasons.append(f"Overall agreement fell: {baseline.agreement:.1%} → {candidate.agreement:.1%}.")
    after = {f.family: f for f in candidate.families}
    for before in baseline.families:
        now = after.get(before.family)
        if before.agreement is None or now is None or now.agreement is None:
            continue
        if before.agreement - now.agreement > MAX_FAMILY_DROP:
            reasons.append(f"{before.family}: agreement fell {before.agreement:.1%} → {now.agreement:.1%}.")
    if golden_base is not None and golden_new is not None and golden_new < golden_base:
        reasons.append(f"Golden-set agreement fell: {golden_base:.1%} → {golden_new:.1%}.")
    return GateResult(passed=not reasons, reasons=reasons)


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def _auc(value: float | None) -> str:
    return f"n/a (<{MIN_NEGATIVES} negatives)" if value is None else f"{value:.2f}"


def as_markdown(report: AccountsReport) -> str:
    """The report: account ids, role families, counts and scores. Never CV or job text."""
    lines = [
        f"# Per-account eval — {report.model}",
        "",
        f"Fit bar {report.bar} · cost ${report.cost_usd:.4f} · {report.seconds} s"
        + (" · **stopped at the budget**" if report.stopped_by_budget else ""),
        f"Overall agreement: {_pct(report.agreement)}",
        "",
        "| Account | Usable | Status | Agreement | AUC (fit) | AUC (CV match) |",
        "|---|---|---|---|---|---|",
    ]
    for a in report.accounts:
        lines.append(f"| {a.account} | {a.usable} | {a.status} | {_pct(a.agreement)} | {_auc(a.auc_fit)} | {_auc(a.auc_match)} |")
    lines += ["", "| Role family | Labels | Agreement | AUC (fit) | AUC (CV match) |", "|---|---|---|---|---|"]
    for f in report.families:
        lines.append(f"| {f.family} | {f.n} | {_pct(f.agreement)} | {_auc(f.auc_fit)} | {_auc(f.auc_match)} |")
    return "\n".join(lines) + "\n"


@contextmanager
def read_only(session: Session) -> Iterator[None]:
    """The live database, read and never written: a read-only transaction on Postgres, `query_only` on SQLite."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET TRANSACTION READ ONLY"))
        yield
        return
    session.execute(text("PRAGMA query_only = ON"))
    try:
        yield
    finally:
        session.execute(text("PRAGMA query_only = OFF"))


Scorer = Callable[[Labelled], tuple[float | None, float | None, float]]


def score_all(labels_: list[Labelled], *, score: Scorer, max_usd: float) -> tuple[list[Scored], float, bool]:
    """Each label scored again, until the budget is spent (the eval's own calls, never an account's week).
    Returns the scored rows, the cost and whether the budget stopped it."""
    rows: list[Scored] = []
    cost = 0.0
    for label in labels_:
        if cost >= max_usd:
            return rows, cost, True
        fit, match, spent = score(label)
        cost += spent
        rows.append(Scored(account=label.account, family=label.family, positive=label.positive, fit=fit, match=match))
    return rows, cost, False


def read_labels(accounts: list[str]) -> list[tuple[str, list[Labelled], object | None]]:
    """Each account's labels and current CV, read from the live database in read-only transactions."""
    from .db.session import transaction
    from .services.store import Store

    out: list[tuple[str, list[Labelled], object | None]] = []
    for account in accounts:
        with transaction(account) as session, read_only(session):
            found = labels(session)
            store = Store(session)
            cv = store._saved_cv()
        out.append((account, found, cv))
    return out


def run(accounts: list[str], *, max_usd: float = 1.0, model: str | None = None) -> AccountsReport:
    """Score each account's labels again with `model` (default: the scoring tier) and report. The live
    database is only read; scoring writes to the eval's scratch database (`evaluate._scratch_database`)."""
    import tempfile
    from pathlib import Path

    from .clock import iso, now_ms
    from .config import wera
    from .db.session import transaction
    from .evaluate import _high_water_mark, _scratch_database, _spend, _use_model, to_job
    from .llm.gateway import flush_unrecorded
    from .nodes import fit, prefilter
    from .services import store as st
    from .settings import get_settings

    started = time.monotonic()
    read = read_labels(accounts)
    bar = wera().surface.min_fit
    rows: list[Scored] = []
    cost = 0.0
    stopped = False
    with tempfile.TemporaryDirectory(prefix="wera-eval-accounts-") as tmp, _scratch_database(Path(tmp)):
        from .main import ensure_database

        ensure_database()
        now = now_ms()
        embedder = prefilter.embedder(get_settings().wera_demo_mode)
        with transaction() as session:
            model_id = _use_model(session, model)
            weights = st.Store(session, now).weights()
        for _account, found, cv in read:
            if cv is None or not found or stopped:
                continue
            with transaction() as session:
                st.Store(session, now).put_cv(cv.model_copy(deep=True), rescore=False)  # type: ignore[attr-defined]
                mark = [_high_water_mark(session)]
            cv_vec = prefilter.embed_cached([prefilter.cv_profile_text(cv)], embedder)[0]  # type: ignore[arg-type]

            def score(label: Labelled, cv=cv, cv_vec=cv_vec, mark=mark) -> tuple[float | None, float | None, float]:
                job = to_job(
                    {
                        "id": f"eval-{label.job_id}",
                        "title": label.title or "Role",
                        "company": "Employer",
                        "description": label.ad,
                        "postedDaysAgo": 0,
                    },
                    now,
                )
                # One key per label: untitled decisions all read "Role at Employer" and collided (20 Dec).
                job.dedupe_key = f"eval:{label.account}:{label.job_id}"
                with transaction() as session:
                    st.save_job(session, job, created_at=iso(now))
                    evidence, _scored, _code = fit.evidence_for(session, job, cv, model=model_id, now=now)  # type: ignore[arg-type]
                total = fit.report_for(job, evidence, weights, now).total if evidence is not None else None
                match = float(prefilter.cosine(cv_vec, prefilter.embed_cached([prefilter.job_text(job)], embedder))[0])
                flush_unrecorded()
                with transaction() as session:
                    spent, _calls = _spend(session, mark[0])
                    mark[0] = _high_water_mark(session)
                return total, match, spent

            got, spent, stopped = score_all(found, score=score, max_usd=max_usd - cost)
            rows += got
            cost += spent
    return summarise(rows, model=model_id, bar=bar, cost_usd=cost, stopped=stopped, seconds=time.monotonic() - started)
