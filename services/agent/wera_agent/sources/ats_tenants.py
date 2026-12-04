"""Where each employer job system puts the employer's name in its addresses (3 Dec).

Two readers need this and used to keep their own copies: the hunt (`hunt.ats_employer`), which only
wants a display name for a link it found, and board discovery (`ats_discovery.board_from_url`), which
needs the exact board token a feed is fetched by. They disagree on strictness, not on the facts, so
the facts live here once and each reader derives what it needs:

* `PATH_TENANT_HOSTS` — vendor → the exact hosts whose first path segment is the employer
  (`jobs.lever.co/acme/…`, `apply.workable.com/acme/…`).
* `HOST_TENANT_PARENTS` — vendor → the parent domains whose one extra label is the employer
  (`acme.teamtailor.com`, `acme.jobs.personio.de`).

Both are keyed by the `ats_feeds` vendor, and each token they yield is the `{token}` its feed URL
and careers page take (`ats_feeds.URLS`, `ats_feeds.CAREERS`), so a board read from a link is a
board WERA can fetch. The hunt's looser suffix lists (`TENANT_IN_HOST`, `TENANT_IN_PATH`) are the
registrable domains of these, plus the systems WERA has no feed for but whose links still name
the employer (Workday, Breezy).
"""

PATH_TENANT_HOSTS: dict[str, tuple[str, ...]] = {
    # `boards.greenhouse.io` is the older host and still serves plenty of live boards.
    "greenhouse": ("job-boards.greenhouse.io", "boards.greenhouse.io"),
    "lever": ("jobs.lever.co",),
    "ashby": ("jobs.ashbyhq.com",),
    "workable": ("apply.workable.com",),
    "smartrecruiters": ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"),
}

HOST_TENANT_PARENTS: dict[str, tuple[str, ...]] = {
    "recruitee": ("recruitee.com",),
    # The same tenant answers on both; the feed is fetched from `.de` (`ats_feeds.PERSONIO`).
    "personio": ("jobs.personio.de", "jobs.personio.com"),
    "teamtailor": ("teamtailor.com",),
    "bamboohr": ("bamboohr.com",),
    # Workable's older per-employer hosts (`acme.workable.com`) name the same account the
    # `apply.workable.com/acme` board and its widget API do.
    "workable": ("workable.com",),
}

# Employer systems whose links name the employer in the host, but which WERA has no feed for.
# The hunt still reads a display name from them; discovery never makes them boards.
NO_FEED_TENANT_IN_HOST = ("myworkdayjobs.com", "breezy.hr")


def _registrable(host: str) -> str:
    """`jobs.personio.de` → `personio.de`. Every vendor here sits on a two-label registrable domain."""
    return ".".join(host.split(".")[-2:])


def _unique(items: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


# The hunt's suffix lists: any host on these domains, tenant from the first host label or path part.
TENANT_IN_HOST = _unique(
    [_registrable(d) for parents in HOST_TENANT_PARENTS.values() for d in parents] + list(NO_FEED_TENANT_IN_HOST)
)
TENANT_IN_PATH = _unique([_registrable(h) for hosts in PATH_TENANT_HOSTS.values() for h in hosts])

# Host labels and path parts that are the vendor's own pages rather than an employer: the hunt's list.
NOT_A_TENANT = frozenset(
    {"www", "jobs", "careers", "apply", "boards", "job-boards", "embed", "api", "en", "uk", "us", "o", "j", "job"}
)

# Discovery's stricter list: everything the hunt refuses, plus the vendor's own app, help, marketing
# and asset pages. A board read wrongly here is fetched every morning for ever, so it errs on refusing.
RESERVED = NOT_A_TENANT | frozenset(
    {
        "_next", "about", "academy", "admin", "app", "assets", "auth", "blog", "cdn", "community", "company", "demo",
        "developers", "docs", "documentation", "email", "go", "help", "hire", "info", "login", "mail", "marketplace",
        "media", "my", "oneclick-ui", "partners", "pricing", "privacy", "resources", "search", "security", "signin",
        "signup", "sso", "static", "status", "support", "terms", "v1", "widget",
    }
)  # fmt: skip
