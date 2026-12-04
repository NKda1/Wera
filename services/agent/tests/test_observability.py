"""What a run looks like from the outside (ARCHITECTURE §7.2 #9, PRIV-03).

Telemetry is usually untested because nothing breaks when it is wrong — which is precisely how
it ends up wrong. Three things here are worth holding:

* **A model call is a span.** `instrument_fastapi` traced the request and nothing inside it, so
  a seven-minute run appeared as one flat span and the only way to ask where the time went was
  SQL against `llm_calls`. A trace that can't answer that is decoration.
* **The figures reach the span and the metrics.** Cost, tokens and latency are the numbers the
  dashboard exists for.
* **No text of any kind leaves.** PRIV-03 is the reason this file asserts on absence as hard as
  it asserts on presence: a span that carried a prompt would be a privacy failure that no test
  of behaviour would ever catch.
"""

import json

import logfire
import pytest
from logfire.testing import InMemoryMetricReader, SimpleSpanProcessor, TestExporter, get_collected_metrics

from wera_agent.schemas.llm_outputs import ProfileProposal


@pytest.fixture
def traced():
    """Capture spans and metrics for one test, then put Logfire back as it was."""
    exporter, reader = TestExporter(), InMemoryMetricReader()
    logfire.configure(
        send_to_logfire=False,
        console=False,
        inspect_arguments=False,
        additional_span_processors=[SimpleSpanProcessor(exporter)],
        metrics=logfire.MetricsOptions(additional_readers=[reader]),
    )
    yield exporter, reader
    exporter.clear()


def call_a_model(store, cv_text: str = "Jordan Ellery, backend engineer") -> None:
    """One real `structured()` call, on the demo responder (DEMO-02: no network)."""
    from wera_agent.llm.gateway import structured

    structured(store.s, "profile.generate", ProfileProposal, {"cv": cv_text}, context={"cv": store.cv()})


class TestAModelCallIsASpan:
    def test_the_task_gets_its_own_span(self, store, traced):
        exporter, _ = traced
        call_a_model(store)
        names = [s["name"] for s in exporter.exported_spans_as_dict()]
        assert "llm {task}" in names, names

    def test_the_span_names_the_task_and_tier(self, store, traced):
        exporter, _ = traced
        call_a_model(store)
        span = next(s for s in exporter.exported_spans_as_dict() if s["name"] == "llm {task}")
        assert span["attributes"]["task"] == "profile.generate"
        assert span["attributes"]["tier"] == "fast"

    def test_the_span_carries_the_figures_the_table_carries(self, store, traced):
        """Whatever is in `llm_calls` should be answerable from the trace, or the trace sends
        you back to SQL — which is the state this replaced."""
        exporter, _ = traced
        call_a_model(store)
        attrs = next(s["attributes"] for s in exporter.exported_spans_as_dict() if s["name"] == "llm {task}")
        for key in ("llm.model", "llm.ok", "llm.input_tokens", "llm.output_tokens", "llm.latency_ms", "llm.attempts"):
            assert key in attrs, f"{key} missing from {sorted(attrs)}"

    def test_a_refusal_puts_its_code_on_the_span(self, store, traced):
        """A budget refusal never reaches a model, so `_publish` never runs for it. Without the
        wrapper's own handler the span would say nothing about why the task produced nothing."""
        from wera_agent.errors import ApiError

        exporter, _ = traced
        # Spend is summed from `llm_calls`, and a fresh test database has none — so the only
        # way to be over budget here is to have no budget.
        data = store._settings()
        store._save_settings({**data, "weeklyBudgetUsd": 0})
        with pytest.raises(ApiError):
            call_a_model(store)
        attrs = next(s["attributes"] for s in exporter.exported_spans_as_dict() if s["name"] == "llm {task}")
        assert attrs["llm.code"] == "BUDGET_REACHED"


class TestTheMetrics:
    def test_cost_latency_and_tokens_are_all_published(self, store, traced):
        _, reader = traced
        call_a_model(store)
        names = {m["name"] for m in get_collected_metrics(reader)}
        assert {"wera.llm.calls", "wera.llm.cost_usd", "wera.llm.latency_ms", "wera.llm.tokens"} <= names, names

    def test_metrics_are_broken_down_by_task(self, store, traced):
        """A total with no breakdown answers "how much" and never "what for"."""
        _, reader = traced
        call_a_model(store)
        calls = next(m for m in get_collected_metrics(reader) if m["name"] == "wera.llm.calls")
        points = calls["data"]["data_points"]
        assert any(p["attributes"].get("task") == "profile.generate" for p in points), points


