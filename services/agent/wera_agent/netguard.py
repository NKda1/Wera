"""Where WERA's requests may land (M41, SEC-07).

A URL WERA fetches is very often one a person gave it: a pasted job link, a company's careers
page, a board an alert email named. Without this, any of those could point the agent at
itself — `http://169.254.169.254/` is the cloud's metadata service and hands out credentials,
`http://10.0.0.5:6379/` is somebody's Redis — and WERA would fetch it and show the answer back
as a job description. That is server-side request forgery, and this module is the whole defence:

* **Only the public internet.** A host is resolved and *every* address it resolves to must be a
  public one. Private ranges, loopback, link-local, CGNAT (100.64/10), multicast, reserved and
  unspecified addresses are refused, in IPv4 and IPv6, as are IPv6 unique-local addresses and
  the IPv4 address hidden inside an IPv4-mapped, NAT64 or 6to4 one. The metadata addresses
  (169.254.169.254, fd00:ec2::254, …) are named on their own as well, so a refusal says why.
* **Only ports 80 and 443.** Nothing WERA reads is served anywhere else; every caller was
  checked on 15 Dec and none names a port.
* **The checked address is the one connected to.** A name can answer a public address to the
  check and a private one a second later (DNS rebinding). `GuardedBackend` closes that: it sits
  under httpx as the transport's network backend, resolves the name itself, checks every
  address, and opens the socket to the address it checked. TLS still verifies the certificate
  against the name, because httpcore takes SNI from the URL, not from the socket.

`http.check` calls `check_url` before every request, so a refusal arrives as the same
`ApiError` LinkedIn gets, before anything is sent. The backend is the second line, and the
one that pins.

**What it can't cover.** Chromium resolves names itself, so a page in the browser rung
(`sources.browser`) is only checked by URL before each request, not pinned; its documents are
fetched here instead (see that module). A model provider's base URL is the operator's setting
(`services.providers`), not a person's input, and doesn't come through here.

Tests never touch real DNS: `resolver` is a hook, and `tests/conftest.py` swaps in a fake that
answers a public address for every name. A test of the guard itself swaps in its own.
"""

import ipaddress
import socket
import threading
import time
from collections.abc import Callable, Iterable
from urllib.parse import urlparse

import httpcore

from .errors import ApiError

ALLOWED_PORTS = frozenset({80, 443})

# Cloud metadata services. All but one are inside a refused range anyway; they are named so the
# refusal says "metadata" and so a future relaxation of a range can't quietly let one through.
METADATA = frozenset(
    ipaddress.ip_address(a)
    for a in (
        "169.254.169.254",  # AWS, GCP, Azure, DigitalOcean, OpenStack
        "169.254.170.2",  # AWS ECS task credentials
        "fd00:ec2::254",  # AWS over IPv6
        "100.100.100.200",  # Alibaba Cloud
    )
)

# Names that never mean the public internet, refused before any lookup.
NAMES = ("localhost", "metadata.google.internal", "metadata")
NAME_SUFFIXES = (".localhost", ".internal", ".local")

# Ranges `ipaddress` doesn't already call non-global on every Python we run, listed so the rule
# doesn't depend on the interpreter's tables.
_EXTRA = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "100.64.0.0/10",  # CGNAT, and Alibaba's metadata
        "192.0.0.0/24",
        "198.18.0.0/15",
        "240.0.0.0/4",
        "fc00::/7",  # unique local
        "fe80::/10",
        "fec0::/10",  # site-local, deprecated but still routed by some stacks
        "2001:db8::/32",
    )
)
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Resolver = Callable[[str, int], list[str]]


class Refused(ApiError):
    """An address WERA won't send a request to. A 422 with its own code, so a caller that already
    handles `http.check`'s refusals (LinkedIn, an email link) handles this one the same way."""

    def __init__(self, host: str, why: str):
        super().__init__(422, "ADDRESS_NOT_ALLOWED", f"WERA only fetches public web pages, and {host or 'that address'} {why}.")
        self.host = host
        self.why = why


class Unresolvable(OSError):
    """The name has no address. Not a refusal: the request would simply fail, and does."""


# ---------------------------------------------------------------------------
# Addresses


def _embedded_v4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address an IPv6 one carries, if it is one of the forms that route to it."""
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip.sixtofour is not None:
        return ip.sixtofour
    return None


def refusal(address: str | Address) -> str | None:
    """Why WERA won't connect to `address`, or None for a public one."""
    try:
        ip = address if not isinstance(address, str) else ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return "isn't an address"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in METADATA:
            return "is a cloud metadata address"
        if ip.teredo is not None:
            return "is a tunnelled address"
        inner = _embedded_v4(ip)
        if inner is not None:
            return refusal(inner)
    if ip in METADATA:
        return "is a cloud metadata address"
    if ip.is_loopback:
        return "is this machine"
    if ip.is_unspecified:
        return "is unspecified"
    if ip.is_multicast:
        return "is a multicast address"
    if ip.is_link_local:
        return "is a link-local address"
    if ip.is_private or any(ip in net for net in _EXTRA if net.version == ip.version):
        return "is a private network address"
    if ip.is_reserved or not ip.is_global:
        return "is a reserved address"
    return None


