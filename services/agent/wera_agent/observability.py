"""Logfire tracing, next to the redacting logger it reuses (ARCHITECTURE §7.2 #9, SPEC SEC-05).

Nothing is sent without a Logfire project token, so WERA runs exactly as before for anyone
who hasn't connected one. What is sent stays metadata: request spans keep the route, the
status and how many fields failed validation, and drop the payload itself, so job text, CV
content and contact details never leave this machine. Log records forwarded to Logfire pass
through the same `RedactingFilter` as the console ones.

Queries aren't traced yet: opentelemetry-instrumentation-sqlalchemy supports SQLAlchemy < 2.1.0
and this service pins 2.1.4, so its instrumentor refuses to attach.
"""

import logging
from importlib.metadata import PackageNotFoundError, version
from typing import Any

import logfire
from fastapi import FastAPI, Request

from .logging import RedactingFilter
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


def _route_only(_request: Request, attributes: dict[str, Any]) -> dict[str, Any]:
    """Keep the shape of the request, not its contents: a count replaces the failed fields."""
    kept = {k: v for k, v in attributes.items() if k not in ("values", "errors")}
    kept["error_count"] = len(attributes.get("errors") or [])
    return kept


def configure(app: FastAPI | None = None) -> None:
    """Set up tracing for this process, and instrument `app` if there is one.

    `app` is None for the CLI. It used to be required, which meant `wera eval`, `wera discover`
    and `wera serve`'s own startup produced no spans at all — the only commands that make model
    calls, and the only ones nobody could trace. A CLI run is a process like any other; the
    difference is that it has no routes to instrument, not that it has nothing to say.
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
            logging.getLogger().addHandler(handler)
    if s.logfire_enabled and app is not None:
        # The health check and a run's progress poll answer every second or two while a search
        # runs; a span tree for each was most of what the exporter thread was encoding when the
        # request loop froze (14 Nov). A run's own spans say everything a poll would.
        logfire.instrument_fastapi(app, request_attributes_mapper=_route_only, excluded_urls=POLLED_URLS)
        # Phase 4 (30 Nov): every outbound HTTP call is a span, so a slow or failing provider shows up in
        # Logfire next to the run that made it. The provider's own span (`provider {feed}`) names it.
        try:
            logfire.instrument_httpx(capture_headers=False)
        except Exception:  # noqa: BLE001 — telemetry must never stop the agent from starting
            logfire.warn("Outbound HTTP spans are off: httpx couldn't be instrumented")
