"""15 Dec (M46): the app's Feedback button (`POST /feedback`) and what `/admin` shows of it
(`GET /admin/feedback`)."""

from typing import Annotated

from pydantic import Field, StringConstraints

from .base import Model, Opt

# What the dialog allows; the API refuses more (422).
MESSAGE_MAX = 2000


class FeedbackIn(Model):
    """A message (1–2000 characters), an optional rating, and the page it was written on."""

    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MESSAGE_MAX)]
    rating: Opt[Annotated[int, Field(ge=1, le=5)]] = None
    # The path only (`/jobs`), as the browser had it; a query or fragment is cut off by the API.
    page: Opt[Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]] = None


class FeedbackSaved(Model):
    id: int
    at: str


class AdminFeedback(Model):
    id: int
    at: str
    account: str
    # The account's email, when it still has one.
    email: Opt[str] = None
    page: Opt[str] = None
    rating: Opt[int] = None
    message: str


class AdminFeedbackList(Model):
    items: list[AdminFeedback]
