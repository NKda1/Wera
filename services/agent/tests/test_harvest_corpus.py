"""M35 (9 Dec): the job APIs harvested in bulk into the postings corpus, once a day, for everyone.

Himalayas is browsed newest first until a page the corpus already holds; Arbeitnow's pages are the
ones the day's searches read, through the same shared answers; Reed and USAJOBS are read only where
some account looks. Every call goes through its API's guard inside the scheduled reserve, counted for
everyone rather than as one account's share, and waits for its host's turn. Adzuna, Careerjet and
Jooble are never harvested. Nothing here reaches the network.
"""

import re
from datetime import UTC, date, datetime, timedelta

import fakeredis
import httpx
import pytest
from sqlalchemy import select

from wera_agent import cli
from wera_agent.api import scheduler
from wera_agent.clock import parse_ms
from wera_agent.config import CrawlerConfig, FeedConfig, HarvestConfig, HarvestFeed, wera
from wera_agent.crawler import harvest, snapshot
from wera_agent.crawler.ratelimit import RateLimiter
from wera_agent.db.models import PostingRow, ProfileRow, ProviderCallsDailyRow
from wera_agent.db.session import transaction
from wera_agent.schemas.profile import SearchProfile
from wera_agent.services.accounts import ensure_account
from wera_agent.settings import get_settings
from wera_agent.sources.feeds import arbeitnow, himalayas, reed, usajobs
from wera_agent.sources.provider_guard import METER, Guard
from wera_agent.tenancy import PLATFORM

NOW = parse_ms("2026-12-09T03:30:00Z")
AT = datetime.fromtimestamp(NOW / 1000, tz=UTC)
DAY = 86_400_000
TEXT = (
    "<p>Join the analytics team to build dashboards in SQL and Python, explain what the numbers say to "
    "product and finance, and own the weekly metrics review with stakeholders across the business.</p>"
) * 2


def days_ago(n: float, at: datetime = AT) -> int:
    return int((at - timedelta(days=n)).timestamp())


def him(n: int, *, age: float = 1, expires: float = 30, at: datetime = AT, **over) -> dict:
    """A Himalayas browse item, as its API documents one."""
    return {
        "title": f"Data Analyst {n}",
        "excerpt": "Analytics.",
        "companyName": f"Acme {n}",
        "locationRestrictions": [{"alpha2": "GB", "name": "United Kingdom"}],
        "description": TEXT,
        "pubDate": days_ago(age, at),
        "expiryDate": int((at + timedelta(days=expires)).timestamp()),
        "applicationLink": f"https://acme{n}.example/jobs/{n}?utm_source=himalayas",
        "guid": f"https://himalayas.app/companies/acme-{n}/jobs/data-analyst-{n}",
    } | over


