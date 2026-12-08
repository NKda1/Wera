"""6 Dec (M22, M23): a Master CV save reaches the scores, the strength card, Upskills and the searches.

The user: "when we make changes to the CV in the Master CV section the changes don't reflect in the
CV strength score and the search profile, so when jobs are searched they come up missing the same
added skills." A save re-scored only the review list (nothing, with nothing shortlisted); strength
averaged every report whatever CV it was scored against; the analyst's notes stayed with the old
version; and the searches paired titles with the CV's first skills, where an added one never is.
"""

import asyncio

from sqlalchemy import select

from wera_agent.clock import iso
from wera_agent.config import wera
from wera_agent.db.models import ApplicationRow, FitReportRow, JobRow, SkillNoteRow
from wera_agent.db.session import transaction
from wera_agent.domain import filters
from wera_agent.domain.profile_diff import new_first
from wera_agent.graphs import intake
from wera_agent.nodes import fit, strategist
from wera_agent.schemas.cv import Skill
from wera_agent.services import cv_strength, upskills
from wera_agent.services import store as store_module
from wera_agent.services.store import Store, get_kv, save_job, set_kv
from wera_agent.services.upskills_analyst import SUMMARY_KEY

from .test_cv_edits import rescore_runs, scored  # noqa: F401 — `scored` is a fixture
from .test_cv_strength import STRONG, WEAK, total
from .test_cv_strength import scored as score_job
from .test_upskills import NOW
from .test_upskills_scope import only_mine  # noqa: F401 — a fixture


def level_edit(store: Store, *, rescore: bool = True) -> int:
    """An edit the scorer reads: the first skill's level, changed."""
    cv = store.cv()
    cv.skills[0].level = "expert" if cv.skills[0].level != "expert" else "familiar"
    return store.put_cv(cv, rescore=rescore)


def set_status(store: Store, job_id: str, status: str, reason: str | None = None) -> None:
    j = store._job(store._job_row(job_id))
    j.status, j.hidden_reason = status, reason
    save_job(store.s, j)


def nothing_to_review(store: Store) -> None:
    """The person has shortlisted nothing and applied to nothing."""
    for app in store.s.scalars(select(ApplicationRow)).all():
        app.status = "discarded"
    for row in store._review_rows():
        set_status(store, row.id, "new")
    store.s.flush()


class TestWhatASaveReScores:
    def test_with_nothing_shortlisted_the_board_and_the_fit_hidden_are_re_scored(self, scored):  # noqa: F811
        with transaction() as session:
            store = Store(session)
            nothing_to_review(store)
            board = [r.id for r in store.s.scalars(select(JobRow).where(JobRow.status == "new"))]
            assert len(board) >= 3, "the demo seed's board"
            hidden = board.pop()
            set_status(store, hidden, "hidden", filters.fit_below(2.0, 4))
        with transaction() as session:
            store = Store(session)
            version = level_edit(store)
            model = store.scoring_model()
            assert store.jobs_needing_score(cv_version=version, model=model, scope="review") == []
            waiting = [j.id for j in store.jobs_needing_score(cv_version=version, model=model, scope="cv")]
            assert set(waiting) == {*board, hidden}
            assert waiting[-1] == hidden  # the fit-hidden after the board
            # The board by its previous total, best first, so the day's cap spends on the likeliest.
            totals = [store.scored(store._job(store._job_row(i))).fit.total for i in waiting[:-1]]
            assert totals == sorted(totals, reverse=True)
        assert len(rescore_runs()) == 1, "an edit with nothing shortlisted still starts a re-score"

    def test_the_pass_re_scores_them_and_the_hidden_job_follows_its_new_score(self, scored):  # noqa: F811
        with transaction() as session:
            store = Store(session)
            board = [r.id for r in store.s.scalars(select(JobRow).where(JobRow.status == "new"))]
            hidden = board[0]
            set_status(store, hidden, "hidden", filters.fit_below(1.0, 4))
            level_edit(store)
        (run,) = rescore_runs()
        intake.rescore(run.id, scope="cv")
        with transaction() as session:
            store = Store(session)
            version, model = store.cv().version, store.scoring_model()
            assert store.jobs_needing_score(cv_version=version, model=model, scope="cv") == []
            row = session.get(FitReportRow, (store.account, hidden))
            assert row.cv_hash == store.cv_fingerprint()
            j = store._job(store._job_row(hidden))
            new_total = store.scored(j).fit.total
            bar = wera().surface.min_fit
            if new_total >= bar:
                assert (j.status, j.hidden_reason) == ("new", None)
            else:
                assert (j.status, j.hidden_reason) == ("hidden", filters.fit_below(new_total, bar))

    def test_a_job_the_bar_hid_comes_back_once_it_clears_it(self, store):
        board = [r.id for r in store.s.scalars(select(JobRow).where(JobRow.status == "new"))]
        up, down, mine = board[:3]
        for job_id in (up, down):
            set_status(store, job_id, "hidden", filters.fit_below(3.0, 4))
        set_status(store, mine, "hidden", "Hidden by you")
        store.fit_bar([(up, 7.5), (down, 2.5), (mine, 9.0)])
        get = lambda i: store._job(store._job_row(i))  # noqa: E731
        assert (get(up).status, get(up).hidden_reason) == ("new", None)
        assert (get(down).status, get(down).hidden_reason) == ("hidden", filters.fit_below(2.5, 4))
        assert get(mine).status == "hidden"  # hidden by the person, not the bar

    def test_an_asked_read_never_lifts_or_hides(self, store):
        board = [r.id for r in store.s.scalars(select(JobRow).where(JobRow.status == "new"))]
        set_status(store, board[0], "hidden", filters.fit_below(3.0, 4))
        store.fit_bar([(board[0], 8.0)], apply=False)
        assert store._job(store._job_row(board[0])).status == "hidden"


