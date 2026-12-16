"""15 Dec (M45): the kill switches — stop one kind of work at once, from config or from /admin.

Four switches (`kill` in config/wera.yaml) and a list of providers switched off (`providers_off`):

* **crawler** — the crawler's workers claim no board (`crawler.run`); a pass ends, `wera crawler` idles.
* **scoring** — no fit score is asked: the day's allowance reads 0 (`Store.score_allowance`), so a search,
  a preview read or "score more" stops where the daily cap would stop it, with this module's words.
* **harvest** — the job APIs' daily harvest asks nothing (`crawler.harvest.run`).
* **search** — no new search or intake run starts (`Store.start_runs`): a 503 `SEARCH_PAUSED`, and a
  scheduled run is recorded as skipped.
* **providers_off** — the guard refuses that provider's calls as an open breaker would (`Guard.off`).

An admin's override (`POST /admin/kill`) is a platform `kv` row (`killSwitches`) merged over the file at
read time: a switch it names wins, and its provider list, when it has one, replaces the file's. So a
switch thrown from the page needs no edit on the host and no restart. Read through a short cache
(`CACHE_SECONDS`), since the guard asks on every call; the process that writes it forgets its cache at once.

Nothing here raises into the work it guards: a database that can't be read means the file's switches.
"""

import threading
import time
from dataclasses import dataclass, field
from typing import Any

import logfire
from sqlalchemy.orm import Session

from ..config import wera

SWITCHES = ("crawler", "scoring", "harvest", "search")
KEY = "killSwitches"
CACHE_SECONDS = 10.0

# What each switch, thrown, tells the person or the run it stopped.
WORDS = {
    "crawler": "The crawler is paused by an admin.",
    "scoring": "Scoring is paused by an admin for now. Your jobs are kept and will be scored once it is back on.",
    "harvest": "The job-API harvest is paused by an admin.",
    "search": "Searching is paused by an admin for now. Try again later.",
}
PROVIDER_OFF = "switched off by an admin"


@dataclass(frozen=True)
class Switches:
    kill: dict[str, bool]
    providers_off: list[str]
    # The override as stored, for the admin page: who threw it and when.
    override: dict[str, Any] = field(default_factory=dict)


_lock = threading.Lock()
_cached: tuple[float, Switches] | None = None


def forget() -> None:
    """Drop the cached switches: after a write, and between tests (`db.session.reset_caches`)."""
    global _cached
    with _lock:
        _cached = None


def merge(override: dict[str, Any] | None) -> Switches:
    """The file's switches with `override` over them."""
    config = wera()
    kill = {name: bool(getattr(config.kill, name)) for name in SWITCHES}
    off = [p.strip().lower() for p in config.providers_off if p.strip()]
    override = dict(override or {})
    for name, value in (override.get("kill") or {}).items():
        if name in kill and isinstance(value, bool):
            kill[name] = value
    if isinstance(override.get("providersOff"), list):
        off = [str(p).strip().lower() for p in override["providersOff"] if str(p).strip()]
    return Switches(kill=kill, providers_off=sorted(set(off)), override=override)


def _stored() -> dict[str, Any] | None:
    from ..db.session import transaction
    from ..tenancy import LOCAL
    from .store import get_kv

    with transaction(LOCAL) as session:
        value = get_kv(session, KEY)
    return value if isinstance(value, dict) else None


def current() -> Switches:
    """The switches in force now: the file's, with the admin's override over them. Never raises."""
    global _cached
    now = time.monotonic()
    with _lock:
        if _cached is not None and now - _cached[0] < CACHE_SECONDS:
            return _cached[1]
    try:
        found = merge(_stored())
    except Exception:  # noqa: BLE001 — a database that can't be read leaves the file's switches
        logfire.warn("Couldn't read the kill switches' override; using config/wera.yaml's")
        found = merge(None)
    with _lock:
        _cached = (now, found)
    return found


def killed(switch: str) -> bool:
    return bool(current().kill.get(switch))


def provider_off(provider: str) -> bool:
    return provider.strip().lower() in current().providers_off


def words(switch: str) -> str:
    return WORDS[switch]


def set_override(
    session: Session, actor: str, *, kill: dict[str, bool] | None, providers_off: list[str] | None, at: str
) -> Switches:
    """An admin's override, written in the caller's unit of work with its audit row (`admin.audit`): the
    switches it names change, the rest keep the override they had; `providers_off`, when given, replaces
    the list. Returns the switches now in force."""
    from .admin import audit
    from .store import get_kv, set_kv

    before = get_kv(session, KEY)
    stored = dict(before) if isinstance(before, dict) else {}
    merged_kill = dict(stored.get("kill") or {})
    for name, value in (kill or {}).items():
        if name not in SWITCHES:
            from ..errors import ApiError

            raise ApiError(422, "VALIDATION", f"There is no kill switch called {name!r}.")
        merged_kill[name] = bool(value)
    stored["kill"] = merged_kill
    if providers_off is not None:
        stored["providersOff"] = sorted({p.strip().lower() for p in providers_off if p.strip()})
    stored.update({"at": at, "by": actor})
    set_kv(session, KEY, stored)
    audit(
        session,
        actor,
        "kill.set",
        detail={"kill": kill or {}, "providersOff": providers_off, "before": before if isinstance(before, dict) else None},
    )
    forget()
    switches = merge(stored)
    logfire.warn(
        "Kill switches set by {actor}: {kill}, providers off {off}", actor=actor, kill=switches.kill, off=switches.providers_off
    )
    return switches
