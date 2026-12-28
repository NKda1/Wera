"""M34 (9 Dec): one account matched against the corpus — what it saves, when its watermark moves, and how
the watchlist run, shadow mode and a change of "where" or titles behave with it.

The demo account's profile is the seed's: AI, Graduate Software, ML and Backend Engineer; London, Berlin
and the rest; graduate to entry level, "Senior" excluded, the last 7 days.
"""

from datetime import date

import pytest
from sqlalchemy import select

from wera_agent import clock
from wera_agent.db.models import IntakeRunRow, JobRow, PostingRow
from wera_agent.db.session import transaction
from wera_agent.domain import filters
from wera_agent.graphs import intake
from wera_agent.match import compare, queue
from wera_agent.match import run as matching
from wera_agent.services import companies as watchlist
from wera_agent.services.store import Store, get_kv
from wera_agent.sources.ats_feeds import FeedResult
from wera_agent.tenancy import LOCAL

from .matcher_corpus import HOUR, feed, posting, store

TOKEN = "corpusco"


def corpus_postings(token: str = TOKEN) -> list:
    return [
        posting("Graduate Software Engineer", token=token, job_id="kept-1"),
        posting("ML Engineer", token=token, job_id="kept-2", city="Berlin", country="DE"),
        posting("Graduate Data Engineer", token=token, job_id="near-1"),  # one shared word, and early-career
        posting("Account Executive", token=token, job_id="off-1"),  # not their kind of job
        posting("Senior Software Engineer", token=token, job_id="excluded-1"),  # an excluded word
        posting("Graduate Software Engineer", token=token, job_id="away-1", city="Tokyo", country="JP"),
    ]


@pytest.fixture
def corpus_mode(client):
    with transaction() as session:
        matching.set_mode(session, matching.CORPUS)


def matched_rows() -> list[JobRow]:
    with transaction() as session:
        return list(session.scalars(select(JobRow).where(JobRow.posting_id.is_not(None))).all())


def by_job_id(rows: list[JobRow]) -> dict[str, JobRow]:
    return {r.dedupe_key.rsplit(":", 1)[1]: r for r in rows}


def watermark():
    with transaction() as session:
        return queue.watermark(session, LOCAL)


class TestTheMode:
    def test_every_account_is_on_the_corpus_as_shipped(self):
        """21 Dec: the shipped config (the suite pins both off in `conftest.isolated`)."""
        from wera_agent.config import WeraConfig, _load

        shipped = WeraConfig.model_validate(_load("wera.yaml"))
        assert shipped.matcher.mode == "corpus" and shipped.search.corpus_first is True

    def test_legacy_unless_the_account_or_the_platform_says_otherwise(self, client, monkeypatch):
        with transaction() as session:
            assert matching.mode_for(session) == "legacy"
            matching.set_mode(session, "shadow")
            assert matching.mode_for(session) == "shadow"
            matching.set_mode(session, None)
            assert matching.mode_for(session) == "legacy"
            with pytest.raises(ValueError):
                matching.set_mode(session, "sideways")


