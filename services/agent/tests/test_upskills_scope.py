"""3 Dec (M2): Upskills counts only what was scored or read for the current CV, near misses are one
account's, and the AI summary's numbers are code's.

The user switched to a law CV and Upskills still listed Python and C++: none of the 233 fit reports
asked for them — they came from near misses read 20–22 Nov for the CV before. A CV import now
stamps `cv_imported_at`, and nothing from before it counts (nothing is deleted either).
"""

import pytest
from alembic import command
from sqlalchemy import func, select, text

from wera_agent.clock import iso
from wera_agent.db.models import FitReportRow, IntakeRunRow, JobSignalRow
from wera_agent.db.session import engine, transaction
from wera_agent.migrate import _config
from wera_agent.schemas.jobs import FitEvidence, JobKeyword, SubScore
from wera_agent.schemas.llm_outputs import UpskillsSummaryReply
from wera_agent.services import upskills, upskills_summary
from wera_agent.services.store import CV_IMPORTED_KEY, Store, get_kv, save_job, set_kv
from wera_agent.tenancy import acting_for

from .test_near_misses import signal
from .test_upskills import DAY, NOW, find, job, scored


def rescore(store, j, *terms: tuple[str, str], now: int) -> None:
    """A fit report for `j`, written at `now` against the CV as it stands."""
    from wera_agent.nodes import fit

    save_job(store.s, j, questions=[])
    sub = SubScore(score=5, job_quote="", cv_bullet_ids=[])
    evidence = FitEvidence(
        core=sub, adjacent=sub, experience=sub, eligibility=sub, reason="", job_quote="", cv_bullet_ids=[], model="demo",
        keywords=[JobKeyword(term=t, weight=w, category="tool") for t, w in terms],
    )  # fmt: skip
    fit.save_evidence(store.s, j, evidence, cv_version=store.cv().version, now=now)


def import_cv(store, *, at: int) -> None:
    """A CV import at `at`: the same CV, saved as a replacement."""
    store.now = at
    store.put_cv(store.cv().model_copy(deep=True), rescore=False, replace=True)
    store.s.flush()


def near(report, term):
    view = report.with_near_misses
    return next((u for u in (view.missing if view else []) if term.lower() in {s.lower() for s in u.spellings}), None)