class TestTheRestOfASave:
    def test_the_packs_ats_reports_are_measured_again(self, client):
        with transaction() as session:
            store = Store(session)
            app_id = next(a.id for a in store.list_applications() if a.status == "ready_for_review")
            pack = store._load_pack(app_id)
            pack.ats = pack.ats.model_copy(update={"score": 1.0})
            store._save_pack(app_id, pack, ("ats",))
            level_edit(store, rescore=False)
            assert "ats:remeasure" in [name for _make, name in store.deferred]
        store_module._remeasure_packs()  # what the deferred task runs, after the save commits
        with transaction() as session:
            assert Store(session)._load_pack(app_id).ats.score != 1.0

    def test_an_edit_carries_the_analysts_notes_and_summary_and_an_import_doesnt(self, store):
        before = store.cv().version
        store.s.add(SkillNoteRow(term="kafka", cv_version=before, kind="trait", model="m", created_at=iso(NOW)))
        set_kv(store.s, f"{SUMMARY_KEY}{before}", {"text": "Kafka leads.", "version": "v"})
        store.s.flush()

        edited = store.put_cv(store.cv().model_copy(deep=True), rescore=False)
        notes = store.s.scalars(select(SkillNoteRow).where(SkillNoteRow.cv_version == edited)).all()
        assert [(n.term, n.kind) for n in notes] == [("kafka", "trait")]
        assert get_kv(store.s, f"{SUMMARY_KEY}{edited}")["text"] == "Kafka leads."

        imported = store.put_cv(store.cv().model_copy(deep=True), rescore=False, replace=True)
        assert not store.s.scalars(select(SkillNoteRow).where(SkillNoteRow.cv_version == imported)).all()
        assert not get_kv(store.s, f"{SUMMARY_KEY}{imported}")

    def test_the_upskills_version_moves_as_re_scores_land(self, only_mine):  # noqa: F811
        cv = only_mine.cv()
        score_job(only_mine, 1, STRONG, cv_version=cv.version - 1)
        before = upskills.version(only_mine.s, cv)
        row = only_mine.s.scalars(select(FitReportRow)).one()
        row.cv_version = cv.version  # re-scored in place: same count, same `created_at`
        only_mine.s.flush()
        moved = upskills.version(only_mine.s, cv)
        assert moved != before
        row.cv_hash = fit.scoring_fingerprint(cv)  # re-scored again, under the same newest version
        only_mine.s.flush()
        assert upskills.version(only_mine.s, cv) != moved


