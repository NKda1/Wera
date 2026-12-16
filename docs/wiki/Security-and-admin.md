# Security and admin

The front door (request limits, cross-site requests, headers, the bot check) and who may act as an admin. Built 15 Dec (M42); SPEC 3.67, requirements HOST-05, SEC-09 and SEC-10.

## Request limits

Two layers. The web app limits first, in `apps/web/proxy.ts` (`lib/server/ratelimit.ts`), with `@upstash/ratelimit` sliding windows over Upstash's REST API:

| Limit | Applies to | Key |
|---|---|---|
| 10 a minute | POST, PUT, PATCH or DELETE to `/auth/*` (sign in, create, reset, sign-in link, resend) | IP (first `X-Forwarded-For` hop) |
| 10 a minute | Starting a search or an import: `/api/intake/run`, `score-more`, `rescore`, `/api/jobs/import`, `recheck`, `previews/read`, `/api/cv/import`, `parse`, `upload` (POST) | Account |
| 120 a minute | Every `/api/*` call | Account; IP when signed out or self-hosted |

Over a limit: `429` with `{"error": {"code": "RATE_LIMITED"}}` and `Retry-After`. Redis keys are `wera:rl:{auth|start|api}:{account:<id>|ip:<ip>}:…`.

Needs `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN`. Without them nothing is limited (dev, the demo, self-hosted). A Redis that doesn't answer within a second lets the request through: failing closed would take WERA down with Redis.

The agent keeps its own limit per account, in `require_token` (`wera_agent/ratelimit.py`): `ratelimit.per_minute` (300) in `config/wera.yaml`, on `REDIS_URL`. It is defence in depth, so it is generous; it fails open without Redis, and once Redis fails it stops asking for a minute. Keys: `wera:rl:agent:{account}:{minute}`.

## Cross-site requests

A POST, PUT, PATCH or DELETE to `/api/*` or `/auth/*` must come from WERA's own pages: its `Origin` (else its `Referer`) must be `WERA_PUBLIC_URL`'s origin or the address the request came to. Otherwise `403 CROSS_SITE`. An opaque `Origin: null` is refused. A request with neither header is let through: browsers always send `Origin` on those methods, so only a non-browser client (curl, `scripts/sign-in.mjs`) omits both, and it carries no victim's cookies. GETs are never checked, so emailed links and the Supabase callbacks work.

## Headers

