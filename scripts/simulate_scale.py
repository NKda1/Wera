"""How WERA's job APIs, ATS boards and the rest would hold up at 100, 1,000 and 10,000 users (7 Dec, M30).

Run with the agent's environment, so the limits are read from `config/wera.yaml` itself:

    services/agent/.venv/bin/python scripts/simulate_scale.py --out data/eval/scale.json

A Monte Carlo over one simulated week per scenario: each day draws how many people are active, how
many searches they run and how many have the morning watchlist on, then works out what that asks
of each shared resource against its limit. The busiest day of the week (p95 over the runs) is what
is compared with the limit, because a daily cap breaks on the busy day, not the average one.

**What people share is modelled, not assumed away.** A job API's answer is cached for a day keyed on
the query alone, Serper's for six hours, an ATS board's for 20 hours (`provider_guard`), so two
people asking for "Graduate Software Engineer, London" cost one call. Queries and boards are drawn
from a Zipf distribution over a pool — a few popular, a long tail — and the number of *distinct*
ones is what reaches the provider. The pools and the Zipf exponents are assumptions, stated in the
output; everything per search is calibrated from one real account (14 days to 7 Dec, see
`CALIBRATION`).

Nothing here calls a provider, a database or Redis.
"""

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "agent"))

from wera_agent.config import wera  # noqa: E402 — after the path is set
from wera_agent.sources.provider_guard import ACCOUNT_FLOOR, BOARD_TTL_SECONDS, PACE_MS  # noqa: E402

DAYS = 7
RUNS = 40  # simulated weeks per scenario
USERS = (100, 1_000, 10_000)
GRID = (5, 10, 15, 25, 50, 100, 200, 350, 500, 750, 1_000, 2_000, 3_500, 5_000, 7_500, 10_000, 20_000, 50_000, 100_000)

# From the live account (Supabase, 23 Nov – 7 Dec): `intake_runs`, `provider_calls_daily`,
# `companies`, `account_watches` and the jobs table. One heavy tester, so "per search" and "per
# watchlist pass" are the numbers to trust, not "per day".
CALIBRATION = {
    "serper_per_search": 23,  # board_search runs average 23 queries (`intake_runs.queries`)
    "serper_lookups_per_search": 6,  # 75 Serper calls a day over 2.6 searches = 29, less the 23
    "api_calls_per_search": {  # `provider_calls_daily` over the same days, per board search
        "adzuna": 7.4,
        "careerjet": 9.3,
        "reed": 5.8,
        "jooble": 4.9,
        "himalayas": 4.7,
        "usajobs": 0.4,
        "reliefweb": 0.2,
    },
    "arbeitnow_pages_per_day": 10,  # a feed, not a search: the same latest pages for everyone
    "firecrawl_credits_per_search": 9.9,  # `intake_runs.credits_used`, board_search
    "watchlist_postings_per_board": 92,  # `companies.last_job_count`, mean of 149 boards
    "watchlist_seconds": {"feeds": 91.8, "filtering": 67.8, "collapsing": 62.4, "scoring": 15.8},
    "watchlist_boards": 39,  # the account's watches when those passes ran
    "watchlist_postings": 2_991,  # `intake_runs.results`, watchlist, mean
    "watchlist_new_jobs": 278,  # `intake_runs.new_jobs`, watchlist, mean: stored per account
    "board_vendor_share": {
        "greenhouse": 0.54,
        "ashby": 0.28,
        "lever": 0.09,
        "teamtailor": 0.04,
        "smartrecruiters": 0.04,
        "other": 0.01,
    },
    "jobs_per_account": 4_818,  # rows in `jobs` for the one account, ~45 days of use
    "jobs_bytes_per_row": 47_276_032 / 4_818,  # `pg_total_relation_size('jobs')` over its rows
    "scored_per_search": 20,  # `surface.max`
    "scored_per_watchlist_pass": 8,
    "usd_per_score": 0.00095,  # fit.score on qwen3.8-27b via Wafer, telemetry archive
    "recheck_seconds_per_account": 20,  # the 07:20 sweep: ~40 listed jobs, a HEAD/GET each
}


@dataclass
class Behaviour:
    name: str
    active_share: float  # of users, on a given day
    searches_per_active: float  # board searches a day, per active user
    watchlist_share: float  # of users with the morning watchlist on
    watches: int  # boards per watching user
    scheduled_search_share: float  # of users with a scheduled search each morning


BEHAVIOURS = (
    Behaviour("light", 0.15, 1.0, 0.4, 20, 0.2),
    Behaviour("typical", 0.30, 1.5, 0.6, 40, 0.4),
    Behaviour("heavy", 0.55, 3.0, 0.85, 60, 0.7),
)

