"""SRCH-26, 18 Nov: a search that balances itself, best match first.

On 18 Nov, 9 of the 16 jobs left on the list were one agency's London reposts through Reed, and a
country with weaker matches could get none of a search's reads. Now: the best match first, within a
floor for each ticked country; APIs, Google and Firecrawl each with a job; and the pool of public
postings shared by an industry, ranked against each reader's own CV. The per-source ceiling went on
20 Nov: reads are shared out by quality, not by site.
"""

import fakeredis
import pytest

from wera_agent.config import wera
from wera_agent.sources import firecrawl_search
from wera_agent.sources.firecrawl_search import FirecrawlSearch, SearchCaps, SearchOutcome
from wera_agent.sources.provider_guard import Guard
from wera_agent.sources.targets import Balance, Target, TargetQueue, floors_first, source_floor, source_of


def posting(n: int, *, country: str, via: str | None = None, title: str = "Software Engineer", query: str = "q") -> Target:
    return Target(
        f"https://example.com/{country}/{via or 'web'}/{n}",
        "example.com",
        "feed" if via else "open",
        query,
        n,
        title,
        "",
        None,
        via=via,
        country=country,
    )


@pytest.fixture
def r():
    return fakeredis.FakeRedis(decode_responses=True)


class TestTheShares:
    def test_each_ticked_country_gets_its_floor_even_with_weaker_matches(self):
        """The UK's matches are all better, but Switzerland still gets its share of the 12."""
        ordered = [*(posting(i, country="gb") for i in range(12)), *(posting(i, country="ch") for i in range(12))]
        balance = Balance(["ch", "gb"], per_run=12)
        chosen = balance.choose(ordered, 12)
        assert sum(t.country == "ch" for t in chosen) >= 6

    def test_one_site_still_takes_the_rest_with_its_better_matches(self):
        """20 Nov, reversing 18 Nov's 40% ceiling: "1 site could actually contain a lot of quality
        jobs". 23 Nov: each source gets its floor first (half of 12 between 3 sources: 2 each),
        and Reed's better matches take all the rest — no ceiling."""
        ordered = [
            *(posting(i, country="gb", via="reed") for i in range(12)),
            *(posting(i, country="gb") for i in range(10)),
            *(posting(i, country="gb", via="adzuna") for i in range(10)),
        ]
        chosen = Balance(["gb"], per_run=12, floor_share=0.5).choose(ordered, 12)
        assert sum(source_of(t) == "reed" for t in chosen) == 8
        assert sum(source_of(t) == "google" for t in chosen) == 2
        assert sum(source_of(t) == "adzuna" for t in chosen) == 2

    def test_the_country_floor_still_stands(self):
        """It is about places, not sites: the US's weaker matches still get their share."""
        ordered = [*(posting(i, country="gb", via="reed") for i in range(12)), *(posting(i, country="us") for i in range(6))]
        chosen = Balance(["gb", "us"], per_run=12).choose(ordered, 12)
        assert sum(t.country == "us" for t in chosen) == 6

    def test_one_country_and_one_source_is_plain_best_match(self):
        ordered = [posting(i, country="gb") for i in range(6)]
        assert Balance(["gb"], per_run=12).choose(ordered, 4) == ordered[:4]

    def test_google_is_one_source_and_each_api_its_own(self):
        """23 Nov: the open web, boards, hunted links and Firecrawl's stand-in search are one
        source, "google", for the floors; each job API is its own, by id."""
        assert source_of(posting(1, country="gb", query="firecrawl: site:x q")) == "google"
        assert source_of(posting(1, country="gb")) == "google"
        assert source_of(posting(1, country="gb", via="adzuna")) == "adzuna"

    def test_the_split_is_said(self):
        balance = Balance(["ch", "gb"], per_run=4)
        balance.choose([posting(1, country="gb", via="reed"), posting(2, country="ch")], 2)
        assert balance.split() in (
            "gb 1, ch 1 · reed 1, google 1",
            "ch 1, gb 1 · google 1, reed 1",
            "gb 1, ch 1 · google 1, reed 1",
            "ch 1, gb 1 · reed 1, google 1",
        )