- `next.config.ts` `headers()`, on every path: `Strict-Transport-Security: max-age=63072000; includeSubDomains`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Content-Type-Options: nosniff`, and a Permissions-Policy that turns off the camera, microphone, location, payments, USB and topics.
- `proxy.ts`, per response: a Content-Security-Policy with a fresh nonce (`lib/securityHeaders.ts`). Scripts need the nonce (`'strict-dynamic'` lets them load what they need); Next.js adds it to its own scripts by reading the request's copy of the header, and the layout's theme script and the Turnstile loader read `x-nonce`. Inline styles are allowed, because React writes `style=` attributes into server HTML. Allowed hosts: Supabase (`NEXT_PUBLIC_SUPABASE_URL`, https and wss), Cloudflare Turnstile, PostHog EU (`eu.i.posthog.com`, `eu-assets.i.posthog.com`). `frame-ancestors 'none'`. Development adds `'unsafe-eval'` and `ws:`; an https `WERA_PUBLIC_URL` adds `upgrade-insecure-requests`.

A new third-party script or API the browser talks to has to be added to `contentSecurityPolicy`, or the browser blocks it (the console says which directive).

## Bot check (Turnstile)

Cloudflare Turnstile is on Create account and Email me a sign-in link. The widget fills a hidden `cf-turnstile-response` field; `/auth/password` (create only) and `/auth/magic` check it with Cloudflare's `siteverify` before Supabase is asked, and send the person back with `error=bot` when it fails. Password sign-in isn't checked; the 10-a-minute limit covers it.

Set up: dash.cloudflare.com → Turnstile → add a widget for the app's hostname (and `localhost` to try it locally). Put the site key in `NEXT_PUBLIC_TURNSTILE_SITE_KEY` (public; a Docker build arg, because Next.js inlines `NEXT_PUBLIC_*` at build) and the secret in `TURNSTILE_SECRET_KEY` (runtime). With either empty there is no widget and no check.

## Admins

**Who.** `users.role` is `user` or `admin` (migration 0031; `is_admin` is kept in step for older readers). Roles come from `ADMIN_EMAILS`:

- granted **and revoked** at every start (`accounts.sync_admin_roles`, from `ensure_database` and `wera prepare`) and on every request that names an email;
- only for a **confirmed** address. The web app asks Supabase (`getUser().email_confirmed_at`, cached ten minutes per account) and sends `x-wera-email-verified`; it never trusts `user_metadata.email_verified`, which a person can write. Someone who signs up with an admin's address but never confirms it is an ordinary account. `WERA_ADMIN_LOCAL_ACCOUNT` needs a confirmed address too;
- the `local` account (self-hosted, the demo) is always the admin of its install.

**Second factor.** Hosted, every admin action needs the session at `aal2`: the web app reads the Supabase token's `aal` claim and sends `x-wera-aal`, and the agent's `require_admin` (`api/admin.py`) refuses without it (`403 MFA_REQUIRED`). Settings → Two-step sign-in enrols an authenticator app (Supabase TOTP; `/api/mfa`), and confirming a code there steps the current session up. Self-hosted needs no second factor.

Supabase project setup: Authentication → Multi-Factor → TOTP **enabled** (it is by default on new projects; check it). Keep **Confirm email** on.

**What admins do.** `/jobs/clear` (GET preview and POST) and everything under `/admin/*` go through `require_admin`. The `/admin` page (hosted: a 404 unless the session is aal2 and the agent agrees the account is an admin) shows every account (role, created, last run, the week's spend and budget), the providers' breakers and meters (`wera providers status`, read-only; not shown in demo mode or without Redis) and the last 100 audit rows, and lets an admin set an account's weekly model budget (`POST /admin/accounts/{id}/budget`; hosted, `gateway.weekly_limit` caps the account at that instead of the platform's `weekly_budget_usd`).

**Plans (M47).** The accounts table has a plan column: changing it posts `POST /admin/accounts/{id}/plan` (`{"plan": "beta" | "standard" | "pro"}`, behind `require_admin`, so the role and, hosted, aal2) and saves at once. It goes through `plans.set_plan(session, account, plan, source)`, the one function that changes a plan, which Stripe's webhook will call next week with source `stripe`. An account whose weekly budget was still its old plan's moves to the new plan's; an admin's per-account budget stays and still wins over the plan's. See [Caching and limits](Caching-and-limits.md#plans-m47) for what each plan allows.

**Operations (M45).** The page also has Kill switches (`GET`/`POST /admin/kill`: `{"search": true, "providersOff": ["serper"]}`; a switch left out keeps its value), a Forecast (`GET /admin/forecast`) and the last Balances check. See [Runbooks](Runbooks.md#kill-switches). `/readyz` is unauthenticated by design and answers only true/false and ages.

**Audit.** Every admin action writes an `admin_audit` row in the same transaction: `jobs.clear` (with the counts), `role.grant` / `role.revoke` (actor `system`, `via` `start` or `sign-in`), `budget.set` (from and to), `plan.set` (from, to and source; the actor is the admin, or the source when no person acted), `kill.set` (the switches changed, the provider list, and the override before). An erased account's id is replaced with `erased` there (M43).

## The agent's bearer token

The web app proves itself to the agent with `AGENT_TOKEN`; the agent believes `x-wera-user`, `x-wera-email`, `x-wera-email-verified` and `x-wera-aal` only because the token came with them. To rotate it, see [Runbooks](Runbooks.md#rotating-the-agent-token).
