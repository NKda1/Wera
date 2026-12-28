"""SRCH-20 and SRCH-26: one pipeline, in one order, stopping at 8–12 jobs.

Serper and Redis are replaced (a table of answers, fakeredis) and so is the model that scores, but
the classifier, the queue, the Harvester and its checks are the real ones: what is under test is
the order the stages run in and when the pipeline stops — which is where it could drift.
"""

import ast
from pathlib import Path

import fakeredis
import pytest

from wera_agent.config import wera
from wera_agent.db.models import IntakeRunRow
from wera_agent.db.session import transaction
from wera_agent.errors import ApiError
from wera_agent.graphs import intake, search_pipeline
from wera_agent.services.store import Store
from wera_agent.settings import get_settings
from wera_agent.sources import extract, firecrawl_search, harvest, robots
from wera_agent.sources.firecrawl_search import SearchCaps
from wera_agent.sources.serper import Result
from wera_agent.sources.targets import Target, TargetQueue

DESCRIPTION = "You will build and run backend services in Python for our payments platform. " * 6


def posting(i: int) -> str:
    return f"https://builtinlondon.uk/job/role-{i}/{1000000 + i}"


def page(url: str) -> str:
    n = url.rsplit("/", 1)[-1]
    return (
        '<html><head><script type="application/ld+json">'
        f'{{"@type":"JobPosting","title":"Graduate Software Engineer {n}","hiringOrganization":{{"name":"Company {n}"}},'
        f'"description":"{DESCRIPTION}"}}'
        "</script></head><body></body></html>"
    )


class FakeSerper:
    """Serper's interface, answering each tier's first query from a table."""

    instances: list["FakeSerper"] = []

    def __init__(self, *, max_queries: int, answers: dict[int, list[str]], planned):
        self.max_queries, self.sent, self.answered, self.errors, self.stopped = max_queries, 0, 0, [], None
        self.cached = self.coalesced = 0
        self.asked: list[str] = []
        firsts = {}
        for q in planned:
            firsts.setdefault(q.tier, q.q)
        self.table = {firsts[t]: urls for t, urls in answers.items() if t in firsts}

    @property
    def credits_used(self) -> int:
        return self.answered

    def search(self, q: str, *, gl: str, hl: str, page: int = 1):
        if self.sent >= self.max_queries:
            self.stopped = "cap"
            return None
        self.asked.append(q)
        self.sent += 1
        self.answered += 1
        return [
            Result(url=u, title="Graduate Software Engineer", snippet="", date=None, position=i + 1)
            for i, u in enumerate(self.table.get(q, []))
        ]


class AllowAll:
    def allows(self, _url: str) -> bool:
        return True


def no_plan(_store) -> None:
    """The Strategist's model isn't here; the queries are built from the CV and profile alone."""
    raise ApiError(424, "LLM_KEY_MISSING", "No model in this test.")


