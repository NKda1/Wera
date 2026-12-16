# syntax=docker/dockerfile:1.7
#
# WERA as one image: the Next.js web app (public, :3000) and the Python agent (loopback, :8787),
# started together by scripts/container-start.sh, as `pnpm dev` does on a laptop.
# 4 Dec (M5): the agent is several processes in this one container — `wera prepare` once, then the
# schedule (`wera scheduler`) and AGENT_WORKERS API workers (default 2) — before the web app.
#
#   docker build \
#     --build-arg NEXT_PUBLIC_SUPABASE_URL=https://<project>.supabase.co \
#     --build-arg NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<publishable key> \
#     --build-arg NEXT_PUBLIC_TURNSTILE_SITE_KEY=<Turnstile site key, optional> \
#     --build-arg NEXT_PUBLIC_POSTHOG_KEY=<PostHog project key, optional> \
#     -t wera .
#
# The two build args are inlined into the web bundle by `next build`. Both are public by design (the
# browser needs them); nothing secret is ever a build arg. Every secret is a runtime env var: see the
# "Container (AWS + ngrok)" section of .env.example.

ARG NODE_VERSION=22.23
ARG PYTHON_VERSION=3.12.16
ARG UV_VERSION=0.13.6

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

# --- Web: pnpm install + next build (standalone output) ---------------------------------------------
FROM node:${NODE_VERSION}-bookworm-slim AS web-build
ARG NEXT_PUBLIC_SUPABASE_URL
ARG NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY
# 15 Dec (M42): Cloudflare Turnstile's site key (public); optional, no bot check without it.
ARG NEXT_PUBLIC_TURNSTILE_SITE_KEY
# 15 Dec (M46): PostHog's project key (public: it can only send events) and host; optional, no PostHog without.
ARG NEXT_PUBLIC_POSTHOG_KEY
ARG NEXT_PUBLIC_POSTHOG_HOST
ENV NEXT_TELEMETRY_DISABLED=1 \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH
WORKDIR /repo
# pnpm at the exact version in package.json's `packageManager`.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/package.json
RUN corepack enable pnpm && pnpm --version
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store \
    pnpm config set store-dir /pnpm/store && pnpm install --frozen-lockfile
COPY apps/web apps/web
RUN if [ -z "${NEXT_PUBLIC_SUPABASE_URL}" ] || [ -z "${NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY}" ]; then \
      echo "warning: NEXT_PUBLIC_SUPABASE_URL / NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY not set; hosted sign-in will not work" >&2; \
    fi \
 && mkdir -p apps/web/public \
 && pnpm -C apps/web build

# --- Agent: the uv-managed virtualenv, plus the downloads a first real run would otherwise make -----
FROM python:${PYTHON_VERSION}-slim-bookworm AS agent-build
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/services/agent/.venv \
    XDG_CACHE_HOME=/app/.cache \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed
WORKDIR /app/services/agent
COPY services/agent/pyproject.toml services/agent/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY services/agent/ ./
# Editable install of wera-agent itself: the code stays at /app/services/agent, where
# wera_agent/paths.py expects the repo root (config/, fixtures/) three levels up.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev
# Warm the caches so the first CV render and the first real search don't stall on a download:
#  - RenderCV's Typst template imports @preview/fontawesome, which Typst fetches into
#    $XDG_CACHE_HOME/typst on first compile (RenderCV ships its own fonts and its own Typst package).
#  - The prefilter's embedding model (fastembed, BAAI/bge-small-en-v1.5).
# Both are fetched again at run time if this fails, so a flaky network only warns.
ARG PREFETCH=true
RUN if [ "$PREFETCH" = "true" ]; then \
      mkdir -p /tmp/typst-warm && cd /tmp/typst-warm \
      && printf '#import "@preview/fontawesome:0.6.0": fa-icon\nWERA\n' > warm.typ \
      && (/app/services/agent/.venv/bin/python -c "import typst; typst.compile('warm.typ', format='pdf')" \
          || echo "warning: Typst package prefetch failed; it will download on first render" >&2) \
      && (/app/services/agent/.venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='BAAI/bge-small-en-v1.5')" \
          || echo "warning: embedding model prefetch failed; it will download on first real search" >&2) \
      && rm -rf /tmp/typst-warm; \
    fi \
 && mkdir -p /app/.cache

