"""The watchlist that maintains itself (ATS-05) and the title filter in front of it (MATCH-01).

These two go together. Discovery makes the watchlist big — potentially sixty boards, every
vacancy each company has — and the title filter is what stops that volume reaching a paid
model. Either one without the other is a mistake: the filter alone leaves a list nobody
maintains, and discovery alone turns a good source into a bill.

The watchlist is the shared `companies` table and each account's `account_watches` (30 Nov).
"""

import shutil
from datetime import date

import pytest
from sqlalchemy import select

from wera_agent import config
from wera_agent.clock import iso, now_ms
from wera_agent.config import Company
from wera_agent.db.models import AccountWatchRow, CompanyRow
from wera_agent.db.session import transaction
from wera_agent.domain import filters
from wera_agent.errors import ApiError
from wera_agent.schemas.llm_outputs import IndustryPick, IndustryPickList
from wera_agent.schemas.profile import SearchProfile
from wera_agent.services import companies as watchlist
from wera_agent.services.store import Store
from wera_agent.sources import ats_discovery
from wera_agent.sources.ats_discovery import Candidate
from wera_agent.tenancy import LOCAL

from .test_intake_domain import job, profile

TODAY = date(2026, 10, 21)


def company(token: str, vendor: str = "greenhouse", **kw) -> Company:
    return Company(name=kw.pop("name", token.title()), vendor=vendor, token=token, **kw)  # type: ignore[arg-type]


def add_to_watchlist(*boards: Company, account: str = LOCAL, source: str = watchlist.SOURCE_DISCOVERY, cap: int = 60) -> None:
    """Puts boards in the shared table and makes them one account's watches (a discovery pass does this)."""
    with transaction(account) as session:
        watchlist.upsert_found(session, list(boards), titles=["ML Engineer"], countries=["GB"], today=TODAY)
        watchlist.add_watches(session, list(boards), cap=cap, source=source, today=TODAY)


def row(vendor: str, token: str) -> CompanyRow | None:
    with transaction() as session:
        found = session.get(CompanyRow, (vendor, token))
        if found is not None:
            session.expunge(found)
        return found


def fail(token: str, times: int = 1, vendor: str = "greenhouse") -> None:
    with transaction() as session:
        for _ in range(times):
            watchlist.record_check(session, vendor, token, ok=False, job_count=None)


def succeed(token: str, jobs: int = 1, vendor: str = "greenhouse") -> None:
    with transaction() as session:
        watchlist.record_check(session, vendor, token, ok=True, job_count=jobs)


# ---------------------------------------------------------------------------
# MATCH-01: is this the kind of job I asked for?


