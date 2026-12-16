"""15 Dec (M43): an account deleted by its owner (`DELETE /account`, `services/erase.py`)."""

from typing import Literal

from .base import Model

# What the person types in Settings to delete their account, sent as is.
CONFIRM_DELETE = "DELETE"


class AccountDeleteIn(Model):
    """The typed confirmation. Anything but the word refuses the delete (422)."""

    confirm: Literal["DELETE"]


class AccountErased(Model):
    """What `DELETE /account` removed: rows by table, Redis keys and entries, graph threads, and
    whether the Supabase sign-in went too (false self-hosted, where there is none)."""

    rows: dict[str, int]
    redis_keys: int
    threads: int
    auth_user: bool
