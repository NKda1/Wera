"""M32 (8 Dec): the crawler end to end — its requests, a pass over due boards, and its commands.

HTTP is respx (demo mode off through `outbound`, so `http.request` lets the mocked calls through);
Redis is absent, so the rate limiter keeps its buckets in the process, with an injected clock where
a test cares about waiting. Boards are Greenhouse and Lever, shaped like their live answers.
"""

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import respx
from sqlalchemy import select

from wera_agent import clock
from wera_agent.cli import main
from wera_agent.config import CrawlerConfig, CrawlerHost, wera
from wera_agent.crawler import net as crawler_net
from wera_agent.crawler import schedule
from wera_agent.crawler.net import Net, Seen, Throttled, retry_after
from wera_agent.crawler.ratelimit import RateLimiter
from wera_agent.crawler.run import Crawler
from wera_agent.db import backup
from wera_agent.db.models import CompanyRow, PostingRow
from wera_agent.db.session import transaction
from wera_agent.sources import ats_feeds

GREENHOUSE = ats_feeds.GREENHOUSE.format(token="acme")
LEVER = ats_feeds.LEVER.format(token="lark")
GH_BODY = {
    "jobs": [
        {
            "id": 11,
            "title": "Graduate Software Engineer",
            "company_name": "Acme",
            "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/11",
            "location": {"name": "London, UK"},
            "content": "&lt;p&gt;Python and FastAPI.&lt;/p&gt;",
            "first_published": "2026-11-20T09:00:00Z",
        },
        {
            "id": 12,
            "title": "Data Analyst",
            "company_name": "Acme",
            "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/12",
            "location": {"name": "Manchester, UK"},
            "content": "&lt;p&gt;SQL every day.&lt;/p&gt;",
            "first_published": "2026-11-22T09:00:00Z",
        },
    ]
}
LEVER_BODY = [
    {
        "id": "ad2084",
        "text": "Graduate AI Engineer",
        "categories": {"location": "Atlanta, Georgia"},
        "hostedUrl": "https://jobs.lever.co/lark/ad2084",
        "createdAt": 1788199939703,
        "descriptionPlain": "Join a scaling team.",
        "workplaceType": "hybrid",
    }
]
# Fast enough that no test waits on a real clock: the pacing itself is tested in test_crawler_ratelimit.
FAST = CrawlerConfig(default_rps=1000, default_burst=100, concurrency=2, retries=2, max_wait_seconds=5)


class Clock:
    def __init__(self) -> None:
        self.t = 1_765_195_200.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def crawler(config: CrawlerConfig = FAST) -> Crawler:
    limiter = RateLimiter(None, config)
    return Crawler(config=config, redis=None, limiter=limiter, net=Net(limiter, config, sleep=lambda s: None))


@pytest.fixture
def boards(migrated, outbound) -> None:
    with transaction() as session:
        for vendor, token in (("greenhouse", "acme"), ("lever", "lark")):
            session.add(
                CompanyRow(
                    vendor=vendor,
                    token=token,
                    name=token.title(),
                    role_families=[],
                    countries=[],
                    source="discovery",
                    enabled=True,
                    consecutive_failures=0,
                )
            )


def company(vendor: str, token: str) -> CompanyRow:
    with transaction() as session:
        return session.get(CompanyRow, (vendor, token))


def open_postings() -> dict[str, str | None]:
    with transaction() as session:
        return dict(session.execute(select(PostingRow.key, PostingRow.closed_at)).all())