class TestTitleRelevance:
    TARGETS = ["Software Engineer", "AI Engineer", "ML Engineer", "Backend Engineer (Python)"]

    @pytest.mark.parametrize(
        "title",
        [
            "Software Engineer",
            "Software Engineer II",  # a level marker is not a different job
            "Senior Software Engineer, Payments",  # more specific is fine
            "Graduate Software Engineer",
            "Software Developer",  # the same work under another name
            "Machine Learning Engineer",  # "ML Engineer" expanded
            "AI Engineer, Platform",
            "Backend Engineer",  # the target's bracketed note isn't a requirement
            "SWE III",
        ],
    )
    def test_a_posting_the_person_is_looking_for_is_kept(self, title):
        assert ats_discovery and filters.matches_a_target(title, self.TARGETS), title

    @pytest.mark.parametrize(
        "title",
        [
            "Account Executive",
            "Senior Recruiter",
            "Warehouse Operative",
            "Product Designer",
            "Sales Engineer",  # shares a word, not the job
            "Engineering Manager",
            "Data Scientist",
            "Customer Success Manager",
        ],
    )
    def test_a_posting_from_a_different_department_is_hidden(self, title):
        assert not filters.matches_a_target(title, self.TARGETS), title

    def test_a_posting_may_be_more_specific_than_the_target_but_not_less(self):
        """ "AI Engineer" should not be satisfied by a bare "Engineer" — that direction would
        let every vacancy at a watched company through, which is the problem, not the fix."""
        assert filters.matches_a_target("AI Engineer, Safety", ["AI Engineer"])
        assert not filters.matches_a_target("Engineer", ["AI Engineer"])

    def test_no_target_titles_hides_nothing(self):
        """An empty profile hasn't been set up; it is not a request to hide every job. The
        policy lives in `title_mismatch` — `matches_a_target` stays honest about the fact that
        nothing matches an empty list."""
        assert not filters.matches_a_target("Account Executive", [])
        # PRF-03 won't let a saved profile have no titles at all, so whitespace is the shape
        # this really arrives in; `model_construct` covers the defensive branch behind it.
        assert filters.title_mismatch("Account Executive", profile(titles=["  "])) is None
        assert filters.title_mismatch("Account Executive", SearchProfile.model_construct(titles=[])) is None

    def test_plurals_do_not_change_the_job(self):
        assert filters.matches_a_target("Software Engineers", ["Software Engineer"])
        assert filters.matches_a_target("Software Engineer", ["Software Engineers"])

    def test_the_reason_names_the_title_so_a_person_can_disagree(self):
        reason = filters.hidden_reason(job(title="Account Executive"), profile(titles=["ML Engineer"]))
        assert reason == "Not one of your target titles: Account Executive"

    def test_seniority_is_reported_before_being_off_target(self):
        """Both are true of "Head of Data"; "more senior" is the sharper thing to be told,
        because it means the work is right and the level isn't."""
        reason = filters.hidden_reason(job(title="Head of Data"), profile(titles=["ML Engineer"]))
        assert reason and "more senior" in reason

    def test_an_untitled_posting_is_left_for_the_scorer(self):
        assert filters.matches_a_target("", ["ML Engineer"])
        assert filters.matches_a_target("   ", ["ML Engineer"])


# ---------------------------------------------------------------------------
# ATS-05: finding the boards


class TestReadingBoardUrls:
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("https://job-boards.greenhouse.io/monzo/jobs/4471023", ("greenhouse", "monzo")),
            ("https://boards.greenhouse.io/monzo/jobs/4471023", ("greenhouse", "monzo")),
            ("https://jobs.lever.co/monzo/8f3c1a2b-0000", ("lever", "monzo")),
            ("https://jobs.ashbyhq.com/monzo/8f3c1a2b", ("ashby", "monzo")),
            ("https://job-boards.greenhouse.io/monzo", ("greenhouse", "monzo")),
            ("https://job-boards.greenhouse.io/monzo/jobs/1?utm_source=x", ("greenhouse", "monzo")),
        ],
    )
    def test_the_board_token_is_the_first_path_segment(self, url, expected):
        assert ats_discovery.board_from_url(url) == expected

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.linkedin.com/jobs/view/4100000001",  # never, under any circumstances
            "https://example.com/monzo/jobs/1",
            "https://job-boards.greenhouse.io/embed/job_board?for=monzo",  # the vendor's own page
            "https://jobs.lever.co/",
            "not a url",
            "",
        ],
    )
    def test_anything_that_is_not_an_employer_board_is_ignored(self, url):
        assert ats_discovery.board_from_url(url) is None

    def test_one_query_per_title_not_a_title_by_location_grid(self):
        """A board's URL is the same whichever office the vacancy is in, so multiplying by
        location would multiply the credits for nothing."""
        queries = ats_discovery.queries_for(["AI Engineer", "ML Engineer"], ["London", "Dublin", "Berlin", "Zurich"])
        assert len(queries) == 2
        assert queries[0].startswith('"AI Engineer"')
        assert "Zurich" not in queries[0]  # at most three locations as context


