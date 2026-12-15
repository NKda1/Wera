"""A job's fields read without its description (9 Dec).

`jobs.data` holds the whole job, descriptions included, and Postgres unpacks every row's whole JSON
to read one key from it: 7.7 s for one field over 13k rows on 10 Dec, inside every search. On
Postgres the stored `brief` column (migration 0028) is the same JSON without the description, about
1 KB a row, so a field read from it costs milliseconds. SQLite (tests, self-hosted) has no `brief`
and reads `data`, as before.
"""

from typing import Any

from sqlalchemy import ColumnElement, literal_column
from sqlalchemy.orm import Session

from .models import JobRow, Json


def light_field(session: Session, key: str) -> ColumnElement[Any]:
    """`data ->> key` for one top-level field, from `brief` where there is one."""
    if session.get_bind().dialect.name == "postgresql":
        return literal_column("jobs.brief", Json)[key].as_string()
    return JobRow.data[key].as_string()