@pytest.fixture
def world(client, outbound, monkeypatch):
    """A real (not demo) run, with Serper, Redis, robots and the scoring model replaced."""
    monkeypatch.setenv("SERPER_API_KEY", "test-serper-key")
    get_settings.cache_clear()
    redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(search_pipeline.targets, "connect", lambda: redis)
    monkeypatch.setattr(harvest, "Robots", AllowAll)
    monkeypatch.setattr(robots, "Robots", AllowAll)  # and the plan's own check (SRCH-30)
    monkeypatch.setattr(firecrawl_search, "_client", lambda: pytest.fail("Firecrawl was asked"))
    events: list[str] = []
    read: list[str] = []

    def get(url: str) -> str:
        events.append("harvest")
        read.append(url)
        return page(url)

    monkeypatch.setattr(extract, "_get", get)

    def judge(jobs, *, now, run_ids, progress_from=0.0, progress_to=1.0, limit=None, only_these=False):
        events.append("score")
        taken = list(jobs)[: limit if limit is not None else None]
        ids = {j.id for j in taken}
        return intake.Judged(surfaced=len(taken), new_ids=ids, visible_new=ids)

    monkeypatch.setattr(intake, "judge", judge)

    class World:
        def __init__(self):
            self.redis, self.events, self.read, self.serper = redis, events, read, None

        def answers(self, by_tier: dict[int, list[str]]) -> None:
            def make(*, max_queries: int, guard=None, window=None, lookups=False):
                with transaction() as session:
                    planned, _ = Store(session).search_queries(refresh=False)
                real_search = FakeSerper(max_queries=max_queries, answers=by_tier, planned=planned)
                original = real_search.search

                def search(q, *, gl, hl, page=1):
                    events.append("discover")
                    return original(q, gl=gl, hl=hl, page=page)

                real_search.search = search
                if window is None:  # the search's own client, not its lookups' (`_Lookups`)
                    self.serper = real_search
                return real_search

            monkeypatch.setattr(search_pipeline, "Serper", make)

        def queue(self) -> TargetQueue:
            with transaction() as session:
                store = Store(session)
                return TargetQueue(redis, store.plan_key(), pool=store.pool_key(), reader=store.reader_key())

        def run(self, mode: str = "search"):
            return search_pipeline.run({}, now=1_762_850_000_000, caps=SearchCaps(), mode=mode)

    monkeypatch.setattr(Store, "refresh_strategy", no_plan)
    # One country and two boards, so tier 1 is nine searches. The demo profile names five cities in
    # five countries, and its tier 1 alone would be 33 — past the cap of 30 before tier 2.
    with transaction() as session:
        store = Store(session)
        store.put_profile(
            store.get_profile().model_copy(
                # `only`: London and nowhere else in the UK, so the tiers stay the size counted here.
                update={
                    "locations": ["London"],
                    "countries": ["GB"],
                    "city_scope": "only",
                    "sites": ["builtinlondon.uk", "gradcracker.com"],
                }  # fmt: skip
            )
        )
    return World()


class TestTheOrder:
    def test_plan_then_discover_then_harvest_then_score(self, world):
        world.answers({1: [posting(i) for i in range(4)]})
        world.run()
        firsts = list(dict.fromkeys(world.events))
        assert firsts == ["discover", "harvest", "score"]

    def test_the_harvester_refuses_anything_not_classified_a_posting(self, world):
        """The drift guard: a results page that reached the queue some other way is not read."""
        world.answers({1: []})
        world.queue().push([Target("https://www.gradcracker.com/search/technology-it/graduate-jobs?page=2", "gradcracker.com",
                                   "open", "q", 0, "Graduate jobs", "", None)])  # fmt: skip
        out = world.run(mode="more")
        assert out.rejected["not a posting"] == 1 and world.read == []


