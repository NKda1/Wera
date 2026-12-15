"""M37 (13 Dec): the clean-up after the corpus.

* the 07:20 sweep reads a job's corpus posting (`postings.closed_at`) instead of fetching its board,
  and fetches only the boards the corpus can't speak for;
* `wera jobs prune-hidden` never deletes a row someone touched, applied to, decided on, scored above
  the bar, or a near miss;
* `wera jobs backfill-postings` ties saved jobs to their postings by key.
"""

import pytest
from sqlalchemy import select, update

from wera_agent import clock
from wera_agent.clock import iso
from wera_agent.config import wera
from wera_agent.db.models import ApplicationRow, CompanyRow, DecisionRow, FitReportRow, JobRow, JobSignalRow
from wera_agent.db.session import owned, transaction
from wera_agent.domain import filters
from wera_agent.graphs import recheck
from wera_agent.schemas.jobs import FitEvidence, Job
from wera_agent.services import cleanup
from wera_agent.services.store import Store, save_job
from wera_agent.sources import ats_feeds
from wera_agent.sources.ats_feeds import FeedResult
from wera_agent.tenancy import LOCAL

from .matcher_corpus import DAY, HOUR, posting, store

TOKEN = "sweepco"


def save(job: Job, *, posting_id: int | None = None, evidence: FitEvidence | None = None) -> None:
    with transaction() as session:
        save_job(session, job, evidence, created_at=job.first_seen, cv_version=1 if evidence else None)
        session.flush()
        if posting_id is not None:
            session.execute(update(JobRow).where(JobRow.id == job.id).values(posting_id=posting_id))


def board(token: str = TOKEN, *, checked_hours_ago: float = 1, crawled: bool = True, status: str = "ok") -> None:
    now = clock.now_ms()
    with transaction() as session:
        session.add(
            CompanyRow(
                vendor="greenhouse",
                token=token,
                name=token.title(),
                role_families=[],
                countries=[],
                source="discovery",
                enabled=True,
                consecutive_failures=0,
                last_checked_at=iso(now - int(checked_hours_ago * HOUR)),
                last_status=status,
                next_due_at=iso(now + HOUR) if crawled else None,
            )
        )


def status_of(job_id: str) -> str:
    with transaction() as session:
        return owned(session, JobRow, job_id).status


@pytest.fixture
def fetched(monkeypatch) -> list[str]:
    """The boards the sweep fetched; each answers with nothing listed, so a job asked about is gone."""
    asked: list[str] = []

    def fetch(boards, *, limit, redis=None):
        boards = list(dict.fromkeys(boards))
        asked.extend(boards)
        return FeedResult(answered=set(boards))

    monkeypatch.setattr(ats_feeds, "fetch_boards", fetch)
    return asked


@pytest.fixture
def from_corpus(monkeypatch):
    monkeypatch.setattr(wera().lifecycle, "from_corpus", True)