class TestTheImportCutoff:
    def test_an_import_stamps_the_time_and_an_edit_doesnt(self, store):
        import_cv(store, at=NOW - DAY)
        assert get_kv(store.s, CV_IMPORTED_KEY) == iso(NOW - DAY)
        store.now = NOW
        store.put_cv(store.cv().model_copy(deep=True), rescore=False)  # an edit
        assert get_kv(store.s, CV_IMPORTED_KEY) == iso(NOW - DAY)

    def test_jobs_scored_before_the_import_stop_counting_and_nothing_is_deleted(self, store):
        scored(store, job(1, seen=NOW - 5 * DAY), ("Kafka", "required"))  # scored at NOW…
        store.s.execute(text("update fit_reports set created_at = :at"), {"at": iso(NOW - 3 * DAY)})  # …3 days ago
        assert find(upskills.report(store.s, store.cv(), now=NOW), "Kafka") is not None
        before = store.s.scalar(select(func.count()).select_from(FitReportRow))
        import_cv(store, at=NOW - DAY)
        assert find(upskills.report(store.s, store.cv(), now=NOW), "Kafka") is None
        assert store.s.scalar(select(func.count()).select_from(FitReportRow)) == before

    def test_a_job_seen_before_the_import_and_rescored_after_counts(self, store):
        old = job(2, seen=NOW - 10 * DAY)
        rescore(store, old, ("Kafka", "required"), now=NOW - 9 * DAY)
        import_cv(store, at=NOW - DAY)
        assert find(upskills.report(store.s, store.cv(), now=NOW), "Kafka") is None
        # Re-scored for the new CV: `save_evidence` keeps the report's first `created_at` and moves
        # its `cv_version`, which is what counts.
        rescore(store, old, ("Kafka", "required"), now=NOW)
        assert find(upskills.report(store.s, store.cv(), now=NOW), "Kafka") is not None

    def test_a_job_scored_after_the_import_counts(self, store):
        import_cv(store, at=NOW - DAY)
        rescore(store, job(3, seen=NOW - 20 * DAY), ("Terraform", "required"), now=NOW)
        assert find(upskills.report(store.s, store.cv(), now=NOW), "Terraform") is not None

    def test_near_misses_read_before_the_import_stop_counting(self, store):
        scored(store, job(4), ("Kafka", "required"))
        signal(store.s, "old", ("Python", "required"), ("Bloomberg Terminal", "nice"), seen=NOW - 3 * DAY)
        signal(store.s, "new", ("Snowflake", "required"), seen=NOW)
        import_cv(store, at=NOW - DAY)
        report = upskills.report(store.s, store.cv(), now=NOW)
        assert near(report, "Bloomberg Terminal") is None and near(report, "Snowflake") is not None
        assert report.with_near_misses.near_misses == 1
        assert store.s.scalar(select(func.count()).select_from(JobSignalRow)) == 2  # kept, not counted

    def test_the_trend_fortnights_start_at_the_import(self, store):
        import_cv(store, at=NOW - 3 * DAY)
        rescore(store, job(5, seen=NOW - 20 * DAY), ("Kafka", "required"), now=NOW)  # seen before: no fortnight
        rescore(store, job(6, seen=NOW - DAY), ("Kafka", "required"), now=NOW)
        kafka = find(upskills.report(store.s, store.cv(), now=NOW), "Kafka")
        assert (kafka.jobs, kafka.recent, kafka.previous, kafka.trend) == (2, 1, 0, "new")

    def test_the_version_moves_on_an_import(self, store):
        before = upskills.version(store.s, store.cv())
        import_cv(store, at=NOW)
        assert upskills.version(store.s, store.cv()) != before

    def test_mark_import_stamps_a_versions_save_time(self, store):
        version = store.cv().version
        stamp = store.mark_cv_import(version, dry_run=True)
        assert get_kv(store.s, CV_IMPORTED_KEY) is None
        assert store.mark_cv_import(version) == stamp and get_kv(store.s, CV_IMPORTED_KEY) == stamp
        assert upskills.cutoff_of(store.s).cv_version == version

    def test_mark_import_cli(self, client):
        from wera_agent.cli import main

        with transaction() as session:
            version = Store(session).cv().version
        assert main(["upskills", "mark-import", "--version", str(version), "--account", "local"]) == 0
        assert main(["upskills", "mark-import", "--version", "999", "--account", "local"]) == 1
        with transaction() as session:
            assert get_kv(session, CV_IMPORTED_KEY) is not None


class TestNearMissesAreOneAccounts:
    def test_another_account_never_reads_them(self, store):
        signal(store.s, "mine", ("Kafka", "required"))
        store.s.commit()
        with acting_for("someone-else"), transaction() as session:
            assert session.scalar(select(func.count()).select_from(JobSignalRow)) == 0
        with transaction() as session:
            assert session.scalar(select(func.count()).select_from(JobSignalRow)) == 1

    def test_two_accounts_keep_their_own_row_for_one_posting(self, store):
        signal(store.s, "same", ("Kafka", "required"))
        store.s.commit()
        with acting_for("someone-else"), transaction() as session:
            signal(session, "same", ("Rust", "required"))
        with engine().connect() as conn:
            assert conn.execute(text("select count(*) from job_signals where key = 'same'")).scalar() == 2