class TestEightToTwelve:
    def test_thirty_queued_twenty_read_ten_left_and_none_paid_for(self, world):
        """`surface.max` is 20 since 20 Nov (12 before)."""
        world.answers({1: [posting(i) for i in range(30)]})
        out = world.run()
        assert out.surfaced == wera().surface.max == 20
        assert len(world.read) == 20, "postings past the twentieth were read"
        assert out.queued == 10 and world.queue().size() == 10
        assert out.spend.credits_used == 0 and out.short is None

    def test_short_of_eight_the_next_tier_is_sent(self, world):
        world.answers({1: [posting(i) for i in range(3)], 2: [posting(i) for i in range(10, 16)]})
        out = world.run()
        assert out.tiers == [1, 2]
        assert out.surfaced == 9 and out.short is None

    def test_the_job_apis_go_first_and_serper_only_when_they_leave_it_short(self, world, monkeypatch):
        """SRCH-31: the APIs are tier 0. Three postings from them is short of eight, so Serper's first
        tier is sent after; their jobs say who found them."""
        monkeypatch.setattr(search_pipeline.feeds, "skipped", lambda f, **_k: None if f == "reed" else "off")
        asked = []

        def from_apis(planned, profile, *, queue, **_kw):
            world.events.append("apis")
            asked.append(True)
            targets = [Target(posting(i), "builtinlondon.uk", "open", "Reed: x", i, "Graduate Software Engineer", "", None, via="reed") for i in range(20, 23)]  # fmt: skip
            queue.push(targets)
            return search_pipeline.strategist.FeedDiscovery(by_feed={"reed": {"queued": 3}}, queued=3)

        monkeypatch.setattr(search_pipeline.strategist, "discover_feeds", from_apis)
        scored, judge = [], intake.judge

        def judging(jobs, **kw):
            scored.extend(jobs)
            return judge(jobs, **kw)

        monkeypatch.setattr(intake, "judge", judging)
        world.answers({1: [posting(i) for i in range(6)]})
        out = world.run()
        assert list(dict.fromkeys(e for e in world.events if e in ("apis", "discover"))) == ["apis", "discover"]
        assert out.tiers == [1] and out.feeds == {"reed": {"queued": 3}}
        assert [j.via for j in scored[:3]] == ["reed"] * 3 and all(j.via is None for j in scored[3:])

    def test_an_empty_market_ends_below_eight_and_says_why(self, world):
        world.answers({1: [posting(0)]})
        out = world.run()
        # 22 Nov: short of eight, it read the demo's previews in the places ticked (London's two;
        # Dublin's and Amsterdam's wait) too, and is still short.
        assert out.previews_read == 2 and out.surfaced == 3
        assert out.short and "every search in the plan has been sent" in out.short
        assert any(code == "FEWER_THAN_8" for code, _ in out.errors) and out.partial

    def test_the_serper_cap_ends_it_and_is_named(self, world, monkeypatch):
        world.answers({1: [posting(0)]})
        monkeypatch.setattr(search_pipeline, "SearchCaps", SearchCaps)
        out = search_pipeline.run({}, now=1_762_850_000_000, caps=SearchCaps(max_serper_queries=2))
        assert world.serper.sent == 2
        assert out.short and "limit of 2 searches" in out.short

    def test_find_more_reads_the_queue_then_sends_a_tier_not_yet_sent(self, world):
        world.answers({1: [posting(i) for i in range(30)], 2: [posting(200 + i) for i in range(6)]})
        queue = world.queue()
        queue.push([Target(posting(100 + i), "builtinlondon.uk", "board", "q", i, "Graduate", "", None) for i in range(5)])
        queue.mark_tier_sent(1)
        out = world.run(mode="more")
        assert world.read[:5] == [posting(100 + i) for i in range(5)]  # the queue first
        assert out.tiers == [2]  # then the next tier — tier 1 was sent today already
        assert out.surfaced == 11

    def test_find_more_with_enough_waiting_never_searches(self, world):
        world.answers({1: [posting(i) for i in range(30)]})
        queue = world.queue()
        queue.push([Target(posting(100 + i), "builtinlondon.uk", "board", "q", i, "Graduate", "", None) for i in range(28)])
        queue.mark_tier_sent(1)
        out = world.run(mode="more")
        assert out.surfaced == 20 and out.tiers == [] and world.serper.asked == []
        assert world.queue().size() == 8


class TestABoardThatRefusesWera:
    """SRCH-30: a board whose robots.txt refuses WERA isn't searched — every posting a `site:`
    query found there was one the Harvester then had to turn down (Bright Network, 12 Nov)."""

    def test_its_site_queries_are_dropped_and_open_searches_leave_it_out(self, world, monkeypatch):
        class RefusesGradcracker:
            def allows(self, url: str) -> bool:
                return "gradcracker" not in url

        monkeypatch.setattr(robots, "Robots", RefusesGradcracker)
        world.answers({1: [posting(i) for i in range(4)]})
        world.run()
        asked = world.serper.asked
        assert asked and not any(q.startswith("site:gradcracker.com") for q in asked)
        assert any(q.startswith("site:builtinlondon.uk") for q in asked)  # the board that allows it stays
        assert all("-site:gradcracker.com" in q for q in asked if not q.startswith("site:"))
        assert world.redis.get("wera:robots:gradcracker.com") == "refuse"  # and isn't asked again this week


