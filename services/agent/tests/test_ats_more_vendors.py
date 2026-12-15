"""M33 (8 Dec): every posting of every board, and three more vendors.

SmartRecruiters is read to its `totalFound`, and SmartRecruiters, BambooHR and Polymer fetch details
only for postings the caller doesn't already hold (`known`). Pinpoint, Gem and Polymer are documented
public APIs, read by default. A vendor switched off in `config/wera.yaml` `ats_vendors` has its boards
recorded and never fetched, watched or adopted. 14 Dec: Workday, Rippling, Breezy and Manatal employer
boards were removed (their terms don't allow commercial use).

The payloads below are small, made in each vendor's published or observed shape. Every HTTP call is
answered by respx; none reaches a network.
"""

from collections import Counter
from datetime import date

import httpx
import pytest
import respx
from sqlalchemy import select

from wera_agent.config import Company, VendorSwitch
from wera_agent.db.models import AccountWatchRow, CompanyRow
from wera_agent.db.session import transaction
from wera_agent.schemas.jobs import Ats
from wera_agent.services import companies as watchlist
from wera_agent.services import company_import
from wera_agent.sources import ats_discovery, ats_feeds
from wera_agent.sources.provider_guard import Guard

TODAY = date(2026, 12, 8)


def company(vendor: str, token: str = "acme", name: str = "Acme") -> Company:
    return Company(name=name, vendor=vendor, token=token)  # type: ignore[arg-type]


@pytest.fixture
def paused(monkeypatch) -> list[float]:
    """The waits the feed layer would sleep before a 429's one retry."""
    waits: list[float] = []
    monkeypatch.setattr(ats_feeds, "_pause", waits.append)
    return waits


@pytest.fixture
def no_shared_state(monkeypatch) -> None:
    monkeypatch.setattr(ats_feeds, "shared_redis", lambda: None)


# ---------------------------------------------------------------------------------------------------
# Payloads

PINPOINT_BODY = {
    "data": [
        {
            "id": "1041",
            "title": "Senior Data Analyst",
            "url": "https://acme.pinpointhq.com/en/postings/5c1b2a8e-1041",
            "path": "/en/postings/5c1b2a8e-1041",
            "description": "<p>You will own our reporting.</p>",
            "key_responsibilities": "<ul><li>Build dashboards</li></ul>",
            "skills_knowledge_expertise": "<ul><li>SQL</li></ul>",
            "benefits": "<p>25 days&#39; holiday</p>",
            "location": {"city": "London", "name": "London HQ", "province": "England", "country": "United Kingdom"},
            "workplace_type": "hybrid",
            "workplace_type_text": "Hybrid",
            "compensation_visible": True,
            "compensation_minimum": 50000,
            "compensation_maximum": 60000,
            "compensation_currency": "GBP",
            "compensation_frequency": "year",
            "deadline_at": "2026-12-31T23:59:00.000Z",
        },
        {
            "id": "1042",
            "title": "Support Engineer",
            "description": "<p>Help our customers.</p>",
            "location": {"name": "Remote"},
            "workplace_type": "remote",
            "compensation": "£40,000",
            "compensation_visible": False,
        },
    ]
}

GEM_BODY = [
    {
        "id": "a1b2",
        "title": "Platform Engineer",
        "absolute_url": "https://jobs.gem.com/acme/a1b2",
        "location": {"name": "Berlin, Germany"},
        "location_type": "hybrid",
        "content": "&lt;p&gt;Build &amp;amp; run&lt;/p&gt;",
        "content_plain": "Build and run the platform.",
        "first_published_at": "2026-12-01T09:00:00Z",
    },
    {
        "id": "c3d4",
        "title": "Office Manager",
        "absolute_url": "https://jobs.gem.com/acme/c3d4",
        "location": {"name": "Paris, France"},
        "location_type": "in_office",
        "content": "<p>Keep the office running.</p>",
        "first_published_at": "2026-11-30T09:00:00Z",
    },
]

