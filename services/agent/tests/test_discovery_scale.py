"""M36 (9 Dec): discovery at scale — every board WERA can find, into the shared table, for everyone.

Four passes, each pinned here: the nightly adoption over every open job's and corpus feed posting's
apply link (switched-off vendors' boards recorded, dead links remembered and left alone); a board's tags
from its own open postings; Serper `site:` searches aimed at the (role family × country) cells the
corpus covers worst, inside a capped share of the Serper day; and Common Crawl's URL index, paged,
deduplicated to boards, known boards skipped, the rest confirmed by one paced fetch. Every HTTP call
is answered by respx (or a fake Serper); none reaches a network. Dry runs write nothing.
"""

from datetime import date

import httpx
import pytest
import respx
from sqlalchemy import select

from wera_agent.api import scheduler
from wera_agent.clock import iso, now_ms
from wera_agent.config import Company, VendorSwitch, wera
from wera_agent.db.models import CompanyRow, PostingRow, ProfileRow
from wera_agent.db.session import transaction
from wera_agent.services import board_discovery
from wera_agent.services import companies as watchlist
from wera_agent.services.accounts import ensure_account
from wera_agent.settings import get_settings
from wera_agent.sources import ats_feeds, commoncrawl
from wera_agent.sources.serper import Result

TODAY = date(2026, 12, 9)
GH = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
CDX = "https://index.commoncrawl.org/CC-MAIN-2026-49-index"
COLLECTIONS = [
    {"id": "CC-MAIN-2026-49", "name": "November 2026 Index", "cdx-api": CDX},
    {"id": "CC-MAIN-2026-44", "name": "October 2026 Index", "cdx-api": "https://index.commoncrawl.org/CC-MAIN-2026-44-index"},
]


def gh_answer(title: str = "Analyst", name: str = "Acme Ltd") -> httpx.Response:
    job = {"id": 1, "title": title, "absolute_url": "https://x", "location": {"name": "London"}, "company_name": name}
    return httpx.Response(200, json={"jobs": [job]})


def posting(
    n: int,
    title: str,
    *,
    country: str | None = "GB",
    kind: str = "feed",
    vendor: str = "himalayas",
    token: str | None = None,
    apply: str | None = None,
    closed: bool = False,
) -> PostingRow:
    at = iso(now_ms())
    return PostingRow(
        key=f"{vendor}:{token or '-'}:{n}",
        source_kind=kind,
        vendor=vendor,
        board_token=token,
        external_id=str(n),
        title=title,
        title_norm=title.casefold(),
        company="Co",
        country=country,
        first_seen=at,
        changed_at=at,
        closed_at=at if closed else None,
        content_hash=f"h{n}",
        data={"title": title, "apply_url": apply} if apply else {"title": title},
    )


def add(*rows) -> None:
    with transaction() as session:
        session.add_all(rows)


def board(token: str, vendor: str = "greenhouse", **kw) -> Company:
    return Company(name=token.title(), vendor=vendor, token=token, **kw)  # type: ignore[arg-type]


def in_service(*boards: Company) -> None:
    with transaction() as session:
        watchlist.upsert_found(session, list(boards), titles=[], countries=[], today=TODAY)


def rows() -> dict[tuple[str, str], CompanyRow]:
    with transaction() as session:
        found = session.scalars(select(CompanyRow)).all()
        session.expunge_all()
    return {(r.vendor, r.token): r for r in found}


def profile(account: str, titles: list[str], countries: list[str]) -> None:
    with transaction(account) as session:
        ensure_account(session, account)
        session.add(ProfileRow(user_id=account, data={"titles": titles, "countries": countries, "locations": []}))


# ---------------------------------------------------------------------------------------------------
# Nightly adoption: every open job's and corpus feed posting's apply link