def test_migration_0024_gives_existing_rows_an_owner():
    """By the saved job's owner, else the account whose search was running, else the oldest account."""
    command.upgrade(_config(), "0023")
    with engine().begin() as conn:
        run = conn.execute
        run(text("insert into users (id, email, is_admin, created_at) values ('b', null, false, '2026-12-01T00:00:00.000Z')"))
        for uid, jid in (("b", "job-b"), ("local", "job-shared"), ("b", "job-shared")):
            run(
                text(
                    "insert into jobs (user_id, id, dedupe_key, status, title, company, first_seen, data, questions) "
                    "values (:u, :j, :j, 'new', 't', 'c', '2026-11-20T00:00:00.000Z', '{}', '[]')"
                ),
                {"u": uid, "j": jid},
            )
        rows = [
            ("by-job", "job-b", "2026-11-25T00:00:00.000Z"),  # b owns job-b
            ("by-run", None, "2026-11-21T10:02:00.000Z"),  # during b's search
            ("shared", "job-shared", "2026-11-25T00:00:00.000Z"),  # two owners: falls through
            ("orphan", None, "2026-11-22T00:00:00.000Z"),
        ]
        for key, jid, seen in rows:
            run(
                text(
                    "insert into job_signals (key, job_id, title, company, source, keywords, seen_at) "
                    "values (:k, :j, 't', 'c', 'lead', '[]', :s)"
                ),
                {"k": key, "j": jid, "s": seen},
            )
    with transaction("b") as session:  # the model's defaults fill the run's other columns
        session.add(
            IntakeRunRow(
                id="r1", user_id="b", channel="board_search", status="done",
                started_at="2026-11-21T10:00:00.000Z", finished_at="2026-11-21T10:05:00.000Z",
            )
        )  # fmt: skip
    command.upgrade(_config(), "head")
    with engine().connect() as conn:
        got = dict(conn.execute(text("select key, user_id from job_signals")).all())
    assert got == {"by-job": "b", "by-run": "b", "shared": "local", "orphan": "local"}  # `local` is the oldest
    # And back: one row a posting again, nothing else lost.
    with engine().begin() as conn:
        conn.execute(
            text(
                "insert into job_signals (user_id, key, title, company, source, keywords, seen_at) "
                "values ('b', 'orphan', 't', 'c', 'lead', '[]', '2026-11-23T00:00:00.000Z')"
            )
        )
    command.downgrade(_config(), "0023")
    with engine().connect() as conn:
        keys = conn.execute(text("select key, seen_at from job_signals order by key")).all()
    assert [k for k, _ in keys] == ["by-job", "by-run", "orphan", "shared"]
    assert dict(keys)["orphan"] == "2026-11-23T00:00:00.000Z"  # the most recently read is kept


# ---- ats_uplift ----


@pytest.fixture
def only_mine(store):
    """No seeded fit reports: the measurement is over this test's jobs alone."""
    store.s.query(FitReportRow).delete()
    store.s.flush()
    return store


def two_jobs(store) -> None:
    """Job A: Python (required, on the demo CV), Kafka (required), Terraform (nice) — 2 of 5, 40%.
    Job B: Kafka (nice), Snowflake (required), and a trait that never counts — 0 of 3, 0%."""
    scored(store, job(31), ("Python", "required"), ("Kafka", "required"), ("Terraform", "nice"))
    scored(store, job(32), ("Kafka", "nice"), ("Snowflake", "required"), ("Communication skills", "required"))


class TestAtsUplift:
    def test_the_arithmetic(self, only_mine):
        two_jobs(only_mine)
        got = upskills.ats_uplift(only_mine.s, only_mine.cv(), ["Kafka", "Terraform", "Rust"], now=NOW)
        assert (got.jobs, got.baseline_pct) == (2, 20.0)
        # Kafka: A +2/5 = 40, B +1/3 = 33.33 → 36.67 over both jobs.
        assert (got.terms["Kafka"].uplift_pts, got.terms["Kafka"].jobs) == (36.67, 2)
        # Terraform: A +1/5 = 20, B 0 → 10 over both jobs, though only one asks.
        assert (got.terms["Terraform"].uplift_pts, got.terms["Terraform"].jobs) == (10.0, 1)
        assert (got.terms["Rust"].uplift_pts, got.terms["Rust"].jobs) == (0.0, 0)
        assert round(got.combined(["Kafka", "Terraform"]), 2) == 46.67  # A +60, B +33.33

    def test_a_quick_win_rises_like_any_gap(self, only_mine):
        """3 Dec: measured against the skills list, a skill a line shows but the list doesn't name
        isn't counted yet — listing it is what puts it on every tailored CV. Against the whole CV
        it read +0.0 on every quick win."""
        from wera_agent.domain.vocab import master_cv_text, text_has_term

        two_jobs(only_mine)
        cv = only_mine.cv()
        cv.skills = [s for s in cv.skills if not text_has_term(s.name, "Python")]
        assert text_has_term(master_cv_text(cv), "Python"), "the demo CV should still show Python in a line"
        got = upskills.ats_uplift(only_mine.s, cv, ["Python"], now=NOW)
        # Job A asks for Python (required, 2 of 5): 0 → 40, job B doesn't → 20 over both.
        assert (got.baseline_pct, got.terms["Python"].uplift_pts) == (0.0, 20.0)

    def test_jobs_scored_before_the_import_are_out_of_scope(self, only_mine):
        two_jobs(only_mine)
        only_mine.s.execute(text("update fit_reports set created_at = :at"), {"at": iso(NOW - 3 * DAY)})
        import_cv(only_mine, at=NOW - DAY)
        assert upskills.ats_uplift(only_mine.s, only_mine.cv(), ["Kafka"], now=NOW).jobs == 0


