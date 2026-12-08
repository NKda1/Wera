"""SRCH-20, stages 1 and 2: the Strategist's queries, and discovery into the queue.

The queries must come from the parsed CV and the profile — a new CV, new queries — never quote
the place, never ask LinkedIn, and never ask a board nobody reviewed. Discovery must queue only
postings: a page of results is read for its posting links, everything else is dropped, and a
posting WERA already has never reaches the queue.
"""

from collections import Counter

import fakeredis
import pytest

from wera_agent.config import Site
from wera_agent.db.session import transaction
from wera_agent.nodes import strategist
from wera_agent.schemas.strategy import LocalTerm, Market, TargetMatrix
from wera_agent.services.store import Store
from wera_agent.sources.serper import Result
from wera_agent.sources.targets import TargetQueue

BOARDS = [
    Site(domain="builtinlondon.uk", name="Built In London", terms_reviewed_on="2026-01-01", countries=["GB"]),
    Site(domain="gradcracker.com", name="Gradcracker", terms_reviewed_on="2026-01-01", countries=["GB"]),
    Site(domain="unreviewed.example", name="Proposed", countries=["GB"], discovered_on="2026-11-01"),
    Site(domain="stepstone.de", name="StepStone", terms_reviewed_on="2026-01-01", countries=["DE"], languages=["de"]),
    Site(domain="declined.example", name="Declined", terms_reviewed_on="2026-01-01", declined_on="2026-11-02"),
]
TITLES = ["Graduate Software Engineer", "Junior Software Engineer", "Backend Engineer", "DevOps Engineer"]


def profile(store: Store, **over):
    base = {
        "titles": TITLES,
        "countries": ["GB"],
        "locations": ["London, UK"],
        "remote": "any",
        "sites": [s.domain for s in BOARDS],
    }
    return store.get_profile().model_copy(update=base | over)