class TestTheSweepReadsTheCorpus:
    def sweep(self) -> dict[str, int]:
        summary = {"checked": 0, "closed": 0, "confirmed": 0, "unconfirmed": 0, "archived": 0, "from_corpus": 0}
        summary["closed"] = recheck._by_feed(clock.now_ms(), 40, summary)
        return summary

    def test_closed_and_open_postings_answer_and_only_the_rest_is_fetched(self, client, fetched, from_corpus):
        still = posting("Graduate Software Engineer", token=TOKEN, job_id="still-open")
        gone = posting("Graduate Data Engineer", token=TOKEN, job_id="now-closed")
        elsewhere = posting("ML Engineer", token="othercorp", job_id="not-crawled")
        keys = store([still, gone, elsewhere])
        # The board lists only `still` now: the corpus closes `gone`.
        store([still], close_missing=True, at=clock.now_ms() - HOUR // 2)
        board(TOKEN)
        board("othercorp", crawled=False)  # read only by a watchlist: the corpus can't vouch for it
        save(still, posting_id=keys[still.dedupe_key])
        save(gone)  # saved before there was a posting_id: matched by key
        save(elsewhere, posting_id=keys[elsewhere.dedupe_key])
        summary = self.sweep()
        # The seed's own boards are fetched too (none of them is in the corpus); this one isn't.
        assert "greenhouse:othercorp" in fetched and f"greenhouse:{TOKEN}" not in fetched
        assert status_of(gone.id) == "closed" and status_of(still.id) != "closed"
        assert status_of(elsewhere.id) == "closed"  # fetched, and its board no longer lists it
        assert summary["from_corpus"] == 2 and summary["confirmed"] == 1
        with transaction() as session:
            assert Store(session)._job(owned(session, JobRow, still.id)).last_confirmed_at is not None

    def test_an_open_posting_on_a_board_not_read_lately_is_fetched(self, client, fetched, from_corpus):
        job = posting("Graduate Software Engineer", token=TOKEN, job_id="stale")
        keys = store([job])
        board(TOKEN, checked_hours_ago=wera().crawler.refresh.max_hours + 5)
        save(job, posting_id=keys[job.dedupe_key])
        self.sweep()
        assert f"greenhouse:{TOKEN}" in fetched

    def test_off_by_default_every_board_is_fetched(self, client, fetched):
        job = posting("Graduate Software Engineer", token=TOKEN, job_id="legacy")
        keys = store([job])
        board(TOKEN)
        save(job, posting_id=keys[job.dedupe_key])
        assert self.sweep()["from_corpus"] == 0
        assert f"greenhouse:{TOKEN}" in fetched


def hidden(job_id: str, *, reason: str = "Not one of your target titles", days_old: float = 30, **over) -> Job:
    when = iso(clock.now_ms() - int(days_old * DAY))
    job = posting(f"Account Executive {job_id}", token="prunecorp", job_id=job_id)
    return job.model_copy(
        update={"id": job_id, "status": "hidden", "hidden_reason": reason, "first_seen": when, "last_seen": when, **over}
    )


class TestPruneHidden:
    @pytest.fixture
    def rows(self, client, demo_jobs, monkeypatch):
        """One hidden row for each reason to keep it, and two nobody needs."""
        evidence = FitEvidence.model_validate(demo_jobs["shortlist"][0]["evidence"])
        save(hidden("plain"))
        save(hidden("under-bar", reason=filters.fit_below(2.0, 4)), evidence=evidence)
        save(hidden("near", reason=f"{filters.NEAR_MISS}: Graduate Data Engineer"))
        save(hidden("young", days_old=3))
        save(hidden("seen-lately", last_seen=iso(clock.now_ms() - DAY)))
        save(hidden("opened", seen_at=iso(clock.now_ms() - 20 * DAY)))
        save(hidden("applied"))
        save(hidden("decided"))
        save(hidden("signal"))
        save(hidden("scored"), evidence=evidence)
        now = iso(clock.now_ms())
        with transaction() as session:
            session.add(ApplicationRow(id="app-applied", job_id="applied", status="drafting", created_at=now))
            session.add(DecisionRow(job_id="decided", gate=1, decision="unhide", decided_at=now))
            session.add(
                JobSignalRow(key="k-signal", job_id="signal", title="x", company="y", source="saved", keywords=[], seen_at=now)
            )
            total = Store(session).scored(Store(session)._job(owned(session, JobRow, "scored"))).fit.total
        monkeypatch.setattr(wera().surface, "min_fit", max(total - 0.1, 0.1))  # the score clears the bar

    def test_a_dry_run_counts_and_deletes_nothing(self, rows):
        got = cleanup.prune_hidden(older_than_days=14, apply=False, account=LOCAL)
        assert got.deleted["Not one of your target titles"] >= 1 and got.deleted["scored under the bar"] >= 1
        for kept in (cleanup.NEAR_MISS, cleanup.SEEN_SINCE, cleanup.TOUCHED, cleanup.APPLIED, cleanup.DECIDED):
            assert got.kept[kept] >= 1, kept
        assert got.kept[cleanup.SIGNAL] >= 1 and got.kept[cleanup.SCORED] >= 1
        assert status_of("plain") == "hidden"

    def test_apply_deletes_only_the_rows_nobody_needs(self, rows):
        cleanup.prune_hidden(older_than_days=14, apply=True, account=LOCAL)
        with transaction() as session:
            left = set(session.scalars(select(JobRow.id)))
            scores = set(session.scalars(select(FitReportRow.job_id)))
        assert "plain" not in left and "under-bar" not in left and "under-bar" not in scores
        assert {"near", "young", "seen-lately", "opened", "applied", "decided", "signal", "scored"} <= left
        assert "scored" in scores

    def test_every_account_by_default(self, rows):
        got = cleanup.prune_hidden(older_than_days=14, apply=False)
        assert got.accounts >= 1 and got.deleted


class TestBackfillPostings:
    def test_jobs_get_the_id_of_the_posting_with_their_key(self, client):
        mine = posting("Graduate Software Engineer", token="fillco", job_id="has-posting")
        loose = posting("Graduate Software Engineer", token="fillco", job_id="no-posting")
        keys = store([mine])
        save(mine)
        save(loose)
        dry = cleanup.backfill_postings(apply=False)
        assert dry.by_account == {LOCAL: 1}
        with transaction() as session:
            assert owned(session, JobRow, mine.id).posting_id is None
        done = cleanup.backfill_postings(apply=True, account=LOCAL)
        assert done.total == 1
        with transaction() as session:
            assert owned(session, JobRow, mine.id).posting_id == keys[mine.dedupe_key]
            assert owned(session, JobRow, loose.id).posting_id is None
        assert cleanup.backfill_postings(apply=False).total == 0