class TestAQuietPass:
    def test_it_saves_what_is_kept_and_the_near_misses_each_with_its_posting(self, corpus_mode):
        keys = store(corpus_postings())
        summary = matching.run_account()
        rows = by_job_id(matched_rows())
        assert set(rows) == {"kept-1", "kept-2", "near-1"}
        assert rows["near-1"].status == "hidden" and rows["near-1"].data["hiddenReason"].startswith(filters.NEAR_MISS)
        assert {rows["kept-1"].status, rows["kept-2"].status} <= {"new", "shortlisted", "hidden"}
        for job_id, row in rows.items():
            assert row.posting_id == keys[f"ats:greenhouse:{TOKEN}:{job_id}"]
        # The rest stay in the corpus only: no row for them at all.
        with transaction() as session:
            saved = set(session.scalars(select(JobRow.dedupe_key)).all())
        assert not {f"ats:greenhouse:{TOKEN}:{j}" for j in ("off-1", "excluded-1", "away-1")} & saved
        assert summary.new == 3 and summary.read == 6

    def test_the_watermark_moves_only_after_the_pass_is_saved(self, corpus_mode, monkeypatch):
        store(corpus_postings())

        def broken(*_a, **_k):
            raise RuntimeError("the database went away")

        monkeypatch.setattr(intake, "judge", broken)
        with pytest.raises(RuntimeError):
            matching.run_account()
        assert watermark() is None and matched_rows() == []

        monkeypatch.undo()
        matching.run_account()
        with transaction() as session:
            last = session.scalars(select(PostingRow).order_by(PostingRow.changed_at.desc(), PostingRow.id.desc())).first()
        assert watermark() == matching.Mark(last.changed_at, last.id)
        # Nothing new since: the next pass reads nothing and saves nothing more.
        again = matching.run_account()
        assert again.read == 0 and again.new == 0

    def test_new_postings_after_the_watermark_are_matched_on_the_next_pass(self, corpus_mode):
        store(corpus_postings(), at=clock.now_ms() - 3 * HOUR)
        matching.run_account()
        store([posting("AI Engineer", token=TOKEN, job_id="later-1")], at=clock.now_ms() - HOUR)
        later = matching.run_account()
        assert later.read == 1 and later.new == 1
        assert "later-1" in by_job_id(matched_rows())

    def test_a_job_whose_posting_closed_is_closed(self, corpus_mode):
        jobs = corpus_postings()
        store(jobs, at=clock.now_ms() - 3 * HOUR)
        matching.run_account()
        # A complete snapshot of the board without kept-1: the corpus closes it, and the next pass closes the job.
        store([j for j in jobs if not j.dedupe_key.endswith(":kept-1")], at=clock.now_ms() - 2 * HOUR, close_missing=True)
        summary = matching.run_account()
        assert summary.closed == 1
        assert by_job_id(matched_rows())["kept-1"].status == "closed"


class TestKeepHidden:
    def test_only_near_misses_and_jobs_with_no_posting_are_saved_hidden(self, client):
        jobs = [
            posting("Graduate Software Engineer", token=TOKEN, job_id="kept-1"),
            posting("Graduate Data Engineer", token=TOKEN, job_id="near-1"),
            posting("Account Executive", token=TOKEN, job_id="off-1"),
            posting("Account Manager", token=TOKEN, job_id="alert-1"),  # stands for an alert's job: no posting
        ]
        posting_ids = {j.id: n for n, j in enumerate(jobs[:3], start=100)}
        intake.judge(jobs, now=clock.now_ms(), limit=0, keep_hidden=False, posting_ids=posting_ids)
        with transaction() as session:
            rows = {
                r.dedupe_key.rsplit(":", 1)[1]: r for r in session.scalars(select(JobRow).where(JobRow.company == "Corpusco"))
            }
        assert set(rows) == {"kept-1", "near-1", "alert-1"}
        assert rows["kept-1"].posting_id == 100 and rows["near-1"].posting_id == 101 and rows["alert-1"].posting_id is None

    def test_a_hidden_job_from_an_alert_email_is_still_saved_without_the_corpus(self, client):
        """20 Dec (Phase 2 review): an alert email is read once. A job in it hidden for place or age would be
        gone for good if a pass without the corpus kept only near misses; a widened profile could never
        bring it back. A hidden board job is fetched again next pass, so that one may go."""
        from wera_agent.schemas.jobs import JobSource

        alert = posting("Account Manager", token=TOKEN, job_id="alert-1")
        alert = alert.model_copy(update={"sources": [JobSource(channel="email_alert", detail="inbox", seen_at=alert.first_seen)]})
        board = posting("Account Executive", token=TOKEN, job_id="off-1")
        intake.judge([alert, board], now=clock.now_ms(), limit=0, keep_hidden=False)
        with transaction() as session:
            saved = {r.dedupe_key.rsplit(":", 1)[1] for r in session.scalars(select(JobRow).where(JobRow.company == "Corpusco"))}
        assert saved == {"alert-1"}

    def test_legacy_judging_saves_every_hidden_job(self, client):
        jobs = [posting("Account Executive", token=TOKEN, job_id="off-1")]
        intake.judge(jobs, now=clock.now_ms(), limit=0)
        with transaction() as session:
            assert session.scalars(select(JobRow.status).where(JobRow.company == "Corpusco")).all() == ["hidden"]


