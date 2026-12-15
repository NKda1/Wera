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
registrable domains of these, plus Workday's and Breezy's, whose links name the employer in the host
but which WERA has no board reader for (`OTHER_TENANT_IN_HOST`).

8 Dec (M33): Pinpoint, Gem and Polymer (documented public APIs) are in both tables. 14 Dec: Rippling,
Breezy and Manatal were taken out again with their readers (their terms don't allow commercial use).
"""

PATH_TENANT_HOSTS: dict[str, tuple[str, ...]] = {
    # `boards.greenhouse.io` is the older host and still serves plenty of live boards.
    "greenhouse": ("job-boards.greenhouse.io", "boards.greenhouse.io"),
    "lever": ("jobs.lever.co",),
    "ashby": ("jobs.ashbyhq.com",),
    "workable": ("apply.workable.com",),
    "smartrecruiters": ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"),
    # 8 Dec (M33): `jobs.gem.com/acme/…`, `jobs.polymer.co/acme/123`.
    "gem": ("jobs.gem.com",),
    "polymer": ("jobs.polymer.co",),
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
    # 8 Dec (M33): `acme.pinpointhq.com/en/postings/…`.
    "pinpoint": ("pinpointhq.com",),
}

# Systems with no board reader whose hosts still name the employer (`acme.wd5.myworkdayjobs.com`,
# `acme.breezy.hr`): the hunt reads the tenant as a display name. 14 Dec: Workday's and Breezy's
# employer boards aren't read (their terms don't allow commercial use).
WORKDAY_PARENT = "myworkdayjobs.com"
OTHER_TENANT_IN_HOST = (WORKDAY_PARENT, "breezy.hr")


def _registrable(host: str) -> str:
    """`jobs.personio.de` → `personio.de`. Every vendor here sits on a two-label registrable domain."""
    return ".".join(host.split(".")[-2:])


def _unique(items: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


# The hunt's suffix lists: any host on these domains, tenant from the first host label or path part.
TENANT_IN_HOST = _unique(
    [_registrable(d) for parents in HOST_TENANT_PARENTS.values() for d in parents] + list(OTHER_TENANT_IN_HOST)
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
        "signup", "sso", "static", "status", "support", "terms", "v1", "widget", "developer",
    }
)  # fmt: skip
