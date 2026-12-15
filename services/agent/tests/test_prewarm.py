"""M35 (9 Dec): the nightly pre-warm — the most-asked job-API questions across every account's profile,
each asked once inside the scheduled reserve, so the day's searches find them already answered.

What matters: the questions are the ones a search would ask, under the key it would share them by (so
a following search's call is "cached"); the most-asked go first, bounded per API; an answer still warm
is left alone and one about to run out is asked again; and nothing is sent for Careerjet, nor for a
snippet API no search would read without Serper. Nothing here reaches the network.
"""

from collections import Counter
from datetime import UTC, date, datetime

import fakeredis
import httpx
import pytest

from wera_agent.clock import parse_ms
from wera_agent.config import CrawlerConfig, FeedConfig, HarvestConfig, HarvestPrewarm, wera
from wera_agent.crawler import prewarm
from wera_agent.crawler.ratelimit import RateLimiter
from wera_agent.nodes import strategist
from wera_agent.settings import get_settings
from wera_agent.sources.feeds import adzuna, himalayas, reed
from wera_agent.sources.provider_guard import ANSWERS, METER, Guard
from wera_agent.sources.targets import TargetQueue

from .test_harvest_corpus import TEXT, add_profile, profile

NOW = parse_ms("2026-12-09T04:30:00Z")
AT = datetime.fromtimestamp(NOW / 1000, tz=UTC)
ANALYST = {"titles": ["Junior Data Analyst"], "locations": ["London, UK"], "countries": ["GB"]}
ENGINEER = {"titles": ["Software Engineer"], "countries": ["GB"]}


class Turns(RateLimiter):
    def __init__(self) -> None:
        super().__init__(None, CrawlerConfig(default_rps=1000, default_burst=1000))
        self.hosts: list[str] = []

    def acquire(self, host: str, vendor: str | None = None, *, max_wait: float | None = None) -> bool:
        self.hosts.append(host)
        return True


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


@pytest.fixture
def keys(outbound, monkeypatch):
    for name, value in {"HIMALAYAS_API_KEY": "test-himalayas", "REED_API_KEY": "test-reed"}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def reviewed(monkeypatch):
    for feed_id in ("reed", "himalayas"):
        monkeypatch.setitem(wera().feeds, feed_id, FeedConfig(terms_reviewed_on=date(2026, 11, 22), max_searches=8))


@pytest.fixture
def three(migrated):
    """Two accounts asking the same thing, and one asking something else."""
    add_profile("ana", profile(**ANALYST))
    add_profile("ben", profile(**ANALYST))
    add_profile("cy", profile(**ENGINEER))


@pytest.fixture
def answered(respx_mock):
    rows = {"results": [{"jobId": 7, "jobTitle": "Junior Data Analyst", "employerName": "Acme", "locationName": "London", "date": "07/12/2026", "jobUrl": "https://www.reed.co.uk/jobs/junior-data-analyst/7", "jobDescription": TEXT}]}  # fmt: skip
    jobs = {"jobs": [], "totalCount": 0}
    return {
        "reed": respx_mock.get(reed.SEARCH).mock(return_value=httpx.Response(200, json=rows)),
        "himalayas": respx_mock.get(himalayas.SEARCH).mock(return_value=httpx.Response(200, json=jobs)),
    }


def config(**over) -> HarvestConfig:
    return HarvestConfig(enabled=True, prewarm=HarvestPrewarm(**({"max_per_provider": 10} | over)))


def warm(redis, cfg: HarvestConfig | None = None, turns: Turns | None = None, **kwargs):
    return prewarm.run(redis=redis, limiter=turns or Turns(), config=cfg or config(), now=NOW, **kwargs)