class TestDiscoveryPass:
    def test_a_board_already_in_service_is_not_confirmed_again(self, monkeypatch):
        """The daily run fetches a known board anyway, so a search that finds it again costs nothing more."""
        confirmed: list[str] = []

        def spy(candidate, today):
            confirmed.append(candidate.token)
            return company(candidate.token, discovered_on=today, matched=candidate.matched)

        monkeypatch.setattr(
            ats_discovery,
            "search_boards",
            lambda *a, **k: (
                [Candidate("greenhouse", "monzo", "X"), Candidate("lever", "wise", "X")],
                ats_discovery.DiscoveryOutcome(),
            ),
        )
        monkeypatch.setattr(ats_discovery, "confirm", spy)
        found, outcome = ats_discovery.discover(["X"], [], {"greenhouse:monzo"}, max_queries=1, credits_per_search=2, today=TODAY)
        assert confirmed == ["wise"]
        assert [c.token for c in found] == ["wise"]
        assert outcome.checked == 1


class TestTheSharedWatchlist:
    """The rules that keep one account's discovery from losing another's boards."""

    def test_discovery_adds_and_never_deletes(self, migrated):
        """Merge used to keep only the boards this pass found, so a new run dropped every older one."""
        add_to_watchlist(company("monzo"))
        add_to_watchlist(company("wise", "lever"))
        with transaction() as session:
            assert watchlist.enabled_boards(session) == {"greenhouse:monzo", "lever:wise"}

    def test_a_known_board_keeps_its_name_and_first_date(self, migrated):
        add_to_watchlist(company("monzo", name="Monzo Bank", discovered_on=date(2026, 1, 1)))
        add_to_watchlist(company("monzo", name="Monzo", discovered_on=date(2026, 10, 21)))
        stored = row("greenhouse", "monzo")
        assert stored.name == "Monzo Bank"
        assert stored.discovered_on == date(2026, 1, 1)

    def test_a_board_retires_only_after_three_failed_fetches_in_a_row(self, migrated):
        add_to_watchlist(company("closedco"))
        fail("closedco", times=2)
        with transaction() as session:
            assert watchlist.retire_after(session, 3) == []
        fail("closedco")
        with transaction() as session:
            assert watchlist.retire_after(session, 3) == ["greenhouse:closedco"]
        assert row("greenhouse", "closedco").enabled is False

    def test_a_good_fetch_clears_the_failure_run(self, migrated):
        add_to_watchlist(company("flaky"))
        fail("flaky", times=2)
        succeed("flaky")
        fail("flaky", times=2)
        with transaction() as session:
            assert watchlist.retire_after(session, 3) == []
        assert row("greenhouse", "flaky").consecutive_failures == 2

    def test_a_retired_board_is_out_of_every_watch_until_discovery_confirms_it_again(self, migrated):
        add_to_watchlist(company("gone"))
        fail("gone", times=3)
        with transaction() as session:
            watchlist.retire_after(session, 3)
            assert watchlist.watched(session) == []
            assert "greenhouse:gone" not in watchlist.enabled_boards(session)
        # Found again by a search and confirmed by a live fetch: back in service, failures cleared.
        add_to_watchlist(company("gone"))
        stored = row("greenhouse", "gone")
        assert stored.enabled is True and stored.consecutive_failures == 0

    def test_a_pinned_board_never_retires(self, migrated):
        add_to_watchlist(company("keepme"))
        with transaction() as session:
            session.get(AccountWatchRow, (LOCAL, "greenhouse", "keepme")).pinned = True
        fail("keepme", times=6)
        with transaction() as session:
            assert watchlist.retire_after(session, 3) == []
        assert row("greenhouse", "keepme").enabled is True

    def test_a_hand_made_board_never_retires(self, migrated):
        with transaction() as session:
            watchlist.import_seed(session, [company("mine")], today=TODAY)
        fail("mine", times=6)
        with transaction() as session:
            assert watchlist.retire_after(session, 3) == []

    def test_a_board_another_account_pinned_never_retires(self, migrated):
        """A pin is one account's decision, but it protects the board for everyone watching it."""
        add_to_watchlist(company("shared"), account="ana")
        add_to_watchlist(company("shared"), account="ben")
        with transaction("ana") as session:
            session.get(AccountWatchRow, ("ana", "greenhouse", "shared")).pinned = True
        fail("shared", times=5)
        with transaction() as session:
            assert watchlist.retire_after(session, 3) == []

    def test_two_accounts_add_watches_without_touching_each_other(self, migrated):
        add_to_watchlist(company("monzo"), account="ana")
        add_to_watchlist(company("wise", "lever"), account="ben")
        with transaction("ana") as session:
            assert [c.token for c in watchlist.watched(session)] == ["monzo"]
        with transaction("ben") as session:
            assert [c.token for c in watchlist.watched(session)] == ["wise"]
            # Ben's own watches add nothing to Ana's: the shared table still holds both boards.
            assert len(session.scalars(select(CompanyRow)).all()) == 2

    def test_a_second_account_adopts_the_boards_that_fit_its_titles(self, migrated):
        """Discovery runs once for everyone, so a second account gets the first one's finds with no search of its own."""
        add_to_watchlist(company("monzo", matched="ML Engineer"), account="ana")
        with transaction("ben") as session:
            assert watchlist.adopt(session, ["ML Engineer"], cap=60, today=TODAY) == 1
            assert [c.token for c in watchlist.watched(session)] == ["monzo"]
        with transaction("cara") as session:
            assert watchlist.adopt(session, ["Warehouse Operative"], cap=60, today=TODAY) == 0
            assert watchlist.watched(session) == []

    def test_the_cap_bounds_one_accounts_discovered_watches(self, migrated):
        boards = [company(f"c{n}", discovered_on=TODAY) for n in range(5)]
        add_to_watchlist(*boards, cap=2)
        with transaction() as session:
            assert len(watchlist.watched(session)) == 2

    def test_discovery_clock_is_shared_by_every_account(self, migrated):
        """`atsDiscoveredAt` is a platform key: one pass serves everyone, and no account searches again."""
        now = now_ms()
        with transaction("ana") as session:
            Store(session, now).set_ats_discovered_at(iso(now))
        with transaction("ben") as session:
            assert Store(session, now).ats_discovered_at() == iso(now)


