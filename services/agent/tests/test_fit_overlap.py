"""3 Dec: a job's `keywords.extract` runs beside its `fit.score` when the batch has a call slot free.

On 2 Dec each job ran `fit.score` (~2.1 s) then `keywords.extract` (~2.4 s), one after the other,
though the extract reads the ad alone and never the score. The model is a stand-in here: the
calls sleep, so their overlap can be seen, and the real `structured` (budget check, `llm_calls`
row) is the gateway's own tests'.
"""

import threading
import time
from dataclasses import dataclass

import pytest

from wera_agent.db.session import transaction
from wera_agent.errors import ApiError
from wera_agent.llm.gateway import BUDGET
from wera_agent.nodes import fit
from wera_agent.schemas.llm_outputs import ExtractedKeyword, FitScoreOutput, KeywordList
from wera_agent.services.store import Store


@dataclass
class Call:
    task: str
    session: int
    started: float
    ended: float


@pytest.fixture
def model(client, monkeypatch):
    """A job whose ad no report has read, the demo's answers for it, and a stand-in `structured`
    that sleeps 0.2 s a call and records each. `failing` names tasks that raise instead."""
    with transaction() as session:
        store = Store(session)
        seeded = store._job(store._job_row("job-fernhill-mle"))
        job = seeded.model_copy(update={"description_md": (seeded.description_md or "") + " Also Terraform."})
        cv = store.cv()
        real = fit.score(session, job, cv, model="demo")
    verdict = FitScoreOutput.model_construct(
        core=real.core,
        adjacent=real.adjacent,
        experience=real.experience,
        eligibility=real.eligibility,
        reason=real.reason,
        job_quote=real.job_quote,
        cv_bullet_ids=real.cv_bullet_ids,
    )
    listed = KeywordList.model_construct(
        keywords=[ExtractedKeyword.model_construct(term=k.term, weight=k.weight, category=k.category) for k in real.keywords],
        education=None,
    )
    calls: list[Call] = []
    failing: set[str] = set()
    lock = threading.Lock()

    def structured(session, task, _output, _variables, **_kw):
        started = time.monotonic()
        time.sleep(0.2)
        with lock:
            calls.append(Call(task, id(session), started, time.monotonic()))
        if task in failing:
            raise ApiError(402, BUDGET, f"{task} refused")
        return verdict if task == "fit.score" else listed

    monkeypatch.setattr(fit, "structured", structured)
    # On SQLite and in the demo the two always go one after the other; the stand-in model writes
    # nothing, so here they may overlap.
    monkeypatch.setattr(fit, "_beside_allowed", lambda _s: True)
    return job, cv, real, calls, failing


def scored(job, cv, slots):
    token = fit.CALL_SLOTS.set(slots)
    try:
        with transaction() as session:
            return fit.evidence_for(session, job, cv, model="demo", now=0)
    finally:
        fit.CALL_SLOTS.reset(token)


def both(calls: list[Call]) -> tuple[Call, Call]:
    by = {c.task: c for c in calls}
    return by["fit.score"], by["keywords.extract"]


class TestBesideTheScore:
    def test_with_a_slot_free_the_two_calls_overlap_each_in_its_own_unit_of_work(self, model):
        job, cv, real, calls, _ = model
        slots = threading.BoundedSemaphore(2)
        slots.acquire()  # the job's own slot, as `intake.judge`'s `score_one` holds it
        evidence, scored_now, code = scored(job, cv, slots)

        assert (scored_now, code) == (True, None)
        assert sorted(c.task for c in calls) == ["fit.score", "keywords.extract"]  # once each: the cap counts `fit.score`
        score, extract = both(calls)
        assert score.started < extract.ended and extract.started < score.ended  # at once
        assert score.session != extract.session  # its own transaction, so its own `llm_calls` row
        assert [k.term for k in evidence.keywords] == [k.term for k in real.keywords]
        assert slots.acquire(blocking=False)  # the extract's slot is back
        assert not slots.acquire(blocking=False)  # and no more than that

    def test_with_no_slot_free_they_go_one_after_the_other_in_the_jobs_own(self, model):
        job, cv, real, calls, _ = model
        slots = threading.BoundedSemaphore(1)
        slots.acquire()  # the job's own: the batch is full
        evidence, scored_now, _ = scored(job, cv, slots)

        score, extract = both(calls)
        assert scored_now and extract.started >= score.ended
        assert score.session == extract.session
        assert [k.term for k in evidence.keywords] == [k.term for k in real.keywords]

    def test_outside_a_batch_they_go_one_after_the_other(self, model):
        job, cv, _, calls, _ = model
        scored(job, cv, None)
        score, extract = both(calls)
        assert extract.started >= score.ended

    def test_a_refused_score_fails_the_job_and_leaves_nothing_running(self, model):
        job, cv, _, calls, failing = model
        failing.add("fit.score")
        slots = threading.BoundedSemaphore(2)
        slots.acquire()
        evidence, scored_now, code = scored(job, cv, slots)

        assert (evidence, scored_now, code) == (None, False, BUDGET)
        assert len(calls) == 2  # the extract had finished before the job did
        assert slots.acquire(blocking=False)

    def test_a_refused_extract_fails_the_job_as_it_did_in_series(self, model):
        """The weekly budget is checked before each call (`structured`); a refusal of the second
        is the job's, and — a budget being the account's — stops the run (`intake.STOPS_THE_RUN`)."""
        job, cv, _, calls, failing = model
        failing.add("keywords.extract")
        slots = threading.BoundedSemaphore(2)
        slots.acquire()
        evidence, scored_now, code = scored(job, cv, slots)

        assert (evidence, scored_now, code) == (None, False, BUDGET)
        assert sorted(c.task for c in calls) == ["fit.score", "keywords.extract"]
        with transaction() as session:
            assert (
                fit.cached_evidence(session, job, cv_version=cv.version, model="demo", cv_hash=fit.scoring_fingerprint(cv))
                is None
            )

    def test_keywords_a_report_already_holds_are_not_read_again(self, model):
        job, cv, _, calls, _ = model
        slots = threading.BoundedSemaphore(2)
        slots.acquire()
        scored(job, cv, slots)
        calls.clear()
        newer = cv.model_copy(deep=True, update={"version": cv.version + 1})
        newer.skills[0].level = "familiar" if newer.skills[0].level != "familiar" else "expert"
        _, scored_now, _ = scored(job, newer, slots)
        assert scored_now and [c.task for c in calls] == ["fit.score"]