class TestNightlyAdoption:
    @pytest.fixture
    def corpus(self, migrated, monkeypatch):
        # Gem switched off in `ats_vendors`: its boards are recorded, never fetched.
        monkeypatch.setattr(ats_feeds, "_switches", lambda: {"gem": VendorSwitch(enabled=False)})
        add(
            # A Himalayas posting that applies on the employer's own Greenhouse board, named three times.
            *[posting(n, "Data Analyst", apply=f"https://job-boards.greenhouse.io/acme/jobs/{n}") for n in (1, 2, 3)],
            posting(4, "Analyst", apply="https://job-boards.greenhouse.io/ghost/jobs/9"),
            posting(5, "Economist", apply="https://jobs.gem.com/globex/e1"),
            # A closed posting's board, and a crawled ATS posting's own link, are not chased.
            posting(6, "Analyst", apply="https://job-boards.greenhouse.io/shut/jobs/1", closed=True),
            posting(
                7, "Analyst", kind="ats", vendor="greenhouse", token="wise", apply="https://job-boards.greenhouse.io/other/jobs/1"
            ),
        )

    @pytest.fixture
    def feeds(self, outbound):
        with respx.mock(assert_all_called=False) as mock:
            yield {
                "acme": mock.get(url__startswith=GH.format(token="acme")).mock(return_value=gh_answer()),
                "ghost": mock.get(url__startswith=GH.format(token="ghost")).mock(return_value=httpx.Response(404)),
                "beta": mock.get(url__startswith=GH.format(token="beta")).mock(return_value=gh_answer("Engineer", "Beta")),
            }

    def test_reads_corpus_links_confirms_and_holds_switched_off_boards(self, corpus, feeds):
        done = board_discovery.adopt_nightly(today=TODAY)
        assert done.postings == 5, "open feed postings only: the closed one and the crawled ATS one are left out"
        assert feeds["acme"].call_count == feeds["ghost"].call_count == 1
        found = rows()
        acme = found[("greenhouse", "acme")]
        assert acme.enabled and acme.source == watchlist.SOURCE_JOBS and acme.name == "Acme Ltd"
        assert acme.matched_title == "Data Analyst" and acme.role_families == ["data"]
        held = found[("gem", "globex")]
        assert not held.enabled and held.last_status == watchlist.STATUS_HELD
        ghost = found[("greenhouse", "ghost")]
        assert not ghost.enabled and ghost.last_status == "didn't answer" and done.tried_added == 1
        assert ("greenhouse", "shut") not in found and ("greenhouse", "other") not in found

    def test_a_board_that_didn_t_confirm_is_left_alone_until_retry_days(self, corpus, feeds, monkeypatch):
        board_discovery.adopt_nightly(today=TODAY)
        again = board_discovery.adopt_nightly(today=TODAY)
        assert feeds["ghost"].call_count == 1, "tried last night: not fetched again"
        assert again.report.tried_recently == 1
        monkeypatch.setattr(wera().discovery, "retry_days", 0)
        board_discovery.adopt_nightly(today=TODAY)
        assert feeds["ghost"].call_count == 2

    def test_open_jobs_are_read_beside_the_corpus(self, corpus, feeds):
        from wera_agent.schemas.jobs import Job, JobSource, Location
        from wera_agent.services.store import save_job

        job = Job(
            id="j1",
            dedupe_key="x:j1",
            title="Engineer",
            company="Beta",
            location=Location(raw="London"),
            remote="hybrid",
            description_md="x",
            description_status="full",
            apply_url="https://boards.greenhouse.io/beta/jobs/7",
            sources=[JobSource(channel="board_search", detail="x", seen_at=iso(now_ms()))],
            language="en",
            first_seen=iso(now_ms()),
            lastSeen=iso(now_ms()),
            status="new",
        )
        with transaction() as session:
            save_job(session, job, created_at=iso(now_ms()))
        done = board_discovery.adopt_nightly(today=TODAY)
        assert done.jobs == 1 and feeds["beta"].call_count == 1
        assert rows()[("greenhouse", "beta")].enabled

    def test_the_board_most_links_name_goes_first_within_the_bound(self, corpus, feeds):
        done = board_discovery.adopt_nightly(today=TODAY, limit=1)
        assert feeds["acme"].call_count == 1 and feeds["ghost"].call_count == 0
        assert done.report.held_back == 1

    def test_a_dry_run_fetches_and_writes_nothing(self, corpus, feeds):
        done = board_discovery.adopt_nightly(today=TODAY, dry_run=True)
        assert sum(r.call_count for r in feeds.values()) == 0
        assert rows() == {}
        assert {c.token for c in done.report.candidates} == {"acme", "ghost", "globex"}


# ---------------------------------------------------------------------------------------------------
# Tags from a board's own postings