# Assumptions about how much people overlap — not measurable from one account.
POOLS = {
    # Distinct (title, place) queries a job API or Serper could be asked, across every career and
    # country WERA serves, and how concentrated the asking is (Zipf exponent).
    "query_pool": 60_000,
    "query_zipf": 1.05,
    # Distinct employer boards people watch once discovery has run for everyone (`companies` grows
    # with each account's searches), and how concentrated watching is.
    "board_pool": 12_000,
    "board_zipf": 1.1,
    # Share of a day's searches in each six-hour window, for Serper's six-hour cache.
    "day_windows": (0.10, 0.45, 0.35, 0.10),
    # How long the morning passes may take before people start looking at the results.
    "morning_window_s": 3 * 3600,
    "postgres_workers": 2,  # API worker processes, each with its own pool
}


def zipf_probabilities(n: int, s: float) -> np.ndarray:
    ranks = np.arange(1, n + 1, dtype=float)
    weights = ranks**-s
    return weights / weights.sum()


def expected_distinct(log_miss: np.ndarray, draws: float) -> float:
    """Distinct items in `draws` draws (with replacement) from a distribution, given `log1p(-p)`."""
    if draws <= 0:
        return 0.0
    return float(np.sum(-np.expm1(draws * log_miss)))


@dataclass
class Resource:
    key: str
    name: str
    group: str
    unit: str
    limit: float | None  # per day, or the window, or the plan
    limit_note: str
    fix: str
    demand: dict[str, dict[int, float]] = field(default_factory=dict)  # behaviour -> users -> p95 demand
    breaks_at: dict[str, int | None] = field(default_factory=dict)  # behaviour -> first grid users over the limit


def day_demand(users: int, b: Behaviour, rng: np.random.Generator, q: np.ndarray, boards: np.ndarray) -> dict[str, float]:
    """One simulated day's demand on every resource."""
    cfg = wera()
    c = CALIBRATION
    active = rng.binomial(users, b.active_share)
    searches = rng.poisson(active * b.searches_per_active + users * b.scheduled_search_share)
    watchers = rng.binomial(users, b.watchlist_share)
    out: dict[str, float] = {"searches": searches, "watchers": watchers, "active": active}

    # Serper: six-hour cache on the query, so distinct queries per window; lookups are per lead.
    serper = 0.0
    for share in POOLS["day_windows"]:
        serper += expected_distinct(q, searches * share * c["serper_per_search"])
    out["serper"] = serper + searches * c["serper_lookups_per_search"]

    # Job APIs: a day's cache on the query alone, so distinct queries a day.
    for api, per in c["api_calls_per_search"].items():
        out[api] = expected_distinct(q, searches * per)
    out["arbeitnow"] = c["arbeitnow_pages_per_day"]

    # Firecrawl: no cache shared across accounts but `crawl_cache` (500 entries), so ~all paid.
    out["firecrawl"] = searches * c["firecrawl_credits_per_search"]

    # ATS boards: distinct boards a day, each fetched once inside its 20 hours, one request a second
    # per vendor host. The busiest host is Greenhouse.
    distinct_boards = expected_distinct(boards, watchers * b.watches)
    out["boards"] = distinct_boards
    out["greenhouse_seconds"] = distinct_boards * c["board_vendor_share"]["greenhouse"] * PACE_MS / 1000

    # The morning passes: one account after another (`scheduler._run_channels`). Each account's
    # filtering and collapsing scales with the postings its boards hold; a board is fetched by the
    # first account that watches it and served from the cache to the rest.
    per_posting = (c["watchlist_seconds"]["filtering"] + c["watchlist_seconds"]["collapsing"]) / c["watchlist_postings"]
    per_board_fetch = c["watchlist_seconds"]["feeds"] / c["watchlist_boards"]
    postings = b.watches * c["watchlist_postings_per_board"]
    out["watchlist_seconds"] = (
        watchers * (postings * per_posting + c["watchlist_seconds"]["scoring"]) + distinct_boards * per_board_fetch
    )
    out["recheck_seconds"] = watchers * c["recheck_seconds_per_account"]

    # Scoring: each person's own CV against each job, so nothing is shared; capped per account.
    scored = searches * c["scored_per_search"] + watchers * c["scored_per_watchlist_pass"]
    scored = min(scored, users * cfg.max_scored_per_day)
    out["scores"] = scored
    out["llm_usd"] = scored * c["usd_per_score"]

    # Jobs stored per account: every new posting a watchlist pass or a search finds is a row of
    # that account's own, hidden or not.
    out["job_rows"] = watchers * c["watchlist_new_jobs"] + searches * 9
    # Upstash: ~4 commands per provider call (answer, lock, meter, store), 1 per cache hit; ~5 per
    # board (answer, pace lock polls, store); one MGET and one pipelined SET per watchlist pass for
    # the embeddings; ~40 per run for progress and queues.
    calls = out["serper"] + sum(out[a] for a in c["api_calls_per_search"])
    hits = searches * (c["serper_per_search"] + sum(c["api_calls_per_search"].values())) - calls
    out["redis_commands"] = 4 * calls + max(hits, 0) + 5 * distinct_boards + watchers * (b.watches + 2 + 40) + searches * 40
    return out