POLYMER_PAGES = {
    "1": {
        "items": [
            {
                "id": 501,
                "title": "Product Designer",
                "display_location": "New York, NY",
                "remoteness_pretty": "Hybrid",
                "job_post_url": "https://jobs.polymer.co/acme/501",
                "published_at": "2026-11-28T12:00:00Z",
            }
        ],
        "meta": {"page": 1, "next_page": 2},
    },
    "2": {
        "items": [
            {
                "id": 502,
                "title": "Account Executive",
                "display_location": "Remote",
                "remoteness_pretty": "Remote",
                "job_post_url": "https://jobs.polymer.co/acme/502",
                "published_at": "2026-11-29T12:00:00Z",
            }
        ],
        "meta": {"page": 2, "next_page": None},
    },
}


def sr_rows(start: int, count: int) -> list[dict]:
    return [
        {
            "id": str(7440000 + n),
            "name": f"Chef {n}",
            "company": {"identifier": "Acme"},
            "releasedDate": "2026-12-01T10:00:00Z",
            "location": {"city": "Dublin", "country": "ie", "fullLocation": "Dublin, Ireland", "remote": False},
        }
        for n in range(start, start + count)
    ]


SR_DETAIL = {"jobAd": {"sections": {"jobDescription": {"text": "<p>Cook well.</p>"}}}}


# ---------------------------------------------------------------------------------------------------
# The documented three


class TestPinpoint:
    def test_postings_read_with_their_parts_pay_and_deadline(self, outbound):
        with respx.mock() as mock:
            mock.get("https://acme.pinpointhq.com/postings.json").mock(return_value=httpx.Response(200, json=PINPOINT_BODY))
            jobs, error = ats_feeds.fetch_company(company("pinpoint"))
        assert error is None
        analyst, support = jobs
        assert (analyst.ats.vendor, analyst.ats.board_token, analyst.ats.job_id) == ("pinpoint", "acme", "1041")
        assert (analyst.title, analyst.company) == ("Senior Data Analyst", "Acme")
        assert (analyst.location.city, analyst.location.country) == ("London", "United Kingdom")
        assert analyst.remote == "hybrid"
        assert analyst.apply_url == "https://acme.pinpointhq.com/en/postings/5c1b2a8e-1041"
        assert "Key responsibilities\n- Build dashboards" in analyst.description
        assert "25 days' holiday" in analyst.description
        assert analyst.description.endswith("Salary: GBP 50,000–60,000 a year")
        assert analyst.posted_at is None and analyst.closes_at == "2026-12-31"
        # A posting that hides its pay says nothing about it; one with no link gets its page's.
        assert "Salary" not in support.description and support.remote == "remote"
        assert support.apply_url == "https://acme.pinpointhq.com/en/postings/1042"


class TestGem:
    def test_posts_read_with_plain_text_place_and_workplace(self, outbound):
        with respx.mock() as mock:
            mock.get("https://api.gem.com/job_board/v0/acme/job_posts/").mock(return_value=httpx.Response(200, json=GEM_BODY))
            jobs, error = ats_feeds.fetch_company(company("gem"))
        assert error is None
        platform, office = jobs
        assert platform.description == "Build and run the platform."
        assert (platform.location.city, platform.location.country) == ("Berlin", "Germany")
        assert platform.remote == "hybrid" and office.remote == "onsite"
        assert platform.posted_at == "2026-12-01T09:00:00Z"
        assert platform.apply_url == "https://jobs.gem.com/acme/a1b2"
        assert office.description == "Keep the office running."