class TestTheAsks:
    def test_the_most_asked_first_bounded_per_api(self, keys, reviewed, three):
        chosen = prewarm.top_asks(prewarm.harvest.account_profiles(), config(max_per_provider=2), at=AT)
        assert [(a.label, len(a.accounts)) for a in chosen["reed"]] == [
            ("Reed · Junior Data Analyst in London", 2),
            ("Reed · Junior Data Analyst in GB", 2),
        ]
        # Himalayas asks a role in a country, never a city: one question for both analysts.
        assert [(a.label, sorted(a.accounts)) for a in chosen["himalayas"]] == [
            ("Himalayas · Junior Data Analyst in London", ["ana", "ben"]),
            ("Himalayas · Software Engineer in GB", ["cy"]),
        ]

    def test_an_ask_too_few_accounts_make_is_left_to_the_searches(self, keys, reviewed, three):
        chosen = prewarm.top_asks(prewarm.harvest.account_profiles(), config(min_accounts=2), at=AT)
        assert all(len(a.accounts) >= 2 for asks in chosen.values() for a in asks)
        assert not any("Software Engineer" in a.label for asks in chosen.values() for a in asks)

    def test_never_careerjet_nor_arbeitnow_and_snippet_apis_only_with_serper(self, keys, reviewed, three, monkeypatch):
        for feed_id in ("careerjet", "adzuna", "arbeitnow"):
            monkeypatch.setitem(wera().feeds, feed_id, FeedConfig(terms_reviewed_on=date(2026, 11, 22)))
        for name in ("CAREERJET_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
            monkeypatch.setenv(name, "test")
        get_settings.cache_clear()
        assert set(prewarm.run(dry_run=True, redis=None, config=config(), now=NOW)) == {"reed", "himalayas"}
        monkeypatch.setenv("SERPER_API_KEY", "test-serper")
        get_settings.cache_clear()
        assert set(prewarm.run(dry_run=True, redis=None, config=config(), now=NOW)) == {"reed", "himalayas", "adzuna"}


class TestTheNight:
    def test_each_top_ask_once_and_the_days_search_finds_it_answered(self, keys, reviewed, three, redis, answered):
        turns = Turns()
        out = warm(redis, turns=turns)
        assert out["reed"].hows == Counter({"fetched": 3}) and out["himalayas"].hows == Counter({"fetched": 2})
        assert (answered["reed"].call_count, answered["himalayas"].call_count) == (3, 2)
        assert sorted(set(turns.hosts)) == ["himalayas.app", "www.reed.co.uk"] and len(turns.hosts) == 5

        # Ana's search in the morning, as the pipeline runs it: every job-API question already answered.
        ana = profile(**ANALYST)
        found = strategist.discover_feeds(
            strategist.queries(ana, None, sites=[]),
            ana,
            queue=TargetQueue(redis, "plan"),
            known_urls=set(),
            sites=[],
            now=NOW,
            redis=redis,
        )
        assert found.by_feed["reed"]["how"] == Counter({"cached": 2})
        assert found.by_feed["himalayas"]["how"] == Counter({"cached": 1})
        assert (answered["reed"].call_count, answered["himalayas"].call_count) == (3, 2)  # not one call more

    def test_a_warm_answer_is_left_alone_and_one_running_out_is_asked_again(self, keys, reviewed, three, redis, answered):
        cfg = config(refresh_hours=12)
        asks = prewarm.top_asks(prewarm.harvest.account_profiles(), cfg, at=AT)["reed"]
        redis.set(f"{ANSWERS}{asks[0].key}", '{"results": []}', ex=20 * 3600)  # lasts the day
        redis.set(f"{ANSWERS}{asks[1].key}", '{"results": []}', ex=2 * 3600)  # gone by mid-morning
        out = warm(redis, cfg)["reed"]
        assert (out.warm, out.refreshed, out.hows) == (1, 1, Counter({"fetched": 2}))
        assert answered["reed"].call_count == 2 and redis.ttl(f"{ANSWERS}{asks[1].key}") > 20 * 3600

    def test_counted_for_everyone_inside_the_scheduled_reserve_and_stopped_when_refused(
        self, keys, reviewed, three, redis, answered, monkeypatch
    ):
        monkeypatch.setitem(wera().guard.daily, "reed", 2)  # stop_at 0.8: one call tonight, then refused
        out = warm(redis)["reed"]
        assert out.hows == Counter({"fetched": 1, "daily budget reached": 1}) and out.stopped == "daily budget reached"
        assert answered["reed"].call_count == 1 and Guard(redis, "reed").used_today() == 1
        today = Guard(redis, "reed").today()
        assert not redis.smembers(f"{METER}active:reed:{today}")  # the pre-warm is no account sharing the day

    def test_a_dry_run_sends_nothing(self, keys, reviewed, three, redis, respx_mock):
        out = prewarm.run(dry_run=True, redis=redis, limiter=Turns(), config=config(), now=NOW)
        assert len(out["reed"].chosen) == 3 and not respx_mock.calls

    def test_the_cli(self, three, capsys):
        assert prewarm.run(dry_run=True, redis=None, config=config(), now=NOW) == {}  # every API unreviewed in tests
        from wera_agent import cli

        assert cli.main(["prewarm", "--dry-run"]) == 0
        assert "Nothing to pre-warm" in capsys.readouterr().out


def test_the_snippet_apis_key_is_the_searchs(keys, reviewed, three, monkeypatch):
    """Adzuna's question is shared under the key its own search uses: a probe sends nothing."""
    monkeypatch.setitem(wera().feeds, "adzuna", FeedConfig(terms_reviewed_on=date(2026, 11, 22)))
    for name in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "SERPER_API_KEY"):
        monkeypatch.setenv(name, "test")
    get_settings.cache_clear()
    asks = prewarm.top_asks(prewarm.harvest.account_profiles(), config(), at=AT)["adzuna"]
    probe = prewarm._Probe(None, "adzuna")
    adzuna.search(prewarm.feeds.FeedQuery("Junior Data Analyst", "Data Analyst", "junior", "London", "gb"), probe)
    assert probe.keys[0] in {a.key for a in asks}
