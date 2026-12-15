"""M35 (9 Dec): the provider guard's Redis commands, trimmed — Upstash bills every one.

A job API's shared answer cost six commands on a miss (the breaker's TTL, GET, SET NX, the meter's
script, the release script, SET) and two on a hit; now three and one. A waiter's look is one command,
not two. And the answer is kept in the same step that lets the lock go, so a waiter can no longer see
"no lock, no answer" in between and pay for the call too. A Redis that can't run scripts still works,
a command at a time, as before.
"""

import fakeredis
import httpx
import pytest

from wera_agent.config import BreakerConfig, GuardConfig
from wera_agent.settings import get_settings
from wera_agent.sources import feeds
from wera_agent.sources.provider_guard import Guard

CONFIG = GuardConfig(cache_minutes=180, lock_seconds=2, breaker=BreakerConfig(failures=3, window_seconds=60, open_seconds=60))
URL = "https://api.example.test/search"


class Counted(fakeredis.FakeRedis):
    """fakeredis, noting each command a client sends."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.commands: list[str] = []

    def execute_command(self, *args, **options):
        self.commands.append(str(args[0]).upper())
        return super().execute_command(*args, **options)


class NoScripts(fakeredis.FakeRedis):
    """A Redis that answers commands but can't run scripts."""

    def register_script(self, script):
        raise ConnectionError("scripts are off")


@pytest.fixture
def redis():
    return Counted(server=fakeredis.FakeServer(), decode_responses=True)


@pytest.fixture
def live(outbound, monkeypatch):
    monkeypatch.setenv("REED_API_KEY", "test")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def guard(redis, **over) -> Guard:
    return Guard(redis, "reed", config=CONFIG, sleep=over.pop("sleep", lambda _s: None), **over)


def ask(redis, q: str):
    return feeds.call(guard(redis), "reed", URL, params={"keywords": q})


class TestCommands:
    def test_a_miss_is_three_commands_and_a_hit_one(self, live, redis, respx_mock):
        respx_mock.get(URL).mock(return_value=httpx.Response(200, json={"results": []}))
        ask(redis, "warm the scripts")  # each script is loaded once per client
        redis.commands.clear()
        assert ask(redis, "Data Analyst")[1] == "fetched"
        assert redis.commands == ["EVALSHA", "EVALSHA", "EVALSHA"]  # consult, take, keep (was 6 commands)
        redis.commands.clear()
        assert ask(redis, "data  analyst")[1] == "cached"
        assert redis.commands == ["EVALSHA"]  # the breaker and the answer in one (was TTL, GET)

    def test_an_open_breaker_is_seen_in_the_same_command(self, live, redis, respx_mock):
        guard(redis).trip("HTTP 429")
        ask(redis, "warm")
        redis.commands.clear()
        value, how = ask(redis, "Data Analyst")
        assert value is None and how.startswith("breaker open") and redis.commands == ["EVALSHA"]
        assert not respx_mock.calls

    def test_a_waiter_looks_with_one_command_a_poll(self, redis):
        leader = guard(redis)
        leader.lead("k")
        polls: list[int] = []

        def tick(_seconds):
            polls.append(len(redis.commands))
            if len(polls) == 3:
                leader.remember("k", ["found"])

        waiter = guard(redis, sleep=tick)
        waiter.wait_for("warm")  # nobody holds it: one look, and it returns
        redis.commands.clear()
        assert waiter.wait_for("k") == ["found"]
        # One EVALSHA per look; the leader's SET is the only other command.
        assert redis.commands.count("EVALSHA") == 4 and redis.commands.count("EXISTS") == 0


class TestTheHandOver:
    def test_the_answer_is_kept_before_the_lock_is_let_go_in_one_step(self, redis, monkeypatch):
        g = guard(redis)
        released: list[str] = []
        monkeypatch.setattr(Guard, "release", lambda self, key, token: released.append(key))

        def fetch():
            # While it is being fetched, the lock is held and no answer is there yet.
            assert redis.exists("wera:lock:k") and not redis.exists("wera:answer:k")
            return {"jobs": [1]}

        assert g.shared("k", fetch) == ({"jobs": [1]}, "fetched")
        assert not released  # no separate release: the keep let it go
        assert not redis.exists("wera:lock:k") and g.answer("k") == {"jobs": [1]}

    def test_a_failed_fetch_lets_the_lock_go_and_keeps_nothing(self, redis):
        g = guard(redis)
        assert g.shared("k", lambda: None) == (None, "failed")
        assert not redis.exists("wera:lock:k") and not redis.exists("wera:answer:k")

    def test_a_fetch_that_raises_lets_the_lock_go(self, redis):
        def boom():
            raise RuntimeError("down")

        with pytest.raises(RuntimeError):
            guard(redis).shared("k", boom)
        assert not redis.exists("wera:lock:k")

    def test_someone_elses_lock_is_never_let_go(self, redis):
        """A caller that waited out a lock it never held keeps its answer without touching the lock."""
        redis.set("wera:lock:k", "theirs", ex=60)
        g = guard(redis, clock=iter(range(0, 1000, 5)).__next__)
        assert g.shared("k", lambda: ["mine"]) == (["mine"], "fetched")
        assert redis.get("wera:lock:k") == "theirs" and g.answer("k") == ["mine"]


class TestWithoutScripts:
    def test_the_same_answers_a_command_at_a_time(self):
        redis = NoScripts(server=fakeredis.FakeServer(), decode_responses=True)
        g = guard(redis)
        assert g.shared("k", lambda: ["a"]) == (["a"], "fetched")
        assert g.shared("k", lambda: ["b"]) == (["a"], "cached")
        # Letting a lock go is a script too (M31's atomic release), so here it expires on its own, as before.
        assert 0 < redis.ttl("wera:lock:k") <= CONFIG.lock_seconds
        g.trip("HTTP 429")
        assert g.shared("j", lambda: ["c"], breaker=True)[1].startswith("breaker open")
        holder = guard(redis)
        holder.lead("w")
        assert guard(redis, sleep=lambda _s: holder.remember("w", ["landed"])).wait_for("w") == ["landed"]
