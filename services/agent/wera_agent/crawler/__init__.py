"""The shared postings crawler (M32, 8 Dec): every board read once, for everyone, into one corpus.

Until now each account's watchlist run fetched its own boards (through a shared Redis cache that
saved only the request), then parsed, collapsed, filtered and stored every posting as its own rows.
The crawler does the fetching and keeping once:

* `schedule` — which board is next: a Postgres work queue on `companies.next_due_at`, claimed with
  `FOR UPDATE SKIP LOCKED`, each board's interval set by how often it changes (2–48 hours).
* `ratelimit` — whose turn it is: a token bucket per host and a cap per vendor, in Redis so every
  crawler process shares it, halved on a 429 or a 5xx and crept back up on success. A request waits
  for its turn, boundedly; it never goes ahead without one.
* `net` — the request: through `http.request` (so LinkedIn and demo mode are still refused), with a
  User-Agent naming who to contact, retries with jitter, and `Retry-After` honoured.
* `snapshot` — what changed: an unchanged answer (by hash) writes nothing; otherwise postings are
  inserted, updated only when their content changed, and closed only after a complete snapshot.
* `embed` — vectors for new postings, in their own loop, so embedding never holds up fetching.
* `run` — the process (`wera crawler`) and one pass (`wera crawl once`).

Fetching and parsing are the watchlist's own (`ats_feeds.fetch_body` and `parse`), so every vendor
the watchlist reads, the crawler reads, with no change here. Shadow only: nothing user-facing reads
the corpus until M34, and `crawler.enabled` is off by default.
"""
