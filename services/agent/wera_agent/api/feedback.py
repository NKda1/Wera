"""15 Dec (M46): the Feedback button (`POST /feedback`, any signed-in account) and the admin page's list
of what was sent (`GET /admin/feedback`, `require_admin`)."""

from fastapi import APIRouter, Request

from ..db.session import transaction
from ..schemas.feedback import AdminFeedbackList, FeedbackIn, FeedbackSaved
from ..services import feedback as service
from ..services.accounts import ensure_account
from .admin import Admin

router = APIRouter()


@router.post("/feedback")
def send_feedback(request: Request, body: FeedbackIn) -> FeedbackSaved:
    account = request.state.account
    with transaction(account) as session:
        ensure_account(
            session,
            account,
            email=getattr(request.state, "email", None),
            email_verified=getattr(request.state, "email_verified", False),
        )
        return service.save(session, account, body)


@router.get("/admin/feedback")
def admin_feedback(actor: Admin) -> AdminFeedbackList:
    """The latest 50 messages, newest first. Read-only."""
    with transaction(actor) as session:
        return AdminFeedbackList(items=service.recent(session))
