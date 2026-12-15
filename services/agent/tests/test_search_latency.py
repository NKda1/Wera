"""9 Dec: what made 10 Dec's searches take 219–333 s, put right.

- A provider that refuses WERA itself (401/403 — Careerjet's unregistered address answered 403 to
  every call of a search) is left alone for an hour, for every search, instead of asked again.
- Saved near misses are chosen from the jobs' light fields and only the chosen rows read whole:
  every hidden job in the window was read with its description, 19.8 s for ~11,000 rows.
- `keywords.extract` has a tier of its own, on a model with fast hosts.
"""

import fakeredis
import httpx
import respx

from wera_agent.clock import iso, now_ms
from wera_agent.config import BreakerConfig, GuardConfig, wera
from wera_agent.domain.filters import NEAR_MISS
from wera_agent.services import near_misses
from wera_agent.services.store import save_job
from wera_agent.sources import feeds
from wera_agent.sources.feeds import REFUSED_SECONDS
from wera_agent.sources.provider_guard import Guard

URL = "https://search.api.careerjet.net/v4/query"


class TestARefusalOpensTheBreaker:
    @respx.mock
    def test_a_403_leaves_the_provider_alone_for_an_hour(self, outbound):
        redis = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        guard = Guard(
            redis, "careerjet", config=GuardConfig(breaker=BreakerConfig(failures=3, window_seconds=60, open_seconds=60))
        )
        route = respx.get(URL).mock(return_value=httpx.Response(403, text="IP not registered"))
        assert feeds.call(guard, "careerjet", URL, params={"keywords": "Software Engineer"})[0] is None
        assert 60 < guard.open_for() <= REFUSED_SECONDS
        # The next search doesn't ask at all.
        assert feeds.call(guard, "careerjet", URL, params={"keywords": "Data Engineer"})[1].startswith("breaker open")
        assert route.call_count == 1


def a_hidden_job(store, job_id: str, reason: str, *, days_ago: int = 1):
    job = store._job(store._job_row("job-fernhill-mle"))
    job = job.model_copy(
        update={
            "id": job_id,
            "dedupe_key": f"near:{job_id}",
            "apply_url": f"https://boards.greenhouse.io/acme/jobs/{abs(hash(job_id)) % 10**8}",
            "status": "hidden",
            "hidden_reason": reason,
            "first_seen": iso(now_ms() - days_ago * 24 * 3600 * 1000),
            "description_md": "We build data pipelines and evaluation tooling for large models. " * 8,
        }
    )
    save_job(store.s, job)
    return job


class TestSavedNearMisses:
    def test_only_jobs_hidden_for_their_title_are_candidates(self, store):
        a_hidden_job(store, "near-1", "Not one of your target titles: Data Analyst")
        a_hidden_job(store, "near-2", f"{NEAR_MISS}: Machine Learning Researcher")
        a_hidden_job(store, "elsewhere", "Location isn't in your search: Zürich")
        store.s.flush()
        ids = {c.job_id for c in near_misses.from_saved(store.s, now_ms())}
        assert {"near-1", "near-2"} <= ids and "elsewhere" not in ids

    def test_one_already_read_is_not_read_again(self, store):
        read = a_hidden_job(store, "near-read", "Not one of your target titles: Data Analyst")
        a_hidden_job(store, "near-new", "Not one of your target titles: Data Analyst")
        store.s.flush()
        skip = {near_misses.key_for(read.apply_url, read.dedupe_key)}
        ids = {c.job_id for c in near_misses.from_saved(store.s, now_ms(), skip=skip)}
        assert "near-new" in ids and "near-read" not in ids

    def test_the_newest_are_taken_first_up_to_the_limit(self, store):
        for i in range(5):
            a_hidden_job(store, f"near-{i}", "Not one of your target titles: Data Analyst", days_ago=i + 1)
        store.s.flush()
        ids = {c.job_id for c in near_misses.from_saved(store.s, now_ms(), limit=2)}
        assert ids == {"near-0", "near-1"}


def test_keywords_have_a_tier_of_their_own():
    assert wera().task("keywords.extract").tier == "extract"
    assert wera().models.extract != wera().models.fast
    assert wera().models.extract in wera().prices