class TestRetag:
    @pytest.fixture
    def boards(self, migrated):
        in_service(board("acme", matched="Data Analyst"), board("quiet", matched="Data Analyst"))
        with transaction() as session:
            session.get(CompanyRow, ("greenhouse", "acme")).countries = ["GB"]
            session.get(CompanyRow, ("greenhouse", "quiet")).countries = ["GB"]
        add(
            posting(1, "Account Executive", kind="ats", vendor="greenhouse", token="acme", country="DE"),
            posting(2, "Senior Software Engineer", kind="ats", vendor="greenhouse", token="acme", country="DE"),
            posting(3, "Office Manager", kind="ats", vendor="greenhouse", token="acme", country="FR"),
            posting(4, "Pastry Chef", kind="ats", vendor="greenhouse", token="acme", country=None),
            posting(5, "Data Scientist", kind="ats", vendor="greenhouse", token="acme", country="GB", closed=True),
            # A feed posting is no board's own, whatever its vendor field says.
            posting(6, "Nurse", kind="feed", vendor="greenhouse", token="acme", country="IE"),
        )

    def test_families_and_countries_come_from_the_open_postings(self, boards):
        done = board_discovery.retag()
        assert (done.postings, done.boards, done.changed) == (4, 1, 1)
        acme = rows()[("greenhouse", "acme")]
        assert acme.role_families == ["operations", "sales", "software"]
        assert acme.countries == ["DE", "FR"], "most postings first; the closed one and the feed's are not the board's"
        quiet = rows()[("greenhouse", "quiet")]
        assert quiet.role_families == ["data"] and quiet.countries == ["GB"], "no postings yet: its tags stay"

    def test_a_rerun_writes_nothing_and_a_dry_run_nothing_at_all(self, boards):
        assert board_discovery.retag(dry_run=True).changed == 1
        assert rows()[("greenhouse", "acme")].role_families == ["data"]
        board_discovery.retag()
        assert board_discovery.retag().changed == 0

    def test_the_new_tags_hand_the_board_to_the_accounts_whose_work_it_advertises(self, boards):
        with transaction("ben") as session:
            assert watchlist.adopt(session, ["Sales Manager"], cap=60, today=TODAY) == 0
        board_discovery.retag()
        with transaction("ben") as session:
            assert watchlist.adopt(session, ["Sales Manager"], cap=60, today=TODAY) == 1


# ---------------------------------------------------------------------------------------------------
# Gap-driven Serper searches


class FakeSerper:
    """Answers each query with the links given for its number (1-based), and records what was asked."""

    def __init__(self, answers: dict[int, list[str]] | None = None):
        self.answers = answers or {}
        self.queries: list[tuple[str, str, int]] = []
        self.stopped: str | None = None
        self.errors: list[str] = []

    def search(self, q: str, *, gl: str, hl: str, page: int = 1) -> list[Result]:
        self.queries.append((q, gl, page))
        links = self.answers.get(len(self.queries), [])
        return [Result(url=u, title="", snippet="", date=None, position=i + 1) for i, u in enumerate(links)]


class FakeGuard:
    def __init__(self, spent_after: int | None = None):
        self.spent_after, self.asked = spent_after, 0

    def spent(self) -> bool:
        self.asked += 1
        return self.spent_after is not None and self.asked > self.spent_after


