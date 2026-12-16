"""15 Dec (M44): one alerts mailbox, an address for each account.

Before this, the inbox channel read one platform mailbox (`ALERTS_IMAP_*`) with a last UID per account,
so every account that turned the channel on read every alert in it — everyone's. Now each account has
its own address on that mailbox, `<local>+<tag>@<domain>` (plus-addressing: the mail lands in the same
mailbox, and the tag survives in `To`/`Delivered-To`), shown in Settings for the person to give the job
sites. The tag is a random 10-character token stored for the account (`kv` key `inboxTag`), not derived
from the account id, so nobody can work out another account's address.

The scheduled inbox check reads the mailbox **once** per slot (`collect`, a platform-wide last UID in
`kv`, `inboxRouteLastUid`) and routes each message by its tag to that account's intake, which reads it
exactly as before (`graphs.intake.from_inbox`, `prefetched`). Mail with no tag, or a tag no account
has, is skipped and counted. A self-hosted install whose only account is `local` keeps the old path:
the whole mailbox is that account's, and no tag is needed (`single_mailbox`).
"""

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import logfire
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import now_ms
from ..settings import get_settings

TAG_KEY = "inboxTag"
LAST_UID_KEY = "inboxRouteLastUid"
TAG_BYTES = 5  # 10 hex characters: 2^40 tags, not worth guessing


def new_tag() -> str:
    return secrets.token_hex(TAG_BYTES)


def tag_for(session: Session, *, create: bool = True) -> str | None:
    """The session's account's tag, made and stored the first time it is asked for (with `create`)."""
    from .store import get_kv, set_kv

    value = get_kv(session, TAG_KEY)
    if isinstance(value, str) and value:
        return value
    if not create:
        return None
    tag = new_tag()
    set_kv(session, TAG_KEY, tag)
    session.flush()
    return tag


def address_for(tag: str | None) -> str | None:
    """`alerts+<tag>@example.com` for the mailbox `ALERTS_IMAP_USER`, or None when there is no mailbox
    (or its user isn't an email address)."""
    mailbox = (get_settings().alerts_imap_user or "").strip()
    local, at, domain = mailbox.rpartition("@")
    if not tag or not at or not local or not domain:
        return None
    return f"{local.split('+', 1)[0]}+{tag}@{domain}"


def has_mailbox() -> bool:
    """Whether `ALERTS_IMAP_USER` is an address a plus-tag can be added to."""
    local, at, domain = (get_settings().alerts_imap_user or "").strip().rpartition("@")
    return bool(local and at and domain)


def tags_by_account() -> dict[str, str]:
    """Every account's tag → the account, in one read."""
    from ..db.models import KvRow
    from ..db.session import transaction
    from ..tenancy import LOCAL

    with transaction(LOCAL) as session:
        rows = session.execute(select(KvRow.user_id, KvRow.value).where(KvRow.key == TAG_KEY))
        return {str(value): user_id for user_id, value in rows if isinstance(value, str) and value}


def single_mailbox() -> bool:
    """Whether the mailbox belongs to one account, `local` (self-hosted): then it reads all of it,
    tagged or not, as before M44."""
    from ..tenancy import LOCAL
    from .accounts import account_ids

    try:
        return account_ids() == [LOCAL]
    except Exception:  # noqa: BLE001 — accounts that can't be read: the safe answer is "shared"
        return False


def configured() -> bool:
    env = get_settings()
    password = env.alerts_imap_app_password.get_secret_value() if env.alerts_imap_app_password else ""
    return bool(env.alerts_imap_host and env.alerts_imap_user and password)


@dataclass
class Routed:
    """One read of the mailbox, sorted by account."""

    by_account: dict[str, list[tuple[int, bytes]]] = field(default_factory=dict)
    last_uid: int | None = None
    checked: int = 0
    untagged: int = 0
    unknown_tag: int = 0
    too_large: int = 0
    errors: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, Any]:
        return {
            "checked": self.checked,
            "routed": sum(len(m) for m in self.by_account.values()),
            "accounts": len(self.by_account),
            "untagged": self.untagged,
            "unknownTag": self.unknown_tag,
            "tooLarge": self.too_large,
            **({"errors": self.errors} if self.errors else {}),
        }


def last_uid() -> int | None:
    from ..db.session import transaction
    from ..tenancy import LOCAL
    from .store import get_kv

    with transaction(LOCAL) as session:
        value = get_kv(session, LAST_UID_KEY)
    return int(value) if isinstance(value, int | float) else None


def save_last_uid(uid: int | None) -> None:
    from ..db.session import transaction
    from ..tenancy import LOCAL
    from .store import set_kv

    if uid is None:
        return
    with transaction(LOCAL) as session:
        set_kv(session, LAST_UID_KEY, int(uid))


def collect() -> Routed:
    """Read the mailbox's new messages once and sort them by the account their tag names. The last UID
    is not saved here: the caller saves it (`save_last_uid`) once each account's intake has had them."""
    from ..sources import inbox

    out = Routed()
    if not configured():
        out.errors.append("INBOX_NOT_CONFIGURED")
        return out
    env = get_settings()
    password = env.alerts_imap_app_password.get_secret_value() if env.alerts_imap_app_password else ""
    mailbox = str(env.alerts_imap_user)
    fetched = inbox.fetch_new(
        host=str(env.alerts_imap_host),
        user=mailbox,
        password=password,
        folder=env.alerts_folder,
        last_uid=last_uid(),
        now=datetime.fromtimestamp(now_ms() / 1000, tz=UTC),
    )
    out.last_uid, out.checked, out.too_large, out.errors = (
        fetched.last_uid,
        fetched.checked,
        fetched.skipped_too_large,
        list(fetched.errors),
    )
    tags = tags_by_account() if fetched.messages else {}
    for uid, raw in fetched.messages:
        tag = inbox.plus_tag(raw, mailbox)
        account = tags.get(tag) if tag else None
        if tag is None:
            out.untagged += 1
        elif account is None:
            out.unknown_tag += 1
        else:
            out.by_account.setdefault(account, []).append((uid, raw))
    if out.untagged or out.unknown_tag:
        logfire.info(
            "Alert inbox: {untagged} message(s) with no tag and {unknown} with a tag no account has, skipped",
            untagged=out.untagged,
            unknown=out.unknown_tag,
        )
    return out
