"""The one outbound HTTP client (SEC-07).

Every request WERA makes to anything other than a model provider goes through here, so three
rules hold in one place:

* **LinkedIn is never fetched** (SRCH-03, MAIL-07). A LinkedIn URL is stored and shown to the
  person to open themselves; WERA does not scrape it, whatever config or an email says.
* **Links that came from email are checked against an allowlist**, because an alert email is
  untrusted input and a link in one can point anywhere (SEC-08).
* **Demo mode makes no outbound request at all** (DEMO-02), so the demo can't quietly depend
  on a network or a key.
* **Only the public internet** (M41, 15 Dec). `netguard` refuses private, loopback, link-local
  and metadata addresses and any port but 80 and 443, here before the request and again in the
  client's socket layer, which connects only to the address it checked (DNS rebinding). A
  redirect is a new request to a new address, so nothing here lets httpx follow one: `request`
  and `fetch` follow them by hand, checking each hop, five at most.

Model calls don't come through here: LangChain owns that socket. The same denylist doesn't
apply there because a prompt is never a URL to fetch.
"""

import threading
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from . import netguard
from .errors import ApiError
from .settings import get_settings

DENY = ("linkedin.com",)  # SEC-07, non-negotiable

# Hosts an email-derived link may point at: the boards WERA knows and the ATS vendors.
EMAIL_ALLOW = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "brightnetwork.co.uk",
    "gradcracker.com",
    "welcometothejungle.com",
    "builtinlondon.uk",
    "indeed.com",
)

TIMEOUT = httpx.Timeout(20.0, connect=10.0)

# Redirects followed by hand (M41), each one checked. httpx's own default is 20; five is more than
# any board's posting → canonical address → regional page chain needs.
MAX_REDIRECTS = 5


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _matches(host: str, suffixes: tuple[str, ...]) -> bool:
    return any(host == s or host.endswith(f".{s}") for s in suffixes)


def is_denied(url: str) -> bool:
    return _matches(host_of(url), DENY)


def is_allowed_email_link(url: str) -> bool:
    return _matches(host_of(url), EMAIL_ALLOW)


def check(url: str, *, from_email: bool = False) -> None:
    """Raises before a request is made. Callers don't get to skip this."""
    host = host_of(url)
    if not host or urlparse(url).scheme not in ("http", "https"):
        raise ApiError(422, "VALIDATION", "That isn't a URL WERA can fetch.")
    if _matches(host, DENY):
        raise ApiError(422, "LINKEDIN_BLOCKED", "WERA never fetches LinkedIn. Open the link yourself and paste the description.")
    if from_email and not _matches(host, EMAIL_ALLOW):
        raise ApiError(422, "LINK_NOT_ALLOWED", f"Links from email are only followed to known job sites, not {host}.")
    # 15 Dec (M41): the port, a literal address and a local name need no lookup, so they're refused
    # in demo mode too; the lookup itself is an outbound request, so it waits for the demo check.
    netguard.check_url(url, resolve=False)
    if get_settings().wera_demo_mode:
        raise ApiError(409, "DEMO_MODE", "Demo mode makes no outbound requests. Turn it off in Settings to fetch live data.")
    netguard.check_url(url)


# One client for the whole process (Phase 5). A client per request meant a new connection, TLS handshake
# and pool for every call, with no ceiling on how many were open at once. The limits are the ceiling.
_CLIENT: httpx.Client | None = None
_CLIENT_LOCK = threading.Lock()
MAX_CONNECTIONS = 50
MAX_KEEPALIVE = 20
_LIMITS = httpx.Limits(max_connections=MAX_CONNECTIONS, max_keepalive_connections=MAX_KEEPALIVE)


def _client() -> httpx.Client:
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None:
            # 15 Dec (M41): the transport is passed, rather than left to httpx, so its sockets go through
            # `netguard.GuardedBackend`. A passed transport also means httpx no longer mounts a proxy
            # from HTTP(S)_PROXY, which would connect somewhere the guard never saw.
            _CLIENT = httpx.Client(
                transport=netguard.guard(httpx.HTTPTransport(limits=_LIMITS)),
                timeout=TIMEOUT,
                follow_redirects=False,
                headers={"user-agent": "WERA/0.1"},
            )
        return _CLIENT


def request(method: str, url: str, *, from_email: bool = False, follow_redirects: bool = False, **kwargs) -> httpx.Response:
    """One checked request, on the shared client. The caller handles the status; nothing here retries.

    `follow_redirects=True` follows up to `MAX_REDIRECTS` by hand, running `check` on every hop
    (M41): httpx following them itself would connect to wherever a `Location` header said."""
    check(url, from_email=from_email)
    response = _client().request(method, url, **kwargs)
    history: list[httpx.Response] = []
    while follow_redirects and response.next_request is not None:
        if len(history) >= MAX_REDIRECTS:
            response.close()
            raise httpx.TooManyRedirects("Exceeded maximum allowed redirects.", request=response.request)
        following = response.next_request
        response.close()
        history.append(response)
        check(str(following.url), from_email=from_email)
        response = _client().send(following)
    if history:
        response.history = history
    return response


@dataclass(frozen=True)
class Fetched:
    """A page read by `fetch`: where it ended up, and at most `max_bytes` of its body."""

    url: str
    status_code: int
    headers: httpx.Headers
    content: bytes
    encoding: str | None
    history: tuple[str, ...] = ()  # every address before `url`, first one first
    truncated: bool = False  # the body was longer than `max_bytes` and reading stopped

    @property
    def text(self) -> str:
        return self.content.decode(self.encoding or "utf-8", errors="replace")


def fetch(
    url: str,
    *,
    max_bytes: int,
    headers: dict[str, str] | None = None,
    timeout: float | httpx.Timeout | None = None,
    from_email: bool = False,
    max_redirects: int = MAX_REDIRECTS,
) -> Fetched:
    """A GET for a page, redirects followed by hand and the body capped (M41, 15 Dec).

    Every hop goes through `check`, so a page that redirects to 10.0.0.1 or to LinkedIn raises
    the same `ApiError` asking for it directly would. The body is streamed and reading stops at
    `max_bytes`: a hostile page that is 2 GB long costs `max_bytes` of memory, not 2 GB (the cap
    is on decoded bytes, so a gzip bomb stops there too)."""
    client = _client()
    kwargs = {"timeout": timeout} if timeout is not None else {}
    pending = client.build_request("GET", url, headers=headers, **kwargs)
    history: list[str] = []
    for _hop in range(max_redirects + 1):
        check(str(pending.url), from_email=from_email)
        response = client.send(pending, stream=True)
        try:
            if response.next_request is None:
                content, truncated = _read_capped(response, max_bytes)
                return Fetched(
                    url=str(response.url),
                    status_code=response.status_code,
                    headers=response.headers,
                    content=content,
                    encoding=response.encoding,
                    history=tuple(history),
                    truncated=truncated,
                )
            history.append(str(response.url))
            pending = response.next_request
        finally:
            response.close()
    raise httpx.TooManyRedirects("Exceeded maximum allowed redirects.", request=pending)


def _read_capped(response: httpx.Response, max_bytes: int) -> tuple[bytes, bool]:
    body = bytearray()
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) > max_bytes:
            return bytes(body[:max_bytes]), True
    return bytes(body), False
