"""Logfire tracing, next to the redacting logger it reuses (ARCHITECTURE §7.2 #9, SPEC SEC-05).

Nothing is sent without a Logfire project token, so WERA runs exactly as before for anyone
who hasn't connected one. What is sent stays metadata: request spans keep the route, the
status and how many fields failed validation, and drop the payload itself, so job text, CV
content and contact details never leave this machine. Log records forwarded to Logfire pass
through the same `RedactingFilter` as the console ones.

3 Dec: what a run calls is traced too, not only the run.

* **HTTP** (`instrument_httpx`) — every provider, ATS feed and OpenRouter call (the openai
  client is httpx underneath). No headers, no bodies; the URL is kept but passed through
  `clean_url`, because Adzuna and The Muse put their keys in the query string, Jooble puts its
  key in the path and Careerjet sends the person's IP. Firecrawl's SDK uses `requests`, which
  isn't instrumented: its calls show as the `provider …` span around them and nothing below.
* **Database** (`instrument_psycopg`) — one span per statement, with the statement text and
  never its bound parameters (`capture_parameters=False`): those are CV text, job text and
  contact details. psycopg rather than SQLAlchemy because opentelemetry-instrumentation-
  sqlalchemy supports SQLAlchemy < 2.1.0 and this service pins 2.1.4, so that instrumentor
  refuses to attach; every Postgres connection — the engine's (`postgresql+psycopg`) and the
  LangGraph checkpointer's — is a psycopg 3 connection, so wrapping `psycopg.connect` sees
  them all. SQLite (tests, self-hosted defaults) is untraced.
* **Redis** (`instrument_redis`) — the command name only; the instrumentation writes
  `GET ?`, and `capture_statement=False` keeps the keys and values out.

A run-progress poll is excluded from the request spans, and anything it does underneath is
suppressed with it: without that, each poll's database read would arrive as a root span of its
own, every second or two, which is exactly the noise the exclusion was for.
"""

import logging
import re
from collections.abc import Awaitable, Callable, MutableMapping
from importlib.metadata import PackageNotFoundError, version
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import logfire
from fastapi import FastAPI, Request

from .logging import RedactingFilter, redact
from .paths import ROOT
from .settings import get_settings

SERVICE_NAME = "wera-agent"

_configured = False


def _service_version() -> str | None:
    try:
        return version("wera-agent")
    except PackageNotFoundError:
        return None


POLLED_URLS = r"/healthz$,/intake/runs/[^/?]+$"
_POLLED = re.compile("|".join(POLLED_URLS.split(",")))


def _route_only(_request: Request, attributes: dict[str, Any]) -> dict[str, Any]:
    """Keep the shape of the request, not its contents: a count replaces the failed fields."""
    kept = {k: v for k, v in attributes.items() if k not in ("values", "errors")}
    kept["error_count"] = len(attributes.get("errors") or [])
    return kept


# A query parameter whose name says it carries a credential or the person: Adzuna's app_id and
# app_key, The Muse's api_key, Careerjet's user_ip and user_agent, any token or signature. Whole
# words, not substrings: `keywords` is the search, not a key.
_SECRET_PARAM = re.compile(
    r"(?i)^(?:[\w-]*[_-])?(?:key|apikey|token|secret|sig|signature|passw(?:or)?d|auth\w*|id|ip|agent|email)$"
    r"|(?:api|app|access|client|private|secret)_?(?:key|id|secret|token)"
)


def clean_url(url: str) -> str:
    """The URL an outbound span may carry: host, path and the harmless parameters (`what`,
    `where`, `page`) kept so a slow call can be told apart from the next; credentials in the
    authority, secret-named parameters and keys in the path (Jooble's) masked.

    The query is rebuilt parameter by parameter rather than handed to `redact` whole: its
    `name=value` rule runs to the next space, so `app_key=…&what=python` lost everything after
    the key — safe, but it left nothing to tell one search from another.
    """
    try:
        parts = urlsplit(url)
        query = [
            (k, "[redacted]" if _SECRET_PARAM.search(k) else redact(v)) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        ]
        base = redact(urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2], query="", fragment="")))
    except ValueError:
        return redact(url)
    return f"{base}?{urlencode(query, safe='[]')}" if query else base


def _clean_url_attributes(span: Any, request: Any) -> None:
    """httpx request hook: replace the URL OpenTelemetry recorded with `clean_url`'s. Its own
    `redact_url` masks only user:password and four AWS/Google signature parameters."""
    url = clean_url(str(request.url))
    attributes = getattr(span, "attributes", None) or {}
    for key in ("http.url", "url.full"):
        if key in attributes:
            span.set_attribute(key, url)