# ---- the AI summary ----


class Model:
    """`structured` for `upskills.summary`: answers with `reply`, validated like a real one."""

    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def __call__(self, session, task, Output, variables, *, context=None, **_):
        assert task == "upskills.summary" and Output is UpskillsSummaryReply
        self.calls.append({"prompt": variables["candidates"], "terms": context["terms"]})
        return UpskillsSummaryReply.model_validate(self.reply, context=context)


WRONG = {
    "overview": "Start with Kafka. It is the easiest win. Then Terraform.",
    "wins": [
        # Numbers and a status the model has no business giving: code's replace them.
        {"term": "Kafka", "action": "Show Kafka in a project.", "whereOnCv": "Projects", "upliftPts": 99, "jobs": 42,
         "status": "quick_win"},
        {"term": "Rust", "action": "Learn Rust.", "whereOnCv": "Skills list"},  # never offered
        {"term": "Terraform", "action": "Show Terraform in a project.", "whereOnCv": "Projects"},
        {"term": "Snowflake", "action": "Show Snowflake in a project.", "whereOnCv": "Projects"},
    ],
}  # fmt: skip


@pytest.fixture
def model(monkeypatch):
    def make(reply=WRONG) -> Model:
        m = Model(reply)
        monkeypatch.setattr(upskills_summary, "structured", m)
        return m

    return make


def write(store, *, force: bool = False):
    report = upskills.report(store.s, store.cv(), now=NOW)
    version = upskills.version(store.s, store.cv())
    return upskills_summary.write(store.s, store.cv(), report, version=version, now=NOW, force=force)


