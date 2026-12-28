"""20 Dec (Phase 2, Task 2): a decision keeps the ad it was made on, trimmed as `fit.score` reads it.

Per-account evals (Phase 4) score a person's past decisions again; the job row doesn't outlive a CV
import, so the decision has to carry its ad and the corpus posting it came from.
"""

from sqlalchemy import select

from wera_agent.config import wera
from wera_agent.db.models import DecisionRow, JobRow
from wera_agent.db.session import owned, transaction


def last_decision() -> DecisionRow:
    with transaction() as session:
        row = session.scalars(select(DecisionRow).order_by(DecisionRow.id.desc()).limit(1)).one()
        session.expunge(row)
        return row


def set_job(job_id: str, **data) -> None:
    with transaction() as session:
        row = owned(session, JobRow, job_id)
        row.data = {**row.data, **data}
        if "postingId" in data:
            row.posting_id = data["postingId"]


class TestADecisionKeepsItsAd:
    def test_a_decision_keeps_its_ad_trimmed_as_fit_score_trims(self, api):
        limit = wera().job_description_limit
        set_job("job-fernhill-mle", descriptionMd="x" * (limit + 500))
        api.ok("POST", "/jobs/job-fernhill-mle/decision", {"action": "snooze", "days": 1})
        assert last_decision().ad == "x" * limit

    def test_a_decision_keeps_its_posting_id(self, api):
        set_job("job-fernhill-mle", postingId=4242)
        api.ok("POST", "/jobs/job-fernhill-mle/decision", {"action": "snooze", "days": 1})
        assert last_decision().posting_id == 4242

    def test_a_decision_on_a_job_with_no_description_stores_none(self, api):
        set_job("job-fernhill-mle", descriptionMd=None)
        api.ok("POST", "/jobs/job-fernhill-mle/decision", {"action": "snooze", "days": 1})
        assert last_decision().ad is None