class TestGaps:
    @pytest.fixture
    def demand(self, migrated, monkeypatch):
        monkeypatch.setattr(wera().discovery.gaps, "postings_per_account", 50)
        profile("ana", ["Data Analyst", "Pastry Chef"], ["GB"])
        profile("ben", ["Data Scientist"], ["GB", "DE"])
        profile("cat", ["Software Engineer"], ["GB"])
        profile("dan", ["Data Analyst"], [])  # everywhere: no cell a site: search can aim at
        add(
            *[posting(n, "Software Engineer", country="GB") for n in range(60)],
            *[posting(100 + n, "Data Engineer", kind="ats", vendor="greenhouse", token="acme", country="GB") for n in range(10)],
            posting(200, "Senior Pastry Chef", country="GB"),
            posting(201, "Data Analyst", country="GB", closed=True),
        )

    def test_the_uncovered_cells_rank_first_and_a_covered_one_is_no_gap(self, demand):
        found = board_discovery.gaps()
        assert [(g.family, g.country, g.need, g.have, g.deficit) for g in found] == [
            ("data", "GB", 2, 10, 90),
            ("data", "DE", 1, 0, 50),
            ("other:chef pastry", "GB", 1, 1, 49),
        ]
        assert found[0].titles == ["Data Analyst", "Data Scientist"]

    def test_queries_are_site_searches_on_the_board_hosts_within_the_cap(self, demand):
        planned = board_discovery.plan(board_discovery.gaps(), today=TODAY, sites_per_query=4, pages=3, cap=5)
        assert len(planned) == 5
        assert [p.gl for p in planned] == ["gb"] * 4 + ["de"]
        assert all("site:" in p.q and "United Kingdom" in p.q for p in planned[:4])
        assert "(site:job-boards.greenhouse.io OR site:boards.greenhouse.io OR site:jobs.lever.co" in planned[0].q
        assert any("site:teamtailor.com" in p.q for p in planned)
        assert {p.page for p in planned} == {1 + TODAY.toordinal() % 3}

    def test_a_pass_sends_at_most_the_cap_and_writes_the_boards_it_confirms(self, demand, outbound):
        in_service(board("acme", "lever"))
        client = FakeSerper(
            {
                1: [
                    "https://job-boards.greenhouse.io/newco/jobs/1",
                    "https://job-boards.greenhouse.io/NewCo/jobs/2",  # the same board, another case
                    "https://jobs.lever.co/acme/abc",  # in service already
                    "https://job-boards.greenhouse.io/greenhousedemo/jobs/1",
                    "https://www.example.com/careers",
                ]
            }
        )
        with respx.mock(assert_all_called=False) as mock:
            newco = mock.get(url__startswith=GH.format(token="newco")).mock(return_value=gh_answer("Data Analyst", "NewCo"))
            done = board_discovery.discover_gaps(today=TODAY, client=client, guard=FakeGuard(), cap=5)
        assert len(client.queries) == done.asked == 5
        assert newco.call_count == 1
        written = rows()[("greenhouse", "newco")]
        assert written.enabled and written.source == watchlist.SOURCE_DISCOVERY
        assert written.matched_title in ("Data Analyst", "Data Scientist") and written.name == "NewCo"
        assert done.report.written == 1

    def test_the_pass_stops_when_the_searches_share_of_the_day_is_used(self, demand):
        client = FakeSerper()
        done = board_discovery.discover_gaps(today=TODAY, client=client, guard=FakeGuard(spent_after=2), cap=5)
        assert len(client.queries) == 2 and "share" in (done.stopped or "")

    def test_a_dry_run_plans_and_sends_nothing(self, demand):
        client = FakeSerper()
        done = board_discovery.discover_gaps(today=TODAY, dry_run=True, client=client, cap=5)
        assert len(done.planned) == 5 and client.queries == [] and rows() == {}

    def test_the_cap_is_a_share_of_the_serper_day(self, monkeypatch):
        monkeypatch.setitem(wera().guard.daily, "serper", 1666)
        assert board_discovery.gap_cap() == 166
        assert board_discovery.gap_cap(0.0) == 0

    def test_the_real_client_goes_through_serper_as_a_platform_lookup(self, demand, outbound, monkeypatch):
        monkeypatch.setenv("SERPER_API_KEY", "test-key")
        get_settings.cache_clear()
        with respx.mock(assert_all_called=False) as mock:
            sent = mock.post("https://google.serper.dev/search").mock(return_value=httpx.Response(200, json={"organic": []}))
            done = board_discovery.discover_gaps(today=TODAY, cap=3)
        bodies = [c.request.content.decode() for c in sent.calls]
        assert done.asked == len(bodies) == 3 and all("site:" in b for b in bodies)


# ---------------------------------------------------------------------------------------------------
# Common Crawl


def lines(*urls: str) -> str:
    return "\n".join(f'{{"url": "{u}"}}' for u in urls) + "\nnot json\n"


