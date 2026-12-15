"""M32 (8 Dec): the crawler's work queue on `companies`, and migration 0029 that makes room for it.

Boards are claimed when due (or never crawled), watched ones first, each leased to one worker; the
release sets the next read from how often the board changes, inside `refresh.min_hours`..`max_hours`.
`SKIP LOCKED` is Postgres-only, so its test runs only in the Postgres lane.
"""

import os
from datetime import date

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from wera_agent import clock
from wera_agent.clock import iso
from wera_agent.config import CrawlerConfig, CrawlerRefresh
from wera_agent.crawler import schedule
from wera_agent.db.models import AccountWatchRow, CompanyRow
from wera_agent.db.session import engine, transaction
from wera_agent.migrate import _config, upgrade
from wera_agent.sources import ats_feeds

needs_postgres = pytest.mark.skipif(
    not os.environ.get("WERA_TEST_DATABASE_URL"), reason="needs WERA_TEST_DATABASE_URL (the Postgres lane)"
)
HOUR = 3_600_000
CONFIG = CrawlerConfig(refresh=CrawlerRefresh(min_hours=2, max_hours=48))


def add_board(
    session: Session, vendor: str, token: str, *, due: str | None = None, enabled: bool = True, lease: str | None = None
):
    session.add(
        CompanyRow(
            vendor=vendor,
            token=token,
            name=token.title(),
            role_families=[],
            countries=[],
            source="discovery",
            enabled=enabled,
            consecutive_failures=0,
            next_due_at=due,
            lease_until=lease,
        )
    )


def watch(session: Session, vendor: str, token: str, account: str = "someone") -> None:
    session.add(
        AccountWatchRow(user_id=account, vendor=vendor, token=token, pinned=False, added_on=date(2026, 12, 1), source="manual")
    )


@pytest.fixture
def boards(migrated):
    now = clock.now_ms()
    with transaction() as session:
        add_board(session, "greenhouse", "overdue", due=iso(now - 5 * HOUR))
        add_board(session, "greenhouse", "fresh")  # never crawled: due now
        add_board(session, "lever", "later", due=iso(now + HOUR))
        add_board(session, "lever", "off", due=iso(now - HOUR), enabled=False)
        add_board(session, "ashby", "watched", due=iso(now - HOUR))
        add_board(session, "ashby", "held", due=iso(now - HOUR), lease=iso(now + 60_000))
        session.flush()
        # Another account's watch still puts the board first: the crawl is for everyone.
        watch(session, "ashby", "watched")
    return now


class TestClaim:
    def test_due_boards_come_watched_first_then_longest_overdue_and_are_leased(self, boards):
        now = boards
        with transaction() as session:
            claimed = schedule.claim(session, now_ms=now, limit=10, lease_seconds=600)
        assert [b.key for b in claimed] == ["ashby:watched", "greenhouse:fresh", "greenhouse:overdue"]
        assert claimed[0].watched and not claimed[1].watched
        with transaction() as session:
            leases = dict(session.execute(select(CompanyRow.token, CompanyRow.lease_until)).all())
        assert leases["watched"] == leases["fresh"] == leases["overdue"] == iso(now + 600_000)
        assert leases["later"] is None and leases["off"] is None

    def test_a_leased_board_isnt_claimed_again_until_its_lease_runs_out(self, boards):
        now = boards
        with transaction() as session:
            assert len(schedule.claim(session, now_ms=now, limit=10, lease_seconds=600)) == 3
        with transaction() as session:
            assert schedule.claim(session, now_ms=now, limit=10, lease_seconds=600) == []
        # A worker that died: its lease runs out and the board is due again (with "held", whose lease has too).
        with transaction() as session:
            again = schedule.claim(session, now_ms=now + 601_000, limit=10, lease_seconds=600)
        assert {b.key for b in again} == {"ashby:watched", "greenhouse:fresh", "greenhouse:overdue", "ashby:held"}

    def test_limit_takes_only_the_first(self, boards):
        with transaction() as session:
            assert [b.key for b in schedule.claim(session, now_ms=boards, limit=1, lease_seconds=600)] == ["ashby:watched"]

    def test_a_vendor_switched_off_is_never_claimed(self, boards, monkeypatch):
        monkeypatch.setattr(ats_feeds, "vendor_allowed", lambda vendor: vendor != "greenhouse")
        with transaction() as session:
            assert [b.key for b in schedule.claim(session, now_ms=boards, limit=10, lease_seconds=600)] == ["ashby:watched"]

    def test_counts_for_the_status(self, boards):
        with transaction() as session:
            schedule.claim(session, now_ms=boards, limit=1, lease_seconds=600)
        with transaction() as session:
            assert schedule.counts(session, now_ms=boards) == {"enabled": 5, "due": 2, "leased": 2, "never": 1}