class TestPolymer:
    def test_pages_until_next_page_is_empty_then_each_detail(self, outbound, paused):
        with respx.mock() as mock:
            listing = mock.get(url__regex=r"https://api\.polymer\.co/v1/hire/organizations/acme/jobs(\?page=\d+)?$").mock(
                side_effect=lambda request: httpx.Response(200, json=POLYMER_PAGES[request.url.params.get("page", "1")])
            )
            details = mock.get(url__regex=r"https://api\.polymer\.co/v1/hire/organizations/acme/jobs/\d+$").mock(
                side_effect=lambda request: httpx.Response(
                    200, json={"id": int(request.url.path.rsplit("/", 1)[-1]), "description": "<p>The whole job.</p>"}
                )
            )
            jobs, error = ats_feeds.fetch_company(company("polymer"))
        assert error is None
        assert listing.call_count == 2, "page 2 says there is no next page, so there is no third ask"
        assert details.call_count == 2
        designer, seller = jobs
        assert (designer.ats.job_id, designer.title, designer.remote) == ("501", "Product Designer", "hybrid")
        assert designer.description == "The whole job." and seller.remote == "remote"
        assert designer.apply_url == "https://jobs.polymer.co/acme/501"
        assert paused == []

    def test_a_429_is_waited_out_once_then_the_asking_stops(self, outbound, paused):
        pages = {"1": {"items": [{"id": 1, "title": "A"}, {"id": 2, "title": "B"}], "meta": {"next_page": None}}}
        with respx.mock() as mock:
            mock.get("https://api.polymer.co/v1/hire/organizations/acme/jobs").mock(
                return_value=httpx.Response(200, json=pages["1"])
            )
            details = mock.get(url__regex=r".*/jobs/\d+$").mock(return_value=httpx.Response(429, headers={"Retry-After": "3"}))
            jobs, error = ats_feeds.fetch_company(company("polymer"))
        # The list answered, so the board did; the first detail was asked twice, the second never.
        assert error is None and [j.title for j in jobs] == ["A", "B"]
        assert details.call_count == 2 and paused == [3.0]
        assert all(j.description == "" for j in jobs)

    def test_a_429_then_an_answer_keeps_the_detail(self, outbound, paused):
        with respx.mock() as mock:
            mock.get("https://api.polymer.co/v1/hire/organizations/acme/jobs").mock(
                return_value=httpx.Response(200, json={"items": [{"id": 1, "title": "A"}], "meta": {}})
            )
            mock.get("https://api.polymer.co/v1/hire/organizations/acme/jobs/1").mock(
                side_effect=[httpx.Response(429), httpx.Response(200, json={"job": {"description": "<p>Text.</p>"}})]
            )
            jobs, _ = ats_feeds.fetch_company(company("polymer"))
        assert jobs[0].description == "Text." and paused == [2.0]


# ---------------------------------------------------------------------------------------------------
# SmartRecruiters and BambooHR: all of every board, details for the new postings only