class TestCommonCrawl:
    PAGES = {
        0: lines(
            "https://job-boards.greenhouse.io/acme/jobs/1",
            "https://job-boards.greenhouse.io/acme/jobs/2",
            "https://job-boards.greenhouse.io/Acme",
            "https://job-boards.greenhouse.io/monzo/jobs/3",  # in the table: skipped
            "https://job-boards.greenhouse.io/oldco/jobs/3",  # retired: in the table all the same
            "https://job-boards.greenhouse.io/greenhousedemo/jobs/4",
            "https://job-boards.greenhouse.io/embed/job_app?for=acme",
        ),
        1: lines("https://job-boards.greenhouse.io/newco/jobs/5", "https://job-boards.greenhouse.io/ghost/jobs/6"),
        2: lines("https://job-boards.greenhouse.io/later/jobs/7"),
    }

    @pytest.fixture
    def index(self, migrated, outbound):
        in_service(board("monzo"))
        with transaction() as session:
            watchlist.record_held(session, [board("oldco")], today=TODAY)
        agents: list[str] = []
        state = {"busy": 1}

        def cdx(request):
            agents.append(request.headers["user-agent"])
            params = request.url.params
            if params["url"] != "job-boards.greenhouse.io/*":
                return httpx.Response(404, json={"message": "No Captures found"})
            if params.get("showNumPages"):
                if state["busy"]:
                    state["busy"] -= 1
                    return httpx.Response(503, text="Slow Down")
                return httpx.Response(200, json={"pages": 3, "pageSize": 5, "blocks": 13})
            assert params["fl"] == "url" and params["output"] == "json"
            return httpx.Response(200, text=self.PAGES[int(params["page"])])

        waits: list[float] = []
        with respx.mock(assert_all_called=False) as mock:
            mock.get("https://index.commoncrawl.org/collinfo.json").mock(return_value=httpx.Response(200, json=COLLECTIONS))
            mock.get(url__startswith=CDX).mock(side_effect=cdx)
            boards = {
                "acme": mock.get(url__startswith=GH.format(token="acme")).mock(return_value=gh_answer(name="Acme Ltd")),
                "newco": mock.get(url__startswith=GH.format(token="newco")).mock(return_value=gh_answer(name="NewCo")),
                "ghost": mock.get(url__startswith=GH.format(token="ghost")).mock(return_value=httpx.Response(404)),
                "later": mock.get(url__startswith=GH.format(token="later")).mock(return_value=gh_answer(name="Later")),
            }
            yield {
                "make": lambda: commoncrawl.Index(sleep=waits.append, clock=lambda: 0.0),
                "agents": agents,
                "waits": waits,
                "boards": boards,
            }

    def test_pages_are_read_politely_and_deduplicated_to_boards(self, index):
        scanned = commoncrawl.scan(["greenhouse"], index=index["make"](), max_pages=2)
        assert scanned.collection == "CC-MAIN-2026-49"
        first, second = scanned.patterns
        assert (first.pattern, first.pages, first.read) == ("job-boards.greenhouse.io/*", 3, [0, 1])
        assert (second.pattern, second.pages, second.read) == ("boards.greenhouse.io/*", 0, [])
        assert scanned.boards == [
            ("greenhouse", "acme"),
            ("greenhouse", "monzo"),
            ("greenhouse", "oldco"),
            ("greenhouse", "newco"),
            ("greenhouse", "ghost"),
        ]
        assert scanned.demo_left_out == 1
        # One at a time, `delay_seconds` apart, the 503 waited out too; our contact on every request.
        cfg = wera().discovery.commoncrawl
        assert index["waits"][:3] == [cfg.delay_seconds, cfg.retry_seconds, cfg.delay_seconds]
        assert index["waits"].count(cfg.delay_seconds) == scanned.requests - 1
        assert set(index["agents"]) == {wera().crawler.contact}

    def test_known_boards_are_skipped_and_the_rest_confirmed_within_the_limit(self, index):
        done = board_discovery.from_commoncrawl(today=TODAY, vendors=["greenhouse"], limit=2, index=index["make"]())
        calls = {token: route.call_count for token, route in index["boards"].items()}
        assert calls == {"acme": 1, "newco": 1, "ghost": 0, "later": 0}
        assert done.report.tried_recently == 2 and done.report.held_back == 2
        found = rows()
        assert found[("greenhouse", "acme")].enabled and found[("greenhouse", "acme")].name == "Acme Ltd"
        assert found[("greenhouse", "newco")].source == watchlist.SOURCE_DISCOVERY
        assert ("greenhouse", "Acme") not in found

        # The next run carries on: what the last one wrote is known now, and the ones it held are fetched.
        again = board_discovery.from_commoncrawl(today=TODAY, vendors=["greenhouse"], index=index["make"]())
        assert index["boards"]["ghost"].call_count == index["boards"]["later"].call_count == 1
        assert index["boards"]["acme"].call_count == 1 and again.tried_added == 1
        assert rows()[("greenhouse", "ghost")].last_status == "didn't answer"
        board_discovery.from_commoncrawl(today=TODAY, vendors=["greenhouse"], index=index["make"]())
        assert index["boards"]["ghost"].call_count == 1, "recorded as tried: Common Crawl never names it new again"

    def test_a_later_page_window_finds_the_boards_beyond_the_first(self, index):
        board_discovery.from_commoncrawl(today=TODAY, vendors=["greenhouse"], start_page=2, index=index["make"]())
        assert index["boards"]["later"].call_count == 1 and index["boards"]["acme"].call_count == 0

    def test_a_dry_run_reads_the_index_and_fetches_and_writes_no_board(self, index):
        before = rows()
        done = board_discovery.from_commoncrawl(today=TODAY, vendors=["greenhouse"], dry_run=True, index=index["make"]())
        assert sum(r.call_count for r in index["boards"].values()) == 0
        assert rows().keys() == before.keys()
        assert [c.token for c in done.report.candidates] == ["acme", "newco", "ghost", "later"]

    def test_a_removed_vendor_has_no_patterns(self):
        """14 Dec: Workday employer boards were removed, so Common Crawl is never asked for them."""
        assert "workday" not in commoncrawl.DEFAULT_VENDORS
        assert commoncrawl.patterns_for("workday") == []
        assert commoncrawl.patterns_for("teamtailor") == ["*.teamtailor.com"]

    def test_the_command_dry_run_reads_the_index_and_writes_nothing(self, index, monkeypatch, capsys):
        from wera_agent.cli import main

        monkeypatch.setattr(wera().discovery.commoncrawl, "delay_seconds", 0.0)
        monkeypatch.setattr(wera().discovery.commoncrawl, "retry_seconds", 0.0)
        before = rows()
        assert main(["discover", "commoncrawl", "--vendor", "greenhouse", "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "CC-MAIN-2026-49" in out and "would confirm 4 board(s)" in out
        assert rows().keys() == before.keys()
        assert main(["discover", "commoncrawl", "--vendor", "nope"]) == 1


# ---------------------------------------------------------------------------------------------------
# The commands


class TestCommands:
    def test_each_refuses_in_demo_mode(self, migrated):
        from wera_agent.cli import main

        for source in ("saved", "gaps", "commoncrawl"):
            assert main(["discover", source, "--dry-run"]) == 1

    def test_gaps_dry_run_prints_the_plan_and_sends_nothing(self, migrated, outbound, monkeypatch, capsys):
        from wera_agent.cli import main

        profile("ana", ["Data Analyst"], ["GB"])
        monkeypatch.setattr(board_discovery, "_serper", lambda *a: pytest.fail("a dry run built a Serper client"))
        assert main(["discover", "gaps", "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "data" in out and "site:" in out and "no query was sent" in out

    def test_saved_and_retag_dry_runs(self, migrated, outbound, capsys):
        from wera_agent.cli import main

        add(posting(1, "Data Analyst", apply="https://job-boards.greenhouse.io/acme/jobs/1"))
        assert main(["discover", "saved", "--dry-run"]) == 0
        assert "would confirm 1 board(s)" in capsys.readouterr().out
        assert main(["companies", "retag", "--dry-run"]) == 0
        assert rows() == {}


# ---------------------------------------------------------------------------------------------------
# The schedule


def test_the_discovery_jobs_are_scheduled_only_when_switched_on(monkeypatch):
    ids = {job.id for job in scheduler.build().get_jobs()}
    assert not ids & {"discovery-gaps", "discovery-adopt", "discovery-retag"}
    monkeypatch.setattr(wera().discovery.gaps, "enabled", True)
    monkeypatch.setattr(wera().discovery.retag, "enabled", True)
    jobs = {job.id: job for job in scheduler.build().get_jobs()}
    assert {"discovery-gaps", "discovery-retag"} <= jobs.keys() and "discovery-adopt" not in jobs
    trigger = jobs["discovery-gaps"].trigger
    assert "hour='0'" in str(trigger) and str(trigger.timezone) == "UTC"