class TestEachSourcesFloor:
    """23 Nov (run-224, US/CA): all 26 postings read were Himalayas', with 318 Adzuna, Jooble and
    Careerjet leads waiting. The user: each source with leads gets a guaranteed floor — about half
    the reads shared out evenly — and the rest go to the best match from anywhere. No ceilings."""

    SOURCES = ("himalayas", "adzuna", "jooble", "careerjet", None)

    def pool(self, strong: str = "himalayas", n: int = 20) -> list[Target]:
        """`strong`'s postings all better matches than the rest, then the others' in turn."""
        first = [posting(i, country="us", via=strong) for i in range(n)]
        rest = [posting(100 + i, country="us", via=v) for v in self.SOURCES if v != strong for i in range(n)]
        return [*first, *rest]

    def test_twenty_reads_and_five_sources_each_get_two_before_best_match(self):
        balance = Balance(["us"], per_run=20, floor_share=0.5)
        chosen = balance.choose(self.pool(), 20)
        counts = {s: sum(source_of(t) == s for t in chosen) for s in (v or "google" for v in self.SOURCES)}
        assert source_floor(20, 5, 0.5) == 2
        assert all(counts[s] >= 2 for s in counts), counts
        # The floors come first: the first ten reads are two from each source.
        firsts = [source_of(t) for t in chosen[:10]]
        assert all(firsts.count(s) == 2 for s in counts), firsts
        # And no ceiling: the strong source takes all the rest.
        assert counts["himalayas"] == 12 and balance.split() == "us 20 · himalayas 12, adzuna 2, jooble 2, careerjet 2, google 2"

    def test_it_holds_across_batches(self):
        """The pipeline takes a batch of six at a time: the floors span the search, not a batch."""
        balance = Balance(["us"], per_run=20, floor_share=0.5)
        left = self.pool()
        chosen: list[Target] = []
        while len(chosen) < 20:
            got = balance.choose(left, min(6, 20 - len(chosen)))
            chosen += got
            left = [t for t in left if t not in got]
        assert all(balance.by_source[s] >= 2 for s in ("adzuna", "jooble", "careerjet", "google")), balance.by_source
        assert balance.by_source["himalayas"] == 12

    def test_a_source_with_nothing_left_gives_its_share_up(self):
        ordered = [*(posting(i, country="us", via="himalayas") for i in range(20)), posting(1, country="us", via="reed")]
        balance = Balance(["us"], per_run=20, floor_share=0.5)
        chosen = balance.choose(ordered, 12)
        assert len(chosen) == 12 and balance.by_source == {"reed": 1, "himalayas": 11}
        assert chosen[0].via == "himalayas" and chosen[1].via == "reed"  # Reed's one, in its floor
        assert balance.short_sources() == [("reed", 1, 5)]
        assert balance.split().endswith("· reed 1 of 5, none left to read")

    def test_a_source_that_got_its_floor_is_not_short(self):
        balance = Balance(["us"], per_run=20, floor_share=0.5)
        balance.choose(self.pool(), 20)
        assert balance.short_sources() == [] and "none left" not in balance.split()

    def test_the_country_floors_still_win_first(self):
        """The US's floor is read first even though its only source is a weak one; within a
        country's turn its sources' floors come first."""
        ordered = [
            *(posting(i, country="ca", via="himalayas") for i in range(20)),
            *(posting(i, country="ca", via="adzuna") for i in range(20)),
            *(posting(i, country="us", via="jooble") for i in range(20)),
        ]
        balance = Balance(["ca", "us"], per_run=20, floor_share=0.5)
        balance.choose(ordered, 20)
        assert balance.by_country == {"ca": 10, "us": 10}
        assert balance.by_source["adzuna"] >= source_floor(20, 3, 0.5) == 3

    def test_the_floors_can_be_turned_off(self):
        ordered = [*(posting(i, country="gb", via="reed") for i in range(12)), *(posting(i, country="gb") for i in range(6))]
        assert Balance(["gb"], per_run=12, floor_share=0).choose(ordered, 12) == ordered[:12]