class TestTheRequest:
    @respx.mock
    def test_it_names_who_runs_it(self, outbound):
        route = respx.get(GREENHOUSE).mock(return_value=httpx.Response(200, json=GH_BODY))
        response = crawler().net.send("GET", GREENHOUSE)
        assert response.status_code == 200
        assert route.calls.last.request.headers["user-agent"] == "WERA/0.1 (+https://github.com/NKda1/Wera)"

    @respx.mock
    def test_a_transport_error_is_retried(self, outbound):
        route = respx.get(GREENHOUSE).mock(side_effect=[httpx.ConnectError("reset"), httpx.Response(200, json=GH_BODY)])
        assert crawler().net.send("GET", GREENHOUSE).status_code == 200
        assert route.call_count == 2

    @respx.mock
    def test_a_429_slows_the_host_and_waits_out_its_retry_after(self, outbound):
        route = respx.get(GREENHOUSE).mock(
            side_effect=[httpx.Response(429, headers={"retry-after": "3"}), httpx.Response(200, json=GH_BODY)]
        )
        tick = Clock()
        config = FAST.model_copy(update={"hosts": {"boards-api.greenhouse.io": CrawlerHost(rps=2, burst=2)}})
        limiter = RateLimiter(None, config, clock=tick, sleep=tick.sleep)
        start = tick.t
        assert Net(limiter, config, sleep=tick.sleep).send("GET", GREENHOUSE).status_code == 200
        assert route.call_count == 2
        assert tick.t - start >= 3
        assert limiter.rate("boards-api.greenhouse.io") == pytest.approx(1.0 + 0.2)  # halved, then one step back

    @respx.mock
    def test_a_retry_after_longer_than_the_wait_leaves_the_board_for_later(self, outbound):
        respx.get(GREENHOUSE).mock(return_value=httpx.Response(429, headers={"retry-after": "120"}))
        tick = Clock()
        limiter = RateLimiter(None, FAST, clock=tick, sleep=tick.sleep)
        seen = Seen()
        with pytest.raises(Throttled):
            Net(limiter, FAST, sleep=tick.sleep).send("GET", GREENHOUSE, seen=seen)
        assert seen.throttled and seen.status == 429

    @respx.mock
    def test_a_server_error_that_persists_comes_back_for_the_caller(self, outbound):
        route = respx.get(GREENHOUSE).mock(return_value=httpx.Response(503))
        assert crawler().net.send("GET", GREENHOUSE).status_code == 503
        assert route.call_count == 3  # the request and two retries

    def test_retry_after_reads_seconds_and_dates(self):
        from datetime import UTC, datetime

        now = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)
        assert retry_after("120") == 120.0
        assert retry_after("Tue, 08 Dec 2026 10:00:30 GMT", now) == 30.0
        assert retry_after("soon") is None and retry_after(None) is None


class TestAPass:
    @respx.mock
    def test_due_boards_are_read_into_the_corpus_and_scheduled_again(self, boards):
        gh = respx.get(GREENHOUSE).mock(return_value=httpx.Response(200, json=GH_BODY, headers={"etag": '"abc"'}))
        lv = respx.get(LEVER).mock(return_value=httpx.Response(200, json=LEVER_BODY))
        tally = crawler().run_once()
        assert tally.boards == {schedule.CHANGED: 2}
        assert tally.postings == {"inserted": 3} and tally.requests == 2
        assert gh.call_count == lv.call_count == 1  # two workers, and still each board once
        assert set(open_postings()) == {"ats:greenhouse:acme:11", "ats:greenhouse:acme:12", "ats:lever:lark:ad2084"}
        row = company("greenhouse", "acme")
        assert row.last_status == "ok" and row.etag == '"abc"' and row.lease_until is None
        assert row.next_due_at > clock.iso(clock.now_ms())
        # Nothing is due now, so a second pass reads nothing.
        assert sum(crawler().run_once().boards.values()) == 0
        assert gh.call_count == 1

    @respx.mock
    def test_a_board_read_again_unchanged_writes_nothing(self, boards):
        respx.get(GREENHOUSE).mock(return_value=httpx.Response(200, json=GH_BODY))
        respx.get(LEVER).mock(return_value=httpx.Response(200, json=LEVER_BODY))
        crawler().run_once()
        first = company("greenhouse", "acme").last_changed_at
        clock.advance(49 * 3_600_000)
        tally = crawler().run_once()
        assert tally.boards == {schedule.UNCHANGED: 2} and not tally.postings
        assert company("greenhouse", "acme").last_changed_at == first

    @respx.mock
    def test_a_board_that_fails_closes_nothing_and_counts_a_failure(self, boards):
        respx.get(GREENHOUSE).mock(return_value=httpx.Response(200, json=GH_BODY))
        respx.get(LEVER).mock(return_value=httpx.Response(200, json=LEVER_BODY))
        crawler().run_once()
        clock.advance(49 * 3_600_000)
        respx.get(GREENHOUSE).mock(return_value=httpx.Response(500))
        respx.get(LEVER).mock(return_value=httpx.Response(404))
        tally = crawler().run_once()
        assert tally.boards == {schedule.FAILED: 2} and len(tally.errors) == 2
        assert all(closed is None for closed in open_postings().values())
        row = company("greenhouse", "acme")
        assert row.last_status == "didn't answer" and row.consecutive_failures == 1

    @respx.mock
    def test_a_board_with_no_turn_is_deferred_not_failed(self, boards):
        route = respx.get(GREENHOUSE).mock(return_value=httpx.Response(200, json=GH_BODY))
        respx.get(LEVER).mock(return_value=httpx.Response(200, json=LEVER_BODY))
        run = crawler()
        run.limiter.penalise("boards-api.greenhouse.io", retry_after=600)  # held far past `max_wait_seconds`
        tally = run.run_once()
        assert tally.boards == {schedule.DEFERRED: 1, schedule.CHANGED: 1}
        assert route.call_count == 0
        row = company("greenhouse", "acme")
        assert row.consecutive_failures == 0 and row.last_status is None and row.change_rate is None
        assert row.next_due_at <= clock.iso(clock.now_ms() + 20 * 60_000)

    @respx.mock
    def test_limit_bounds_a_pass_and_embed_fills_the_vectors(self, boards):
        respx.get(GREENHOUSE).mock(return_value=httpx.Response(200, json=GH_BODY))
        respx.get(LEVER).mock(return_value=httpx.Response(200, json=LEVER_BODY))
        tally = crawler().run_once(limit=1, embed_after=True)
        assert sum(tally.boards.values()) == 1 and tally.embedded >= 1
        with transaction() as session:
            assert all(v is not None for v in session.scalars(select(PostingRow.text_vec)))


