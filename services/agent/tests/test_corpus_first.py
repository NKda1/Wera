"""M35 (13 Dec): corpus-first search. With `search.corpus_first` (or an account's own `corpusFirst`), a
search judges the account's matches in the shared corpus first, and asks the job APIs, Serper and
Firecrawl only when that leaves it short of `surface.min`. Off, a search is what it was.

The search pipeline's own test world is reused (Serper from a table, fakeredis, no Firecrawl), with a
stand-in for scoring that also takes the corpus's arguments.
"""

import pytest
from sqlalchemy import update

from wera_agent import clock
from wera_agent.config import wera
from wera_agent.crawler import prewarm
from wera_agent.db.models import JobRow
from wera_agent.db.session import transaction
from wera_agent.graphs import intake, search_pipeline
from wera_agent.match import corpus_first
from wera_agent.nodes import strategist
from wera_agent.services.store import Store, save_job
from wera_agent.sources.firecrawl_search import SearchCaps

from .matcher_corpus import DAY, DESCRIPTION, posting, profile, store
from .test_search_pipeline import posting as board_posting
from .test_search_pipeline import world  # noqa: F401 — the fixture

TITLE = "Graduate Software Engineer"


def corpus(n: int, *, start: int = 0) -> dict[str, int]:
    """`n` postings the demo profile keeps, each at an employer of its own (so none collapse together)."""
    return store([posting(TITLE, token=f"corpco{i}", job_id=f"c{i}") for i in range(start, start + n)])


@pytest.fixture
def scoring(world, monkeypatch):  # noqa: F811 — the fixture imported above
    """Scoring replaced: each job judged is on the list. Records what each call was given."""
    calls: list[dict] = []

    def judge(jobs, *, now, run_ids, progress_from=0.0, progress_to=1.0, limit=None, only_these=False, **kw):
        world.events.append("score")
        taken = list(jobs)[: limit if limit is not None else None]
        calls.append({"jobs": list(jobs), "limit": limit, "only_these": only_these, **kw})
        ids = {j.id for j in taken}
        return intake.Judged(surfaced=len(taken), new_ids=ids, visible_new=ids)

    monkeypatch.setattr(intake, "judge", judge)
    return calls


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(wera().search, "corpus_first", True)


def run(mode: str = "search"):
    return search_pipeline.run({}, now=clock.now_ms(), caps=SearchCaps(), mode=mode)


def no_apis(monkeypatch, world):  # noqa: F811
    def asked(*_a, **_k):
        world.events.append("apis")
        return strategist.FeedDiscovery()

    monkeypatch.setattr(search_pipeline.strategist, "discover_feeds", asked)


class TestTheSwitch:
    def test_the_accounts_own_switch_wins_over_the_platforms(self, client, monkeypatch):
        with transaction() as session:
            assert corpus_first.enabled(session) is False
            corpus_first.set_enabled(session, True)
            assert corpus_first.enabled(session) is True
            monkeypatch.setattr(wera().search, "corpus_first", True)
            corpus_first.set_enabled(session, False)
            assert corpus_first.enabled(session) is False
            corpus_first.set_enabled(session, None)
            assert corpus_first.enabled(session) is True


class TestEnoughInTheCorpus:
    def test_the_surface_fills_from_the_corpus_and_nothing_else_is_asked(self, world, scoring, on, monkeypatch):  # noqa: F811
        no_apis(monkeypatch, world)
        world.answers({1: [board_posting(i) for i in range(10)]})
        keys = corpus(10)
        out = run()
        assert out.surfaced == 10 >= wera().surface.min
        assert "apis" not in world.events and "discover" not in world.events and world.read == []
        assert world.serper is None or world.serper.asked == []
        (call,) = scoring
        assert call["only_these"] is True and call["keep_hidden"] is False
        assert {call["posting_ids"][j.id] for j in call["jobs"]} == set(keys.values())
        assert out.corpus["matched"] == 10 and out.corpus["surfaced"] == 10 and "took_ms" in out.corpus
        assert not out.short and not any(code == "FEWER_THAN_8" for code, _ in out.errors)