class TestSmartRecruitersPaging:
    @pytest.fixture
    def board(self, outbound):
        """230 postings, 100 a page, each with a detail."""

        def page(request):
            offset = int(request.url.params["offset"])
            assert request.url.params["limit"] == "100"
            return httpx.Response(
                200, json={"offset": offset, "limit": 100, "totalFound": 230, "content": sr_rows(offset, min(100, 230 - offset))}
            )

        with respx.mock(assert_all_called=False) as mock:
            pages = mock.get(url__regex=r".*/v1/companies/acme/postings\?").mock(side_effect=page)
            details = mock.get(url__regex=r".*/v1/companies/acme/postings/\d+$").mock(
                return_value=httpx.Response(200, json=SR_DETAIL)
            )
            yield pages, details

    def test_every_page_to_total_found_and_no_further(self, board):
        pages, details = board
        jobs, error = ats_feeds.fetch_company(company("smartrecruiters"))
        assert error is None and len(jobs) == 230
        assert [int(c.request.url.params["offset"]) for c in pages.calls] == [0, 100, 200]
        # The watchlist's own read still fetches the first DETAIL_LIMIT details, as before.
        assert details.call_count == ats_feeds.DETAIL_LIMIT
        assert sum(1 for j in jobs if j.description) == ats_feeds.DETAIL_LIMIT

    def test_a_caller_holding_some_postings_gets_details_for_the_rest_only(self, board):
        _pages, details = board
        held = {str(7440000 + n) for n in range(220)}
        got = ats_feeds.fetch_body(company("smartrecruiters"), Guard(None, "ats-smartrecruiters"), cache=False, known=held)
        assert got.error is None and details.call_count == 10
        assert set(got.body["details"]) == {str(7440000 + n) for n in range(220, 230)}
        assert ats_feeds.complete(got.body)

    def test_with_the_watchlist_filters_only_wanted_postings_are_detailed_kept_first(self, board):
        # 14 Dec: a 700-posting board had 25 details read whatever they were, at a request a second,
        # while the filters hid all but one. Now only what they'd keep, then the near misses.
        _pages, details = board
        rank = {"Chef 7": 1, "Chef 150": 2, "Chef 3": 2}
        got = ats_feeds.fetch_body(
            company("smartrecruiters"), Guard(None, "ats-smartrecruiters"), cache=False, wanted=lambda j: rank.get(j.title, 0)
        )
        assert got.error is None and details.call_count == 3
        assert [c.request.url.path.rsplit("/", 1)[1] for c in details.calls] == ["7440003", "7440150", "7440007"]
        assert set(got.body["details"]) == {"7440003", "7440150", "7440007"}

    def test_a_cached_board_is_topped_up_with_the_wanted_details_it_lacks(self, board, monkeypatch):
        import fakeredis

        from wera_agent.sources import provider_guard

        monkeypatch.setattr(provider_guard, "PACE_MS", 0)
        pages, details = board
        guard = Guard(fakeredis.FakeRedis(decode_responses=True), "ats-smartrecruiters")
        first = ats_feeds.fetch_body(company("smartrecruiters"), guard, wanted=lambda j: j.title == "Chef 1")
        assert set(first.body["details"]) == {"7440001"} and pages.call_count == 3
        # Another account, other titles: no list pages read again, one detail for what it wants.
        second = ats_feeds.fetch_body(company("smartrecruiters"), guard, wanted=lambda j: j.title in ("Chef 1", "Chef 2"))
        assert pages.call_count == 3 and details.call_count == 2
        assert set(second.body["details"]) == {"7440001", "7440002"}
        # Kept for the next one, which asks nothing.
        ats_feeds.fetch_body(company("smartrecruiters"), guard, wanted=lambda j: j.title == "Chef 2")
        assert details.call_count == 2

    def test_a_slow_board_is_announced_and_a_raising_on_read_stops_the_fetch(self, board, no_shared_state):
        said: list[str] = []

        class Stop(Exception):
            pass

        def on_read(done: int, total: int, sentence: str) -> None:
            said.append(sentence)
            raise Stop

        with pytest.raises(Stop):
            ats_feeds.fetch_all([company("smartrecruiters"), company("smartrecruiters", "beta")], on_read=on_read)
        pages, _details = board
        assert said == ["Acme · reading its smartrecruiters board (1 of 2)"] and pages.call_count == 0

    def test_the_helper_fetches_the_ids_it_is_given(self, board):
        _pages, details = board
        out = ats_feeds.details_for(company("smartrecruiters"), ["7440001", "7440002"], ats_feeds.paced(None))
        assert set(out) == {"7440001", "7440002"} and details.call_count == 2

    def test_a_list_cut_at_the_page_cap_closes_nothing(self, board, monkeypatch, no_shared_state):
        monkeypatch.setitem(ats_feeds.MAX_PAGES, "smartrecruiters", 2)
        result = ats_feeds.fetch_all([company("smartrecruiters")])
        assert len(result.jobs) == 200
        assert result.answered == {"smartrecruiters:acme"} and result.partial == {"smartrecruiters:acme"}
        # A job past the cap was not read, not closed.
        far = Ats(vendor="smartrecruiters", board_token="acme", job_id="7440225")
        assert ats_feeds.closed_tokens(result, {"j1": far}) == []

    def test_a_whole_list_still_closes_what_left_it(self, board, no_shared_state):
        result = ats_feeds.fetch_all([company("smartrecruiters")])
        gone = Ats(vendor="smartrecruiters", board_token="acme", job_id="9999999")
        assert result.partial == set()
        assert ats_feeds.closed_tokens(result, {"j1": gone}) == ["j1"]


class TestBambooHRKnown:
    def test_details_only_for_openings_the_caller_lacks(self, outbound):
        listing = {"result": [{"id": str(n), "jobOpeningName": f"Role {n}", "location": {"city": "Leeds"}} for n in range(5)]}
        detail = {"result": {"jobOpening": {"description": "<p>Role text.</p>", "datePosted": "2026-12-01"}}}
        with respx.mock() as mock:
            mock.get("https://acme.bamboohr.com/careers/list").mock(return_value=httpx.Response(200, json=listing))
            asked = mock.get(url__regex=r"https://acme\.bamboohr\.com/careers/\d+/detail").mock(
                return_value=httpx.Response(200, json=detail)
            )
            got = ats_feeds.fetch_body(company("bamboohr"), Guard(None, "ats-bamboohr"), cache=False, known={"0", "1", "2"})
        assert asked.call_count == 2 and set(got.body["details"]) == {"3", "4"}
        jobs = ats_feeds.parse(company("bamboohr"), got.body)
        assert [bool(j.description) for j in jobs] == [False, False, False, True, True]