class TestTheWatchlistRun:
    def test_a_run_reads_the_corpus_instead_of_the_boards(self, corpus_mode, monkeypatch):
        store(corpus_postings())

        def no_fetch(*_a, **_k):
            raise AssertionError("corpus mode fetches no board")

        monkeypatch.setattr(intake.ats_feeds, "fetch_all", no_fetch)
        monkeypatch.setattr(intake, "organisations", list)
        with transaction() as session:
            run_ids = Store(session).start_runs(["watchlist"], scheduled=True)
        summary = intake.run(["watchlist"], run_ids)
        assert set(by_job_id(matched_rows())) == {"kept-1", "kept-2", "near-1"}
        # 14 Dec: "new" is what reached the list — the near miss is saved, hidden, and not counted.
        assert summary["new_jobs"] == 2
        with transaction() as session:
            run = Store(session).get_run(run_ids["watchlist"])
            row = session.get(IntakeRunRow, run_ids["watchlist"])
            # Candidates: the three it keeps, and the excluded "Senior" title the filters hide.
            assert row.status == "succeeded" and row.new_jobs == 2 and row.results == 4
        assert any(step.message.startswith("Shared postings: 6 new since your last match") for step in run.log), run.log
        assert any("hidden posting(s) left in the shared corpus" in step.message for step in run.log), run.log
        assert watermark() is not None

    def test_a_cancelled_run_leaves_the_watermark_where_it_was(self, corpus_mode, monkeypatch):
        store(corpus_postings())
        monkeypatch.setattr(intake, "organisations", list)
        with transaction() as session:
            run_ids = Store(session).start_runs(["watchlist"], scheduled=True)

        def cancelled(*_a, **_k):
            raise intake.Cancelled

        monkeypatch.setattr(intake, "judge", cancelled)
        intake.run(["watchlist"], run_ids)
        assert watermark() is None and matched_rows() == []


class TestShadowMode:
    def test_it_runs_both_and_saves_nothing_the_matcher_found(self, client, monkeypatch):
        with transaction() as session:
            matching.set_mode(session, matching.SHADOW)
            acme = watchlist.Company(name="Acme", vendor="greenhouse", token="acme")
            watchlist.upsert_found(session, [acme], titles=[], countries=[], today=date(2026, 12, 1))
            watchlist.add_watches(session, [acme], cap=60, source=watchlist.SOURCE_MANUAL, today=date(2026, 12, 1))
        # The watched board, in the corpus and fetched; and another board only the corpus has.
        watched = [
            feed("Graduate Software Engineer", token="acme", job_id="a1"),
            feed("Account Executive", token="acme", job_id="a2"),
        ]
        store([posting(f.title, token="acme", job_id=f.ats.job_id) for f in watched])
        store([posting("ML Engineer", token="elsewhere", job_id="e1")])
        monkeypatch.setattr(
            intake.ats_feeds, "fetch_all", lambda *_a, **_k: FeedResult(jobs=watched, answered={"greenhouse:acme"})
        )
        monkeypatch.setattr(intake, "organisations", list)
        with transaction() as session:
            run_ids = Store(session).start_runs(["watchlist"], scheduled=True)
        intake.run(["watchlist"], run_ids)
        with transaction() as session:
            mine = JobRow.dedupe_key.like("ats:greenhouse:acme:%") | JobRow.dedupe_key.like("ats:greenhouse:elsewhere:%")
            saved = {r.dedupe_key: r for r in session.scalars(select(JobRow).where(mine))}
            shadow = get_kv(session, compare.SHADOW_KEY)
        # The legacy path saved what it kept, with no posting; nothing from the other board. 20 Dec (Phase 2):
        # not the hidden Account Executive any more — a pass without the corpus keeps only kept jobs and
        # near misses, as a corpus pass does (11,000+ hidden rows per account slowed every save).
        assert set(saved) == {"ats:greenhouse:acme:a1"}
        assert all(r.posting_id is None for r in saved.values())
        assert shadow["legacy"] == 1 and shadow["found"] == 1 and shadow["recall"] == 1.0 and shadow["extra"] == 1
        assert watermark() is None