class TestPreviewReadsAreBalancedToo:
    """23 Nov: a short search's preview reads (`floors_first` with `source`) by the same floors."""

    def test_each_source_gets_its_floor_of_the_previews_from_its_good_ones(self):
        items = [
            *(("google", 0.99 - i / 100) for i in range(10)),
            ("adzuna", 0.86),
            ("careerjet", 0.77),
            ("jooble", 0.6),  # under the lookup bar: no floor for it
        ]
        order = floors_first(
            items, 24, ["gb"], lambda _x: "gb", floor_ok=lambda x: x[1] >= 0.72, limit=len(items), source=lambda x: x[0]
        )
        taken = [items[i][0] for i in order]
        assert taken[:3] == ["google", "adzuna", "careerjet"]
        assert taken[-1] == "jooble"  # it waits for the best match, after every better one

    def test_without_a_source_it_is_the_country_rule_as_before(self):
        items = [("gb", 0.9), ("gb", 0.8), ("ch", 0.5)]
        assert floors_first(items, 2, ["gb", "ch"], lambda x: x[0]) == [0, 2]


class TestACountryThatRunsDry:
    """18 Nov: the US got 2 of its 3 reads in two runs because only 2 US postings were left, and
    nothing said so. The floor still gives way; the log now says why."""

    def test_a_country_with_too_few_postings_is_short(self):
        ordered = [*(posting(i, country="gb") for i in range(12)), *(posting(i, country="us") for i in range(2))]
        balance = Balance(["gb", "us"], per_run=12)
        assert len(balance.choose(ordered, 12)) == 12
        assert balance.short() == [("us", 2, 6)]
        assert balance.split().endswith("· us 2 of 6, none left to read")

    def test_a_country_that_got_its_floor_is_not_short(self):
        ordered = [*(posting(i, country="gb") for i in range(12)), *(posting(i, country="us") for i in range(12))]
        balance = Balance(["gb", "us"], per_run=12)
        balance.choose(ordered, 12)
        assert balance.short() == []
        assert "none left" not in balance.split()

    def test_a_search_that_stopped_early_is_not_a_country_running_dry(self):
        ordered = [*(posting(i, country="gb") for i in range(12)), *(posting(i, country="us") for i in range(12))]
        balance = Balance(["gb", "us"], per_run=12)
        balance.choose(ordered, 4)
        assert balance.short() == []


class TestASharedPool:
    def test_two_readers_rank_one_pool_by_their_own_cvs(self, r):
        """The pool holds postings only; each reader's own rank decides their order, and what one
        reads stays in the pool for the other."""
        pool = TargetQueue(r, "plan-a", pool="backend-engineering:graduate")
        pool.push([posting(1, country="gb", title="Data Engineer"), posting(2, country="gb", title="Frontend Engineer")])
        likes_data = TargetQueue(r, "plan-a", pool="backend-engineering:graduate", reader="a",
                                 rank=lambda items: [1.0 if "Data" in t else 0.0 for t, _ in items])  # fmt: skip
        likes_frontend = TargetQueue(r, "plan-b", pool="backend-engineering:graduate", reader="b",
                                     rank=lambda items: [1.0 if "Frontend" in t else 0.0 for t, _ in items])  # fmt: skip
        assert likes_data.take(1)[0].title == "Data Engineer"
        assert likes_frontend.take(1)[0].title == "Frontend Engineer"
        assert likes_data.size() == 1 and likes_frontend.size() == 1  # each has one left to read
        assert int(r.zcard("wera:pool:backend-engineering:graduate")) == 2  # and the pool is whole

    def test_a_put_back_posting_is_read_again(self, r):
        q = TargetQueue(r, "p", pool="x:any", reader="a")
        q.push([posting(1, country="gb")])
        taken = q.take(1)
        assert q.size() == 0
        q.put_back(taken)
        assert q.size() == 1

    def test_a_new_plan_never_retires_a_shared_pool(self, r):
        TargetQueue(r, "p", pool="backend:graduate", reader="a").push([posting(1, country="gb")])
        TargetQueue(r, "q", pool="data:graduate", reader="a").retire_others()
        assert int(r.zcard("wera:pool:backend:graduate")) == 1