class TestBeforeAnythingIsSpent:
    def test_redis_down_stops_the_search_and_nothing_is_asked(self, client, outbound, monkeypatch):
        monkeypatch.setenv("SERPER_API_KEY", "test-serper-key")
        get_settings.cache_clear()
        monkeypatch.setattr(Store, "refresh_strategy", no_plan)
        monkeypatch.setattr(search_pipeline, "Serper", lambda **_k: pytest.fail("Serper was asked"))
        out = search_pipeline.run({}, now=1_762_850_000_000, caps=SearchCaps())
        assert [code for code, _ in out.errors] == ["REDIS_DOWN"]


    def test_a_full_redis_stops_the_search_before_the_strategist_plans(self, client, outbound, monkeypatch):
        """21 Dec: run 469 planned its 24 searches (a model call, 13.6 s) before Redis refused its first write."""
        monkeypatch.setattr(Store, "refresh_strategy", lambda _s: pytest.fail("the Strategist was asked"))

        def full():
            raise ApiError(503, "REDIS_FULL", "Search is unavailable: the Redis request limit is reached.")

        monkeypatch.setattr(search_pipeline.targets, "connect", full)
        out = search_pipeline.run({}, now=1_762_850_000_000, caps=SearchCaps())
        assert [code for code, _ in out.errors] == ["REDIS_FULL"]


class TestFindMoreSaysWhenItIsUsedUp:
    """SRCH-26 (14 Nov): runs 73–75 each started, sent nothing and failed. Knowable beforehand."""

    def _sent(self, world, *, all_tiers: bool) -> None:
        with transaction() as session:
            planned, _ = Store(session).search_queries(refresh=False)
        queue = world.queue()
        tiers = sorted({0, *(q.tier for q in planned)})
        for tier in tiers if all_tiers else tiers[:-1]:
            queue.mark_tier_sent(tier)

    def test_every_tier_sent_and_nothing_waiting_is_refused_with_why(self, world, monkeypatch):
        monkeypatch.setattr(Store, "jobs_needing_score", lambda *_a, **_k: [])
        # No previews either (21 Nov): "Find more" reads those once every tier is sent.
        monkeypatch.setattr(Store, "count_jobs", lambda _self, status: 0)
        self._sent(world, all_tiers=True)
        with transaction() as session, pytest.raises(ApiError) as raised:
            Store(session).start_score_more()
        assert raised.value.code == "SEARCH_USED_UP"
        assert "regenerate" in raised.value.message

    def test_a_tier_left_to_send_still_runs(self, world, monkeypatch):
        monkeypatch.setattr(Store, "jobs_needing_score", lambda *_a, **_k: [])
        self._sent(world, all_tiers=False)
        with transaction() as session:
            assert Store(session).start_score_more().run_ids


class TestTheRunRow:
    def test_a_board_search_records_what_it_surfaced_and_queued(self, world, monkeypatch):
        monkeypatch.setattr(intake, "sites_due", lambda *_a: False)  # SRCH-12 is its own test
        world.answers({1: [posting(i) for i in range(28)]})
        with transaction() as session:
            ids = Store(session).start_runs(["board_search"], scheduled=True)
        intake.run(["board_search"], ids)
        with transaction() as session:
            row = session.get(IntakeRunRow, ids["board_search"])
            assert (row.status, row.queued, row.queries) == ("succeeded", 8, world.serper.sent)
            assert row.new_jobs == 20