class TestAChangeOfProfile:
    def save(self, **over):
        with transaction() as session:
            store_ = Store(session)
            store_.put_profile(store_.get_profile().model_copy(update=over))
            return store_.where_change

    def test_a_where_change_matches_the_corpus_again(self, corpus_mode):
        self.save(locations=["London"])
        store(corpus_postings())
        matching.run_account()
        assert "kept-2" not in by_job_id(matched_rows())  # Berlin isn't in the search yet
        change = self.save(locations=["London", "Berlin"])
        assert change is not None and change.shown >= 1
        rows = by_job_id(matched_rows())
        assert rows["kept-2"].status == "new"

    def test_it_brings_back_a_saved_job_the_corpus_holds(self, corpus_mode):
        """A job the per-account watchlist saved hidden for its place, before the corpus: the re-match finds
        it by its key, brings it back, and gives it its posting."""
        self.save(locations=["London"])
        berlin = posting("ML Engineer", token=TOKEN, job_id="kept-2", city="Berlin", country="DE")
        keys = store([berlin.model_copy(deep=True)])
        with transaction() as session:
            berlin.status, berlin.hidden_reason = "hidden", f"{filters.ELSEWHERE}: Berlin"
            Store(session).upsert_jobs([berlin])
        change = self.save(locations=["London", "Berlin"])
        # It, and the seed's own Berlin jobs the first save hid (no posting stands behind those).
        assert change.shown >= 1
        row = by_job_id(matched_rows())["kept-2"]
        assert row.status == "new", row.data.get("hiddenReason")
        assert row.posting_id == keys[f"ats:greenhouse:{TOKEN}:kept-2"]

    def test_a_titles_change_matches_the_corpus_again_too(self, corpus_mode):
        store([posting("Data Analyst", token=TOKEN, job_id="analyst-1")])
        matching.run_account()
        assert "analyst-1" not in by_job_id(matched_rows())
        with transaction() as session:
            titles = Store(session).get_profile().titles
        change = self.save(titles=[*titles, "Data Analyst"])
        assert change is not None and change.shown == 1
        assert by_job_id(matched_rows())["analyst-1"].status == "new"

    def test_another_rule_change_forgets_the_watermark(self, corpus_mode):
        store(corpus_postings())
        matching.run_account()
        assert watermark() is not None
        self.save(exclude=["Senior", "Staff"])
        assert watermark() is None

    def test_in_legacy_mode_a_where_change_never_reads_the_corpus(self, client):
        store(corpus_postings())
        self.save(locations=["London", "Berlin", "Tokyo"])
        assert matched_rows() == []


class TestCompare:
    def test_it_finds_everything_the_watchlist_would_and_says_what_it_adds(self, client):
        with transaction() as session:
            acme = watchlist.Company(name="Acme", vendor="greenhouse", token="acme")
            watchlist.upsert_found(session, [acme], titles=[], countries=[], today=date(2026, 12, 1))
            watchlist.add_watches(session, [acme], cap=60, source=watchlist.SOURCE_MANUAL, today=date(2026, 12, 1))
        store(corpus_postings("acme"))
        store([posting("AI Engineer", token="elsewhere", job_id="e1")])
        got = compare.compare()
        assert got.watched_postings == 6 and got.legacy == 3
        assert got.recall == 1.0 and got.missed == []
        assert got.extra == 1  # the AI Engineer job on a board the account doesn't watch