class QuietBelowWarning(logging.Filter):
    """Drop a chatty library's INFO lines on the way to Logfire, and keep its warnings.

    APScheduler logs every add, run and success at INFO ("Adding job tentatively -- it will be
    properly scheduled when the scheduler starts", "Job … executed successfully"), and through the
    root logger's Logfire handler each became a root span of its own (3 Dec). httpx's (and httpx2's, 4 Dec) "HTTP
    Request: GET …" line goes the same way now that each request is a span of its own. On the
    handler, not `setLevel` on the logger, so the console still shows them at INFO as before.
    """

    def __init__(self, *names: str) -> None:
        super().__init__()
        self.names = names

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        return not any(record.name == n or record.name.startswith(f"{n}.") for n in self.names)


Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


class QuietPolls:
    """ASGI middleware: a polled request runs with instrumentation suppressed.

    `excluded_urls` only stops the request's own span. Its database read, under nothing, would
    start a trace of its own — one per poll, every second or two while a search runs. A poll that
    fails still prints to the console, and the run it polls carries its own spans.
    """

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _POLLED.search(scope.get("path", "")):
            with logfire.suppress_instrumentation():
                await self.app(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def _instrument_clients() -> None:
    """HTTP, Postgres and Redis spans for this process (see the module docstring). Each is tried
    on its own and warns once: telemetry must never stop the agent from starting, and one
    missing instrumentor is no reason to lose the other two."""
    # Phase 4 (30 Nov): every outbound HTTP call is a span, so a slow or failing provider shows up in
    # Logfire next to the run that made it. The provider's own span (`provider {feed}`) names it.
    # 3 Dec: it never was — `logfire[httpx]` wasn't installed, so this raised and warned every start.
    try:
        logfire.instrument_httpx(
            capture_headers=False, request_hook=_clean_url_attributes, async_request_hook=_clean_url_attributes
        )
    except Exception as exc:  # noqa: BLE001
        logfire.warn("Outbound HTTP spans are off: httpx couldn't be instrumented ({error})", error=repr(exc))
    try:
        logfire.instrument_psycopg("psycopg", capture_parameters=False)
    except Exception as exc:  # noqa: BLE001
        logfire.warn("Database spans are off: psycopg couldn't be instrumented ({error})", error=repr(exc))
    try:
        logfire.instrument_redis(capture_statement=False)
    except Exception as exc:  # noqa: BLE001
        logfire.warn("Redis spans are off: redis couldn't be instrumented ({error})", error=repr(exc))


def configure(app: FastAPI | None = None) -> None:
    """Set up tracing for this process, and instrument `app` if there is one.

    `app` is None for the CLI. It used to be required, which meant `wera eval`, `wera discover`
    and `wera serve`'s own startup produced no spans at all — the only commands that make model
    calls, and the only ones nobody could trace. A CLI run is a process like any other; the
    difference is that it has no routes to instrument, not that it has nothing to say. The same
    goes for its HTTP and database calls (3 Dec), which are instrumented with or without an app.
    """
    global _configured
    s = get_settings()
    if not _configured:
        logfire.configure(
            service_name=SERVICE_NAME,
            service_version=_service_version(),
            # Demo data and real data are worth keeping apart; this is the same split as `wera reset`.
            # A live eval is its own: real models, a throwaway database.
            environment=s.environment,
            send_to_logfire="if-token-present" if s.logfire_enabled else False,
            data_dir=ROOT / ".logfire",
            # Warnings and errors print to the terminal; spans and info lines don't, so `pnpm dev`
            # stays readable. Without this a drafting failure was visible only in Logfire, which
            # is no help to someone running WERA with no token.
            console=logfire.ConsoleOptions(min_log_level="warn", span_style="simple"),
            # Every message here uses `{placeholders}` with keyword arguments, never an f-string,
            # so there is nothing for Logfire to recover by inspecting the call site — and the
            # inspection itself failed on calls inside the gateway's retry loop, printing
            # "Failed to introspect calling code" beside every warning that mattered.
            inspect_arguments=False,
            # The only caller sending trace context is our own web app, so join its traces rather
            # than warn "Found propagated trace context" on every request (~30 an hour, 1 Dec).
            distributed_tracing=True,
        )
        _configured = True
        if s.logfire_enabled:
            handler = logfire.LogfireLoggingHandler()
            handler.addFilter(RedactingFilter())
            handler.addFilter(QuietBelowWarning("apscheduler", "httpx", "httpx2"))
            logging.getLogger().addHandler(handler)
            _instrument_clients()
    if s.logfire_enabled and app is not None:
        # The health check and a run's progress poll answer every second or two while a search
        # runs; a span tree for each was most of what the exporter thread was encoding when the
        # request loop froze (14 Nov). A run's own spans say everything a poll would.
        logfire.instrument_fastapi(app, request_attributes_mapper=_route_only, excluded_urls=POLLED_URLS)
        app.add_middleware(QuietPolls)
