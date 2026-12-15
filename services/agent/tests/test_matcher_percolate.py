"""M34 (9 Dec): the percolator's candidates hold everything the filters keep or call a near miss.

The decision stays with `filters.apply`; the percolator only has to hand it a superset, cheaply. So
the property is checked on a corpus made to sit on every edge of the title, place and age rules —
word subsets, near misses (two shared words, or one and an early-career word), titles with no words
left, places named by city, by country, by an area, unplaced or remote, and dates either side of the
recency window — for profiles that differ in each, with the title-meaning rule off (the demo) and on
(a stand-in embedder). The word stage is also checked to agree with the filters exactly.
"""

import itertools

import numpy as np
import pytest

from wera_agent import clock
from wera_agent.crawler.embed import to_bytes
from wera_agent.db.models import PostingRow
from wera_agent.db.session import transaction
from wera_agent.domain import filters
from wera_agent.match import percolate
from wera_agent.match.percolate import Account, Mark
from wera_agent.match.run import is_near_miss
from wera_agent.schemas.profile import SearchProfile

from .matcher_corpus import HOUR, all_jobs, ids, posting, profile, store, use_meaning

TITLES = [
    "Software Engineer",
    "Senior Software Engineer, Payments",
    "Graduate Software Developer",
    "Software Engineer II (Python)",
    "Sales Engineer",
    "Graduate Data Engineer",
    "Data Engineer",
    "Data Analyst",
    "Junior Data Analyst",
    "Account Executive",
    "Engineering Manager",
    "Machine Learning Engineer",
    "ML Engineer, Graduate",
    "AI Engineer",
    "Graduate",
    "Intern",
    "Financial Analyst",
    "Commercial Finance Analyst",
    "Treasury Analyst",
    "Equity Research Analyst",
    "Staff Nurse",
    "Registered Nurse - Graduate Programme",
    "Backend Engineer",
    "Platform Engineer (Remote)",
    "Head of Data",
]
PLACES = [
    {"city": "London", "country": "GB"},
    {"city": "Manchester", "country": "GB"},
    {"city": "Zürich", "country": "CH"},
    {"city": "Berlin", "country": "DE"},
    {"city": "New York", "country": "US"},
    {"city": "Shoreditch", "country": None, "raw": "Shoreditch"},
    {"city": None, "country": None, "raw": "Hybrid"},
    {"city": "New York", "country": "US", "raw": "New York, US; London, UK"},
    {"city": "Toronto", "country": "CA", "remote": "remote"},
    {"city": None, "country": None, "raw": "Somewhere Unheard Of"},
]
AGES = [0.5, 5, 10, 30, None]

PROFILES = {
    "software, London": profile(titles=["Software Engineer", "Backend Engineer"], locations=["London"]),
    "data, GB first": profile(titles=["Data Engineer"], countries=["GB"], locations=["London"], city_scope="first"),
    "data, GB only London": profile(titles=["Data Engineer"], countries=["GB"], locations=["London"], city_scope="only"),
    "finance, anywhere, 7d": profile(titles=["Financial Analyst"], recency="7d"),
    "ml, CH and DE, remote only": profile(titles=["ML Engineer", "AI Engineer"], countries=["CH", "DE"], remote="remote_only"),
    "nurse, no remote": profile(titles=["Nurse"], countries=["GB"], remote="no_remote"),
    "levels only": profile(titles=["Graduate"], seniority=["graduate"]),
    "senior software, 24h": profile(titles=["Software Engineer"], seniority=["senior"], recency="24h"),
}


@pytest.fixture
def corpus(migrated):
    jobs = []
    for n, (title, place, age) in enumerate(itertools.product(TITLES, PLACES, AGES)):
        jobs.append(posting(title, token=f"board{n % 7}", job_id=f"j{n}", posted_days_ago=age, **place))
    store(jobs)
    return ids()


def legacy(wanted: SearchProfile) -> set[str]:
    """What the per-account watchlist kept or called a near miss, by key: `filters.apply` on every posting."""
    jobs = all_jobs()
    kept, hidden = filters.apply(jobs, wanted, clock.now_ms())
    return {j.dedupe_key for j in [*kept, *hidden] if j.status != "hidden" or is_near_miss(j)}