class TestFirecrawlAsTheStandIn:
    class FakeClient:
        def __init__(self):
            self.asked: list[dict] = []

        def search(self, query, **kw):
            self.asked.append({"q": query, **kw})
            item = type("Item", (), {"url": "https://jobs.example.ch/1", "title": "Junior Developer", "description": "Zürich"})
            return type("Data", (), {"web": [item]})

    def test_it_answers_like_serper_and_charges_the_run(self, monkeypatch):
        client = self.FakeClient()
        monkeypatch.setattr(firecrawl_search, "_client", lambda: client)
        spend = SearchOutcome()
        searcher = FirecrawlSearch(max_queries=2, spend=spend, caps=SearchCaps(max_credits=100))
        results = searcher.search('"Junior Developer" job in "Zürich"', gl="ch", hl="en")
        assert results[0].url == "https://jobs.example.ch/1" and results[0].position == 1
        assert client.asked[0]["country"] == "CH"
        assert spend.credits_used == firecrawl_search.SEARCH_CREDITS

    def test_it_stops_at_its_own_limit_and_the_runs_credits(self, monkeypatch):
        monkeypatch.setattr(firecrawl_search, "_client", lambda: self.FakeClient())
        capped = FirecrawlSearch(max_queries=1, spend=SearchOutcome(), caps=SearchCaps(max_credits=100))
        capped.search("a", gl="gb", hl="en")
        assert capped.search("b", gl="gb", hl="en") is None and capped.stopped == "cap"
        broke = FirecrawlSearch(max_queries=5, spend=SearchOutcome(credits_used=99), caps=SearchCaps(max_credits=100))
        assert broke.search("a", gl="gb", hl="en") is None and broke.stopped == "credits"


class TestTheSettings:
    def test_a_hundred_a_day(self):
        # 22 Nov, the user: 70 → 100, as the new job APIs bring more jobs to score (MATCH-05).
        assert wera().max_scored_per_day == 100

    def test_an_api_answer_is_kept_for_a_day_and_serpers_for_six_hours(self, r):
        Guard(r, "adzuna").remember("adzuna:k", {"x": 1})
        Guard(r, "serper").remember("serper:k", {"x": 1})
        assert 23 * 3600 < r.ttl("wera:answer:adzuna:k") <= 24 * 3600
        assert 5 * 3600 < r.ttl("wera:answer:serper:k") <= 6 * 3600

    def test_the_serper_day_is_the_months_plan_with_a_fifth_kept_for_lookups(self):
        # 23 Nov, the user: "increase the searches to 200 then retain some left over for look ups".
        # 8 Dec (M31): the day is the 50k credits bought before launch, spread over a month.
        g = wera().guard
        assert g.daily["serper"] == g.monthly["serper"] // 30 == 1666 and g.stop_at == 0.8
        assert wera().max_serper_queries == 50 and wera().lookups_per_search == 25  # 23 Nov: was 15
        assert wera().source_share.floor_share == 0.5

    def test_settings_says_both_allowances(self, r, monkeypatch):
        from wera_agent.services import store
        from wera_agent.sources import targets

        monkeypatch.setattr(targets, "connect", lambda: r)
        Guard(r, "serper").count(30)
        daily = wera().guard.daily["serper"]
        searches = int(daily * 0.8 * 0.8)  # 31 Nov: stop_at, less the 20% kept for scheduled runs
        lookups = daily - int(daily * 0.8)
        assert store._google_left(False) == {
            "googleSearchesLeftToday": searches - 30,
            "googleSearchesPerDay": searches,
            "lookupsLeftToday": lookups,
            "lookupsPerDay": lookups,
        }
        assert store._google_left(True) == {}
