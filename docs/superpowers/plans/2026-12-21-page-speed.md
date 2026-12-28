# Page Speed Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Jobs, Upskills and other app pages show their content in about a second on the beta setup (agent on a laptop, Supabase in eu-west-1), down from 2.4–2.8 s.

**Architecture:** The pages wait on agent data, not on rendering (dev and production builds measured within 0.5 s of each other). The agent makes too many sequential ~37 ms database round trips, re-runs keyword regexes to answer a yes/no question, opens throwaway connections when a page fans out, and blocks its event loop on a Redis call. The Jobs list ships every job's full description (about 330 of 489 KB) that the screen shows only when a card is opened.

**Tech Stack:** FastAPI + SQLAlchemy 2 + psycopg 3 (agent), Next.js 16 / React 19 (web), pytest, vitest, Playwright.

**Spec:** No spec file. The design was approved in conversation on 21 Dec 2026 (fixes 1–4; fix 5, static public pages, dropped: warm signed-out pages already answer in 50–280 ms). The measured baseline below is the spec's evidence.

## Baseline (21 Dec, test account, 48 jobs on the list, 63 in meta)

| Measure | Before |
|---|---|
| Content complete, production build: /jobs, /upskills, /review, /tracker, /settings, /cv | 2,813 / 2,445 / 1,404 / 1,123 / 1,027 / 723 ms |
| Agent alone: /jobs/meta, /jobs, /nav, /cv | 2,130 / 1,426 / 563 / 429 ms |
| The Jobs page's 8 agent calls in parallel (wall) | 2,556 ms |
| `shortlist_meta` statements / time in DB | 23 / 1,358 ms (stale_on_board 657 ms, 519 of it `jobs_needing_score`) |
| `nav_counts` statements | 4 |
| /jobs JSON / Jobs page HTML | 489 KB / 997 KB |

Scripts: `scratchpad/fanout.py` (agent calls, serial and parallel), `scratchpad/pages.sh` (pages via curl with the test session), `scratchpad/prof.py` (statements per store call).

## Global Constraints

- No change to what any count, list or score means: the same jobs are counted, shown and re-scored as before.
- A score's validity must stay exactly `fit.cached_evidence(...) is not None` (COST-04, SCH-02): no extra and no missed re-scoring, so no extra model spend.
- Supabase session pooler: **15 client connections in total** across the agent, scheduler and crawler (EMAXCONNSESSION on 20 Dec).
- Tenancy: every ORM read stays scoped to the account by `_to_the_account` loader criteria, including in subqueries.
- The repo has no formatter; indent by hand. The user commits; never commit.

## Review Focus

1. Another account's jobs or applications counted in a combined count query (loader criteria inside scalar subqueries) → counts are the account's own. Test in Task 1 and Task 2.
2. A pooled connection the pooler dropped while idle, with pre-ping no longer on every checkout → the next request still succeeds. Test in Task 3.
3. A snoozed job whose time has passed, read inside the settle throttle window → it wakes at most 60 s late and is never lost. Test in Task 2.
4. Opening a card whose full description fails to load (network, 404) → the card says so; it doesn't stay blank or show the clipped teaser as the whole post. Test in Task 4.
5. A job with no description at all, in the brief list → still shows "No public posting was found", not a fetch. Test in Task 4.

---

### Task 1: `/jobs/meta` and the job list with fewer round trips and no regex validity check

**Files:**
- Modify: `services/agent/wera_agent/nodes/fit.py` (next to `cached_evidence`)
- Modify: `services/agent/wera_agent/services/store.py` (`jobs_needing_score`, `stale_on_board`, `shortlist_meta`, the count helpers)
- Test: `services/agent/tests/test_page_speed.py` (new)

**Interfaces:**
- Produces: `fit.score_is_current(session, job, *, cv_version: int, model: str, cv_hash: str | None = None) -> bool`, the same checks as `cached_evidence` without `with_posted_keywords`.
- Produces: `Store._job_counts() -> JobCounts` (a dataclass in store.py: `hidden: int, snoozed: int, rejected: int, near_misses: int, awaiting_score: int`), one statement.
- Produces: test helper `statements(fn) -> tuple[result, list[str]]` in `tests/test_page_speed.py` (counts cursor executes on `db.session.engine()`), reused by Task 2.

- [ ] **Step 1: Write the failing tests**