_QUERIES = np.log1p(-zipf_probabilities(POOLS["query_pool"], POOLS["query_zipf"]))
_BOARDS = np.log1p(-zipf_probabilities(POOLS["board_pool"], POOLS["board_zipf"]))
_WEEKS: dict[tuple[int, str], dict[str, float]] = {}


def p95_week(users: int, b: Behaviour) -> dict[str, float]:
    """The p95 of each day's demand over RUNS simulated weeks, worked out once per scenario."""
    if (users, b.name) not in _WEEKS:
        rng = np.random.default_rng(users)
        days = [day_demand(users, b, rng, _QUERIES, _BOARDS) for _ in range(RUNS * DAYS)]
        _WEEKS[users, b.name] = {k: float(np.percentile([d[k] for d in days], 95)) for k in days[0]}
    return _WEEKS[users, b.name]


def resources() -> list[Resource]:
    cfg = wera()
    g = cfg.guard
    out: list[Resource] = []

    def api(key: str, name: str, fix: str, note: str = "") -> None:
        daily = g.daily.get(key)
        # A search stops at `stop_at` of the day; an interactive one short of the scheduled reserve too.
        limit = None if daily is None else daily * g.stop_at
        out.append(
            Resource(
                key,
                name,
                "Job APIs",
                "calls / day",
                limit,
                (f"{daily}/day in wera.yaml; searches stop at {g.stop_at:.0%}" if daily else "no cap in wera.yaml") + note,
                fix,
            )
        )

    out.append(
        Resource(
            "serper",
            "Serper (web search)",
            "Search",
            "queries / day",
            g.daily.get("serper", 250),
            f"{g.daily.get('serper', 250)}/day for the whole platform (searches 200, lookups the last 50)",
            "A paid Serper plan sized to users (≈$1 per 1,000 queries), or Brave/Tavily as a second engine; "
            "keep the 6-hour cache keyed on the query alone.",
        )
    )
    api("adzuna", "Adzuna", "Commercial licence (also needed for accounts, SRCH-32) with a per-day quota from Adzuna.")
    api("careerjet", "Careerjet", "Partner terms with registered server IPs (SRCH-32); ask for a quota.")
    api("jooble", "Jooble", "Ask Jooble for a partner quota; the 24-hour shared cache already absorbs repeats.")
    api("himalayas", "Himalayas", "Within its own 10,000/day; raise `guard.daily.himalayas` towards it.")
    api(
        "reed",
        "Reed",
        "Set a `guard.daily.reed` from Reed's terms before launch; until then nothing stops a runaway.",
        " — Reed's own limit unknown",
    )
    api("arbeitnow", "Arbeitnow", "A shared feed: the same pages for everyone, so users never move it.")
    out.append(
        Resource(
            "firecrawl",
            "Firecrawl credits",
            "Search",
            "credits / day",
            5_000 / 30,
            "5,000 a month on the plan (~167/day); 600/week per account, with no platform meter",
            "A platform-wide Firecrawl meter in the provider guard (like Serper's), a bigger plan, "
            "and a shared crawl cache keyed on the URL (500 entries today).",
        )
    )
    out.append(
        Resource(
            "greenhouse_seconds",
            "ATS boards — Greenhouse host",
            "ATS boards",
            "seconds of fetching / day",
            POOLS["morning_window_s"],
            f"1 request a second per vendor host, every board refetched after {BOARD_TTL_SECONDS // 3600} h; "
            "inside the 3-hour morning window",
            "Fetch boards ahead of the morning (a board pass, not per account), and spread hosts in parallel.",
        )
    )
    out.append(
        Resource(
            "watchlist_seconds",
            "Morning watchlist pass",
            "Scheduler",
            "seconds / morning",
            POOLS["morning_window_s"],
            "One account after another (`scheduler._run_channels`), ~240 s each; 3-hour window",
            "Filter each board's postings once for everyone and match accounts to them, and run accounts on a "
            "worker pool; the per-account filtering and collapsing is what grows.",
        )
    )
    out.append(
        Resource(
            "recheck_seconds",
            "07:20 open-job sweep",
            "Scheduler",
            "seconds / morning",
            POOLS["morning_window_s"],
            "One account after another; ~20 s each",
            "Check each posting URL once for everyone (postings are shared facts) on a worker pool.",
        )
    )
    out.append(
        Resource(
            "llm_usd",
            "Scoring spend (OpenRouter)",
            "Models",
            "USD / day",
            None,
            f"{cfg.max_scored_per_day} scores/day and ${cfg.weekly_budget_usd:g}/week per account; one key with its own credit cap",
            "Per-account caps hold; the platform needs a key per environment with a credit cap sized to "
            "users, and the M29 levers (hosts, shorter replies, rough jobs on the fast tier).",
        )
    )
    out.append(
        Resource(
            "job_rows",
            "Job rows stored",
            "Postgres",
            "new rows / day",
            None,
            "Every posting stored again per account (~4,800 rows, ~45 MB per account so far)",
            "Store a posting once and keep each account's status, score and decision beside it.",
        )
    )
    out.append(
        Resource(
            "redis_commands",
            "Upstash commands",
            "Redis",
            "commands / day",
            None,
            "Pay-as-you-go per command; the plan's own ceiling applies",
            "Batch the board pace locks and progress writes; the caches themselves save far more than they cost.",
        )
    )
    return out


