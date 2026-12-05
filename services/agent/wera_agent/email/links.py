"""5 Dec: the signed "turn these emails off" link in the new-jobs digest.

A digest is read in a mail client, signed out, so its off switch can't rely on a session. The link
carries the account and an HMAC of it instead: `{base}/email/off?a=<account>&t=<token>` is a page
asking to confirm (a link scanner opening it changes nothing), and `{base}/email/unsubscribe?…` is
the RFC 8058 one-click address in the `List-Unsubscribe` header, which Gmail and Yahoo POST to from
their own "Unsubscribe" button. Both reach the agent's `POST /email/unsubscribe`, which checks the
token before turning `emailDigest` off.

The key is `EMAIL_LINK_SECRET`, or derived from `RESEND_API_KEY` when that's unset — a server secret
that stays the same across restarts (`AGENT_TOKEN` doesn't: `pnpm dev` makes a new one each start,
which would break every link already sent). So a link can't be made for another account. Rotating
the secret retires the links in emails already sent; their footer still points at Settings.
"""

import hashlib
import hmac
from urllib.parse import urlencode

from ..settings import get_settings

PURPOSE = b"wera-email-off-v1"


def _key() -> bytes | None:
    env = get_settings()
    for secret in (env.email_link_secret, env.resend_api_key):
        value = secret.get_secret_value().strip() if secret is not None else ""
        if value:
            return hmac.new(value.encode(), PURPOSE, hashlib.sha256).digest()
    return None


def token(account: str) -> str | None:
    """The account's off-switch token; None when there's no key to sign with."""
    key = _key()
    if key is None:
        return None
    return hmac.new(key, f"digest-off:{account}".encode(), hashlib.sha256).hexdigest()[:32]


def verify(account: str, given: str) -> bool:
    expected = token(account)
    return bool(expected and given) and hmac.compare_digest(expected, given.strip())


def off_urls(base_url: str, account: str) -> tuple[str, str] | None:
    """(the confirm page, the one-click POST address), or None without a key."""
    signed = token(account)
    if signed is None:
        return None
    query = urlencode({"a": account, "t": signed})
    base = base_url.rstrip("/")
    return f"{base}/email/off?{query}", f"{base}/email/unsubscribe?{query}"
