"""7 Dec (M29): `fit.score` was about half of all model spend — 1,509 calls at p50 2.6 s, p95 13.7 s.

Four levers that change no score's meaning (`RUBRIC` is unchanged): a rough-only job is scored on
the fast tier (`fit.rough`), the ad is cut to `job_description_limit` as the writing prompts cut
it, the reply is asked to be shorter, and the model's hosts are chosen (`providers`, the gateway's
own tests). The stand-in `structured` here records what each call was sent.
"""

import pytest

from wera_agent.config import wera
from wera_agent.db import state
from wera_agent.db.models import FitReportRow
from wera_agent.db.session import owned
from wera_agent.llm import prompts
from wera_agent.nodes import fit
from wera_agent.schemas.llm_outputs import AXIS_IDS, QUOTE_WORDS, REASON_LIMIT, REASON_TARGET
from wera_agent.services.store import save_job


@pytest.fixture
def calls(store, monkeypatch):
    """Every `structured` call fit makes, as (task, variables), answered by the demo responders."""
    sent: list[tuple[str, dict]] = []
    real = fit.structured

    def recording(session, task, output, variables, **kw):
        sent.append((task, variables))
        return real(session, task, output, variables, **kw)

    monkeypatch.setattr(fit, "structured", recording)
    return sent


def a_job(store, *, status: str, description: str):
    job = store._job(store._job_row("job-fernhill-mle"))
    job = job.model_copy(
        update={
            "id": f"job-cost-{status}",
            "dedupe_key": f"cost:{status}",
            "description_status": status,
            "description_md": description,
        }
    )
    save_job(store.s, job)
    store.s.flush()
    return job


def scoring_calls(calls):
    return [(task, v) for task, v in calls if task in fit.SCORE_TASKS]


class TestARoughJobIsScoredOnTheFastTier:
    def test_it_goes_to_fit_rough(self, store, calls):
        job = a_job(store, status="partial", description="A summary of the role from a job API. " * 10)
        evidence, scored, _ = fit.evidence_for(store.s, job, store.cv(), model=store.scoring_model(), now=store.now)
        assert scored and [task for task, _ in scoring_calls(calls)] == ["fit.rough"]
        assert evidence.model == state.settings_data(store.s)["models"]["fast"] != store.scoring_model()

    def test_its_score_is_kept_rather_than_paid_for_again(self, store, calls):
        job = a_job(store, status="partial", description="A summary of the role from a job API. " * 10)
        fit.evidence_for(store.s, job, store.cv(), model=store.scoring_model(), now=store.now)
        _, scored, _ = fit.evidence_for(store.s, job, store.cv(), model=store.scoring_model(), now=store.now)
        assert not scored and len(scoring_calls(calls)) == 1
        assert not store._stale_score(job)

    def test_a_full_job_still_goes_to_fit_score(self, store, calls):
        job = a_job(store, status="full", description="We need a Python engineer. " * 40)
        fit.evidence_for(store.s, job, store.cv(), model=store.scoring_model(), now=store.now)
        assert [task for task, _ in scoring_calls(calls)] == ["fit.score"]

    def test_a_fast_tier_score_is_stale_once_the_full_ad_arrives(self, store, calls):
        """Its content changed, so it is re-scored, on the scoring tier."""
        rough = a_job(store, status="partial", description="A summary of the role from a job API. " * 10)
        fit.evidence_for(store.s, rough, store.cv(), model=store.scoring_model(), now=store.now)
        full = rough.model_copy(update={"description_status": "full", "description_md": "The whole ad. " * 60})
        assert store._stale_score(full)
        fit.evidence_for(store.s, full, store.cv(), model=store.scoring_model(), now=store.now)
        assert [task for task, _ in scoring_calls(calls)] == ["fit.rough", "fit.score"]
        assert owned(store.s, FitReportRow, full.id).model == store.scoring_model()

    def test_it_counts_towards_the_days_scoring_limit(self, store, calls):
        before = store.scored_today()
        job = a_job(store, status="partial", description="A summary of the role from a job API. " * 10)
        fit.evidence_for(store.s, job, store.cv(), model=store.scoring_model(), now=store.now)
        assert store.scored_today() == before + 1


class TestTheAdIsCut:
    def test_the_score_reads_the_first_part_of_a_long_ad(self, store, calls):
        long_ad = "Responsibilities and requirements. " * 600  # ~21,000 characters
        job = a_job(store, status="full", description=long_ad)
        fit.evidence_for(store.s, job, store.cv(), model=store.scoring_model(), now=store.now)
        (_, sent), *_ = scoring_calls(calls)
        assert long_ad[: wera().job_description_limit] in sent["job"]
        assert long_ad[: wera().job_description_limit + 40] not in sent["job"]

    def test_the_keywords_still_read_all_of_it(self, store, calls):
        """Every term `keywords.extract` returns is checked against the whole post."""
        long_ad = "Responsibilities and requirements. " * 600 + "Terraform."
        job = a_job(store, status="full", description=long_ad)
        fit.evidence_for(store.s, job, store.cv(), model=store.scoring_model(), now=store.now)
        (_, sent), *_ = [(t, v) for t, v in calls if t == "keywords.extract"]
        assert "Terraform." in sent["job"]


def test_the_prompt_asks_for_a_shorter_reply_than_the_schema_allows():
    """The targets are asked for in the prompt; the schema's limits stay where they were, so a
    reply a little over a target is kept, not retried."""
    system = prompts.FIT_SCORE.messages[0].prompt.template
    assert f"at most {QUOTE_WORDS} words" in system and f"at most {AXIS_IDS}" in system
    assert f"under {REASON_TARGET} characters" in system and REASON_TARGET < REASON_LIMIT