# ---------------------------------------------------------------------------------------------------
# The switches


@pytest.fixture
def switched_off(monkeypatch) -> None:
    """Gem and Pinpoint switched off in `ats_vendors`: the state a person's `enabled: false` leaves."""
    off = {v: VendorSwitch(enabled=False) for v in ("gem", "pinpoint")}
    monkeypatch.setattr(ats_feeds, "_switches", lambda: off)


REMOVED = ["workday", "rippling", "breezy", "manatal"]


class TestTheSwitches:
    def test_the_shipped_config_reads_every_vendor_it_has_a_reader_for(self):
        assert all(ats_feeds.vendor_allowed(v) for v in ats_feeds.PARSERS)
        assert {"pinpoint", "gem", "polymer"} <= set(ats_feeds.PARSERS)

    @pytest.mark.parametrize("vendor", REMOVED)
    def test_a_removed_vendor_has_no_reader_and_is_never_asked(self, outbound, vendor):
        """14 Dec: Workday, Rippling, Breezy and Manatal employer boards were removed (their terms don't
        allow commercial use). A board stored before that is refused before anything is asked."""
        assert vendor not in ats_feeds.PARSERS and vendor not in ats_feeds.URLS
        assert "no reader" in ats_feeds.vendor_refusal(vendor)
        board = Company.model_construct(name="Acme", vendor=vendor, token="acme", enabled=True, pinned=False)
        with respx.mock(assert_all_called=False) as mock:
            mock.route().mock(return_value=httpx.Response(200, json=[]))
            got = ats_feeds.fetch_one(board)
            assert mock.calls.call_count == 0
        assert got.paused and got.jobs == []

    def test_a_vendor_can_be_switched_off(self, monkeypatch):
        monkeypatch.setattr(ats_feeds, "_switches", lambda: {"gem": VendorSwitch(enabled=False)})
        assert "switched off" in ats_feeds.vendor_refusal("gem")
        assert ats_feeds.vendor_allowed("greenhouse")

    def test_a_switched_off_board_is_held_not_failed_by_the_watchlist(self, no_shared_state, switched_off):
        result = ats_feeds.fetch_all([company("gem")])
        assert result.skipped == {"gem:acme"} and result.answered == set()

    def test_a_switched_off_board_is_recorded_not_watched_or_adopted(self, migrated, monkeypatch, switched_off):
        board = Company(name="Acme", vendor="gem", token="acme", matched="Data Analyst")
        with transaction() as session:
            watchlist.upsert_found(session, [board], titles=["Data Analyst"], countries=[], today=TODAY)
            watchlist.add_watches(session, [board], cap=60, source=watchlist.SOURCE_MATCH, today=TODAY)
            assert watchlist.watched(session) == []
        with transaction("ben") as session:
            assert watchlist.adopt(session, ["Data Analyst"], cap=60, today=TODAY) == 0
        # Switched back on: the same board is watched and adopted.
        monkeypatch.setattr(ats_feeds, "_switches", lambda: {})
        with transaction() as session:
            assert [c.token for c in watchlist.watched(session)] == ["acme"]
        with transaction("ben") as session:
            assert watchlist.adopt(session, ["Data Analyst"], cap=60, today=TODAY) == 1

    def test_a_stored_board_of_a_removed_vendor_is_never_loaded(self, migrated):
        """Boards recorded before 14 Dec stay in the table, inert: never watched, adopted or due."""
        token = "acme|wd5|External"
        with transaction() as session:
            session.add(
                CompanyRow(
                    vendor="workday",
                    token=token,
                    name="Acme",
                    matched_title="Data Analyst",
                    source=watchlist.SOURCE_JOBS,
                    enabled=True,
                )
            )
            session.flush()
            session.add(AccountWatchRow(vendor="workday", token=token, added_on=TODAY, source=watchlist.SOURCE_MATCH))
            session.flush()
            assert watchlist.watched(session) == []
        with transaction("ben") as session:
            assert watchlist.adopt(session, ["Data Analyst"], cap=60, today=TODAY) == 0