class TestTheSeed:
    def test_only_hand_pinned_entries_are_imported(self, migrated):
        """companies.yaml's own finds are not imported: that is the restore step, reviewed separately."""
        entries = [company("mine"), company("pinned", pinned=True), company("found", discovered_on=TODAY)]
        with transaction() as session:
            watchlist.import_seed(session, entries, today=TODAY)
            tokens = sorted(c.token for c in watchlist.watched(session))
        assert tokens == ["mine", "pinned"]
        assert row("greenhouse", "found") is None

    def test_importing_twice_changes_nothing(self, migrated):
        entries = [company("mine")]
        with transaction() as session:
            first = watchlist.import_seed(session, entries, today=TODAY)
        with transaction() as session:
            second = watchlist.import_seed(session, entries, today=TODAY)
        assert (first, second) == (1, 0)

    def test_a_disabled_entry_switches_its_board_off(self, migrated):
        with transaction() as session:
            watchlist.import_seed(session, [company("off", enabled=False)], today=TODAY)
        assert row("greenhouse", "off").enabled is False


class TestConfirming:
    def test_a_board_that_answers_with_jobs_is_kept_and_named_from_its_feed(self, monkeypatch):
        from wera_agent.schemas.jobs import Ats, Location
        from wera_agent.sources import ats_feeds

        def feed(company_in):
            return [
                ats_feeds.FeedJob(
                    ats=Ats(vendor="greenhouse", board_token=company_in.token, job_id="1"),
                    title="Software Engineer",
                    company="Monzo Bank",
                    location=Location(raw="London"),
                    apply_url="https://job-boards.greenhouse.io/monzo/jobs/1",
                    description="",
                    posted_at=None,
                )
            ], None

        monkeypatch.setattr(ats_feeds, "fetch_company", feed)
        found = ats_discovery.confirm(Candidate("greenhouse", "monzo", "Software Engineer"), date(2026, 10, 21))
        assert found and found.name == "Monzo Bank"
        assert found.discovered_on == date(2026, 10, 21)
        assert found.matched == "Software Engineer"

    @pytest.mark.parametrize(("jobs", "error"), [([], None), ([], "404")])
    def test_a_board_that_does_not_answer_is_not_added(self, monkeypatch, jobs, error):
        """A search result proves a URL was indexed once, not that the board exists today."""
        from wera_agent.sources import ats_feeds

        monkeypatch.setattr(ats_feeds, "fetch_company", lambda c: (jobs, error))
        assert ats_discovery.confirm(Candidate("greenhouse", "ghost", "X"), date(2026, 10, 21)) is None