def test_the_stages_keep_to_their_own_modules():
    """The Strategist and Serper never read a posting or pay Firecrawl; the Harvester never
    searches. Imports, checked from the source, so a shortcut can't creep in unnoticed."""
    root = Path(__file__).parents[1] / "wera_agent"

    def imports(path: str) -> set[str]:
        tree = ast.parse((root / path).read_text())
        found: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                found |= {f"{node.module or ''}.{a.name}".strip(".") for a in node.names} | {node.module or ""}
            elif isinstance(node, ast.Import):
                found |= {a.name for a in node.names}
        return found

    reading = ("firecrawl_search", "extract", "harvest")
    for path in ("nodes/strategist.py", "sources/serper.py", "sources/targets.py", "sources/postings.py"):
        assert not [m for m in imports(path) if any(r in m for r in reading)], path
    assert not [m for m in imports("sources/harvest.py") if "serper" in m or "strategist" in m]


class TestEachStepSaysWhatItIsDoing:
    """UX-01, 17 Nov: the bar had no number, and "the job APIs" or "tier 1 · 15 searches" stood
    for a minute at a time. Every heartbeat now names what it is doing, every finished step adds
    a line saying what it found, and the bar only rises."""

    def _watch(self, monkeypatch) -> list[dict]:
        seen: list[dict] = []
        real = intake.report

        def spy(run_ids, **kw):
            seen.append(kw)
            return real(run_ids, **kw)

        monkeypatch.setattr(intake, "report", spy)
        return seen

    def test_the_sentences_name_the_searches_postings_and_counts(self, world, monkeypatch):
        seen = self._watch(monkeypatch)
        world.answers({1: [posting(i) for i in range(12)]})
        world.run()

        details = [kw.get("detail") or "" for kw in seen]
        notes = [kw["note"] for kw in seen if kw.get("note")]
        assert any(d.startswith("Planning searches for 1 country with the Strategist") for d in details)
        assert notes[0].startswith("The Strategist didn't answer, so the searches use your titles as written")
        first = next(d for d in details if d.startswith("Search 1 of "))
        assert first == 'Search 1 of 3 · "AI Engineer" graduate job in "London" (United Kingdom): 12 results, 12 postings'
        assert "site:" not in " ".join(details)  # Google's operators are not the person's words
        # 22 Nov: links and reads, not jobs — the jobs are what the reading step adds to the list.
        assert any(n.startswith("Google, tier 1: ") and "12 links to postings, 12 to read" in n for n in notes)
        assert any(d.startswith("Reading Graduate Software Engineer on builtinlondon.uk") for d in details)
        # What reached the list first (22 Nov), then the split by place and source, inside the
        # log's 200 characters (SRCH-26).
        assert notes[-1] == "12 added to your list · read 12 postings (gb 12 · google 12): 12 readable", notes[-1]
        assert len(notes[-1]) <= intake.DETAIL_LIMIT

    def test_each_step_has_a_percentage_and_the_bar_only_rises(self, world, monkeypatch):
        seen = self._watch(monkeypatch)
        world.answers({1: [posting(i) for i in range(12)]})
        world.run()
        progress = [kw["progress"] for kw in seen if kw.get("phase") != "scoring"]
        assert progress == sorted(progress), progress
        stages = [kw["stage"] for kw in seen if kw.get("phase") == "searching" and kw.get("stage") is not None]
        assert stages and stages[-1] == 1.0 and all(0 <= s <= 1 for s in stages)

    def test_a_long_plan_moves_its_bar_while_it_waits(self, world, monkeypatch):
        import time as clock

        monkeypatch.setattr(search_pipeline, "PACE_SECONDS", 0.01)
        real = Store.search_queries

        def slow(self, **kw):
            clock.sleep(0.1)
            return real(self, **kw)

        monkeypatch.setattr(Store, "search_queries", slow)
        monkeypatch.setattr(Store, "plan_seconds", lambda self: 0.05)
        seen = self._watch(monkeypatch)
        world.answers({1: [posting(i) for i in range(12)]})
        world.run()
        planning = [kw for kw in seen if kw.get("phase") == "planning" and not kw.get("note")]
        assert len(planning) > 2, "the planning bar should move while the plan is awaited"
        assert max(kw["stage"] for kw in planning) <= 0.95
        assert any((kw.get("detail") or "").endswith(", usually 0 s") for kw in planning), (
            "an overrun says how long it usually takes"
        )


