"""15 Dec (M46): what people send with the Feedback button, kept in `feedback` (migration 0034).

Global rows with an `account` column, so an erase deletes and an export includes them
(`erase.ACCOUNT_COLUMN`), and `/admin` reads every account's with no scope to step out of."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import iso, now_ms
from ..db.models import FeedbackRow, UserRow
from ..schemas.feedback import AdminFeedback, FeedbackIn, FeedbackSaved

SHOWN = 50


def _path(page: str | None) -> str | None:
    """The path alone: a query string can carry a search term or a token."""
    if not page:
        return None
    path = page.split("?", 1)[0].split("#", 1)[0]
    return path if path.startswith("/") else None


def save(session: Session, account: str, body: FeedbackIn) -> FeedbackSaved:
    row = FeedbackRow(at=iso(now_ms()), account=account, page=_path(body.page), rating=body.rating, message=body.message)
    session.add(row)
    session.flush()
    return FeedbackSaved(id=row.id, at=row.at)


def recent(session: Session, limit: int = SHOWN) -> list[AdminFeedback]:
    rows = session.execute(
        select(FeedbackRow, UserRow.email)
        .outerjoin(UserRow, UserRow.id == FeedbackRow.account)
        .order_by(FeedbackRow.at.desc(), FeedbackRow.id.desc())
        .limit(limit)
    ).all()
    return [
        AdminFeedback(id=r.id, at=r.at, account=r.account, email=email, page=r.page, rating=r.rating, message=r.message)
        for r, email in rows
    ]