class TestWhatRobotsTxtLeavesOut:
    """SRCH-30. Bright Network answers its robots.txt with a 403, so every posting its `site:`
    queries found was one the Harvester refused; Indeed disallows `/viewjob`."""

    def test_a_refusing_boards_site_queries_go_and_open_ones_name_it(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        kept = strategist.leave_out(planned, {"gradcracker.com", "www.indeed.com"})
        assert not any(q.domain == "gradcracker.com" for q in kept)
        assert any(q.domain == "builtinlondon.uk" for q in kept)
        assert all(q.q.endswith("-site:linkedin.com -site:gradcracker.com -site:indeed.com") for q in kept if q.source == "open")
        assert strategist.leave_out(kept, {"gradcracker.com", "indeed.com"}) == kept  # twice changes nothing

    def test_nothing_refusing_is_the_plan_unchanged(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        assert strategist.leave_out(planned, set()) == planned

    def test_no_more_than_eight_hosts_are_named(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        kept = strategist.leave_out(planned, {f"refuses{i}.example" for i in range(12)})
        assert max(q.q.count("-site:refuses") for q in kept) == strategist.MAX_LEFT_OUT

    def test_the_boards_are_asked_at_their_posting_path_and_the_hints_after(self, store):
        boards = [*BOARDS, Site(domain="brightnetwork.co.uk", name="Bright Network", terms_reviewed_on="2026-01-01",
                                countries=["GB"], posting_pattern=r"^/graduate-jobs/(?!in-)[^/]+/[^/?#]+/?$")]  # fmt: skip
        probes = strategist.robots_probes(
            profile(store, sites=[b.domain for b in boards]), boards, {"indeed.com": "/viewjob?jk=1", "gradcracker.com": "/x"}
        )
        assert probes["brightnetwork.co.uk"] == "https://brightnetwork.co.uk/graduate-jobs/wera-check"
        assert probes["indeed.com"] == "https://indeed.com/viewjob?jk=1"
        assert probes["gradcracker.com"] == "https://gradcracker.com/"  # a board's own entry wins over a hint
        assert "unreviewed.example" not in probes and "declined.example" not in probes


class TestTheQueries:
    def test_tier_one_is_the_top_titles_as_open_searches(self, store):
        """17 Nov: a search for each title on each of five UK-only boards gave the UK 15 of tier 1's
        27 searches. Tier 1 is the open web, one search a title; boards wait for tier 2."""
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        tier1 = [(q.source, q.title) for q in planned if q.tier == 1]
        assert tier1 == [("open", t) for t in TITLES[:3]]
        assert all((q.gl, q.hl) == ("gb", "en") for q in planned)

    def test_each_title_asks_one_board_taking_turns(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        boards = [(q.title, q.domain) for q in planned if q.source == "board" and q.tier == 2]
        assert [t for t, _ in boards] == TITLES[:3]  # one board each, not every board
        assert boards[0][1] != boards[1][1]  # the next board in turn (two of the fixtures serve the UK)

    def test_every_country_is_in_tier_one_title_by_title(self, store):
        """The run's cap cuts titles, never countries: title 1 in every country, then title 2."""
        planned = strategist.queries(
            profile(store, countries=["CH", "DE", "GB"], locations=[]), store.cv_profile_cached(), BOARDS
        )
        tier1 = [(q.title, q.gl) for q in planned if q.tier == 1]
        assert tier1[:3] == [(TITLES[0], "ch"), (TITLES[0], "de"), (TITLES[0], "gb")]
        assert {gl for _, gl in tier1} == {"ch", "de", "gb"}

    def test_the_profiles_whole_place_is_never_an_exact_phrase(self, store):
        """`"London, UK"` as a phrase is why 11 of the last 12 Firecrawl searches came back empty.
        The city alone is quoted; the country is Google's `gl`."""
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        assert not any("London," in q.q or "UK" in q.q for q in planned)

    def test_a_country_with_no_city_is_asked_by_its_cities_one_a_search(self, store):
        """16 Nov: `job in "Switzerland"` came back as salary pages and social posts, and so did one
        search OR-ing its cities together. `job in "Zürich"` found postings."""
        planned = strategist.queries(profile(store, countries=["CH"], locations=[]), store.cv_profile_cached(), BOARDS)
        opened = [(q.tier, q.q) for q in planned if q.source == "open" and q.title == TITLES[0] and q.tier in (1, 2)]
        assert opened[:3] == [
            (1, '"Graduate Software Engineer" job in "Zürich" -site:linkedin.com'),
            (2, '"Graduate Software Engineer" job in "Geneva" -site:linkedin.com'),
            (2, '"Graduate Software Engineer" job in "Basel" -site:linkedin.com'),
        ]
        assert not any("Switzerland" in q.q for q in planned)

    def test_first_asks_the_rest_of_the_country_a_tier_later_and_only_does_not(self, store):
        first = strategist.queries(profile(store, city_scope="first"), store.cv_profile_cached(), BOARDS)
        only = strategist.queries(profile(store, city_scope="only"), store.cv_profile_cached(), BOARDS)
        assert {q.tier for q in first if '"Manchester"' in q.q} == {2}
        assert not any('"Manchester"' in q.q for q in only)
        assert all('"London"' in q.q for q in only if q.source == "open" and q.tier == 1)

    def test_every_named_city_is_asked_not_only_the_first(self, store):
        planned = strategist.queries(profile(store, locations=["London, UK", "Leeds, UK"], city_scope="only"), store.cv_profile_cached(), BOARDS)  # fmt: skip
        assert {q.tier for q in planned if '"London"' in q.q} >= {1} and any('"Leeds"' in q.q for q in planned)

    def test_open_searches_never_ask_linkedin(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        assert all(q.q.endswith("-site:linkedin.com") for q in planned if q.source == "open")

    def test_only_reviewed_enabled_boards_serving_the_country(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        assert {q.domain for q in planned if q.source == "board"} == {"builtinlondon.uk", "gradcracker.com"}

    def test_tier_two_pairs_titles_with_the_cvs_own_top_skills(self, store):
        cvp = store.cv_profile_cached()
        top = cvp.core_competencies.technical_stack[:2]
        planned = strategist.queries(profile(store), cvp, BOARDS)
        skilled = [q.q for q in planned if q.tier == 2 and q.source == "open" and any(s in q.q for s in top)]
        assert skilled and skilled[0] == f'"Graduate Software Engineer" {top[0]} job in "London" -site:linkedin.com'

    def test_a_search_is_written_as_a_person_asks_for_the_job(self, store):
        """Title, level, "job", and where: precise to the profile, not a bare title and a city."""
        planned = strategist.queries(profile(store, seniority=["graduate"]), None, BOARDS)
        assert '"Backend Engineer" graduate job in "London" -site:linkedin.com' in {q.q for q in planned}
        remote = strategist.queries(profile(store, seniority=["graduate"], remote="remote_only"), None, BOARDS)
        assert '"Backend Engineer" graduate remote job -site:linkedin.com' in {q.q for q in remote}

    def test_a_board_search_asks_for_postings_only_where_the_path_is_known(self, store):
        """Most of what Google holds for a board is its own search and category pages."""
        board = Site(
            domain="builtinlondon.uk",
            name="Built In",
            terms_reviewed_on="2026-01-01",
            countries=["GB"],
            posting_pattern=r"^/job/[^/]+/\d+",
        )
        planned = strategist.queries(profile(store, sites=["builtinlondon.uk"]), None, [board])
        boards = {q.q for q in planned if q.source == "board"}
        assert 'site:builtinlondon.uk inurl:job "Graduate Software Engineer" job in "London"' in boards

    def test_a_title_without_a_level_asks_for_the_persons_level(self, store):
        """Measured live: `"Software Engineer" London` came back mostly Senior and Lead roles."""
        planned = strategist.queries(profile(store, seniority=["graduate", "junior"]), None, BOARDS)
        asked = {q.q for q in planned if q.source == "open"}
        assert '"Backend Engineer" graduate job in "London" -site:linkedin.com' in asked
        assert '"Graduate Software Engineer" job in "London" -site:linkedin.com' in asked  # it says so already

    def test_someone_open_to_mid_level_isnt_narrowed(self, store):
        planned = strategist.queries(profile(store, seniority=["junior", "mid"]), None, BOARDS)
        assert '"Backend Engineer" job in "London" -site:linkedin.com' in {q.q for q in planned}

    def test_tier_four_is_page_two_of_tier_one(self, store):
        planned = strategist.queries(profile(store), None, BOARDS)
        tier1 = [(q.q, q.gl, q.hl) for q in planned if q.tier == 1]
        tier4 = [(q.q, q.gl, q.hl) for q in planned if q.tier == 4]
        assert tier4 == tier1 and all(q.page == 2 for q in planned if q.tier == 4)

    def test_preferences_have_a_place_already(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS, preferences=["fintech"])
        assert '"Graduate Software Engineer" fintech job in "London" -site:linkedin.com' in {q.q for q in planned}

    def test_tier_three_asks_in_the_local_language(self, store):
        matrix = TargetMatrix(
            field="backend",
            markets=[
                Market(
                    country="DE",
                    languages=["de", "en"],
                    search_terms=[LocalTerm(term="Softwareentwickler", language="de", title="Graduate Software Engineer")],
                    boards=["stepstone.de"],
                    proposed=[],
                )
            ],
            cv_version=1,
            profile_key="k",
            model="m",
            generated_at="t",
        )
        planned = strategist.queries(profile(store, countries=["DE"], locations=["Berlin"]), None, BOARDS, matrix)
        local = [(q.source, q.gl, q.hl, q.q) for q in planned if q.tier == 3]
        assert ("open", "de", "de", '"Softwareentwickler" "Berlin" -site:linkedin.com') in local
        assert ("board", "de", "de", 'site:stepstone.de "Softwareentwickler" "Berlin"') in local


class TestANewCvIsANewSearch:
    def test_a_different_cv_makes_new_queries_and_a_new_queue(self, client):
        with transaction() as session:
            store = Store(session)
            # One skill of the profile's own, which leads the CV's (6 Dec, M22: `_query_skills`), so
            # the CV's top skill is the one the queries pair with next.
            store.put_profile(store.get_profile().model_copy(update={"countries": ["GB"], "skills": ["Kotlin"]}))
        assert client.post("/strategy").status_code == 200
        with transaction() as session:
            store = Store(session)
            before_key = store.plan_key()
            before = [q.q for q in store.strategy().queries]
            assert before, "a plan carries its queries"

            cv = store.cv()
            cv.skills = [cv.skills[-1], *cv.skills[:-1]]  # a different top skill
            store.put_cv(cv)
        with transaction() as session:
            store = Store(session)
            assert store.strategy() is None  # the old plan is for somebody else's search now
            assert store.plan_key() != before_key  # so its queue is never read
            after, _ = store.search_queries(refresh=False)
            assert [q.q for q in after] != before


class FakeSerper:
    """Serper's interface, answering from a table."""

    def __init__(self, answers: dict[str, list[Result]]):
        self.answers, self.sent, self.answered, self.errors, self.stopped = answers, 0, 0, [], None
        self.cached = self.coalesced = 0
        self.asked: list[str] = []

    @property
    def credits_used(self) -> int:
        return self.answered

    def search(self, q: str, *, gl: str, hl: str, page: int = 1) -> list[Result] | None:
        self.asked.append(q)
        self.sent += 1
        self.answered += 1
        return self.answers.get(q, [])


class AllowAll:
    def allows(self, _url: str) -> bool:
        return True


def result(url: str, title: str = "A job", n: int = 1) -> Result:
    return Result(url=url, title=title, snippet="", date=None, position=n)


LISTING_HTML = """
<a href="/job/backend-engineer/12000001">Backend Engineer</a>
<a href="/job/backend-engineer/12000001?utm_source=x">Backend Engineer (again)</a>
<a href="/jobs/remote">Remote jobs</a>
<a href="https://elsewhere.example/job/x/99999999">An advert</a>
"""


class TestDiscovery:
    @pytest.fixture
    def queue(self):
        return TargetQueue(fakeredis.FakeRedis(decode_responses=True), "5-abc")

    def run(self, store, queue, answers, *, known=frozenset(), tiers=(1,), fetch=None):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        serper = FakeSerper({planned[0].q: answers})
        out = strategist.discover(
            planned,
            tiers,
            serper=serper,
            queue=queue,
            known_urls=set(known),
            sites=BOARDS,
            robots=AllowAll(),
            fetch=fetch or (lambda _u: None),
        )
        return out, serper, planned

    def test_only_postings_are_queued(self, store, queue):
        out, _, _ = self.run(
            store,
            queue,
            [
                result("https://builtinlondon.uk/job/graduate-software-engineer/12138050", "Graduate SWE", 1),
                result("https://www.gradcracker.com/search/technology-it/graduate-jobs?page=2", "Graduate jobs", 2),
                result("https://www.gradcracker.com/hub/1/x/graduate-job/86762/swe", "Not Found", 3),
                result("https://builtinlondon.uk/company/shield-5", "Company", 4),
            ],
        )
        assert out.kinds == Counter({"posting": 1, "listing": 1, "closed": 1, "other": 1})
        assert [t.url for t in queue.peek()] == ["https://builtinlondon.uk/job/graduate-software-engineer/12138050"]

    def test_a_page_of_results_is_read_for_its_posting_links(self, store, queue):
        listing = "https://builtinlondon.uk/jobs?search=backend"
        out, _, _ = self.run(store, queue, [result(listing, "Backend jobs")], fetch=lambda url: LISTING_HTML)
        assert (out.listings_read, out.listing_links) == (1, 1)
        assert [t.url for t in queue.peek()] == ["https://builtinlondon.uk/job/backend-engineer/12000001"]

    def test_a_posting_wera_already_has_is_not_queued(self, store, queue):
        url = "https://builtinlondon.uk/job/graduate-software-engineer/12138050"
        out, _, _ = self.run(store, queue, [result(url)], known={url.replace("https://", "https://www.")})
        assert (out.known, queue.size()) == (1, 0)

    def test_a_declined_board_never_reaches_the_queue(self, store, queue):
        out, _, _ = self.run(store, queue, [result("https://declined.example/jobs/engineer-1234567")])
        assert (out.blocked, queue.size()) == (1, 0)

    def test_only_the_tiers_asked_for_are_sent(self, store, queue):
        _, serper, planned = self.run(store, queue, [])
        assert len(serper.asked) == sum(1 for q in planned if q.tier == 1)

    def test_a_title_the_profile_excludes_isnt_queued(self, store, queue):
        """MATCH-01 would hide it after it was read; reading it would spend one of the 8–12."""
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        out = strategist.discover(
            planned,
            [1],
            serper=FakeSerper(
                {
                    planned[0].q: [
                        result("https://builtinlondon.uk/job/senior-backend-engineer/9939160", "Senior Backend Engineer - Omaze"),
                        result("https://builtinlondon.uk/job/graduate-swe/12138050", "Graduate Software Engineer"),
                    ]
                }
            ),
            queue=queue,
            known_urls=set(),
            sites=BOARDS,
            profile=profile(store, exclude=["Senior"]),
            robots=AllowAll(),
        )
        assert out.excluded == 1
        assert [t.title for t in queue.peek()] == ["Graduate Software Engineer"]

    def test_a_title_thats_not_a_target_isnt_queued(self, store, queue):
        """Seen live: a `site:` search of a board for "Backend Engineer" London answered with an
        administrative assistant and a growth associate. MATCH-01 hid both after paying to read."""
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        out = strategist.discover(
            planned,
            [1],
            serper=FakeSerper(
                {
                    planned[0].q: [
                        result("https://builtinlondon.uk/job/admin/12000002", "Administrative Assistant – Bloodstock & Equine"),
                        result("https://builtinlondon.uk/job/backend/12000003", "Backend Engineer - Monzo"),
                        result("https://builtinlondon.uk/job/backend-ii/12000004", "Apply"),  # says nothing: kept
                    ]
                }
            ),
            queue=queue,
            known_urls=set(),
            sites=BOARDS,
            profile=profile(store),
            robots=AllowAll(),
        )
        assert out.excluded == 1
        assert [t.title for t in queue.peek()] == ["Backend Engineer - Monzo", "Apply"]

    def test_a_host_that_refuses_a_listing_isnt_asked_again(self, store, queue):
        """Measured live: Gradcracker answers plain HTTP with a bot check, and eight results pages
        in a row went to it. A refusal is final for the pass, and never worked around."""
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        asked: list[str] = []

        def refuse(url: str) -> str:
            asked.append(url)
            raise strategist.Refused("HTTP 403")

        pages = [result(f"https://www.gradcracker.com/search/technology-it/graduate-jobs?page={n}") for n in range(2, 6)]
        out = strategist.discover(
            planned,
            [1],
            serper=FakeSerper({planned[0].q: pages}),
            queue=queue,
            known_urls=set(),
            sites=BOARDS,
            robots=AllowAll(),
            fetch=refuse,
        )
        assert len(asked) == 1 and out.refused == {"gradcracker.com"}

    def test_a_listing_robots_disallows_is_not_read(self, store, queue):
        class DenyAll:
            def allows(self, _url: str) -> bool:
                return False

        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        fetched: list[str] = []
        out = strategist.discover(
            planned,
            [1],
            serper=FakeSerper({planned[0].q: [result("https://builtinlondon.uk/jobs?search=x")]}),
            queue=queue,
            known_urls=set(),
            sites=BOARDS,
            robots=DenyAll(),
            fetch=lambda u: fetched.append(u) or LISTING_HTML,
        )
        assert fetched == [] and out.listings_read == 0


class TestStageOneIsPaidForOnce:
    """What the scheduler used to check before every scheduled search, now stage 1's own rule."""

    def test_a_current_plan_is_not_paid_for_again(self, client, monkeypatch):
        with transaction() as session:
            store = Store(session)
            store.put_profile(store.get_profile().model_copy(update={"countries": ["GB"]}))
        assert client.post("/strategy").status_code == 200
        monkeypatch.setattr(Store, "refresh_strategy", lambda self: pytest.fail("refreshed a current plan"))
        with transaction() as session:
            planned, matrix = Store(session).search_queries()
        assert matrix is not None and planned

    def test_a_plan_that_cant_be_made_still_searches(self, store, monkeypatch):
        """Budget reached, provider down: the search runs in the person's own words."""
        from wera_agent.errors import ApiError

        def spent(_self):
            raise ApiError(402, "BUDGET_REACHED", "spent")

        monkeypatch.setattr(Store, "refresh_strategy", spent)
        planned, matrix = store.search_queries()
        assert matrix is None and planned


class TestPageTwoOnlyWherePageOneWasRich:
    """SRCH-26 tier 4 (14 Nov): page 2 of a query is sent only when its page 1 held at least
    `PAGE_TWO_MIN_POSTINGS` postings. On 13 Nov, 12 page-2 queries surfaced one job."""

    def test_the_count_is_kept_per_query_and_decides_page_two(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        firsts = [q for q in planned if q.tier == 1 and q.page == 1]
        rich, thin = firsts[0], firsts[1]
        queue = TargetQueue(fakeredis.FakeRedis(decode_responses=True), "plan-x")
        serper = FakeSerper({rich.q: [result(f"https://builtinlondon.uk/job/graduate-engineer-{i}/{12138050 + i}", n=i) for i in range(6)],
                             thin.q: [result("https://builtinlondon.uk/job/graduate-tester/12139999")]})  # fmt: skip
        strategist.discover([rich, thin], [1], serper=serper, queue=queue, known_urls=set(), sites=BOARDS, profile=profile(store), robots=AllowAll())  # fmt: skip
        assert queue.postings_by_query() == {rich.q: 6, thin.q: 1}

        kept = strategist.page_two_worth_asking(planned, queue.postings_by_query())
        page_two = {q.q for q in kept if q.page == 2}
        assert rich.q in page_two and thin.q not in page_two
        assert all(q in kept for q in planned if q.page == 1)  # page 1s are never touched

    def test_with_no_page_one_remembered_no_page_two_is_sent(self, store):
        planned = strategist.queries(profile(store), store.cv_profile_cached(), BOARDS)
        assert not [q for q in strategist.page_two_worth_asking(planned, {}) if q.page == 2]


class TestATiersSearchesGoAFewAtOnce:
    """3 Dec: on 2 Dec Google tier 2's 19 searches went one by one, ~3.1 s apart, ~80 s in all.
    Now `strategist.SEARCHES_AT_ONCE` are in flight on the search's one Serper client, the cap
    still exact, and every answer handled in the plan's order whatever order it lands in."""

    @pytest.fixture
    def key(self, outbound, monkeypatch):
        from wera_agent.settings import get_settings

        monkeypatch.setenv("SERPER_API_KEY", "test-serper-key")
        get_settings.cache_clear()
        yield
        get_settings.cache_clear()

    @staticmethod
    def planned(n: int):
        from wera_agent.schemas.strategy import PlannedQuery

        return [PlannedQuery(q=f"query {i}", gl="gb", hl="en", source="open", tier=2, title="Backend Engineer") for i in range(n)]

    def test_at_most_four_at_once_the_cap_exact_and_answers_in_the_plans_order(self, key, monkeypatch):
        import threading
        import time

        from wera_agent.sources import serper as serper_module

        client = serper_module.Serper(max_queries=7, sleep=lambda _s: None)
        lock, live, peak, sent = threading.Lock(), [0], [0], []

        def send(self, q, _body, _key):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
                sent.append(q)
            n = int(q.split()[-1])
            time.sleep(0.02 * (4 - n % 4))  # later ones in a window answer first
            with lock:
                live[0] -= 1
                self.answered += 1
            return [result(f"https://builtinlondon.uk/job/backend-engineer/1200000{n}", f"Backend Engineer {n}")]

        monkeypatch.setattr(serper_module.Serper, "_send", send)
        handled: list[str] = []
        queue = TargetQueue(fakeredis.FakeRedis(decode_responses=True), "5-abc")
        out = strategist.discover(
            self.planned(12),
            [2],
            serper=client,
            queue=queue,
            known_urls=set(),
            sites=BOARDS,
            robots=AllowAll(),
            fetch=lambda _u: None,
            on_asked=lambda query, _postings: handled.append(query.q),
        )

        assert peak[0] == strategist.SEARCHES_AT_ONCE == 4  # four at once, never more
        assert len(sent) == client.sent == 7 and client.stopped == "cap"  # the cap, exactly
        assert handled == [f"query {i}" for i in range(7)]  # in the plan's order
        assert out.results == 7 and client.credits_used == 7

    def test_a_client_that_cant_take_it_is_asked_one_at_a_time_in_order(self, store, monkeypatch):
        import threading
        import time

        lock, live, peak = threading.Lock(), [0], [0]

        class OneAtATime(FakeSerper):
            def search(self, q, *, gl, hl, page=1):
                with lock:
                    live[0] += 1
                    peak[0] = max(peak[0], live[0])
                time.sleep(0.01)
                try:
                    return super().search(q, gl=gl, hl=hl, page=page)
                finally:
                    with lock:
                        live[0] -= 1

        fake = OneAtATime({})
        strategist.discover(
            self.planned(6),
            [2],
            serper=fake,  # type: ignore[arg-type]
            queue=TargetQueue(fakeredis.FakeRedis(decode_responses=True), "5-abc"),
            known_urls=set(),
            sites=BOARDS,
            robots=AllowAll(),
            fetch=lambda _u: None,
        )
        assert peak[0] == 1
        assert fake.asked == [f"query {i}" for i in range(6)]