class TestThePoolAcrossPlaces:
    """17 Nov: a pooled posting found for a country no longer ticked is not read, and waits for it."""

    def test_only_the_ticked_countries_postings_are_read(self, world):
        world.answers({1: []})
        world.queue().push([
            Target(posting(300), "builtinlondon.uk", "open", "q", 0, "Graduate Software Engineer", "", None, country="de"),
            Target(posting(301), "builtinlondon.uk", "open", "q", 1, "Graduate Software Engineer", "", None, country="gb"),
        ])  # fmt: skip
        world.run(mode="more")
        assert posting(301) in world.read and posting(300) not in world.read
        assert [t.url for t in world.queue().peek()] == [posting(300)]  # still pooled for Germany


class TestFirecrawlTakesOver:
    """SRCH-26, 18 Nov: when Serper's day is spent, the search goes on through Firecrawl's search,
    within its own limit — and never past the run's own cap, which is the person's limit."""

    def _stand_in(self, monkeypatch, asked):
        class Stand:
            def __init__(self, *, max_queries, spend, caps):
                self.max_queries, self.sent, self.stopped, self.errors = max_queries, 0, None, []
                self.cached = self.coalesced = self.answered = 0

            @property
            def credits_used(self):
                return 0

            def search(self, q, *, gl, hl, page=1):
                asked.append(q)
                self.sent += 1
                return [
                    Result(url=posting(500 + self.sent), title="Graduate Software Engineer", snippet="", date=None, position=1)
                ]

        monkeypatch.setattr(search_pipeline, "FirecrawlSearch", Stand)
        monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test")
        get_settings.cache_clear()

    def test_a_spent_serper_day_hands_the_tier_to_firecrawl(self, world, monkeypatch):
        asked: list[str] = []
        self._stand_in(monkeypatch, asked)
        world.answers({1: []})
        real = search_pipeline.Serper

        def resting(**kw):
            client = real(**kw)
            client.stopped = "daily_budget"
            return client

        monkeypatch.setattr(search_pipeline, "Serper", resting)
        out = world.run()
        assert asked, "Firecrawl should have searched in Serper's place"
        assert any(t.query.startswith("firecrawl: ") for t in world.queue().peek()) or out.read > 0

    def test_the_runs_own_cap_is_not_a_reason_to_switch(self, world, monkeypatch):
        asked: list[str] = []
        self._stand_in(monkeypatch, asked)
        world.answers({1: []})
        real = search_pipeline.Serper

        def capped(**kw):
            client = real(**kw)
            client.stopped = "cap"
            return client

        monkeypatch.setattr(search_pipeline, "Serper", capped)
        world.run()
        assert asked == []


class TestADryCountryIsToppedUp:
    """20 Nov: with no share by site, Reed's 22 London postings filled a search and it ended with
    the US and Canada at 0 and 1 of their 6. A ticked country that runs dry under its floor gets
    the next tier's searches for it — and only for it — once, before the search ends."""

    def test_the_next_tiers_searches_for_the_dry_country_only(self, world, monkeypatch):
        with transaction() as session:
            store = Store(session)
            store.put_profile(store.get_profile().model_copy(update={"countries": ["GB", "US"], "locations": ["London"]}))
        monkeypatch.setattr(search_pipeline.feeds, "skipped", lambda f, **_k: None if f == "reed" else "off")

        def from_apis(planned, profile, *, queue, **_kw):
            queue.push([Target(posting(i), "builtinlondon.uk", "open", "Reed: x", i, "Graduate Software Engineer", "", None, via="reed", country="gb") for i in range(10)])  # fmt: skip
            return search_pipeline.strategist.FeedDiscovery(by_feed={"reed": {"queued": 10}}, queued=10)

        monkeypatch.setattr(search_pipeline.strategist, "discover_feeds", from_apis)
        world.answers({1: []})
        asked: list[str] = []
        make = search_pipeline.Serper

        def recording(**kw):
            serper = make(**kw)
            real = serper.search

            def search(q, *, gl, hl, page=1):
                asked.append(gl)
                return real(q, gl=gl, hl=hl, page=page)

            serper.search = search
            return serper

        monkeypatch.setattr(search_pipeline, "Serper", recording)
        out = world.run()
        assert out.surfaced == 10
        assert asked and set(asked) == {"us"}
        assert 1 not in world.queue().tiers_sent()  # tier 1 is still to send in full


