"""Whose data a piece of work is about (Phase 3 M2).

Every person-owned row carries a `user_id`. The account a request, a background task or a
scheduled run acts for lives in one context variable, so no query has to be told it: the session
layer filters every read to that account and stamps every new row with it (`db.session`).

Self-hosted WERA is one account, `LOCAL`, and every existing row belongs to it, so a single-user
install behaves exactly as it did. A hosted request names its account through the web app, which
is the one place that checks who is signed in (`api.routes.account`).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, copy_context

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


def carried[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """`fn`, to run on another thread as the account that handed it over (2 Dec).

    A `ThreadPoolExecutor` or a `threading.Thread` starts with an empty context, so its work acted
    for `LOCAL`: on Supabase a search's scores were written as `local` and failed their foreign key.
    (`asyncio.to_thread` copies the context itself; these don't.) Each call gets its own copy of the
    caller's context, because one context can't be entered by two threads at once.
    """
    handed_over = copy_context()

    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        return handed_over.copy().run(fn, *args, **kwargs)

    return run