def candidates(wanted: SearchProfile, keys: dict[str, int], **account) -> set[str]:
    by_id = {v: k for k, v in keys.items()}
    with transaction() as session:
        found = percolate.percolate(session, [Account("someone", wanted, **account)], now=clock.now_ms())
    return {by_id[i] for i in found.candidates["someone"]}


class TestTheSuperset:
    @pytest.mark.parametrize("name", list(PROFILES))
    def test_by_words_alone_as_in_the_demo(self, corpus, name):
        wanted = legacy(PROFILES[name])
        found = candidates(PROFILES[name], corpus)
        assert wanted <= found, sorted(wanted - found)
        # And it is a cut, not the whole corpus: the place, age and title rules took something away.
        assert len(found) < len(corpus)

    @pytest.mark.parametrize("name", list(PROFILES))
    def test_with_title_meaning(self, corpus, name, monkeypatch):
        use_meaning(monkeypatch)
        wanted = legacy(PROFILES[name])
        found = candidates(PROFILES[name], corpus)
        assert wanted <= found, sorted(wanted - found)

    def test_meaning_brings_in_what_words_dont(self, corpus, monkeypatch):
        """ "Commercial Finance Analyst" shares one word with "Financial Analyst" and none of the early
        ones: only the title-meaning rule keeps it, and the percolator has to hand it over."""
        finance = PROFILES["finance, anywhere, 7d"]
        words_only = candidates(finance, corpus)
        use_meaning(monkeypatch)
        wanted = legacy(finance)
        commercial = {k for k in wanted if k not in words_only}
        assert commercial, "the stand-in embedder should keep something the word rule doesn't"
        assert commercial <= candidates(finance, corpus)

    def test_several_accounts_at_once_get_what_each_would_alone(self, corpus):
        accounts = [Account(name, one) for name, one in PROFILES.items()]
        with transaction() as session:
            together = percolate.percolate(session, accounts, now=clock.now_ms())
            alone = {a.id: percolate.percolate(session, [a], now=clock.now_ms()).candidates[a.id] for a in accounts}
        assert {k: set(v) for k, v in together.candidates.items()} == {k: set(v) for k, v in alone.items()}


class TestTheWordStage:
    def test_it_agrees_with_the_filters_title_rule_exactly(self):
        """The numpy word and near-miss masks are the filters' own rules, title by title."""
        profiles = list(PROFILES.values())
        words = percolate._Words([[t.strip() for t in p.titles if t.strip()] for p in profiles])
        mask = words.mask(TITLES)
        for i, title in enumerate(TITLES):
            for a, one in enumerate(profiles):
                expected = (
                    filters.matches_a_target(title, one.titles)
                    or filters.near_miss(title, one)
                    or not filters.title_tokens(title)
                )
                assert bool(mask[i, a]) == expected, (title, one.titles)

    def test_an_account_with_no_titles_keeps_to_the_boards_it_watches(self, corpus):
        bare = profile(titles=[])
        found = candidates(bare, corpus, watched=frozenset({("greenhouse", "board3")}))
        assert found and all(":board3:" in key for key in found)
        assert candidates(bare, corpus) == set()


