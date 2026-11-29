"""Whose data a piece of work is about (Phase 3 M2).

Every person-owned row carries a `user_id`. The account a request, a background task or a
scheduled run acts for lives in one context variable, so no query has to be told it: the session
layer filters every read to that account and stamps every new row with it (`db.session`).

Self-hosted WERA is one account, `LOCAL`, and every existing row belongs to it, so a single-user
install behaves exactly as it did. A hosted request names its account through the web app, which
is the one place that checks who is signed in (`api.routes.account`).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

LOCAL = "local"
# The owner of rows that belong to no account: the id counter, which every account shares.
PLATFORM = "_platform"

_current: ContextVar[str] = ContextVar("wera_user", default=LOCAL)


def current_user() -> str:
    """The account the work in this context belongs to."""
    return _current.get()


@contextmanager
def acting_for(user_id: str) -> Iterator[None]:
    """Run the enclosed work as `user_id`, and put the context back afterwards."""
    token = _current.set(user_id)
    try:
        yield
    finally:
        _current.reset(token)