class TestNothingSensitiveLeaves:
    """PRIV-03: `llm_calls` holds metadata only, and so must the trace."""

    def test_no_prompt_or_reply_text_is_attached(self, store, traced):
        exporter, _ = traced
        secret = "Jordan Ellery, ada-the-unmistakable-token@example.com, +44 7700 900100"
        call_a_model(store, secret)
        dumped = json.dumps(exporter.exported_spans_as_dict())
        assert "ada-the-unmistakable-token" not in dumped
        assert "900100" not in dumped

    def test_the_span_carries_no_free_text_attributes(self, store, traced):
        """Every attribute on the span should be a number, a flag, or a closed vocabulary —
        a task name, a tier, a model id, an error code. Nothing a person typed."""
        exporter, _ = traced
        call_a_model(store)
        attrs = next(s["attributes"] for s in exporter.exported_spans_as_dict() if s["name"] == "llm {task}")
        allowed = {
            "task", "tier", "llm.model", "llm.ok", "llm.code", "llm.attempts",
            "llm.input_tokens", "llm.output_tokens", "llm.latency_ms",
        }  # fmt: skip
        extra = {k for k in attrs if not k.startswith("logfire.") and not k.startswith("code.") and k not in allowed}
        assert not extra, f"unvetted attribute(s) on the span: {extra}"


class TestTheCliConfiguresItsOwnTracing:
    def test_configure_works_without_a_fastapi_app(self):
        """`wera eval` and `wera discover` are the two commands that spend money, and both ran
        with no tracing at all because `configure` required an app to instrument."""
        from wera_agent.observability import configure

        configure()  # no app, no exception


class TestWhatACallLeavesBehind:
    """3 Dec: outbound HTTP, Postgres and Redis are traced. The URL is the one free-text
    attribute that comes with them, and three providers put a key or the person in it."""

    @pytest.mark.parametrize(
        ("url", "kept", "gone"),
        [
            # Adzuna: both credentials in the query, beside the search that makes the span useful.
            (
                "https://api.adzuna.com/v1/api/jobs/gb/search/1?app_id=AB12&app_key=CD34&what=python&where=london",
                ["api.adzuna.com/v1/api/jobs/gb/search/1", "what=python", "where=london"],
                ["AB12", "CD34"],
            ),
            # Jooble: the key is the last path segment.
            ("https://jooble.org/api/9f1e-secret-key", ["jooble.org/api/"], ["9f1e-secret-key"]),
            # Careerjet: the person's IP and browser, by its terms, on every call.
            (
                "https://search.api.careerjet.net/v4/query?user_ip=203.0.113.9&user_agent=Mozilla&keywords=nurse",
                ["keywords=nurse"],
                ["203.0.113.9", "Mozilla"],
            ),
            # Credentials in the authority, and a key-shaped value under an innocent name.
            (
                "https://user:hunter2@example.com/feed?q=sk-or-v1-abcdef123",
                ["example.com/feed"],
                ["hunter2", "sk-or-v1-abcdef123"],
            ),
        ],
    )
    def test_clean_url_keeps_the_route_and_drops_the_secrets(self, url, kept, gone):
        from wera_agent.observability import clean_url

        cleaned = clean_url(url)
        for part in kept:
            assert part in cleaned, cleaned
        for part in gone:
            assert part not in cleaned, cleaned

    def test_the_http_span_carries_the_cleaned_url(self, traced):
        """Through a real instrumented client, so a change in where OpenTelemetry keeps the URL
        (`http.url` or `url.full`) fails here rather than leaking a key."""
        import httpx

        from wera_agent.observability import _clean_url_attributes

        exporter, _ = traced
        client = httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={})))
        logfire.instrument_httpx(client, request_hook=_clean_url_attributes)
        client.get("https://api.adzuna.com/v1/api/jobs/gb/search/1?app_id=AB12&app_key=CD34&what=python")
        spans = [
            s
            for s in exporter.exported_spans_as_dict()
            if s["attributes"].get("http.method") or s["attributes"].get("http.request.method")
        ]
        assert spans, [s["name"] for s in exporter.exported_spans_as_dict()]
        dumped = json.dumps(spans)
        assert "what=python" in dumped
        assert "CD34" not in dumped and "AB12" not in dumped


class TestQuietNoise:
    def test_scheduler_info_lines_stay_out_of_logfire_but_warnings_reach_it(self):
        import logging

        from wera_agent.observability import QuietBelowWarning

        quiet = QuietBelowWarning("apscheduler", "httpx")

        def record(name: str, level: int) -> logging.LogRecord:
            return logging.LogRecord(name, level, __file__, 1, "msg", (), None)

        assert not quiet.filter(record("apscheduler.scheduler", logging.INFO))
        assert not quiet.filter(record("apscheduler.executors.default", logging.INFO))
        assert not quiet.filter(record("httpx", logging.INFO))
        assert quiet.filter(record("apscheduler.scheduler", logging.WARNING))
        assert quiet.filter(record("apschedulerish", logging.INFO))
        assert quiet.filter(record("wera_agent.api.scheduler", logging.INFO))

    @pytest.mark.parametrize(
        ("path", "suppressed"),
        [("/intake/runs/run-1", True), ("/healthz", True), ("/intake/runs/run-1/cancel", False), ("/jobs", False)],
    )
    def test_a_poll_runs_with_instrumentation_suppressed(self, path, suppressed):
        """A poll's own span is excluded; without suppression its database read would start a
        trace of its own on every poll."""
        import asyncio

        from opentelemetry.instrumentation.utils import is_instrumentation_enabled

        from wera_agent.observability import QuietPolls

        seen: list[bool] = []

        async def inner(_scope, _receive, _send):
            seen.append(is_instrumentation_enabled())

        asyncio.run(QuietPolls(inner)({"type": "http", "path": path}, None, None))
        assert seen == [not suppressed]