class TestSavedJobsAdoption:
    LINKS = [
        {"title": "Data Analyst", "applyUrl": "https://jobs.gem.com/acme/a1b2c3"},
        {"title": "Sales Lead", "applyUrl": "https://acme.pinpointhq.com/en/postings/5c1b2a8e-1041"},
    ]

    def test_switched_off_boards_are_recorded_without_a_fetch(self, migrated, monkeypatch, switched_off):
        def no_fetch(*_a, **_kw):
            raise AssertionError("a switched-off board must not be fetched")

        monkeypatch.setattr(ats_feeds, "fetch_one", no_fetch)
        report = company_import.adopt_from_jobs(self.LINKS, today=TODAY, limit=1)
        assert report.held_back == 0, "a board that isn't fetched costs nothing against the limit"
        assert [o.state for o in report.outcomes] == [company_import.SWITCHED_OFF] * 2
        with transaction() as session:
            rows = session.scalars(select(CompanyRow).order_by(CompanyRow.vendor)).all()
        assert [(r.vendor, r.token, r.enabled, r.last_status) for r in rows] == [
            ("gem", "acme", False, watchlist.STATUS_HELD),
            ("pinpoint", "acme", False, watchlist.STATUS_HELD),
        ]
        # A rerun finds them recorded already.
        company_import.adopt_from_jobs(self.LINKS, today=TODAY)
        with transaction() as session:
            assert len(session.scalars(select(CompanyRow)).all()) == 2

    def test_switched_on_the_next_pass_confirms_and_enables_them(self, migrated, monkeypatch, switched_off):
        monkeypatch.setattr(ats_feeds, "fetch_one", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError))
        company_import.adopt_from_jobs(self.LINKS, today=TODAY)  # switched off: recorded, not fetched
        monkeypatch.setattr(ats_feeds, "_switches", lambda: {})
        fetched: list[str] = []

        def answered(board, *, redis=None):
            fetched.append(board.board)
            job = ats_feeds.FeedJob(
                ats=Ats(vendor=board.vendor, board_token=board.token, job_id="R1"),
                title="Data Analyst",
                company="Acme Holdings plc",
                location=ats_feeds._location("London"),
                apply_url="https://x",
                description="",
                posted_at=None,
            )
            return ats_feeds.Fetched([job])

        monkeypatch.setattr(ats_feeds, "fetch_one", answered)
        report = company_import.adopt_from_jobs(self.LINKS, today=TODAY)
        assert sorted(fetched) == ["gem:acme", "pinpoint:acme"]
        assert {o.state for o in report.outcomes} == {"answered"}
        with transaction() as session:
            rows = session.scalars(select(CompanyRow)).all()
        assert all(r.enabled and r.last_status == "ok" for r in rows)

    def test_an_organisation_s_workday_site_is_not_an_employer_board(self):
        imf = {
            "title": "Economist",
            "ats": {"vendor": "workday", "boardToken": "imf", "jobId": "26-R9861"},
            "applyUrl": "https://imf.wd5.myworkdayjobs.com/IMF/job/USA-Washington-DC/Economist-Program-2027_26-R9861",
        }
        assert company_import.boards_from_jobs([imf]) == (1, [])
        assert not ats_feeds.is_board("workday", "imf")
        assert ats_feeds.board_company("workday:imf") is None

    def test_hold_back_counts_only_what_it_would_fetch(self, switched_off):
        cands = [
            company_import.Candidate("gem", "held", None, None, None, "jobs", from_url=True),
            company_import.Candidate("lever", "acme", None, None, None, "jobs", from_url=True),
            company_import.Candidate("lever", "beta", None, None, None, "jobs", from_url=True),
        ]
        kept, held = company_import.hold_back(cands, in_service=set(), limit=1)
        assert [c.token for c in kept] == ["held", "acme"] and held == 1


def test_record_feed_counts_nothing_against_a_held_board(migrated, no_shared_state, switched_off):
    board = company("gem")
    with transaction() as session:
        watchlist.upsert_found(session, [board], titles=[], countries=[], today=TODAY)
    result = ats_feeds.fetch_all([board])
    with transaction() as session:
        watchlist.record_feed(session, [board], answered=result.answered, job_counts=Counter(), skipped=result.skipped)
        assert session.get(CompanyRow, ("gem", "acme")).consecutive_failures == 0


# ---------------------------------------------------------------------------------------------------
# Reading boards from links


