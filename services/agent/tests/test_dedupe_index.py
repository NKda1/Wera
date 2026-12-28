"""20 Dec (Phase 2, Task 4): `NearIndex` finds a near duplicate without the pairwise rescans.

`dedupe.collapse` compared each job with its whole employer+city bucket, recomputing keys and titles per
pair: O(b²), 8–18 s of a merge. The index computes each job's keys once and asks rapidfuzz for the
titles above the cutoff in one call. It must give exactly the old answers.
"""

import random
import time

from wera_agent.clock import iso
from wera_agent.domain import dedupe
from wera_agent.domain.dedupe import employer_key, is_near_duplicate, key_for, merge_sources
from wera_agent.schemas.jobs import Job, JobSource, Location

DAY = 86_400_000
NOW = 1_797_700_000_000


def make(i: int, title: str, company: str, city: str, days_ago: int, url: str | None = None) -> Job:
    return Job.model_validate(
        {
            "id": f"job-{i}",
            "dedupe_key": "",
            "title": title,
            "company": company,
            "location": Location(city=city, country="UK", raw=f"{city}, UK"),
            "remote": "hybrid",
            "description_md": "",
            "description_status": "full",
            "apply_url": url,
            "sources": [JobSource(channel="board_search", detail=f"site-{i % 3}", seen_at=iso(NOW))],
            "language": "en",
            "first_seen": iso(NOW - days_ago * DAY),
            "last_seen": iso(NOW),
            "status": "new",
        }
    )


def old_collapse(jobs: list[Job]) -> list[Job]:
    """Today's `collapse`, kept here as the reference the index must agree with."""
    out: list[Job] = []
    by_key: dict[str, Job] = {}
    buckets: dict[tuple[str, str], list[Job]] = {}
    for job in jobs:
        key = key_for(job)
        if key in by_key:
            merge_sources(by_key[key], job)
            continue
        bucket = buckets.setdefault((employer_key(job.company, job.title), (job.location.city or "").lower()), [])
        near = next((k for k in bucket if is_near_duplicate(k, job)), None)
        if near is not None:
            merge_sources(near, job)
            continue
        by_key[key] = job
        job.dedupe_key = key
        out.append(job)
        bucket.append(job)
    return out


TITLES = [
    "Graduate Data Analyst", "Data Analyst, Graduate", "Graduate Data Analyst (London)", "Junior Data Analyst",
    "Software Engineer", "Software Engineer II", "Graduate Software Engineer", "Investment Banking Analyst, M&A",
    "Investment Banking Analyst, M&A - Citi", "Junior FP&A Analyst", "FP&A Analyst, Junior", "Management Accountant",
]  # fmt: skip
COMPANIES = ["Citi", "eFinancialCareers", "Monzo", "Fernhill AI", "Reed"]
CITIES = ["London", "Leeds", "Manchester"]


def batch(seed: int) -> list[Job]:
    rnd = random.Random(seed)
    return [
        make(
            i,
            rnd.choice(TITLES),
            rnd.choice(COMPANIES),
            rnd.choice(CITIES),
            rnd.randint(0, 45),
            rnd.choice([None, f"https://x.test/{rnd.randint(0, 30)}"]),
        )
        for i in range(rnd.randint(20, 120))
    ]


def shape(jobs: list[Job]) -> list[tuple[str, str, list[str]]]:
    return [(j.id, j.dedupe_key, sorted(s.detail or "" for s in j.sources)) for j in jobs]


def test_collapse_matches_the_old_pairwise_collapse():
    for seed in range(20):
        assert shape(dedupe.collapse(batch(seed))) == shape(old_collapse(batch(seed))), seed


def test_the_index_finds_what_the_old_scan_found():
    index = dedupe.NearIndex()
    first = make(1, "Graduate Data Analyst", "Monzo", "London", 0)
    index.add(first)
    assert index.find(make(2, "Data Analyst, Graduate", "Monzo", "London", 3)) is first
    assert index.find(make(3, "Graduate Data Analyst", "Monzo", "Leeds", 0)) is None  # another city
    assert index.find(make(4, "Graduate Data Analyst", "Monzo", "London", 40)) is None  # outside the window


def _spread(n: int, employers: int) -> list[Job]:
    rnd = random.Random(7)
    words = ["analyst", "engineer", "graduate", "junior", "data", "finance", "risk", "ops", "platform", "client"]
    return [
        make(i, " ".join(rnd.sample(words, 4)) + f" {i}", f"Employer {i % employers}", "London", rnd.randint(0, 60))
        for i in range(n)
    ]


def test_collapse_of_5000_jobs_across_50_employers_takes_under_2s():
    # Measured 20 Dec: the pairwise scan took 4.0 s here, the index 0.8 s.
    started = time.perf_counter()
    dedupe.collapse(_spread(5000, 50))
    assert time.perf_counter() - started < 2.0


def test_even_5000_jobs_from_one_employer_and_city_stay_under_12s():
    # The worst case: one bucket. The pairwise scan took 25.6 s; the index 7.4 s, the title comparisons
    # themselves (rapidfuzz, in C), which pruning could only cut by changing which jobs merge.
    started = time.perf_counter()
    dedupe.collapse(_spread(5000, 1))
    assert time.perf_counter() - started < 12.0


# ---- Task 5: copies across sites (`Store._copy_of`) and a pass's saved jobs (`intake._Pass`) ----


def old_copy_candidates(job_title: str, company: str, saved: list[tuple[str, str]]) -> list[str]:
    """Today's title test in `Store._copy_of`, kept as the reference: the saved ids whose bare title is
    within `COPY_TITLE` of the new job's, in index order."""
    bare = dedupe.bare_title(company, job_title)
    return [job_id for job_id, title in saved if dedupe.title_similarity_sorted(title, bare) >= dedupe.COPY_TITLE]


def test_copy_candidates_are_the_same_as_before():
    for seed in range(20):
        rnd = random.Random(seed)
        saved = [(f"s{i}", dedupe.bare_title("Citi", rnd.choice(TITLES))) for i in range(rnd.randint(5, 80))]
        index = [(job_id, dedupe.normalise_title(title)) for job_id, title in saved]
        for title in TITLES:
            want = old_copy_candidates(title, "Citi", saved)
            got = [
                index[at][0]
                for at in dedupe.copy_candidates(dedupe.normalise_title(dedupe.bare_title("Citi", title)), [t for _, t in index])
            ]
            assert got == want, (seed, title)


def test_a_sighting_saved_in_round_one_merges_with_its_copy_in_round_three():
    from wera_agent.graphs.intake import _Pass

    run = _Pass()
    first = make(1, "Graduate Data Analyst", "Monzo", "London", 0)
    run.remember([first])
    run.remember([make(2, "Software Engineer", "Monzo", "London", 0)])  # round two: something else
    (again,) = run.same_as_saved([make(3, "Data Analyst, Graduate", "Monzo", "London", 2)])
    assert again.id == "job-1"
    (other,) = run.same_as_saved([make(4, "Graduate Data Analyst", "Monzo", "Leeds", 0)])
    assert other.id == "job-4"