# --- Runtime: Python 3.12 + Node 22 + ngrok, non-root ------------------------------------------------
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

# No system fonts: RenderCV renders through the `typst` wheel with the fonts bundled in
# `rendercv-fonts`, and the web app's PDF/DOCX exports embed their own Source Sans 3.
# No Chromium: Playwright is only the optional `browser` extra (sources/browser.py), which isn't
# installed; that rung reports "couldn't render" and the ladder moves on.
# libstdc++6 for the node binary, libgomp1 for onnxruntime (fastembed), ngrok from its apt repo.
# 15 Dec (M48): pg_dump/pg_restore for the nightly backup and `wera backup restore`, from the PostgreSQL
# apt repo at the server's major version (a pg_dump older than the server refuses to dump it; Supabase
# projects are 17). Bookworm's own client is 15.
ARG PG_CLIENT_MAJOR=17
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl libstdc++6 libgomp1 \
 && curl -fsSL https://ngrok-agent.s3.amazonaws.com/ngrok.asc -o /etc/apt/trusted.gpg.d/ngrok.asc \
 && echo "deb https://ngrok-agent.s3.amazonaws.com bookworm main" > /etc/apt/sources.list.d/ngrok.list \
 && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /etc/apt/trusted.gpg.d/pgdg.asc \
 && echo "deb https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends ngrok "postgresql-client-${PG_CLIENT_MAJOR}" \
 && rm -rf /var/lib/apt/lists/*

COPY --from=web-build /usr/local/bin/node /usr/local/bin/node

RUN groupadd --system --gid 10001 wera \
 && useradd --system --uid 10001 --gid wera --create-home --home-dir /home/wera --shell /usr/sbin/nologin wera

ENV WERA_ROOT=/app \
    NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    XDG_CACHE_HOME=/app/.cache \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    HOME=/home/wera \
    AGENT_WORKERS=2 \
    PATH=/app/services/agent/.venv/bin:$PATH

WORKDIR /app

# Agent: venv + code (root-owned, read-only to the app user).
COPY --from=agent-build /app/services/agent /app/services/agent
# Repo-level files the agent reads: config (it rewrites sites.yaml / companies.yaml on review, so
# the app user owns it), demo fixtures, JSON schemas, the Supabase schema.
COPY --chown=wera:wera config/ /app/config/
COPY fixtures/ /app/fixtures/
COPY packages/schemas/json/ /app/packages/schemas/json/
COPY supabase/ /app/supabase/

# Web: Next's standalone server (server.js lands at apps/web/ because tracing starts at the repo root).
COPY --from=web-build /repo/apps/web/.next/standalone/node_modules /app/node_modules
COPY --from=web-build /repo/apps/web/.next/standalone/apps/web /app/apps/web
COPY --from=web-build /repo/apps/web/.next/static /app/apps/web/.next/static
COPY --from=web-build /repo/apps/web/public /app/apps/web/public

# Caches warmed at build time (Typst package, embedding model), writable for anything fetched later.
COPY --from=agent-build --chown=wera:wera /app/.cache /app/.cache

COPY scripts/container-start.sh /app/scripts/container-start.sh
RUN chmod 0755 /app/scripts/container-start.sh \
 && mkdir -p /app/data /app/.logfire \
 && chown wera:wera /app/data /app/.logfire

USER wera
EXPOSE 3000

# The web app answers once the agent is up (the entrypoint starts it only after /healthz).
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD curl -fsS -o /dev/null http://127.0.0.1:3000/login || exit 1

ENTRYPOINT ["/app/scripts/container-start.sh"]