class TestTheAiSummary:
    def test_the_numbers_are_codes_and_unknown_terms_are_dropped(self, only_mine, model):
        m = model()
        two_jobs(only_mine)
        got = write(only_mine)
        assert m.calls and set(m.calls[0]["terms"]) == {"Kafka", "Terraform", "Snowflake"}
        assert "+36.7 points" in m.calls[0]["prompt"] and "<<<UNTRUSTED DATA" in m.calls[0]["prompt"]
        wins = {w.term: w for w in got.wins}
        assert list(wins) == ["Kafka", "Terraform", "Snowflake"]  # Rust dropped
        assert (wins["Kafka"].uplift_pts, wins["Kafka"].jobs, wins["Kafka"].status) == (36.67, 2, "missing")
        assert (wins["Terraform"].uplift_pts, wins["Terraform"].jobs) == (10.0, 1)
        # Snowflake: B +2/3 = 66.67 → 33.33. All three together: A +60, B +100 → 80.
        assert wins["Snowflake"].uplift_pts == 33.33 and got.combined_uplift_pts == 80.0
        assert got.baseline_pct == 20.0 and got.overview == "Start with Kafka. It is the easiest win."  # two sentences

    def test_a_kept_summary_is_returned_without_a_call_unless_forced(self, only_mine, model):
        m = model()
        two_jobs(only_mine)
        first = write(only_mine)
        assert write(only_mine) == first and len(m.calls) == 1
        write(only_mine, force=True)
        assert len(m.calls) == 2

    def test_state_is_current_then_stale_when_the_report_moves(self, only_mine, model):
        model()
        two_jobs(only_mine)
        assert upskills_summary.state(only_mine.s, upskills.version(only_mine.s, only_mine.cv())).summary is None
        written = write(only_mine)
        now = upskills_summary.state(only_mine.s, upskills.version(only_mine.s, only_mine.cv()))
        assert now.summary == written and not now.stale
        scored(only_mine, job(33), ("Kafka", "required"))  # a new score: a new report version
        later = upskills_summary.state(only_mine.s, upskills.version(only_mine.s, only_mine.cv()))
        assert later.summary == written and later.stale

    def test_too_few_offered_terms_is_asked_again(self, only_mine):
        two_jobs(only_mine)
        with pytest.raises(ValueError):
            UpskillsSummaryReply.model_validate(
                {"overview": "x.", "wins": [{"term": "Rust", "action": "a", "whereOnCv": "b"}]},
                context={"terms": ["Kafka", "Terraform", "Snowflake"]},
            )

    def test_an_empty_report_says_so_without_a_call(self, only_mine, model):
        m = model()
        got = write(only_mine)
        assert got.wins == [] and got.model == "none" and not m.calls

    def test_quick_wins_come_first(self, only_mine):
        cv = only_mine.cv()
        line = cv.experience[0].bullets[0].text
        word = next(
            w.strip(".,")
            for w in line.split()
            if len(w) > 6 and w.isalpha() and not any(w.lower() in s.name.lower() for s in cv.skills)
        )
        scored(only_mine, job(34), (word, "required"), ("Kafka", "required"))
        report = upskills.report(only_mine.s, cv, now=NOW)
        cands, _ = upskills_summary.measure(only_mine.s, cv, upskills_summary.candidates(report), now=NOW)
        assert cands[0].term == word and cands[0].status == "quick_win" and cands[0].tier == 0


class TestTheRoutes:
    def test_demo_mode_writes_keeps_and_reads_it(self, api, store):
        store.s.query(FitReportRow).delete()
        two_jobs(store)
        store.s.commit()
        assert api.ok("GET", "/upskills/summary") == {"stale": False}
        written = api.ok("POST", "/upskills/summary")
        assert {w["term"] for w in written["wins"]} == {"Kafka", "Terraform", "Snowflake"}
        assert written["baselinePct"] == 20.0 and written["model"].startswith("demo:")
        assert api.ok("GET", "/upskills/summary") == {"summary": written, "stale": False}
        assert api.ok("POST", "/upskills/summary") == written
        assert api.ok("POST", "/upskills/summary?force=true")["createdAt"] == written["createdAt"]  # frozen clock

    def test_the_budget_error_comes_back_as_usual(self, api, store, monkeypatch):
        from wera_agent.errors import ApiError

        def spent(*_a, **_k):
            raise ApiError(402, "BUDGET_EXCEEDED", "This week's model budget is spent.")

        monkeypatch.setattr(upskills_summary, "structured", spent)
        store.s.query(FitReportRow).delete()
        two_jobs(store)
        store.s.commit()
        assert api.code("POST", "/upskills/summary") == "BUDGET_EXCEEDED"


def test_the_settings_switch_round_trips(api):
    assert api.ok("GET", "/settings")["upskillsSummaryAuto"] is False
    assert api.ok("PUT", "/settings", {"upskillsSummaryAuto": True})["upskillsSummaryAuto"] is True
    assert api.ok("GET", "/settings")["upskillsSummaryAuto"] is True
    assert api.ok("PUT", "/settings", {"redactContact": True})["upskillsSummaryAuto"] is True  # another save keeps it


def test_set_kv_is_per_account(store):
    set_kv(store.s, CV_IMPORTED_KEY, iso(NOW))
    store.s.commit()
    with acting_for("someone-else"), transaction() as session:
        assert get_kv(session, CV_IMPORTED_KEY) is None
