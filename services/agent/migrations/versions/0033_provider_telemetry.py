"""provider telemetry: failures, 429s, latency and breaker trips per day, one row per key (15 Dec, M45)

`provider_calls_daily` gains `failures`, `rate_limited`, `latency_ms_sum` and `breaker_trips` (each 0 by
default), and becomes one row per (day, provider, account). Until now each write read the row and added
one when there was none, so two calls at the same moment could both add one: the duplicates are summed
into the lowest id first, then a unique index holds the key. It is an expression index on
`coalesce(account, '')`, so the day's total (account null) is one row too; both SQLite and Postgres
accept it as the target of `INSERT … ON CONFLICT DO UPDATE` (`services.provider_rollups`).

Postgres only, like 0011/0014/0022's analytics views:

* `analytics.provider_daily` — each row with its new figures and the mean latency of the calls sent;
* `analytics.quota_forecast` — per provider, the 7-day moving average of daily units (calls; Firecrawl
  counts credits) and the month to date, from the larger of the day's total and its accounts' rows; and
  `llm` the same in dollars from `llm_calls`. The plans' sizes live in config/wera.yaml (`guard.monthly`),
  which a view can't read: days-until-exhausted is `services.forecast`'s, on `GET /admin/forecast`.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-15 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0033"
down_revision: str | Sequence[str] | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("failures", "rate_limited", "latency_ms_sum", "breaker_trips")
INDEX = "uq_provider_calls_daily_key"

# The duplicates summed into the row with the lowest id of each key, then the others deleted. Plain SQL
# both dialects run; `calls` and `refusals` are the only figures there were before this migration.
MERGE = """
UPDATE provider_calls_daily SET
    calls = (SELECT SUM(d.calls) FROM provider_calls_daily d
             WHERE d.day = provider_calls_daily.day AND d.provider = provider_calls_daily.provider
               AND COALESCE(d.account, '') = COALESCE(provider_calls_daily.account, '')),
    refusals = (SELECT SUM(d.refusals) FROM provider_calls_daily d
                WHERE d.day = provider_calls_daily.day AND d.provider = provider_calls_daily.provider
                  AND COALESCE(d.account, '') = COALESCE(provider_calls_daily.account, ''))
WHERE id IN (
    SELECT MIN(id) FROM provider_calls_daily GROUP BY day, provider, COALESCE(account, '') HAVING COUNT(*) > 1
)
"""
DROP_DUPLICATES = """
DELETE FROM provider_calls_daily
WHERE id NOT IN (SELECT MIN(id) FROM provider_calls_daily GROUP BY day, provider, COALESCE(account, ''))
"""

PROVIDER_DAILY = """
create view analytics.provider_daily as
select
    p.day,
    p.provider,
    p.account,
    p.calls,
    p.refusals,
    p.failures,
    p.rate_limited,
    p.breaker_trips,
    p.latency_ms_sum,
    -- `calls` are the calls sent (a refusal never left, a shared answer is never counted).
    case when p.calls > 0 then round(p.latency_ms_sum::numeric / p.calls, 1) end as avg_latency_ms
from provider_calls_daily p
"""

QUOTA_FORECAST = """
create view analytics.quota_forecast as
with today as (
    select (now() at time zone 'utc')::date as d
),
days as (
    -- A day's units: the midnight total when it has been written, else (today) the accounts' rows so far.
    select
        p.day::date as day,
        p.provider,
        greatest(
            coalesce(max(p.calls) filter (where p.account is null), 0),
            coalesce(sum(p.calls) filter (where p.account is not null), 0)
        ) as units
    from provider_calls_daily p
    group by p.day, p.provider
    union all
    select substr(l.called_at, 1, 10)::date, 'llm', sum(l.cost_usd)
    from llm_calls l
    group by substr(l.called_at, 1, 10)
)
select
    days.provider,
    round(coalesce(sum(days.units) filter (where days.day > today.d - 7 and days.day <= today.d), 0)::numeric / 7, 4)
        as avg_daily_7d,
    coalesce(sum(days.units) filter (where days.day >= date_trunc('month', today.d)::date and days.day <= today.d), 0)
        as month_to_date,
    (date_trunc('month', today.d) + interval '1 month')::date - today.d as days_to_month_end
from days cross join today
group by days.provider, today.d
"""


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("provider_calls_daily", schema=None) as batch_op:
        for name in COLUMNS:
            batch_op.add_column(sa.Column(name, sa.Integer(), nullable=False, server_default="0"))
    op.execute(MERGE)
    op.execute(DROP_DUPLICATES)
    op.create_index(INDEX, "provider_calls_daily", ["day", "provider", sa.text("coalesce(account, '')")], unique=True)
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("create schema if not exists analytics")
    op.execute(PROVIDER_DAILY)
    op.execute(QUOTA_FORECAST)


def downgrade() -> None:
    """Downgrade schema. The merged duplicates stay merged."""
    if op.get_bind().dialect.name == "postgresql":
        op.execute("drop view if exists analytics.quota_forecast")
        op.execute("drop view if exists analytics.provider_daily")
    op.drop_index(INDEX, table_name="provider_calls_daily")
    # 15 Dec: on SQLite the batch copies the table and renames the copy back, which SQLite refuses while
    # 0022's `provider_spend_daily` view reads it; the view is set aside and put back as it was.
    view = None
    if op.get_bind().dialect.name == "sqlite":
        view = (
            op.get_bind()
            .execute(sa.text("select sql from sqlite_master where type = 'view' and name = 'provider_spend_daily'"))
            .scalar()
        )
        op.execute("drop view if exists provider_spend_daily")
    with op.batch_alter_table("provider_calls_daily", schema=None) as batch_op:
        for name in reversed(COLUMNS):
            batch_op.drop_column(name)
    if view:
        op.execute(view)
