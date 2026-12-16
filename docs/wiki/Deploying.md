# Deploying

How WERA gets from a tag to the AWS host, how to go back, and how the data is kept safe (15 Dec, M48). Commands run from the repo root unless they say otherwise. Never paste a key, a password or a database URL with its password into an issue, a chat or a log.

## Environments

| | Local | Staging | Production (the beta) |
|---|---|---|---|
| Runs | `pnpm dev` on a laptop | The same image, a second container on the AWS host (or a second host) | The image on the AWS host |
| Env | `.env.local` (from `.env.example`) | `/etc/wera/staging.env` (from `.env.staging.example`) | `/etc/wera/wera.env` (from `.env.example`'s "Container" section) |
| Database | Local Postgres (`wera`, `wera_demo`) | A separate Supabase project, or a Supabase branch of Wera Flow | Supabase Wera Flow (eu-west-1), session pooler |
| Redis | Local Redis | Its own Upstash database | Upstash |
| Address | `http://localhost:3000` | Its own ngrok domain and `WERA_PUBLIC_URL` | The reserved ngrok domain |
| Demo mode | Either | `WERA_DEMO_MODE=false` | `WERA_DEMO_MODE=false` |
| Backups | `data/backups/` only | `WERA_BACKUP_PREFIX=staging` (optional) | S3, prefix `prod` |

Staging exists to try a release against real providers and a real Supabase before production gets it. It must never share production's database, Redis, ngrok domain or backup prefix. The Supabase browser keys (`NEXT_PUBLIC_SUPABASE_*`) are build args, so a staging image is built with the staging project's values: build it on the host (`WERA_BUILD=1`) or give the release workflow a `staging` environment with its own variables.

## The image

One image runs everything: the web app on :3000 (the only port), the agent on 127.0.0.1:8787, the scheduler, and optionally the crawler and matcher workers and ngrok, started by `scripts/container-start.sh`. The `Dockerfile` header lists the build args; nothing secret is a build arg.

**Release builds.** Pushing a `v*` tag runs `.github/workflows/release.yml`: it builds the image and pushes `ghcr.io/<owner>/wera:<tag>` and `:latest`, with the workflow's own `GITHUB_TOKEN`. Its build args come from repository **variables** (not secrets; they are public in the browser bundle): `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, `NEXT_PUBLIC_TURNSTILE_SITE_KEY`, `NEXT_PUBLIC_POSTHOG_KEY`. Nothing in CI reaches AWS: deploying is the manual step below.

```bash
git tag v0.9.0 && git push origin v0.9.0     # then watch Actions → Release image
```

## First deploy

On the AWS host (Docker installed, the deploy user in the `docker` group):

1. **GHCR access.** The package is private by default. Create a GitHub personal access token (classic) with `read:packages` only, then once: `echo <token> | docker login ghcr.io -u <github user> --password-stdin`. (Or make the package public in GitHub → Packages → wera → Package settings; the image holds no secrets.)
2. **The env file.** Copy the "Container (AWS + ngrok)" variables from `.env.example` into `/etc/wera/wera.env` as `KEY=value` lines (no quotes, no `export`). `sudo chown <deploy user> /etc/wera/wera.env && chmod 600 /etc/wera/wera.env`.
3. **The code for the script.** `git clone` the repo (or copy `scripts/deploy.sh` alone); the script needs nothing else unless you build on the host.
4. **Deploy:** `scripts/deploy.sh /etc/wera/wera.env v0.9.0`. The first run migrates the empty database, starts the container, waits for it to be ready, and records the tag in `~/.wera-deploy/current`.
5. **Check:** the ngrok URL loads the sign-in page; `docker exec wera curl -s 127.0.0.1:8787/healthz?deep=1` shows `db`, `redis` and `scheduler` ok; after the first night, `job_runs` has a `nightly-backup` and a `backup-upload` row.

## Routine deploy

```bash
scripts/deploy.sh /etc/wera/wera.env v0.9.1
```

What it does, in order (all in the script's header too):

1. Pulls `ghcr.io/nkda1/wera:v0.9.1` (`WERA_IMAGE` to change the repository; `WERA_BUILD=1` to build here instead).
2. Stops if the running container already has that exact image and is ready: re-running a deploy is safe.
3. Records the database's Alembic revision, then runs `wera migrate` with the **new** image while the old container still serves.
4. Stops the old container and keeps it as `wera-previous`; starts the new one with `--restart unless-stopped`, the env file, the `wera-data` volume on `/app/data` (the local backups) and `127.0.0.1:3000:3000`. Its entrypoint runs `wera prepare` (migrate again — a no-op — seed, settle runs a dead process left running), as always.
5. Polls `/readyz` inside the container (falling back to `/healthz` on an image without it), then `/login`, every 5 s for up to `DEPLOY_TIMEOUT` (240 s).
6. Ready: removes `wera-previous` and remembers the tag before as `previous`. Not ready: prints the new container's last 60 log lines, removes it, starts the old one again and exits 1.

Downtime is the new container's start (about a minute): ngrok runs inside the container, so the old and new can't both hold the domain. For a beta that is fine; deploy away from the scheduled jobs (the backup at 03:00 UTC and the morning intake, `scheduler` in `config/wera.yaml`). A job cut off by the restart is caught up or settled at the next start.

## Migrations

- `wera migrate` runs Alembic to head; `wera prepare` does the same plus seeding and settling. Both are idempotent.
- **Write migrations that the previous release can live with** (add a column with a default, add a table; drop or rename only in a later release). The old container keeps serving while the new image migrates, and a rollback without a downgrade relies on it.
- An old image can't start against a newer revision: its `wera prepare` can't find that revision. So after a release that migrated, a rollback needs a downgrade first. The script prints the exact command; `DEPLOY_AUTO_DOWNGRADE=1` runs it on its own. A downgrade drops what the new revision added, so prefer fixing forward.

## Rollback

- **Automatic**, when a deploy doesn't become ready (above).
- **On purpose:** `scripts/deploy.sh /etc/wera/wera.env previous` deploys the tag recorded before the last good deploy (`~/.wera-deploy/previous`), or name any older tag.
- After a migrating release, see "Migrations". The [Runbooks](Runbooks.md#a-deploy-failed) table covers each message.

## Backups and the restore drill

The nightly job (`nightly-backup`, 03:00 UTC) dumps the database into `/app/data/backups/` (14 days kept on the volume) and copies the dump to `s3://<bucket>/<prefix>/YYYY-MM-DD.dump`, encrypted with SSE-S3. Without `WERA_BACKUP_BUCKET` the copy is skipped and `job_runs` says so (`backup-upload`, `skipped`).

**One-time AWS setup** (in the AWS console or CLI; WERA's code never creates AWS resources):

1. **Bucket.** S3 → Create bucket, e.g. `wera-backups-<something unique>`, region `eu-west-1` (next to Supabase). Keep *Block all public access* on, *Bucket versioning* off (the lifecycle rule is the retention), default encryption SSE-S3.
2. **Lifecycle rule** (Management → Create lifecycle rule), or with the CLI:

   ```json
   {
     "Rules": [
       {
         "ID": "wera-dumps-14-days",
         "Status": "Enabled",
         "Filter": { "Prefix": "prod/" },
         "Expiration": { "Days": 14 },
         "AbortIncompleteMultipartUpload": { "DaysAfterInitiation": 1 }
       }
     ]
   }
   ```

   `aws s3api put-bucket-lifecycle-configuration --bucket <bucket> --lifecycle-configuration file://lifecycle.json`. Add a second rule for `staging/` if staging uploads too. The key is the date, so a second upload on one day replaces that day's copy.
3. **IAM.** Best: an EC2 instance role on the host with the policy below (boto3 finds it; no keys in the env file). Otherwise an IAM user with only this policy, and its `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` in the env file.

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "DumpsUnderThePrefix",
         "Effect": "Allow",
         "Action": ["s3:PutObject", "s3:GetObject"],
         "Resource": "arn:aws:s3:::<bucket>/prod/*"
       },
       {
         "Sid": "ListThePrefix",
         "Effect": "Allow",
         "Action": "s3:ListBucket",
         "Resource": "arn:aws:s3:::<bucket>",
         "Condition": { "StringLike": { "s3:prefix": ["prod/", "prod/*"] } }
       }
     ]
   }
   ```

   No `DeleteObject`: the lifecycle rule expires copies, so a leaked key can't wipe them (it can overwrite a day's key, which is why the 14 days matter). For a laptop that runs restore drills, a second user with only `GetObject` and `ListBucket` is enough.
4. **Env:** `WERA_BACKUP_BUCKET=<bucket>`, `WERA_BACKUP_PREFIX=prod`, `WERA_BACKUP_REGION=eu-west-1`, then deploy (or restart) so the scheduler reads them.
5. **Check:** `docker exec wera wera db backup` makes a dump and prints "Copied to S3 as prod/<today>.dump"; `docker exec wera wera backup list` shows it under `s3`.

**The restore drill** is in [Runbooks](Runbooks.md#restoring-a-backup-the-drill): restore last night's S3 copy into a scratch Supabase branch or local database with `wera backup restore`, check the counts, delete the scratch copy. Do it before the beta and monthly.

### Supabase point-in-time recovery

The nightly dump can lose up to a day. Supabase's **PITR** add-on (paid; Pro plan and up, priced by retention) keeps the WAL and restores the project to any second in the window from the dashboard (Database → Backups → Point in time). Supabase's daily backups on Pro are kept 7 days and restore the whole project in place. Either way, the S3 dumps stay: they are the copy outside Supabase, and the one the drill proves. To test PITR without touching production, restore into a new project where the dashboard offers it, not over Wera Flow.

## Secrets

All runtime, in the host's env file (or the EC2 role); never build args, never in the image, never in CI:

| Secret | Used by |
|---|---|
| `DATABASE_URL` (with the password) | The agent |
| `REDIS_URL`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | The agent; the web app's request limits |
| `LLM_API_KEY`, `FIRECRAWL_API_KEY`, `SERPER_API_KEY`, `REED_API_KEY`, `USAJOBS_API_KEY`, `ADZUNA_APP_KEY`, `CAREERJET_API_KEY`, `HIMALAYAS_API_KEY`, `JOOBLE_API_KEY`, `ALERTS_IMAP_APP_PASSWORD` | The agent only |
| `RESEND_API_KEY`, `EMAIL_LINK_SECRET` | The agent's emails (digest, welcome, alerts) |
| `TURNSTILE_SECRET_KEY` | The web app |
| `POSTHOG_PROJECT_KEY` | The agent's funnel events |
| `LOGFIRE_TOKEN` | Both |
| `NGROK_AUTHTOKEN` | ngrok only |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | The backup upload, only without an instance role |
| `AGENT_TOKEN` | Leave unset: made fresh on each start |

The Resend key also lives in Supabase's SMTP settings; the GHCR read token only in the host's Docker login. Rotating any of them: change it at the provider, edit the env file, `scripts/deploy.sh <env-file> <current tag>` with `WERA_FORCE=1`, since the image is unchanged; `docker restart` would keep the old environment.

## ngrok

ngrok runs inside the container when `NGROK_AUTHTOKEN` and `NGROK_DOMAIN` are both set, and is the only way in: the host publishes 3000 on loopback only (`WERA_PUBLISH`), so the security group needs no inbound port but SSH. A reserved domain can be held by one agent at a time, so staging needs its own domain, and a deploy has a short gap while the old container lets go. If ngrok is replaced by a load balancer or Cloudflare Tunnel later, set `WERA_PUBLISH=0.0.0.0:3000:3000` (or the tunnel's own container) and `WERA_PUBLIC_URL` to the new address.

## Email

The welcome email, the new-jobs digest and the admin alerts go through Resend's API; Supabase's auth emails go through Resend as Supabase's SMTP. The DNS records (SPF, DKIM, DMARC) and the SMTP steps: `supabase/templates/README.md`.
