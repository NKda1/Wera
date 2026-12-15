"""8 Dec (M31): the quick wins on today's path before the shared corpus — a collapse that compares a
job only with its own employer's, job-API keys that ignore case and spacing, an atomic lock release,
a platform meter for Firecrawl, boards found from job links handed to accounts, a board retired only
after failing on separate days, and a weekly model budget a hosted account can't raise."""

from datetime import date

import fakeredis
import pytest

from wera_agent.config import Company, wera
from wera_agent.db.models import CompanyRow, UserRow
from wera_agent.db.session import account_of
from wera_agent.domain import dedupe
from wera_agent.llm.gateway import weekly_limit
from wera_agent.services import companies
from wera_agent.settings import get_settings
from wera_agent.sources import firecrawl_search, targets
from wera_agent.sources.provider_guard import Guard, answer_key

from .test_agency_dedupe import job


def collapse_by_scanning_everything(jobs):
    """`dedupe.collapse` before 8 Dec: each job compared with every job kept so far."""
    out, by_key = [], {}
    for one in jobs:
        key = dedupe.key_for(one)
        if key in by_key:
            dedupe.merge_sources(by_key[key], one)
            continue
        near = next((k for k in out if dedupe.is_near_duplicate(k, one)), None)
        if near is not None:
            dedupe.merge_sources(near, one)
            continue
        by_key[key] = one
        one.dedupe_key = key
        out.append(one)
    return out


def a_board_of_postings():
    jobs = []
    for i in range(40):
        company = f"Acme {i % 7}"
        city = ("London", "Leeds", "Paris")[i % 3]
        jobs.append(job(f"j{i}", f"https://acme{i % 7}.example/jobs/{i}", f"Software Engineer {i % 5}", company, city))
        # A repost of the same role with a slightly different title: a near duplicate.
        jobs.append(job(f"r{i}", f"https://board.example/r/{i}", f"Software Engineer {i % 5} (Remote)", company, city))
    return jobs


class TestCollapse:
    def test_it_keeps_what_scanning_everything_kept(self):
        fast = dedupe.collapse(a_board_of_postings())
        slow = collapse_by_scanning_everything(a_board_of_postings())
        assert [j.id for j in fast] == [j.id for j in slow]
        assert [sorted(s.detail or "" for s in j.sources) for j in fast] == [
            sorted(s.detail or "" for s in j.sources) for j in slow
        ]


class TestJobApiKeys:
    def test_case_and_spacing_share_one_answer(self):
        one = answer_key(
            "adzuna",
            "https://api.adzuna.com/v1/api/jobs/gb/search/1",
            [("what", "Graduate Software Engineer"), ("where", "London")],
        )
        two = answer_key(
            "adzuna",
            "https://api.adzuna.com/v1/api/jobs/gb/search/1",
            [("what", "graduate  software engineer "), ("where", "LONDON")],
        )
        assert one == two

    def test_different_words_are_still_different_questions(self):
        assert answer_key("reed", "u", [("keywords", "Software Engineer")]) != answer_key(
            "reed", "u", [("keywords", "Data Engineer")]
        )

    def test_a_lock_is_released_only_by_its_holder(self):
        redis = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        holder, other = Guard(redis, "reed"), Guard(redis, "reed")
        token = holder.lead("q")
        other.release("q", "someone-else")
        assert redis.exists("wera:lock:q")
        holder.release("q", token)
        assert not redis.exists("wera:lock:q")


class TestFirecrawlPlatformMeter:
    @pytest.fixture
    def shared(self, monkeypatch):
        redis = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        monkeypatch.setattr(targets, "connect", lambda: redis)
        monkeypatch.setitem(wera().guard.daily, "firecrawl", 10)
        return redis

    def test_credits_are_counted_for_every_account(self, shared):
        assert firecrawl_search.platform_allows(5)
        assert Guard(shared, "firecrawl").used_today() == 5

    def test_it_stops_short_of_the_day(self, shared):
        # An interactive search stops at stop_at × (1 − scheduled_reserve) of the day: 10 × 0.8 × 0.8 = 6.
        assert firecrawl_search.platform_allows(5)
        assert not firecrawl_search.platform_allows(2)

    def test_without_redis_nothing_is_stopped(self, monkeypatch):
        def down():
            raise ConnectionError("no redis")

        monkeypatch.setattr(targets, "connect", down)
        assert firecrawl_search.platform_allows(500)

    def test_a_month_becomes_a_day(self):
        assert wera().guard.daily["serper"] == wera().guard.monthly["serper"] // 30
        assert wera().guard.daily["firecrawl"] == wera().guard.monthly["firecrawl"] // 30


class TestBoards:
    def test_a_board_from_a_job_link_is_handed_to_accounts_whose_titles_fit(self, store):
        found = Company(name="Fernhill", vendor="greenhouse", token="fernhill", matched="Graduate Software Engineer")
        companies.upsert_found(store.s, [found], titles=[], countries=[], today=date(2026, 12, 8), source=companies.SOURCE_JOBS)
        assert companies.adopt(store.s, ["Graduate Software Engineer"], cap=60, today=date(2026, 12, 8)) >= 1

    def test_failures_count_once_a_day(self, store, monkeypatch):
        board = Company(name="Down Ltd", vendor="lever", token="downltd", matched="Engineer")
        companies.upsert_found(store.s, [board], titles=[], countries=[], today=date(2026, 12, 8))
        day = 24 * 3600 * 1000
        clock = [1_796_000_000_000]
        monkeypatch.setattr(companies, "now_ms", lambda: clock[0])
        for _account in range(3):  # three accounts' morning runs, minutes apart
            companies.record_check(store.s, "lever", "downltd", False, None)
            clock[0] += 60_000
        row = store.s.get(CompanyRow, ("lever", "downltd"))
        assert row.consecutive_failures == 1
        assert companies.retire_after(store.s, 3) == []
        for _day in range(2):
            clock[0] += day
            companies.record_check(store.s, "lever", "downltd", False, None)
        assert row.consecutive_failures == 3
        assert companies.retire_after(store.s, 3) == ["lever:downltd"]


class TestWeeklyBudget:
    @pytest.fixture
    def hosted(self, monkeypatch):
        monkeypatch.setattr(get_settings(), "wera_hosted", True)

    def test_a_hosted_account_cant_raise_it_past_the_platform(self, store, hosted):
        store.s.get(UserRow, account_of(store.s)).is_admin = False
        assert weekly_limit(store.s, {"weeklyBudgetUsd": 5}) == wera().weekly_budget_usd

    def test_an_admin_still_can(self, store, hosted):
        store.s.get(UserRow, account_of(store.s)).is_admin = True
        assert weekly_limit(store.s, {"weeklyBudgetUsd": 5}) == 5

    def test_self_hosted_it_is_what_was_saved(self, store):
        assert weekly_limit(store.s, {"weeklyBudgetUsd": 5}) == 5