def first_break(key: str, limit: float | None, b: Behaviour) -> int | None:
    if limit is None:
        return None
    for users in GRID:
        if p95_week(users, b)[key] > limit:
            return users
    return None


def run() -> dict:
    found = resources()
    table: dict[str, dict[int, dict[str, float]]] = {}
    for b in BEHAVIOURS:
        table[b.name] = {u: p95_week(u, b) for u in USERS}
    for r in found:
        for b in BEHAVIOURS:
            r.demand[b.name] = {u: round(table[b.name][u][r.key], 2) for u in USERS}
            r.breaks_at[b.name] = first_break(r.key, r.limit, b)
    storage = {
        b.name: {u: round(u * CALIBRATION["jobs_per_account"] * CALIBRATION["jobs_bytes_per_row"] / 1e9, 1) for u in USERS}
        for b in BEHAVIOURS
    }
    return {
        "generatedAt": datetime.now(UTC).isoformat(timespec="seconds"),
        "users": list(USERS),
        "behaviours": [asdict(b) for b in BEHAVIOURS],
        "calibration": CALIBRATION,
        "assumptions": {**POOLS, "accountFloor": ACCOUNT_FLOOR},
        "activity": {
            b.name: {u: {k: round(table[b.name][u][k]) for k in ("active", "searches", "watchers", "scores")} for u in USERS}
            for b in BEHAVIOURS
        },
        "storageGb": storage,
        "resources": [
            {
                **{k: v for k, v in asdict(r).items() if k not in ("demand", "breaks_at")},
                "demand": {b: {str(u): v for u, v in d.items()} for b, d in r.demand.items()},
                "utilisation": {
                    b: {str(u): (None if r.limit is None else round(v / r.limit, 3)) for u, v in d.items()}
                    for b, d in r.demand.items()
                },
                "breaksAt": r.breaks_at,
            }
            for r in found
        ],
        "codeRisks": [
            {
                "where": "services/store.py `plan_key` / the `me-<pool_key>` lead pool",
                "risk": "Redis keys without the account id: two accounts with the same pool key share one lead pool and one plan cache.",
            },
            {
                "where": "Firecrawl",
                "risk": "No platform-wide meter: 600 credits/week per account, so 10 searching accounts can empty a 5,000/month plan.",
            },
            {
                "where": "crawl_cache (500 entries)",
                "risk": "Shared but tiny: at scale it holds minutes of reads, so nearly every page is paid for again.",
            },
            {
                "where": "jobs table",
                "risk": "Every posting is a row per account: a board 40 people watch is stored 40 times, and its "
                "`lastSeen` touched 40 times every morning.",
            },
            {
                "where": "scheduler._run_channels and _recheck",
                "risk": "Accounts are run one after another; a morning pass grows linearly with users.",
            },
            {
                "where": "Adzuna / Careerjet (SRCH-32)",
                "risk": "Adzuna needs a commercial licence and Careerjet registered IPs before accounts.",
            },
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = run()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    for r in data["resources"]:
        t = r["demand"]["typical"]
        print(
            f"{r['name']:<34} {t['100']:>12,.0f} {t['1000']:>12,.0f} {t['10000']:>14,.0f}  breaks (typical): {r['breaksAt']['typical']}"
        )
    print(f"Wrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