class TestStrength:
    def test_only_scores_for_this_cv_count(self, only_mine):  # noqa: F811
        v = only_mine.cv().version
        score_job(only_mine, 1, STRONG)
        score_job(only_mine, 2, WEAK, cv_version=v - 1)
        got = cv_strength.build(only_mine.s, only_mine.cv(), only_mine.get_profile(), NOW)
        assert (got.jobs, got.score, got.stale_jobs, got.from_previous) == (1, total(only_mine, STRONG), 1, False)
        assert got.rescoring is False  # no run going

    def test_the_fingerprint_decides_when_the_report_has_one(self, only_mine):  # noqa: F811
        cv = only_mine.cv()
        current, old = score_job(only_mine, 1, STRONG, cv_version=cv.version - 1), score_job(only_mine, 2, WEAK)
        only_mine.s.get(FitReportRow, (only_mine.account, current.id)).cv_hash = fit.scoring_fingerprint(cv)
        only_mine.s.get(FitReportRow, (only_mine.account, old.id)).cv_hash = "0" * 32
        only_mine.s.flush()
        got = cv_strength.build(only_mine.s, cv, only_mine.get_profile(), NOW)
        assert (got.jobs, got.score, got.stale_jobs) == (1, total(only_mine, STRONG), 1)

    def test_with_no_current_score_the_previous_numbers_stand_in(self, only_mine):  # noqa: F811
        v = only_mine.cv().version
        for i in (1, 2, 3):
            score_job(only_mine, i, WEAK, cv_version=v - 1)
        got = cv_strength.build(only_mine.s, only_mine.cv(), only_mine.get_profile(), NOW)
        assert (got.jobs, got.stale_jobs, got.from_previous, got.previous_score) == (3, 3, True, None)

    def test_rescoring_while_a_run_is_going_and_the_version_moves_as_scores_land(self, only_mine):  # noqa: F811
        v = only_mine.cv().version
        score_job(only_mine, 1, STRONG)
        score_job(only_mine, 2, WEAK, cv_version=v - 1)
        only_mine._start_scoring_run("rescore")
        only_mine.s.flush()
        first = cv_strength.build(only_mine.s, only_mine.cv(), only_mine.get_profile(), NOW)
        assert first.rescoring is True
        score_job(only_mine, 2, WEAK)  # re-scored for this CV
        landed = cv_strength.build(only_mine.s, only_mine.cv(), only_mine.get_profile(), NOW)
        assert (landed.stale_jobs, landed.rescoring, landed.jobs) == (0, False, 2)
        assert landed.version != first.version

    def test_the_trend_survives_every_job_being_re_scored(self, only_mine):  # noqa: F811
        before = only_mine.cv().version
        for i in (1, 2, 3):
            score_job(only_mine, i, STRONG)
        version = level_edit(only_mine, rescore=False)
        assert get_kv(only_mine.s, cv_strength.PREVIOUS_KEY)["cvVersion"] == before
        for i in (1, 2, 3):
            score_job(only_mine, i, WEAK)  # every report rewritten in place for the new CV
        got = cv_strength.build(only_mine.s, only_mine.cv(), only_mine.get_profile(), NOW)
        assert got.cv_version == version and got.score == total(only_mine, WEAK)
        assert (got.previous_score, got.previous_cv_version) == (total(only_mine, STRONG), before)


class TestTheSearches:
    def test_a_profile_skill_last_in_the_cvs_list_reaches_the_queries(self, store):
        cv = store.cv()
        store.put_cv(cv.model_copy(update={"skills": [*cv.skills, Skill(name="Kafka", level="proficient")]}), rescore=False)
        cvp = store.cv_profile_cached()
        assert cvp.core_competencies.technical_stack[-1] == "Kafka"
        profile = store.get_profile().model_copy(update={"skills": ["Kafka", *store.get_profile().skills]})
        planned = strategist.queries(profile, cvp, [])
        assert any("Kafka" in q.q for q in planned if q.tier == 2)
        assert any("Kafka" in v for q in planned for v in q.variants)

    def test_a_regenerated_profiles_new_skills_go_first(self, store):
        assert new_first(["Python", "SQL"], ["SQL", "Kafka", "python", "Go"]) == ["Kafka", "Go", "SQL", "python"]
        proposed = store.generate_profile().proposed.skills
        assert len(proposed) >= 2, "the demo proposal's skills"
        kept = proposed[0]  # the profile has the proposal's first skill and nothing else
        store.put_profile(store.get_profile().model_copy(update={"skills": [kept]}))
        again = store.generate_profile()
        assert again.proposed.skills[-1] == kept and sorted(again.proposed.skills[:-1]) == sorted(
            s for s in proposed if s != kept
        )
        assert again.diff["skills"].added == again.proposed.skills[:-1]


def test_the_deferred_remeasure_runs_as_a_coroutine(client):
    """`Store.defer` takes a function that makes the coroutine; `remeasure_packs` is one."""
    asyncio.run(store_module.remeasure_packs())