class TestShortInTheCorpus:
    def test_the_job_apis_and_google_top_it_up(self, world, scoring, on, monkeypatch):  # noqa: F811
        no_apis(monkeypatch, world)
        monkeypatch.setattr(search_pipeline.feeds, "skipped", lambda f, **_k: None if f == "reed" else "off")
        world.answers({1: [board_posting(i) for i in range(6)]})
        corpus(3)
        out = run()
        order = list(dict.fromkeys(e for e in world.events if e in ("score", "apis", "discover")))
        assert order == ["score", "apis", "discover"]
        assert out.corpus["surfaced"] == 3 and out.surfaced == 9 and out.tiers == [1]
        assert all(j.ats is not None for j in scoring[0]["jobs"])

    def test_an_empty_corpus_goes_straight_on(self, world, scoring, on):  # noqa: F811
        world.answers({1: [board_posting(i) for i in range(10)]})
        out = run()
        assert out.corpus["matched"] == 0 and out.surfaced == 10 and out.tiers == [1]


class TestOff:
    def test_a_search_never_reads_the_corpus(self, world, scoring):  # noqa: F811
        world.answers({1: [board_posting(i) for i in range(10)]})
        corpus(10)
        out = run()
        assert out.corpus == {}
        assert all(j.ats is None for call in scoring for j in call["jobs"])
        assert out.tiers == [1]


class TestWhatTheCorpusOffers:
    def test_jobs_the_account_has_and_old_postings_are_left_out(self, client):
        keys = corpus(4)
        with transaction() as session:
            have = posting(TITLE, token="corpco0", job_id="c0")
            save_job(session, have)
            session.flush()
            session.execute(update(JobRow).where(JobRow.id == have.id).values(posting_id=keys[have.dedupe_key]))
        old_at = clock.now_ms() - 30 * DAY
        store([posting(TITLE, token="oldco", job_id="old", posted_days_ago=None)], at=old_at)
        with transaction() as session:
            found = corpus_first.collect(session, profile(locations=["London"], countries=["GB"]), clock.now_ms())
        assert found.matched == 4 and found.known == 1
        assert {j.dedupe_key for j in found.jobs} == set(keys) - {have.dedupe_key}
        assert all(found.posting_ids[j.id] == keys[j.dedupe_key] for j in found.jobs)

    def test_at_most_corpus_max_best_match_first(self, client, monkeypatch):
        store([posting(TITLE, token=f"rankco{i}", job_id=f"r{i}", description=f"Marker{i}. {DESCRIPTION}") for i in range(5)])
        monkeypatch.setattr(wera().search, "corpus_max", 2)

        def rank(items):  # the CV ranker: rankco3's posting is the best match, rankco1's the next
            return [{"Marker3.": 2.0, "Marker1.": 1.0}.get(snippet.split()[0], 0.0) for _title, snippet in items]

        with transaction() as session:
            found = corpus_first.collect(session, profile(), clock.now_ms(), rank=rank)
        assert [j.company for j in found.jobs] == ["Rankco3", "Rankco1"]

    def test_the_run_log_line_says_what_happened(self):
        found = corpus_first.Found(read=1200, matched=12, known=2, jobs=[None] * 10)  # type: ignore[list-item]
        judged = intake.Judged(surfaced=9)
        line = search_pipeline._corpus_note(found, judged, enough=True, stops=False, surface_min=8, read_ms=2100)
        assert "1200 postings" in line and "12 for your titles" in line and "2 already yours" in line and "9 on your list" in line
        assert "no job API" in line
        short = search_pipeline._corpus_note(
            found, intake.Judged(surfaced=3), enough=False, stops=False, surface_min=8, read_ms=5
        )
        assert "short of 8" in short


class TestOneAskSelection:
    def test_the_prewarm_asks_what_a_search_asks(self, client, monkeypatch):
        monkeypatch.setenv("SERPER_API_KEY", "k")
        from wera_agent.settings import get_settings

        get_settings.cache_clear()
        with transaction() as session:
            prof = Store(session).get_profile()
        countries = prewarm.harvest.countries_of(prof)
        titles = list(dict.fromkeys(t.strip() for t in prof.titles if t.strip()))
        _whys, asks = strategist.feed_asks(titles, countries, prof, person=None, snippets=True)
        from datetime import UTC, datetime

        searched = prewarm.searches_for(prof, at=datetime.now(UTC))
        expected = [(f, q) for f, q in asks if f not in prewarm.NOT_PREWARMED]
        assert [f for f, _l, _s in searched] == [f for f, _q in expected]
        assert all(q.title in label for (_f, label, _s), (_g, q) in zip(searched, expected, strict=True))