class TestIndustryTags:
    """ATS-05 (30 Nov): one batched call per pass, tags only in the NACE list, a label never a filter."""

    def test_the_sections_are_the_21_nace_letters_with_labels(self):
        sections = config.industries()
        assert set(sections) == set("ABCDEFGHIJKLMNOPQRSTU")
        assert all(label.strip() for label in sections.values())

    def test_only_a_letter_in_the_list_is_kept(self, migrated, monkeypatch):
        from wera_agent.llm import gateway

        add_to_watchlist(company("a"), company("b"), company("c"))
        answer = IndustryPickList(
            picks=[
                IndustryPick(key="greenhouse:a", section="K"),
                IndustryPick(key="greenhouse:b", section="Z"),  # not a NACE section
                IndustryPick(key="greenhouse:nobody", section="C"),  # a company that wasn't sent
                IndustryPick(key="greenhouse:c", section=" c "),  # tidied, then valid
            ]
        )
        monkeypatch.setattr(gateway, "structured", lambda *a, **k: answer)
        with transaction() as session:
            assert watchlist.classify_pending(session) == 2
        assert row("greenhouse", "a").industry_code == "K"
        assert row("greenhouse", "a").industry_label == config.industries()["K"]
        assert row("greenhouse", "b").industry_code is None
        assert row("greenhouse", "c").industry_code == "C"

    def test_every_tag_written_is_a_valid_code(self, migrated, monkeypatch):
        from wera_agent.llm import gateway

        add_to_watchlist(company("a"))
        answer = IndustryPickList(picks=[IndustryPick(key="greenhouse:a", section="ZZ")])
        monkeypatch.setattr(gateway, "structured", lambda *a, **k: answer)
        with transaction() as session:
            watchlist.classify_pending(session)
        assert row("greenhouse", "a").industry_code is None

    def test_tagged_companies_are_not_sent_again_and_all_go_in_one_call(self, migrated, monkeypatch):
        from wera_agent.llm import gateway

        add_to_watchlist(company("tagged"), company("new1"), company("new2"))
        with transaction() as session:
            session.get(CompanyRow, ("greenhouse", "tagged")).industry_code = "J"
        sent: list[str] = []

        def fake(session, task, Output, variables, **kwargs):
            sent.append(variables["companies"])
            return IndustryPickList(picks=[])

        monkeypatch.setattr(gateway, "structured", fake)
        with transaction() as session:
            watchlist.classify_pending(session)
        assert len(sent) == 1
        assert "greenhouse:new1" in sent[0] and "greenhouse:new2" in sent[0]
        assert "greenhouse:tagged" not in sent[0]

    def test_a_refused_call_leaves_the_companies_untagged_for_the_next_pass(self, migrated, monkeypatch):
        from wera_agent.llm import gateway

        add_to_watchlist(company("a"))

        def refused(*a, **k):
            raise ApiError(402, "BUDGET", "over budget")

        monkeypatch.setattr(gateway, "structured", refused)
        with transaction() as session:
            assert watchlist.classify_pending(session) == 0
        assert row("greenhouse", "a").industry_code is None