class TestWhatIsRead:
    def test_only_postings_past_the_watermark(self, migrated):
        now = clock.now_ms()
        store([posting("Software Engineer", job_id="old")], at=now - 3 * HOUR)
        store([posting("Software Engineer", job_id="new")], at=now - HOUR)
        keys = ids()
        software = PROFILES["software, London"]
        with transaction() as session:
            everything = percolate.percolate(session, [Account("a", software)], now=now)
            old = session.get(PostingRow, keys["ats:greenhouse:acme:old"])
            since = Mark(old.changed_at, old.id)
            later = percolate.percolate(session, [Account("a", software, since=since)], now=now)
            newest = session.get(PostingRow, keys["ats:greenhouse:acme:new"]).changed_at
        assert len(everything.candidates["a"]) == 2
        assert later.candidates["a"] == [keys["ats:greenhouse:acme:new"]]
        assert later.mark == Mark(newest, keys["ats:greenhouse:acme:new"])

    def test_postings_newer_than_the_lag_wait_for_the_next_pass(self, migrated):
        now = clock.now_ms()
        store([posting("Software Engineer", job_id="just-now")], at=now - 10_000)
        with transaction() as session:
            found = percolate.percolate(session, [Account("a", PROFILES["software, London"])], now=now)
        assert found.candidates["a"] == [] and found.mark is None

    def test_closed_postings_are_never_candidates(self, migrated):
        now = clock.now_ms()
        store([posting("Software Engineer", job_id="a"), posting("Software Engineer", job_id="b")], at=now - 3 * HOUR)
        store([posting("Software Engineer", job_id="a")], at=now - 2 * HOUR, close_missing=True)  # b has gone
        with transaction() as session:
            found = percolate.percolate(session, [Account("a", PROFILES["software, London"])], now=now)
        assert found.candidates["a"] == [ids()["ats:greenhouse:acme:a"]]

    def test_watched_boards_come_first(self, migrated):
        now = clock.now_ms()
        store([posting("Software Engineer", token="other", job_id="x")], at=now - 2 * HOUR)
        store([posting("Software Engineer", token="mine", job_id="y")], at=now - 3 * HOUR)
        keys = ids()
        with transaction() as session:
            found = percolate.percolate(
                session, [Account("a", PROFILES["software, London"], watched=frozenset({("greenhouse", "mine")}))], now=now
            )
        assert found.candidates["a"] == [keys["ats:greenhouse:mine:y"], keys["ats:greenhouse:other:x"]]

    def test_a_stored_title_vector_of_the_same_model_is_used(self, migrated, monkeypatch):
        """The crawler's `title_vec` stands in for embedding the title again, when the same model made it."""
        model = use_meaning(monkeypatch)
        store([posting("Zebra Keeper", job_id="z")])
        finance = profile(titles=["Financial Analyst"], locations=["London"])
        target = model.embed(["Financial Analyst"])[0]
        with transaction() as session:
            row = session.get(PostingRow, ids()["ats:greenhouse:acme:z"])
            row.title_vec, row.embed_model = to_bytes(target), percolate._model_name(model)
        with transaction() as session:
            found = percolate.percolate(session, [Account("a", finance)], now=clock.now_ms())
        assert found.candidates["a"] == [ids()["ats:greenhouse:acme:z"]]
        assert np.allclose(
            percolate._vectors[(percolate._model_name(model), "Zebra Keeper")], target / np.linalg.norm(target), atol=1e-3
        )


class TestAFeedPostingOpenToSeveralCountries:
    def test_it_is_a_candidate_wherever_the_filters_would_keep_it(self, migrated):
        """M35's Himalayas harvest: a remote posting open to several countries has no `country`, and the
        countries in its place text. The place rule is the filters' own, so it is a candidate exactly where
        `location_verdict` keeps it — for each listed country, and for anyone who'll take remote."""
        from wera_agent.config import MatcherConfig
        from wera_agent.crawler import snapshot
        from wera_agent.domain import dedupe

        job = posting(
            "Software Engineer",
            token="feed",
            job_id="h1",
            city=None,
            country=None,
            raw="Remote: United Kingdom, Germany, Canada",
            remote="remote",
        )
        with transaction() as session:
            snapshot.upsert(
                session,
                "himalayas",
                None,
                {dedupe.key_for(job): job},
                now_ms=clock.now_ms() - HOUR,
                close_missing=False,
                source_kind=snapshot.SOURCE_FEED,
            )
        feeds = MatcherConfig(source_kinds=["ats", "feed"])
        for wanted, expected in [
            (profile(countries=["GB"]), True),
            (profile(countries=["DE"], remote="remote_only"), True),
            (profile(countries=["FR"]), True),  # remote, and the profile takes remote
            (profile(countries=["GB"], remote="no_remote"), False),
        ]:
            with transaction() as session:
                found = percolate.percolate(session, [Account("a", wanted)], now=clock.now_ms(), config=feeds)
            assert bool(found.candidates["a"]) is expected, wanted
            assert (filters.location_verdict(all_jobs()[0], wanted)[0] is None) is expected
        with transaction() as session:  # employer boards only, by default
            assert percolate.percolate(session, [Account("a", profile(countries=["GB"]))], now=clock.now_ms()).read == 0