class TestBoardsFromLinks:
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("https://acme.pinpointhq.com/en/postings/5c1b2a8e-1041", ("pinpoint", "acme")),
            ("https://acme.pinpointhq.com/", ("pinpoint", "acme")),
            ("https://jobs.gem.com/acme/a1b2c3", ("gem", "acme")),
            ("https://jobs.gem.com/acme-labs", ("gem", "acme-labs")),
            ("https://jobs.polymer.co/acme/501", ("polymer", "acme")),
        ],
    )
    def test_each_new_vendor_s_token_is_read_where_it_puts_it(self, url, expected):
        assert ats_discovery.board_from_url(url) == expected
        assert ats_feeds.is_board(*expected)

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.pinpointhq.com/",
            "https://app.pinpointhq.com/x",
            "https://developers.pinpointhq.com/docs",
            "https://jobs.gem.com/",
            "https://www.gem.com/pricing",
            "https://jobs.polymer.co/hire",
            "https://www.breezy.hr/",
            "https://developer.breezy.hr/docs",
            "https://app.breezy.hr/signin",
            "https://ats.rippling.com/",
            "https://www.rippling.com/careers",
            "https://www.careers-page.com/",
            # 14 Dec: the removed vendors' boards are no boards WERA reads.
            "https://ats.rippling.com/acme/jobs/9f1e",
            "https://acme.breezy.hr/p/abc123-sales-lead",
            "https://www.careers-page.com/acme/job/AB12CD",
            "https://acme.wd5.myworkdayjobs.com/en-US/External/job/London/Analyst_R1",
            "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/careers/jobs",
        ],
    )
    def test_the_vendors_own_pages_are_never_boards(self, url):
        assert ats_discovery.board_from_url(url) is None

    @pytest.mark.parametrize(
        ("vendor", "token"),
        [
            ("pinpoint", "acme"),
            ("gem", "acme"),
            ("polymer", "acme"),
        ],
    )
    def test_the_careers_page_reads_back_to_the_same_board(self, vendor, token):
        page = ats_feeds.careers_url(Ats(vendor=vendor, board_token=token, job_id="1"))  # type: ignore[arg-type]
        assert ats_discovery.board_from_url(page) == (vendor, token)

    def test_the_documented_three_are_searched_in_the_second_group(self):
        newer = ats_discovery.SEARCH_GROUPS[1]
        assert {"pinpointhq.com", "jobs.gem.com", "jobs.polymer.co"} <= set(newer)
        assert len(ats_discovery.SEARCH_GROUPS) == 2, "still two searches a title"
        assert not {"myworkdayjobs.com", "breezy.hr", "ats.rippling.com", "www.careers-page.com"} & set(
            ats_discovery.SEARCH_DOMAINS
        )

    @pytest.mark.parametrize("token", ["gem-demo", "pinpointtest", "gem_sandbox", "polymerdemo"])
    def test_the_new_vendors_demo_boards_are_left_out(self, token):
        assert ats_discovery.DEMO_TOKEN.search(token)

    def test_discovery_never_fetches_a_switched_off_candidate(self, monkeypatch):
        monkeypatch.setattr(ats_feeds, "_switches", lambda: {"pinpoint": VendorSwitch(enabled=False)})
        candidates = [
            ats_discovery.Candidate("pinpoint", "acme", "Sales Lead"),
            ats_discovery.Candidate("gem", "acme", "Sales Lead"),
        ]
        outcome = ats_discovery.DiscoveryOutcome()
        monkeypatch.setattr(ats_discovery, "search_boards", lambda *a, **kw: (candidates, outcome))
        confirmed: list[str] = []
        monkeypatch.setattr(ats_discovery, "confirm", lambda c, today: confirmed.append(c.vendor))
        ats_discovery.discover(["Sales Lead"], [], set(), max_queries=2, credits_per_search=2, today=TODAY)
        assert confirmed == ["gem"]

    def test_the_hunt_reads_the_new_vendors_employers(self):
        from wera_agent.sources import hunt

        assert hunt.ats_employer("https://jobs.gem.com/acme-labs/a1b2") == "Acme Labs"
        assert hunt.ats_employer("https://acme-labs.pinpointhq.com/en/postings/1") == "Acme Labs"