class TestWhenDiscoveryRuns:
    def test_it_never_runs_in_demo_mode(self):
        """DEMO-02: a demo that quietly searched the web would be a lie."""
        from wera_agent.graphs import intake

        assert intake.discovery_due(None, 1_760_000_000_000) is False

    def test_it_runs_on_an_install_that_has_never_done_it(self, outbound):
        from wera_agent.graphs import intake

        assert intake.discovery_due(None, 1_760_000_000_000) is True

    def test_it_waits_the_configured_number_of_days(self, outbound):
        from wera_agent.graphs import intake

        now = 1_760_000_000_000
        day = 24 * 60 * 60 * 1000
        assert intake.discovery_due(iso(now - 2 * day), now) is False
        assert intake.discovery_due(iso(now - 8 * day), now) is True

    def test_an_unreadable_timestamp_runs_rather_than_never_running_again(self, outbound):
        from wera_agent.graphs import intake

        assert intake.discovery_due("not a date", 1_760_000_000_000) is True


class TestWatchTitles:
    def test_it_falls_back_to_the_search_profile(self):
        """Which is what ties the watchlist to the CV: a new CV, an approved profile, and the
        boards WERA watches follow."""
        from wera_agent.graphs import intake

        assert intake.watch_titles(profile(titles=["AI Engineer", "ML Engineer"])) == ["AI Engineer", "ML Engineer"]

    def test_the_file_wins_when_it_says_something(self, tmp_path, monkeypatch):
        from wera_agent.graphs import intake

        monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
        (tmp_path / "companies.yaml").write_text("watch_titles: ['Research Engineer']\n", encoding="utf-8")
        config.companies_file.cache_clear()
        try:
            assert intake.watch_titles(profile(titles=["AI Engineer"])) == ["Research Engineer"]
        finally:
            config.companies_file.cache_clear()