class TestASecondSearchAsksSomethingNew:
    """SRCH-20 (21 Nov): every search sent the same plan, so a second search the same day found its
    postings "already saved". What a pool asked is remembered, and the next search asks the next
    page of a search that found postings, or another phrasing of one that didn't."""

    def _recording(self, monkeypatch) -> list[list[tuple[str, int]]]:
        runs: list[list[tuple[str, int]]] = []
        make = search_pipeline.Serper

        def recording(**kw):
            serper = make(**kw)
            if "window" in kw:
                return serper  # a lookup for an employer's posting (`_Lookups`), not one of the search's queries
            real = serper.search
            sent: list[tuple[str, int]] = []
            runs.append(sent)

            def search(q, *, gl, hl, page=1):
                answer = real(q, gl=gl, hl=hl, page=page)
                if answer is not None:  # the one the cap turned away was never sent
                    sent.append((q, page))
                return answer

            serper.search = search
            return serper

        monkeypatch.setattr(search_pipeline, "Serper", recording)
        return runs

    def test_two_searches_in_a_row_send_different_queries(self, world, monkeypatch):
        world.answers({1: [posting(i) for i in range(3)]})
        runs = self._recording(monkeypatch)
        world.run()
        world.run()
        first, second = runs
        assert first and second
        assert not set(first) & set(second)  # not one query and page asked twice
        # Page 1 of the first search found postings, so its next page goes; the others found none
        # and are asked in other words.
        asked_first = first[0][0]
        assert (asked_first, 2) in second
        assert any(page == 1 and q != asked_first for q, page in second)

    def test_each_search_stays_inside_the_serper_cap(self, world, monkeypatch):
        world.answers({1: []})
        runs = self._recording(monkeypatch)
        for _ in range(3):
            search_pipeline.run({}, now=1_762_850_000_000, caps=SearchCaps(max_serper_queries=4))
        assert [len(r) for r in runs] == [4, 4, 4]
        assert len({x for r in runs for x in r}) == 12  # and each asked something new

    def test_the_log_says_what_is_new_and_what_is_left(self, world, monkeypatch):
        world.answers({1: []})
        world.run()
        seen = TestEachStepSaysWhatItIsDoing._watch(None, monkeypatch)
        world.run()
        notes = [kw["note"] for kw in seen if kw.get("note")]
        assert "in other words" in notes[0], notes[0]
        allowance = next(n for n in notes if n.startswith("Google searches left today: "))
        # 31 Nov: an interactive search keeps `scheduled_reserve` of its share back for scheduled runs
        share = int(wera().guard.daily["serper"] * wera().guard.stop_at * (1 - wera().guard.scheduled_reserve))
        assert f"of {share}" in allowance and f"Firecrawl credits left this week: {wera().max_credits_per_week} of" in allowance
        # 23 Nov: and the lookups' reserve, the part of the Serper day the searches leave.
        reserve = wera().guard.daily["serper"] - int(wera().guard.daily["serper"] * wera().guard.stop_at)
        assert " · lookups left: " in allowance and f" of {reserve} · " in allowance, allowance
        assert any(n.startswith("Google, tier 1: ") and n.endswith(" Google searches left today") for n in notes)
        assert all(len(n) <= intake.DETAIL_LIMIT for n in notes)
