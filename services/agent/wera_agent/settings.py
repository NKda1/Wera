"""Environment settings. The ONLY module that reads secrets on the Python side (SPEC SEC-04).

Secrets are SecretStr, so they never print, log or serialise by accident. Callers ask for
status (set / missing) through `secret_status()`, never for values, except the provider
clients that need a key to make a call.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from .paths import AGENT_DIR, ROOT

SecretStatus = Literal["set", "missing", "invalid"]


class Settings(BaseSettings):
    # One .env.local at the repo root holds the keys for both processes, and the last file wins,
    # so the root file is authoritative. Every path here is gitignored (`.env` and `.env.*`
    # match at any depth) and gitleaks blocks a key in a commit either way (SEC-01).
    model_config = SettingsConfigDict(
        env_file=(AGENT_DIR / ".env", AGENT_DIR / ".env.local", ROOT / ".env", ROOT / ".env.local"),
        extra="ignore",
    )

    wera_demo_mode: bool = True
    # 21 Dec: `WERA_MATCHER=1` when this deployment runs `wera worker` (the container does, scripts/
    # container-start.sh). Only then does the scheduler queue a corpus account's morning watchlist pass
    # for it; without a worker (`pnpm dev`) the scheduler runs the pass itself, from the corpus.
    wera_matcher: bool = False
    # Phase 3: a hosted WERA serves signed-in accounts, so every request must name one (`x-wera-user`,
    # set by the web app after it checks the sign-in). Self-hosted, an unnamed request is the local account.
    wera_hosted: bool = False
    # Hosted: the emails that are admins (clear jobs). Comma-separated. The first sign-in with one of them
    # claims the account as admin; an email can be verified by the sign-in provider, so this is the claim.
    admin_emails: str = ""
    # Self-hosted data under a hosted sign-in (1 Dec): an admin's sign-in opens the `local` account, where
    # an install's data already is. Off by default: on Supabase the admin's data belongs to their own id.
    wera_admin_local_account: bool = False
    # What kind of run this process is, when demo/real isn't the whole answer: `wera eval` sets
    # "eval". A live eval is demo mode off, so it reported itself as "real" — in Logfire and in
    # what WERA tells OpenRouter — though its calls land in a scratch database that is wiped.
    wera_run_label: str | None = None
    database_url: str | None = None
    # The Logfire archive and its status command (services/telemetry_archive.py). Separate so that
    # telemetry never lands in the app's database; unset, it follows DATABASE_URL.
    telemetry_database_url: str | None = None
    # Demo mode's own database. Separate so that a DATABASE_URL in .env.local — which points at
    # the real data — can never be what a demo writes its sample jobs into.
    demo_database_url: str | None = None
    # Postgres connections per process (1 Dec). Supabase's pooler caps clients per project, and the
    # agent, the checkpointer and a CLI command each hold their own pool.
    # 21 Dec (page speed): a page's 8 calls share kept connections; an overflow connection is opened and
    # thrown away again (240–390 ms to the pooler). The session pooler takes 15 clients in all: this 7 + 2,
    # the scheduler 2 + 1 and the crawler 1 + 1 (`cli.small_pool`), and one left for a pack draft's
    # checkpointer. A second API worker (`AGENT_WORKERS`) needs the transaction pooler.
    db_pool_size: int = 7
    db_max_overflow: int = 2
    # Seconds a request waits for a free connection before it fails. Background processes wait longer
    # (`cli.small_pool`): their threads outnumber their connections, and waiting beats failing.
    db_pool_timeout: float = 30
    # 21 Dec: the database is reached through a transaction pooler, which supports no prepared statements.
    # Unset: worked out from the port (Supabase's transaction pooler is 6543; `db.session.psycopg_connect_args`).
    db_transaction_pooler: bool | None = None
    # A kept connection idle this long is pinged before use; one in use isn't (`db.session.ping_if_idle`).
    db_idle_ping_s: float = 30
    data_dir: Path = ROOT / "data"

    # Tracing. Off in effect without a Logfire project token; see wera_agent/observability.py.
    logfire_enabled: bool = True
    # OBS-01: a project *read* token, for copying Logfire's records into `telemetry.records`
    # (services/telemetry_archive.py). The write token in .logfire/ can't read.
    logfire_read_token: SecretStr | None = None

    # Service-to-service auth between the web app and this service (loopback only).
    agent_token: SecretStr | None = None
    agent_host: str = "127.0.0.1"
    agent_port: int = 8787
    # 4 Dec (M5): API worker processes for `wera serve` (AGENT_WORKERS), so a page load doesn't queue
    # behind a running search. 1 in dev; the container defaults to 2. Ignored with `--reload`.
    agent_workers: int = 1
    # 4 Dec (M5): set by `pnpm dev` and the container once `wera prepare` has migrated the database and
    # settled orphaned runs, so the API workers skip both. Unset, `wera serve` does them itself.
    wera_prepared: bool = False
    # 4 Dec (M5): "external" when `wera scheduler` runs the schedule in its own process. The API
    # workers then start no scheduler and leave Settings changes to its once-a-minute reconcile.
    wera_scheduler: str = ""

    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: SecretStr | None = None
    # Optional OpenAI-compatible endpoint to call instead of the provider directly, so a PII
    # gateway can sit in front of it without any node changing (see wera_agent/pii.py).
    llm_proxy_url: str | None = None
    firecrawl_api_key: SecretStr | None = None
    # SRCH-20's discovery: serper.dev, which answers Google searches over an API. Google's own
    # robots.txt disallows `/search` for every agent, so this is the way to ask Google that
    # doesn't mean fetching a page that says no.
    serper_api_key: SecretStr | None = None
    # SRCH-31/32: the job APIs (`sources/feeds`). Each is skipped, and says so, while its key is unset.
    # Reed: the key is the Basic-auth username. USAJOBS: its key, and the email it was registered
    # with, which USAJOBS requires as the User-Agent. Adzuna: an app id and key. Careerjet: the key,
    # which only works from the IP addresses registered on the publisher account.
    reed_api_key: SecretStr | None = None
    usajobs_api_key: SecretStr | None = None
    usajobs_email: str | None = None
    adzuna_app_id: str | None = None
    adzuna_app_key: SecretStr | None = None
    careerjet_api_key: SecretStr | None = None
    # SRCH-35: ReliefWeb's approved `appname`, requested from apidoc.reliefweb.int. Not a secret
    # (it travels in every URL), but nothing is asked without one: ReliefWeb refuses it with a 403.
    reliefweb_appname: str | None = None
    # SRCH-31 (22 Nov): Himalayas' remote jobs, a `Bearer` key from himalayas.app/api. Sent from
    # this server only, as its terms require; never to the browser.
    himalayas_api_key: SecretStr | None = None
    # SRCH-32 (22 Nov): Jooble's key, which goes in the request's path (`/api/<key>`).
    jooble_api_key: SecretStr | None = None
    # Careerjet also wants a Referer: the site its searches are made from. WERA's own web app here;
    # the public address once hosted ("Undeclared referrer" without one, 13 Nov).
    careerjet_referer: str = "http://localhost:3000"
    # Where discovered postings wait for the Harvester (`sources.targets`). Loopback by default;
    # nothing in it outlives a week.
    redis_url: str = "redis://127.0.0.1:6379/0"
    alerts_imap_host: str | None = None
    alerts_imap_user: str | None = None
    alerts_imap_app_password: SecretStr | None = None
    alerts_folder: str = "WERA-alerts"
    # 4 Dec (M16): email through Resend (`services/email.py`). Both unset, nothing is sent and the
    # digest says so in the log. `EMAIL_FROM` is the sender on the verified mail subdomain, e.g.
    # `WERA <jobs@mail.example.com>`.
    resend_api_key: SecretStr | None = None
    email_from: str | None = None
    # 5 Dec: signs the digest's "turn these emails off" link (`email/links.py`). Unset, the key is
    # derived from `RESEND_API_KEY`; not from `AGENT_TOKEN`, which `pnpm dev` makes anew each start.
    email_link_secret: SecretStr | None = None
    # 4 Dec (M16): the web app's public address, for the links in an email (the same `WERA_PUBLIC_URL`
    # the web app reads for its sign-in links).
    wera_public_url: str = "http://localhost:3000"
    # 15 Dec (M46): the beta's funnel events, sent server-side to PostHog's capture API
    # (`analytics_events.py`). The project key is PostHog's public project API key (the same one the
    # web app has as NEXT_PUBLIC_POSTHOG_KEY); unset, nothing is sent. The EU host, so events stay in the EU.
    posthog_project_key: SecretStr | None = None
    posthog_host: str = "https://eu.i.posthog.com"
    # 15 Dec (M48): the nightly dump's copy off the host (`db.backup.upload`), at
    # s3://<bucket>/<prefix>/YYYY-MM-DD.dump. Unset, the dump stays on the host and the upload is recorded
    # as skipped. Credentials are boto3's own chain (AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY, or the EC2
    # instance's role); never a setting here.
    wera_backup_bucket: str | None = None
    wera_backup_prefix: str = "wera"
    wera_backup_region: str | None = None

    @property
    def environment(self) -> str:
        """ "demo", "real", or the run's own label: one name for Logfire and for OpenRouter's traces."""
        return self.wera_run_label or ("demo" if self.wera_demo_mode else "real")

    @property
    def db_url(self) -> str:
        """Postgres on this machine unless DATABASE_URL says otherwise (REL-04).

        Every real run — the app, demo mode, the eval, the schedule — uses Postgres. SQLite is
        what the unit tests point DATABASE_URL at (`tests/conftest.py`), and nothing else: a
        default that quietly made a SQLite file would split someone's data across two databases.
        """
        if self.wera_demo_mode and self.demo_database_url:
            return self.demo_database_url
        if self.database_url:
            return self.database_url
        return f"postgresql://localhost/{'wera_demo' if self.wera_demo_mode else 'wera'}"

    @property
    def telemetry_db_url(self) -> str:
        return self.telemetry_database_url or self.db_url

    def secret_status(self) -> dict[str, SecretStatus]:
        def status(v: SecretStr | None) -> SecretStatus:
            return "set" if v is not None and v.get_secret_value().strip() else "missing"

        return {
            "llm": status(self.llm_api_key),
            "firecrawl": status(self.firecrawl_api_key),
            "serper": status(self.serper_api_key),
            "inbox": status(self.alerts_imap_app_password),
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()


def llm_provider_name(base_url: str) -> str:
    from urllib.parse import urlparse

    try:
        host = urlparse(base_url).hostname or ""
    except ValueError:
        return "Custom endpoint"
    if not host:
        return "Custom endpoint"
    if host.endswith("openrouter.ai"):
        return "OpenRouter"
    if "dashscope" in host or "aliyuncs" in host:
        return "Alibaba Model Studio"
    return host