class TestInsideAnIntakeRun:
    """Discovery as the watchlist channel actually runs it, against the database."""

    @pytest.fixture
    def watchlist_run(self, tmp_path, monkeypatch, outbound, migrated):
        """A real (non-demo) install with a companies.yaml of its own and a stubbed Firecrawl."""
        # A copy of the real config, so anything that reads it still works, and a companies.yaml
        # this test can rewrite without touching the repo's.
        for name in ("sites.yaml", "senders.yaml", "wera.yaml", "organisations.yaml", "industries.yaml"):
            shutil.copy(config.CONFIG_DIR / name, tmp_path / name)
        (tmp_path / "companies.yaml").write_text(
            "watch_titles: ['ML Engineer']\ncompanies:\n  - {name: Mine, vendor: greenhouse, token: mine}\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
        config.companies_file.cache_clear()

        found: list[str] = []

        class Result:
            web = [
                type("Item", (), {"url": "https://job-boards.greenhouse.io/monzo/jobs/1"})(),
                type("Item", (), {"url": "https://jobs.lever.co/wise/abc"})(),
                type("Item", (), {"url": "https://www.linkedin.com/jobs/view/1"})(),
            ]

        class Client:
            def search(self, query, **kw):
                found.append(query)
                return Result()

        monkeypatch.setattr(ats_discovery, "_client", lambda: Client())
        monkeypatch.setattr(
            ats_discovery,
            "confirm",
            lambda c, today: Company(
                name=c.token.title(), vendor=c.vendor, token=c.token, discovered_on=today, matched=c.matched
            ),
        )
        # Tagging has its own tests; here it is switched off so no model is asked.
        monkeypatch.setattr(watchlist, "classify_pending", lambda session, **k: 0)
        yield found
        config.companies_file.cache_clear()

    def watched_tokens(self) -> list[str]:
        with transaction() as session:
            return [c.token for c in watchlist.watched(session)]

    def test_a_discovery_pass_writes_the_boards_it_found(self, watchlist_run, monkeypatch):
        from wera_agent.graphs import intake
        from wera_agent.sources import ats_feeds

        monkeypatch.setattr(ats_feeds, "fetch_all", lambda cs, **_k: ats_feeds.FeedResult())
        out = intake.from_watchlist(profile(titles=["ML Engineer"]), now_ms(), discover=True)

        assert watchlist_run, "no search was run"
        assert out.queries == 1
        assert out.credits_used == 2  # one search, at Firecrawl's own rate
        assert out.discovered == 2  # monzo and wise; the LinkedIn result was never a candidate
        assert sorted(self.watched_tokens()) == ["mine", "monzo", "wise"]

    def test_linkedin_can_never_become_a_watched_board(self, watchlist_run, monkeypatch):
        """SRCH-03/SEC-07: not a preference, and not something a search result can change."""
        from wera_agent.graphs import intake
        from wera_agent.sources import ats_feeds

        monkeypatch.setattr(ats_feeds, "fetch_all", lambda cs, **_k: ats_feeds.FeedResult())
        intake.from_watchlist(profile(), now_ms(), discover=True)
        assert not any("linkedin" in token.lower() for token in self.watched_tokens())

    def test_the_watchlist_still_runs_when_discovery_fails(self, watchlist_run, monkeypatch):
        """A board search that fell over must not cost the feeds that were going to work."""
        from wera_agent.graphs import intake
        from wera_agent.sources import ats_feeds

        monkeypatch.setattr(ats_discovery, "discover", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        monkeypatch.setattr(ats_feeds, "fetch_all", lambda cs, **_k: ats_feeds.FeedResult())
        out = intake.from_watchlist(profile(), now_ms(), discover=True)
        assert [code for code, _ in out.errors] == ["BOARD_DISCOVERY"]
        assert out.feed is not None  # the feeds were still fetched

    def test_not_discovering_costs_no_credits(self, watchlist_run, monkeypatch):
        from wera_agent.graphs import intake
        from wera_agent.sources import ats_feeds

        monkeypatch.setattr(ats_feeds, "fetch_all", lambda cs, **_k: ats_feeds.FeedResult())
        out = intake.from_watchlist(profile(), now_ms(), discover=False)
        assert (out.queries, out.credits_used, out.discovered) == (0, 0, 0)
        assert not watchlist_run

    def test_a_pass_feeds_the_boards_and_records_their_health(self, watchlist_run, monkeypatch):
        from wera_agent.graphs import intake
        from wera_agent.sources import ats_feeds

        add_to_watchlist(company("monzo"), company("ghost"))

        def fetch_all(boards, **_k):
            result = ats_feeds.FeedResult()
            for b in boards:
                if b.token == "monzo":
                    result.answered.add(b.board)
            return result

        monkeypatch.setattr(ats_feeds, "fetch_all", fetch_all)
        intake.from_watchlist(profile(), now_ms(), discover=False)
        assert row("greenhouse", "monzo").last_status == "ok"
        assert row("greenhouse", "ghost").consecutive_failures == 1


def test_a_profile_fixture_is_a_real_search_profile():
    """Guards the shared fixture these tests lean on."""
    assert isinstance(profile(), SearchProfile)


def test_the_new_watch_table_is_account_owned():
    """Every read of a watch is scoped to its account, so no query can see another's (ARCHITECTURE §5)."""
    from wera_agent.db.session import ACCOUNT_OWNED

    assert AccountWatchRow in ACCOUNT_OWNED
    assert CompanyRow not in ACCOUNT_OWNED  # the boards are shared, on purpose