def browse(pages: dict[int, list[dict]], total: int = 1000):
    """A browse route's answers, by offset; an offset not given is an empty page."""

    def answer(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        assert request.url.params["limit"] == "20"
        return httpx.Response(200, json={"offset": offset, "limit": 20, "totalCount": total, "jobs": pages.get(offset, [])})

    return answer


def profile(**over) -> SearchProfile:
    base = {
        "titles": ["Junior Data Analyst"],
        "skills": ["SQL"],
        "locations": [],
        "countries": ["GB"],
        "remote": "any",
        "seniority": ["junior"],
        "exclude": [],
        "sites": [],
        "recency": "21d",
        "channels": {"board_search": True, "inbox": False, "watchlist": False},
        "generated_from_cv_version": 1,
        "updated_at": "2026-12-01T00:00:00.000Z",
    }
    return SearchProfile.model_validate(base | over)


def add_profile(account: str, one: SearchProfile) -> None:
    with transaction(account) as session:
        ensure_account(session, account)
        session.add(ProfileRow(user_id=account, data=one.model_dump(mode="json")))


def postings(vendor: str) -> list[PostingRow]:
    with transaction() as session:
        rows = session.scalars(select(PostingRow).where(PostingRow.vendor == vendor).order_by(PostingRow.id)).all()
        session.expunge_all()
    return list(rows)


class Turns(RateLimiter):
    """The crawler's rate limiter, noting each host that asked for a turn (and granting it, or not)."""

    def __init__(self, grant: bool = True) -> None:
        super().__init__(None, CrawlerConfig(default_rps=1000, default_burst=1000))
        self.hosts: list[str] = []
        self.grant = grant

    def acquire(self, host: str, vendor: str | None = None, *, max_wait: float | None = None) -> bool:
        self.hosts.append(host)
        return self.grant


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


@pytest.fixture
def keys(outbound, monkeypatch):
    for name, value in {
        "HIMALAYAS_API_KEY": "test-himalayas",
        "REED_API_KEY": "test-reed",
        "USAJOBS_API_KEY": "test-usajobs",
        "USAJOBS_EMAIL": "wera@example.com",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def reviewed(monkeypatch):
    """The four harvested APIs' terms read, as config/wera.yaml says once the user has read them."""
    for feed_id in harvest.HARVESTED:
        pages = 2 if feed_id == "arbeitnow" else 10
        monkeypatch.setitem(wera().feeds, feed_id, FeedConfig(terms_reviewed_on=date(2026, 11, 22), max_pages=pages))


@pytest.fixture
def accounts(migrated):
    add_profile("ana", profile())


def config(**feeds_over) -> HarvestConfig:
    return HarvestConfig(
        enabled=True,
        feeds={
            "himalayas": HarvestFeed(max_pages=5),
            "reed": HarvestFeed(max_pages=2, max_queries=5, max_details=10),
            "usajobs": HarvestFeed(max_pages=3, days=2),
        }
        | feeds_over,
    )


def harvest_one(feed: str, redis, *, cfg: HarvestConfig | None = None, now: int = NOW, turns: Turns | None = None):
    [got] = harvest.run(only=feed, redis=redis, limiter=turns or Turns(), now=now, config=cfg or config())
    return got


class TestHimalayas:
    def test_newest_first_until_a_page_the_corpus_already_holds(self, keys, reviewed, accounts, redis, respx_mock):
        route = respx_mock.get(himalayas.BROWSE).mock(
            side_effect=browse({0: [him(1), him(2)], 20: [him(3), him(4)], 40: [him(5, age=25)]})
        )
        got = harvest_one("himalayas", redis)
        assert route.call_count == 3 and got.stopped == "older than 21 days from here on"
        assert (got.inserted, got.kept) == (4, 4)
        assert sorted(p.title for p in postings("himalayas")) == [f"Data Analyst {n}" for n in (1, 2, 3, 4)]

        # The next day: one new job on top, then the page the corpus already holds — and it stops there.
        tomorrow = AT + timedelta(days=1)
        route.side_effect = browse({0: [him(6, at=tomorrow), him(1)], 20: [him(2), him(3)], 40: [him(9, at=tomorrow)]})
        again = harvest_one("himalayas", redis, now=NOW + DAY)
        assert route.call_count == 3 + 2 and again.stopped == "a page the corpus already holds"
        assert again.inserted == 1 and again.updated == 0  # seen again and unchanged: nothing written

    def test_the_page_cap(self, keys, reviewed, accounts, redis, respx_mock):
        pages = {offset: [him(offset + i) for i in range(20)] for offset in range(0, 200, 20)}
        route = respx_mock.get(himalayas.BROWSE).mock(side_effect=browse(pages))
        got = harvest_one("himalayas", redis, cfg=config(himalayas=HarvestFeed(max_pages=2)))
        assert route.call_count == 2 and got.stopped == "the page cap (2)" and got.inserted == 40

    def test_the_apply_link_as_given_and_the_job_on_himalayas_kept(self, keys, reviewed, accounts, redis, respx_mock):
        respx_mock.get(himalayas.BROWSE).mock(side_effect=browse({0: [him(1)]}, total=1))
        harvest_one("himalayas", redis)
        [row] = postings("himalayas")
        job = snapshot.job_of(row)
        assert job.apply_url == "https://acme1.example/jobs/1?utm_source=himalayas"  # their terms: unchanged
        assert job.via == "himalayas" and job.via_url == "https://himalayas.app/companies/acme-1/jobs/data-analyst-1"
        assert (row.source_kind, row.board_token, row.country, row.remote) == ("feed", "remote", "GB", "remote")

    def test_expired_jobs_are_left_out_and_a_stored_one_closes_when_it_expires(self, keys, reviewed, accounts, redis, respx_mock):
        route = respx_mock.get(himalayas.BROWSE).mock(
            side_effect=browse({0: [him(1, expires=1), him(2, expires=-1), him(3)]}, total=3)
        )
        got = harvest_one("himalayas", redis)
        assert got.inserted == 2 and got.dropped["expired or older than 21 days"] == 1
        # Two days on, job 1's `expiryDate` has passed: it is closed, job 3 stays open.
        route.side_effect = browse({}, total=0)
        later = harvest_one("himalayas", redis, now=NOW + 2 * DAY)
        assert later.closed == 1
        assert {p.title: p.closed_at is not None for p in postings("himalayas")} == {
            "Data Analyst 1": True,
            "Data Analyst 3": False,
        }

    def test_counted_on_the_days_meter_inside_the_scheduled_reserve_never_as_an_accounts_share(
        self, keys, reviewed, accounts, redis, respx_mock, monkeypatch
    ):
        monkeypatch.setitem(wera().guard.daily, "himalayas", 10)
        today = Guard(redis, "himalayas").today()
        # Three accounts searched today: an account's share would be 10 × 0.8 / 4 → the floor of 5.
        redis.sadd(f"{METER}active:himalayas:{today}", "ana", "ben", "cy")
        pages = {offset: [him(offset + i) for i in range(20)] for offset in range(0, 400, 20)}
        route = respx_mock.get(himalayas.BROWSE).mock(side_effect=browse(pages))
        got = harvest_one("himalayas", redis, cfg=config(himalayas=HarvestFeed(max_pages=20)))
        # A scheduled run may use stop_at of the day (8 of 10); an interactive search stops at 6.
        assert route.call_count == 8 and got.calls == {"fetched": 8, "daily budget reached": 1}
        assert Guard(redis, "himalayas").used_today() == 8 and got.stopped == "daily budget reached"
        assert redis.smembers(f"{METER}active:himalayas:{today}") == {"ana", "ben", "cy"}  # nobody's share shrank
        assert not redis.keys("wera:answer:himalayas:*")  # a browse page is the corpus's, not a shared answer
        # Its own row in `provider_calls_daily`, beside the accounts': what the harvest spent, and was refused.
        with transaction(PLATFORM) as session:
            row = session.scalars(select(ProviderCallsDailyRow).where(ProviderCallsDailyRow.account == PLATFORM)).one()
        assert (row.provider, row.calls, row.refusals) == ("himalayas", 8, 1)

    def test_each_call_waits_for_its_hosts_turn_and_none_goes_without_one(self, keys, reviewed, accounts, redis, respx_mock):
        route = respx_mock.get(himalayas.BROWSE).mock(side_effect=browse({0: [him(1)], 20: [him(2)]}))
        turns = Turns()
        harvest_one("himalayas", redis, cfg=config(himalayas=HarvestFeed(max_pages=2)), turns=turns)
        assert turns.hosts == ["himalayas.app", "himalayas.app"]
        refused = harvest_one("himalayas", redis, turns=Turns(grant=False))
        assert route.call_count == 2 and refused.stopped == "no turn from its rate limiter"
        assert Guard(redis, "himalayas").used_today() == 2  # a call with no turn is never counted


class TestArbeitnow:
    @staticmethod
    def item(n: int, where: str = "Berlin, Germany") -> dict:
        return {
            "slug": f"job-{n}",
            "company_name": f"Firma {n}",
            "title": f"Data Analyst {n}",
            "description": TEXT,
            "remote": False,
            "url": f"https://www.arbeitnow.com/jobs/companies/firma-{n}/data-analyst-{n}",
            "location": where,
            "created_at": days_ago(1),
        }

    def test_its_pages_into_the_corpus_and_the_days_search_reads_them_free(self, keys, reviewed, accounts, redis, respx_mock):
        pages = {1: [self.item(1), self.item(2)], 2: [self.item(3, "Amsterdam, Netherlands")]}
        route = respx_mock.get(arbeitnow.FEED).mock(
            side_effect=lambda r: httpx.Response(
                200,
                json={
                    "data": pages[int(r.url.params["page"])],
                    "links": {"next": "more" if r.url.params["page"] == "1" else None},
                },
            )
        )
        uk = respx_mock.get(arbeitnow.FEED_UK).mock(
            return_value=httpx.Response(200, json={"data": [self.item(4, "London, United Kingdom")], "links": {"next": None}})
        )
        got = harvest_one("arbeitnow", redis)
        assert (route.call_count, uk.call_count) == (2, 1)  # the UK's feed too: an account looks in the UK
        assert got.inserted == 4
        rows = {p.title: p for p in postings("arbeitnow")}
        assert (rows["Data Analyst 1"].board_token, rows["Data Analyst 1"].country) == ("eu", "DE")
        assert (rows["Data Analyst 3"].country, rows["Data Analyst 4"].board_token) == ("NL", "gb")
        # The day's search reads the same pages, already answered: no call.
        read = arbeitnow.read(
            Guard(redis, "arbeitnow"), targets=["Data Analyst"], countries=["de", "gb"], remote_ok=True, max_pages=2, max_leads=40
        )
        assert read.how == "cached" and (route.call_count, uk.call_count) == (2, 1)

    def test_no_uk_feed_when_nobody_looks_in_the_uk(self, keys, reviewed, migrated, redis, respx_mock):
        add_profile("ana", profile(countries=["DE"]))
        respx_mock.get(arbeitnow.FEED).mock(return_value=httpx.Response(200, json={"data": [self.item(1)], "links": {}}))
        uk = respx_mock.get(arbeitnow.FEED_UK).mock(return_value=httpx.Response(200, json={"data": []}))
        assert harvest_one("arbeitnow", redis).inserted == 1 and uk.call_count == 0


class TestReed:
    @staticmethod
    def row(n: int) -> dict:
        return {
            "jobId": n,
            "jobTitle": f"Data Analyst {n}",
            "employerName": f"Employer {n}",
            "locationName": "London",
            "date": "07/12/2026",
            "jobUrl": f"https://www.reed.co.uk/jobs/data-analyst/{n}",
            "jobDescription": "A snippet.",
        }

    @staticmethod
    def details(request: httpx.Request) -> httpx.Response:
        n = int(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(
            200,
            json={
                "jobId": n,
                "jobTitle": f"Data Analyst {n}",
                "employerName": f"Employer {n}",
                "locationName": "London",
                "jobDescription": TEXT,
                "datePosted": "07/12/2026",
                "expirationDate": "07/01/2027",
                "jobUrl": f"https://www.reed.co.uk/jobs/data-analyst/{n}",
                "currency": "GBP",
            },
        )

    def test_not_read_when_no_account_looks_in_the_uk(self, keys, reviewed, migrated, redis):
        add_profile("ana", profile(countries=["US"]))
        assert harvest_one("reed", redis).skipped == "no account looks in GB"

    def test_the_most_wanted_roles_nationwide_and_details_only_for_new_postings(
        self, keys, reviewed, migrated, redis, respx_mock
    ):
        add_profile("ana", profile(titles=["Junior Data Analyst", "Software Engineer"]))
        add_profile("ben", profile(titles=["Graduate Data Analyst"], seniority=["graduate"]))
        search = respx_mock.get(reed.SEARCH).mock(return_value=httpx.Response(200, json={"results": [self.row(1), self.row(2)]}))
        details = respx_mock.get(url__regex=r"https://www\.reed\.co\.uk/api/1\.0/jobs/\d+").mock(side_effect=self.details)
        got = harvest_one("reed", redis)
        # "Data Analyst" is asked by two accounts, so first; at every level, with no place: the whole UK.
        asked = [dict(c.request.url.params) for c in search.calls]
        assert [a["keywords"] for a in asked] == ["Data Analyst", "Software Engineer"]
        assert "locationName" not in asked[0] and asked[0]["resultsToTake"] == "100"
        assert details.call_count == 2 and got.inserted == 2
        assert {p.country for p in postings("reed")} == {"GB"}
        # The next day the same postings: no details call at all.
        harvest_one("reed", redis)
        assert details.call_count == 2

    def test_the_days_details_are_bounded(self, keys, reviewed, accounts, redis, respx_mock):
        respx_mock.get(reed.SEARCH).mock(return_value=httpx.Response(200, json={"results": [self.row(n) for n in range(1, 6)]}))
        details = respx_mock.get(url__regex=r"https://www\.reed\.co\.uk/api/1\.0/jobs/\d+").mock(side_effect=self.details)
        got = harvest_one("reed", redis, cfg=config(reed=HarvestFeed(max_pages=1, max_queries=1, max_details=3)))
        assert details.call_count == 3 and got.dropped["past the day's details"] == 2


class TestUsajobs:
    @staticmethod
    def descriptor(n: int, where: str = "Washington, District of Columbia") -> dict:
        return {
            "MatchedObjectDescriptor": {
                "PositionID": f"P{n}",
                "PositionTitle": f"IT Specialist {n}",
                "OrganizationName": "Department of Examples",
                "PositionLocationDisplay": where,
                "PositionURI": f"https://www.usajobs.gov/job/{n}",
                "PublicationStartDate": "2026-12-08",
                "ApplicationCloseDate": "2027-01-08",
                "QualificationSummary": re.sub("<[^>]+>", "", TEXT),
                "UserArea": {
                    "Details": {"JobSummary": "Support the department's data platform.", "MajorDuties": ["Build reports."]}
                },
                "PositionRemuneration": [{"MinimumRange": "80000", "MaximumRange": "100000", "RateIntervalCode": "PA"}],
            }
        }

    def test_the_last_days_of_federal_postings_when_an_account_looks_in_the_us(self, keys, reviewed, migrated, redis, respx_mock):
        add_profile("ana", profile(countries=["US"]))
        route = respx_mock.get(usajobs.SEARCH).mock(
            return_value=httpx.Response(
                200,
                json={
                    "SearchResult": {
                        "SearchResultItems": [self.descriptor(1), self.descriptor(2, "Multiple Locations")],
                        "UserArea": {"NumberOfPages": "1"},
                    }
                },
            )
        )
        got = harvest_one("usajobs", redis)
        params = dict(route.calls.last.request.url.params)
        assert (params["Page"], params["DatePosted"], params["Fields"], params["ResultsPerPage"]) == ("1", "2", "Full", "500")
        assert (params["SortField"], params["SortDirection"]) == ("opendate", "desc")
        assert route.call_count == 1 and got.inserted == 2 and got.stopped == "the list ended"
        assert {(p.board_token, p.country) for p in postings("usajobs")} == {("us", "US")}

    def test_not_read_when_no_account_looks_in_the_us(self, keys, reviewed, accounts, redis):
        assert harvest_one("usajobs", redis).skipped == "no account looks in US"


class TestTheGates:
    def test_an_api_whose_terms_arent_read_is_not_harvested(self, keys, accounts, redis):
        assert "terms aren't reviewed" in harvest_one("himalayas", redis).skipped

    def test_a_harvest_switched_off_in_its_own_config(self, keys, reviewed, accounts, redis):
        got = harvest_one("himalayas", redis, cfg=config(himalayas=HarvestFeed(enabled=False)))
        assert got.skipped == "harvest.feeds.himalayas.enabled is false in config/wera.yaml"

    @pytest.mark.parametrize("feed_id", ["adzuna", "careerjet", "jooble"])
    def test_pay_per_click_apis_and_careerjet_are_never_harvested(self, keys, reviewed, accounts, redis, feed_id):
        assert harvest_one(feed_id, redis).skipped.startswith("never harvested")

    def test_a_dry_run_asks_nothing_and_writes_nothing(self, keys, reviewed, accounts, redis, respx_mock):
        runs = harvest.run(dry_run=True, redis=redis, limiter=Turns(), now=NOW, config=config())
        plans = {r.feed: r.plan or r.skipped for r in runs}
        assert plans["himalayas"] == ["its newest jobs, up to 5 page(s) of 20"]
        assert plans["reed"][0] == '"Data Analyst" in the UK, up to 2 page(s)' and plans["usajobs"] == "no account looks in US"
        assert not respx_mock.calls and not postings("himalayas")

    def test_the_cli_dry_run(self, accounts, capsys):
        assert cli.main(["harvest", "--dry-run", "--feed", "himalayas"]) == 0
        assert "himalayas: skipped" in capsys.readouterr().out  # every API starts unreviewed in tests


class TestTheSchedule:
    def test_off_unless_harvest_is_enabled(self, monkeypatch):
        monkeypatch.setattr(wera(), "harvest", HarvestConfig(enabled=False))
        assert scheduler.build().get_job(scheduler.HARVEST_JOB) is None

    def test_a_daily_harvest_and_a_nightly_prewarm_in_utc(self, monkeypatch):
        monkeypatch.setattr(wera(), "harvest", HarvestConfig(enabled=True))
        built = scheduler.build()
        job, warm = built.get_job(scheduler.HARVEST_JOB), built.get_job(scheduler.PREWARM_JOB)
        assert str(job.trigger.timezone) == "UTC" and "hour='3'" in str(job.trigger) and "minute='30'" in str(job.trigger)
        assert "hour='4'" in str(warm.trigger)