class TestTheCommands:
    def test_the_crawler_is_off_unless_switched_on(self, migrated, outbound, capsys, monkeypatch):
        # 20 Dec (Phase 2): the shipped config switches it on; the command still refuses when it's off.
        monkeypatch.setattr(wera().crawler, "enabled", False)
        assert main(["crawler"]) == 1
        assert "crawler.enabled" in capsys.readouterr().err

    def test_demo_mode_crawls_nothing(self, migrated, capsys):
        assert main(["crawl", "once"]) == 1
        assert main(["crawler", "--force"]) == 1
        assert "Demo mode" in capsys.readouterr().err

    @respx.mock
    def test_crawl_once_reads_the_due_boards(self, boards, capsys):
        respx.get(GREENHOUSE).mock(return_value=httpx.Response(200, json=GH_BODY))
        respx.get(LEVER).mock(return_value=httpx.Response(200, json=LEVER_BODY))
        assert main(["crawl", "once", "--limit", "5"]) == 0
        out = capsys.readouterr().out
        assert "2 board(s): 2 changed" in out and "3 inserted" in out
        assert len(open_postings()) == 3

    @respx.mock
    def test_status_counts_boards_and_postings(self, boards, capsys):
        respx.get(GREENHOUSE).mock(return_value=httpx.Response(200, json=GH_BODY))
        respx.get(LEVER).mock(return_value=httpx.Response(200, json=LEVER_BODY))
        crawler().run_once()
        assert main(["crawl", "status"]) == 0
        out = capsys.readouterr().out
        assert "Boards: 2 enabled · 0 due now · 0 leased · 0 never crawled" in out
        assert "Postings: 3 open · 0 closed · 3 waiting for vectors" in out

    @respx.mock
    def test_probe_reports_validators_and_a_304(self, migrated, outbound, capsys):
        def answer(request: httpx.Request) -> httpx.Response:
            if request.headers.get("if-none-match") == '"v7"':
                return httpx.Response(304)
            return httpx.Response(200, json=GH_BODY, headers={"etag": '"v7"', "last-modified": "Mon, 07 Dec 2026 10:00:00 GMT"})

        route = respx.get(GREENHOUSE).mock(side_effect=answer)
        assert main(["crawl", "probe", "greenhouse:acme"]) == 0
        out = capsys.readouterr().out
        assert "greenhouse:acme: HTTP 200" in out and "2 posting(s)" in out
        assert 'ETag: "v7"' in out and "304 supported" in out
        assert route.call_count == 2
        # A probe writes nothing.
        assert open_postings() == {}

    def test_probe_refuses_what_isnt_a_board(self, migrated, outbound, capsys):
        assert main(["crawl", "probe", "nowhere"]) == 1
        assert "isn't a board" in capsys.readouterr().err


def test_the_nightly_backup_leaves_the_corpus_rows_out(monkeypatch, tmp_path):
    ran: list[list[str]] = []

    def run(command, **kwargs):  # noqa: ANN001, ANN003
        ran.append(command)
        Path(next(a for a in command if a.startswith("--file=")).removeprefix("--file=")).write_bytes(b"dump")
        return SimpleNamespace(returncode=0, stderr="")

    settings = SimpleNamespace(db_url="postgresql://wera@localhost:5432/wera", data_dir=tmp_path)
    monkeypatch.setattr(backup, "get_settings", lambda: settings)
    monkeypatch.setattr(backup.shutil, "which", lambda name: "/usr/bin/pg_dump")
    monkeypatch.setattr(backup.subprocess, "run", run)
    backup.backup()
    assert "--exclude-table-data=public.postings" in ran[0]


def test_the_crawler_reads_every_vendor_through_the_watchlists_fetcher():
    """No vendor list of its own: anything `ats_feeds` can parse (and isn't switched off) is crawlable."""
    assert set(schedule.crawlable_vendors()) == {v for v in ats_feeds.PARSERS if ats_feeds.vendor_allowed(v)}
    assert crawler_net.Throttled.__mro__[1] is Exception  # never an httpx error, so never the vendor's failure