# ---------------------------------------------------------------------------
# Names

# Answers the system resolver gave, for a short while. Only checked answers are used — the
# cache saves a lookup, it never changes which address is connected to. A worker on Linux has no
# local DNS cache, and one page costs `check` plus the backend's connect.
CACHE_SECONDS = 30.0
_CACHE_MAX = 2048
_cache: dict[tuple[str, int], tuple[float, list[str]]] = {}
_cache_lock = threading.Lock()


def _system_resolve(host: str, port: int) -> list[str]:
    key = (host, port)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise Unresolvable(f"{host} has no address") from exc
    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        _cache[key] = (now, addresses)
    return addresses


# The hook tests replace (`tests/conftest.py`). Everything here resolves through it.
resolver: Resolver = _system_resolve


def forget() -> None:
    """Drop the cached answers."""
    with _cache_lock:
        _cache.clear()


def _literal(host: str) -> Address | None:
    try:
        return ipaddress.ip_address(host.strip("[]").split("%", 1)[0])
    except ValueError:
        return None


def check_host(host: str, port: int) -> list[str]:
    """Every address `host` resolves to, once each has been checked. Raises `Refused` if any
    of them is refused — one private answer among public ones is how a rebinding attack
    starts — and `Unresolvable` if there are none."""
    host = host.lower().rstrip(".")
    if port not in ALLOWED_PORTS:
        raise Refused(host, f"is on port {port}, and WERA only uses 80 and 443")
    if host in NAMES or host.endswith(NAME_SUFFIXES):
        raise Refused(host, "is a local name")
    literal = _literal(host)
    addresses = [str(literal)] if literal is not None else resolver(host, port)
    if not addresses:
        raise Unresolvable(f"{host} has no address")
    for address in addresses:
        why = refusal(address)
        if why:
            raise Refused(host, why if literal is not None else f"resolves to an address that {why}")
    return addresses


def port_of(url: str) -> int:
    parsed = urlparse(url)
    try:
        port = parsed.port
    except ValueError as exc:
        raise Refused(parsed.hostname or "", "has a port that isn't a number") from exc
    return port if port is not None else (443 if parsed.scheme == "https" else 80)


def check_url(url: str, *, resolve: bool = True) -> None:
    """Raises `Refused` for a URL WERA mustn't fetch. `resolve=False` checks only what the URL
    says (its port, a literal address, a local name) without a lookup.

    A name that doesn't resolve is let through: the request fails at connect, as it always has,
    and a caller reads that as "unreachable" rather than "refused"."""
    host = (urlparse(url).hostname or "").lower()
    port = port_of(url)
    if not resolve:
        if port not in ALLOWED_PORTS:
            raise Refused(host, f"is on port {port}, and WERA only uses 80 and 443")
        if host in NAMES or host.endswith(NAME_SUFFIXES):
            raise Refused(host, "is a local name")
        literal = _literal(host)
        if literal is not None and (why := refusal(literal)):
            raise Refused(host, why)
        return
    try:
        check_host(host, port)
    except Unresolvable:
        return


# ---------------------------------------------------------------------------
# The pin: httpx's sockets open only to checked addresses


class GuardedBackend(httpcore.NetworkBackend):
    """httpcore's network backend, with the check in `connect_tcp`.

    httpcore asks the backend for a socket to `host:port` and does TLS on top of it with the
    URL's own name, so connecting here to the checked IP keeps certificate checks and SNI exactly
    as they were. Raising here aborts the request before a byte is sent."""

    def __init__(self, inner: httpcore.NetworkBackend | None = None):
        self._inner = inner or httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        try:
            addresses = check_host(host, port)
        except Unresolvable as exc:
            raise httpcore.ConnectError(str(exc)) from exc
        last: Exception | None = None
        for address in addresses:
            try:
                return self._inner.connect_tcp(
                    address, port, timeout=timeout, local_address=local_address, socket_options=socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last = exc
        raise last or httpcore.ConnectError(f"couldn't connect to {host}")

    def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options=None) -> httpcore.NetworkStream:
        raise Refused(path, "is a local socket")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


def guard(transport):
    """`transport` (an `httpx.HTTPTransport`) with its sockets opened by `GuardedBackend`.

    httpx doesn't take a network backend as an argument, so this sets the pool's. Checked here
    rather than trusted: if a release renames the attribute, the client fails to build instead
    of silently going unpinned."""
    pool = getattr(transport, "_pool", None)
    if pool is None or not hasattr(pool, "_network_backend"):
        raise RuntimeError("httpx's transport has changed shape; netguard can't pin addresses on it")
    pool._network_backend = GuardedBackend(pool._network_backend)
    return transport