class TestRelease:
    def claimed(self, now: int) -> schedule.Board:
        with transaction() as session:
            return schedule.claim(session, now_ms=now, limit=1, lease_seconds=600)[0]

    def test_a_changed_board_comes_round_sooner_and_its_lease_ends(self, boards):
        now = boards
        board = self.claimed(now)
        with transaction() as session:
            due = schedule.release(session, board, now_ms=now, outcome=schedule.CHANGED, config=CONFIG, rand=lambda: 0.5)
        rate = schedule.next_rate(None, True)
        assert rate == pytest.approx(0.65)
        assert due == iso(now + int(schedule.interval_hours(rate, CONFIG.refresh) * HOUR))
        with transaction() as session:
            row = session.get(CompanyRow, (board.vendor, board.token))
            assert row.lease_until is None and row.change_rate == pytest.approx(0.65)

    def test_the_jitter_stays_within_a_tenth(self, boards):
        now = boards
        board = self.claimed(now)
        hours = schedule.interval_hours(schedule.next_rate(None, False), CONFIG.refresh)
        with transaction() as session:
            low = schedule.release(session, board, now_ms=now, outcome=schedule.UNCHANGED, config=CONFIG, rand=lambda: 0.0)
        assert low == iso(now + int(hours * 0.9 * HOUR))

    def test_a_board_held_back_comes_round_in_minutes_and_its_rate_is_untouched(self, boards):
        now = boards
        board = self.claimed(now)
        with transaction() as session:
            due = schedule.release(session, board, now_ms=now, outcome=schedule.DEFERRED, config=CONFIG, rand=lambda: 0.5)
            assert session.get(CompanyRow, (board.vendor, board.token)).change_rate is None
        assert due == iso(now + schedule.DEFER_MINUTES * 60_000)

    def test_a_failed_board_backs_off(self, boards):
        now = boards
        board = self.claimed(now)
        with transaction() as session:
            session.get(CompanyRow, (board.vendor, board.token)).consecutive_failures = 3
            due = schedule.release(session, board, now_ms=now, outcome=schedule.FAILED, config=CONFIG, rand=lambda: 0.5)
        assert due == iso(now + 16 * HOUR)  # 2 h doubled three times

    def test_an_unknown_outcome_is_refused(self, boards):
        board = self.claimed(boards)
        with transaction() as session, pytest.raises(ValueError):
            schedule.release(session, board, now_ms=boards, outcome="maybe", config=CONFIG)