```python
def test_score_is_current_agrees_with_cached_evidence(client):
    # Scored now, scored for an old CV version, another model, a changed job hash, an old rubric, unscored.
    for job, kwargs in cases():  # built with the existing fit-report fixtures
        assert fit.score_is_current(session, job, **kwargs) == (fit.cached_evidence(session, job, **kwargs) is not None)

def test_jobs_needing_score_never_runs_the_keyword_filter(client, monkeypatch):
    monkeypatch.setattr(fit, "with_posted_keywords", lambda *_: pytest.fail("validity is a yes/no"))
    Store(session).jobs_needing_score(cv_version=..., model=...)

def test_shortlist_meta_runs_at_most_12_statements(client):
    _, ran = statements(lambda s: s.shortlist_meta())
    assert len(ran) <= 12            # 23 before

def test_job_counts_are_the_accounts_own(client):
    # Account B with hidden, snoozed, rejected, near-miss and unscored jobs; read as account A.
    assert Store(session_for_A)._job_counts() == JobCounts(...A's numbers...)

def test_shortlist_meta_answers_as_before(client):
    # Golden: the meta for a seeded account equals the meta captured from the old code (fixture JSON).
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd services/agent && uv run pytest tests/test_page_speed.py -q`
Expected: FAIL (`score_is_current` and `_job_counts` don't exist; 23 statements > 12).

- [ ] **Step 3: Implement**

- `score_is_current`: `cached_evidence`'s checks returning bool; `cached_evidence` calls it, then `with_posted_keywords`.
- `jobs_needing_score` uses `score_is_current`.
- `stale_on_board` takes `awaiting` as a parameter from `shortlist_meta` (no second `awaiting_score()`), and reuses `jobs_needing_score`'s fit map rather than a second `_fit_rows`.
- `_job_counts`: one `select()` of scalar subqueries over `JobRow` and `FitReportRow`; `shortlist_meta` reads `hidden_total`, `near_misses`, `awaiting_score`, `snoozed` and `rejected` from it.
- `hidden_sample`: one query (near misses first, by `order_by(case(near-miss clause, 0, else 1), first_seen desc)`), not two.
- `previews_outside_places()` is read once in `shortlist_meta` (it is read twice now).

- [ ] **Step 4: Run to verify they pass, then the affected suites**

Run: `uv run pytest tests/test_page_speed.py tests/test_jobs_screen*.py tests/test_rescore*.py tests/test_previews.py tests/test_matcher_run.py -q`
Expected: PASS.

### Task 2: `/nav` in one statement; settle at most once a minute

**Files:**
- Modify: `services/agent/wera_agent/services/store.py` (`settle`, `nav_counts`)
- Test: `services/agent/tests/test_page_speed.py`

**Interfaces:**
- Consumes: `statements(fn)` from Task 1.
- Produces: `SETTLE_EVERY_MS = 60_000` (module constant in store.py); a process-local `{account: last_settled_ms}` map, cleared by `db.session.reset_caches()`.

- [ ] **Step 1: Write the failing tests**

```python
def test_nav_counts_is_one_statement_once_settled(client):
    statements(lambda s: s.nav_counts())          # first call settles
    _, ran = statements(lambda s: s.nav_counts())
    assert len(ran) == 1                          # 4 before

def test_a_snoozed_job_still_wakes_within_a_minute(client, clock):
    snooze(job, until=now + 30_000); Store(s).nav_counts()
    clock.advance(31_000); Store(s).nav_counts(); assert status(job) == "snoozed"  # inside the window
    clock.advance(60_000); Store(s).nav_counts(); assert status(job) == "new"

def test_nav_counts_are_the_accounts_own(client): ...  # B's new jobs and ready packs are not A's
```

- [ ] **Step 2: Run to verify they fail** — Expected: 3 statements, not 1.
- [ ] **Step 3: Implement** — `settle()` returns early when this account settled less than `SETTLE_EVERY_MS` ago (demo mode never skips: its runs animate per read). `nav_counts` reads both counts in one `select()` of two scalar subqueries.
- [ ] **Step 4: Run** `uv run pytest tests/test_page_speed.py tests/test_nav*.py tests/test_snooze*.py tests/test_scheduler_m44.py -q` — Expected: PASS.

### Task 3: Connections — no throwaway connections, no ping per request, no blocked event loop

**Files:**
- Modify: `services/agent/wera_agent/settings.py` (`db_pool_size`, `db_max_overflow`, new `db_idle_ping_s`)
- Modify: `services/agent/wera_agent/db/session.py` (`make_engine`)
- Modify: `services/agent/wera_agent/main.py` (`require_token` middleware)
- Modify: `services/agent/wera_agent/cli.py` (`scheduler`, `crawler` commands)
- Test: `services/agent/tests/test_page_speed.py`

**Interfaces:**
- Produces: settings `db_pool_size = 8`, `db_max_overflow = 0`, `db_idle_ping_s = 30`; `pool_pre_ping=False`, plus a `checkout` listener that pings only a connection idle longer than `db_idle_ping_s` (a `checkin` listener stamps the time) and invalidates it on failure so the pool reconnects.
- Produces: `wera scheduler` and `wera crawler` build their engine with a pool of 2 unless `DB_POOL_SIZE` is set. Budget: 8 + 2 + 2 = 12 of the pooler's 15.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_busy_connection_is_not_pinged(client):          # used within 30 s: no extra statement
def test_an_idle_connection_is_pinged_and_replaced_when_dead(client, monkeypatch):
    # Stamp the connection idle 31 s, make the ping raise OperationalError → the request still answers 200.
def test_the_rate_limit_check_does_not_block_other_requests(client, monkeypatch):
    monkeypatch.setattr(ratelimit, "check", lambda _a: time.sleep(0.3))
    # Two concurrent GET /nav through httpx.AsyncClient(transport=ASGITransport(app)): wall < 0.55 s.
def test_the_scheduler_and_crawler_keep_two_connections(monkeypatch): ...
```

- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** — middleware: `wait = await run_in_threadpool(ratelimit.check, account)`.
- [ ] **Step 4: Run** `uv run pytest tests/test_page_speed.py tests/test_ratelimit*.py tests/test_platform.py tests/test_crawler_run.py -q` — Expected: PASS.

### Task 4: The Jobs list without full descriptions; the post loads when a card opens

**Files:**
- Modify: `services/agent/wera_agent/schemas/jobs.py` (`Job.description_clipped: bool = False`)
- Modify: `services/agent/wera_agent/services/store.py` (a `brief(job) -> job` helper; `list_jobs(..., brief=False)`; `shortlist_meta`'s `hidden`, `awaiting` and `previews` are always brief)
- Modify: `services/agent/wera_agent/api/routes.py` (`GET /jobs?brief=1`)
- Modify: `apps/web/lib/server/agent.ts` (`jobList` asks brief), `apps/web/lib/types.ts`
- Create: `apps/web/app/(shell)/jobs/_lib/fullJob.ts` (`needsFullJob(job): boolean`) and `_components/useFullJob.ts` (fetches `GET /api/jobs/{id}` when needed)
- Modify: `apps/web/app/(shell)/jobs/_components/JobCard.tsx` (PostPanel reads the full job), and any other Jobs component that renders `descriptionView` or the whole `descriptionMd`
- Test: `services/agent/tests/test_page_speed.py`, `apps/web/app/(shell)/jobs/_lib/fullJob.test.ts`

**Interfaces:**
- Produces: `BRIEF_CHARS = 280`. Brief: `description_view = None`; `description_md` = the first 280 characters (cut at a word) when longer, with `description_clipped = True`; a job with no description stays `None` and unclipped.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_brief_list_carries_no_full_descriptions(client):
    items = client.get("/jobs?brief=1").json()["items"]
    assert all(j["descriptionView"] is None and len(j["descriptionMd"] or "") <= 280 for j in items)
    assert any(j["descriptionClipped"] for j in items)
def test_a_job_without_a_description_stays_unclipped(client): ...
def test_the_full_list_is_unchanged_without_brief(client): ...
def test_get_job_returns_the_whole_post(client): ...
```

```ts
test("a clipped job needs the full post", () => expect(needsFullJob({ descriptionClipped: true } as ScoredJob)).toBe(true));
test("a job with no description needs nothing", () => expect(needsFullJob({ descriptionMd: null, descriptionClipped: false } as ScoredJob)).toBe(false));
```

- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement.** The card's "No public posting was found" test reads the brief job (`descriptionMd` is null only when there is none). While loading: "Loading the post…" (`role="status"`); on failure: "Couldn't load the post. Open it on the employer's site." with the apply link.
- [ ] **Step 4: Run** agent tests; `pnpm vitest run app/(shell)/jobs`; `pnpm tsc --noEmit -p .`; e2e `jobs*.spec.ts` with dev stopped — Expected: PASS. /jobs?brief=1 JSON for the test account < 150 KB.

### Task 5: Measure after

- [ ] Restart `pnpm dev`; re-run `fanout.py`, `prof.py` and `pages.sh` (dev and a production build on :3100) on the test account; write the before/after table into the ledger.
- [ ] Expected: /jobs/meta alone < 600 ms; the 8-call fan-out < 1,000 ms; Jobs content < 1,300 ms; Jobs HTML < 350 KB.
- [ ] Full agent suite, web unit suite, typecheck, e2e: all green.
