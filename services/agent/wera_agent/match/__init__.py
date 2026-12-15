"""The watchlist as "match the corpus" (M34, 9 Dec): fetch once, filter once, match many.

Until now each account's watchlist run fetched every board it watches, then parsed, collapsed,
filtered and stored every posting as its own row — about 3,500 an account, most of them hidden. The
crawler (M32) now reads every board once into the shared corpus, so an account's watchlist becomes
a question asked of it:

* `percolate` — which postings might suit which accounts: the postings past each account's watermark,
  reduced to their distinct titles and matched against every account's target titles at once (the
  filters' own word rule, near-miss rule and title meaning, in numpy), then cut by place and age. A
  superset: the decision stays with `filters.apply`.
* `run` — one account's pass: its candidates read as jobs, judged by `intake.judge` unchanged except
  that only what is kept and the near misses are saved (the rest stay in the corpus), each with its
  `posting_id`; jobs whose posting closed are closed; and the watermark moves on only after all that
  is saved. Also the account's mode (`matcher.mode`, or its own override) and the corpus re-match a
  change of titles or places makes.
* `queue` — who is next: `match_queue`, claimed with `FOR UPDATE SKIP LOCKED` like the crawler's boards.
* `worker` — `wera worker`: threads that claim accounts and run their passes.
* `compare` — `wera match compare` and the shadow mode's log: what the matcher finds against what the
  per-account fetch would have kept.

Behind `matcher.mode` (`legacy` by default), with a per-account override so one account can go first.
"""