class TestTheInterval:
    def test_it_runs_from_max_for_a_still_board_to_min_for_a_busy_one(self):
        refresh = CrawlerRefresh(min_hours=2, max_hours=48)
        assert schedule.interval_hours(0.0, refresh) == pytest.approx(48)
        assert schedule.interval_hours(1.0, refresh) == pytest.approx(2)
        assert schedule.interval_hours(0.5, refresh) == pytest.approx((2 * 48) ** 0.5)
        steps = [schedule.interval_hours(r / 10, refresh) for r in range(11)]
        assert steps == sorted(steps, reverse=True)

    def test_it_is_clamped_whatever_the_rate_or_the_config(self):
        refresh = CrawlerRefresh(min_hours=2, max_hours=48)
        assert schedule.interval_hours(-3, refresh) == pytest.approx(48)
        assert schedule.interval_hours(7, refresh) == pytest.approx(2)
        swapped = CrawlerRefresh(min_hours=48, max_hours=2)
        assert 2 <= schedule.interval_hours(0.3, swapped) <= 48

    def test_failures_double_up_to_the_longest_interval(self):
        refresh = CrawlerRefresh(min_hours=2, max_hours=48)
        assert [schedule.failure_hours(n, refresh) for n in (1, 2, 3, 4, 5, 9)] == [4, 8, 16, 32, 48, 48]

    def test_the_change_rate_follows_what_reads_find(self):
        rate = None
        for _ in range(20):
            rate = schedule.next_rate(rate, True)
        assert rate > 0.99
        for _ in range(20):
            rate = schedule.next_rate(rate, False)
        assert rate < 0.01


class TestTheMigration:
    def test_it_adds_the_corpus_and_the_schedule_and_takes_them_away_again(self, tmp_path):
        from alembic import command

        url = f"sqlite:///{tmp_path / 'm.db'}"
        upgrade(url)
        eng = create_engine(url)
        try:
            found = inspect(eng)
            columns = {c["name"] for c in found.get_columns("postings")}
            assert {"key", "title_norm", "content_hash", "closed_at", "title_vec", "text_vec", "embed_model", "data"} <= columns
            indexes = {i["name"] for i in found.get_indexes("postings")}
            assert {"ix_postings_open_country", "ix_postings_board", "ix_postings_changed", "ix_postings_unembedded"} <= indexes
            new = {"next_due_at", "lease_until", "etag", "last_modified", "body_hash", "change_rate", "last_changed_at"}
            assert new <= {c["name"] for c in found.get_columns("companies")}
            # A board with a watch on it, to see the downgrade's table rebuild doesn't cascade into the watch.
            with eng.begin() as conn:
                conn.execute(
                    text(
                        "insert into companies (vendor, token, name, role_families, countries, source, enabled, consecutive_failures)"
                        " values ('greenhouse', 'acme', 'Acme', '[]', '[]', 'manual', 1, 0)"
                    )
                )
                conn.execute(
                    text(
                        "insert into account_watches (user_id, vendor, token, pinned, added_on, source)"
                        " values ('local', 'greenhouse', 'acme', 0, '2026-12-01', 'manual')"
                    )
                )
            command.downgrade(_config(url), "0028")
            found = inspect(eng)
            assert "postings" not in found.get_table_names()
            assert not new & {c["name"] for c in found.get_columns("companies")}
            with eng.connect() as conn:
                assert conn.execute(text("select count(*) from account_watches")).scalar() == 1
            command.upgrade(_config(url), "head")
            assert "postings" in inspect(eng).get_table_names()
        finally:
            eng.dispose()


@needs_postgres
def test_two_workers_claiming_at_once_get_different_boards(migrated):
    """`FOR UPDATE SKIP LOCKED`: the second worker skips the boards the first holds, rather than waiting
    for them or taking them too."""
    now = clock.now_ms()
    with transaction() as session:
        for n in range(4):
            add_board(session, "greenhouse", f"board{n}", due=iso(now - (n + 1) * HOUR))
    with Session(engine()) as first, Session(engine()) as second:
        held = schedule.claim(first, now_ms=now, limit=2, lease_seconds=600)  # uncommitted: its rows stay locked
        second.execute(text("SET LOCAL lock_timeout = '2s'"))
        other = schedule.claim(second, now_ms=now, limit=4, lease_seconds=600)
        assert len(held) == 2 and len(other) == 2
        assert {b.key for b in held}.isdisjoint({b.key for b in other})
        first.commit()
        second.commit()
