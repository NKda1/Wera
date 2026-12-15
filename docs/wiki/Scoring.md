# Scoring

A fit score says how well one job matches the person's CV, with evidence they can check. **The model returns sub-scores and quotes; the total is computed in code** from the person's weights, so changing a weight re-ranks everything at once and costs nothing (MATCH-04).

Code: `wera_agent/nodes/fit.py`, `wera_agent/domain/scoring.py`, `wera_agent/graphs/intake.py:judge`, `wera_agent/llm/gateway.py`, `wera_agent/llm/pricing.py`.

## What a score is made of

| Part | From | Range |
|---|---|---|
| `core` | model, with a quoted line from the job and the CV bullet ids it matches | 0–10 |
| `adjacent` | model, same | 0–10 |
| `experience` | model, same | 0–10 |
| `eligibility` | model: working pattern, seniority, stated requirements the person can't meet. **Not location**, which is the hard filter's job | 0–10 |
| `freshness` | code, from `postedAt`: 10 if ≤ 2 days, 7 if ≤ 7, 4 if ≤ 14, else 1 (unknown dates score 1) | 0–10 |

The total (`scoring.fit_total`):

```
total = Σ weight × part, with the weights normalised to sum to 1, rounded half-up to one decimal
```

Weights live in `config/wera.yaml` (`weights:` core 0.35, adjacent 0.20, experience 0.20, eligibility 0.15, freshness 0.10). The same freshness table drives the Jobs screen's urgency groups, so a header can't contradict a score.

**Rough-only.** A job judged on less than the ad — a job API's 270–500-character summary (`description_status: partial`) or nothing (`missing`) — is capped at **6.5** (`scoring.ROUGH_CAP`), whatever it scores.

### Keywords and the extract tier

Each scored job also gets `keywords.extract`, which feeds the ATS check and Upskills. It runs beside the score when a call slot is free, and is reused from the last fit report while the posting's text is unchanged (`EXTRACT_VERSION` 2). The prompt is the job ad alone.

Since 9 Dec (SPEC 3.58) it has **a tier of its own, `extract`** (`models.extract` in `config/wera.yaml`, not in Settings): `google/gemini-2.5-flash-lite`, falling back to `qwen/qwen3.7-flash` (`fallbacks.extract`), `max_tokens` 1,500, reasoning off. On qwen3.7-flash, served only by Alibaba, it had become the call every scored job waited on: p50 3.1 s, p95 7.1 s over 464 calls, against 0.9 s for `fit.score` on Wafer. Golden set, keyword recall and median seconds per ad:

| Model | Keyword recall | Median s/ad | Note |
|---|---|---|---|
| qwen3.7-flash (before) | 87–88% | 3.6 | |
| qwen3.8-27b | 95–96% | 2.8–3.0 | twice the cost |
| mistral-small | 93.9% | 7.8 | |
| **gemini-2.5-flash-lite** (now) | **96.7%** | **2.4** | about $0.35 per 1,000 calls |

## The two scoring tasks

`fit.judge_for` picks the task per job:

| Task | When | Tier and model (`config/wera.yaml`) | Max tokens |
|---|---|---|---|
| `fit.score` | The job has its full ad | scoring: `qwen/qwen3.8-27b` | 1,200, reasoning off |
| `fit.rough` | Rough-only job (summary or nothing) | fast: `qwen/qwen3.7-flash` | 1,200, reasoning off |
| `keywords.extract` (beside either) | Every scored job whose text changed | extract: `google/gemini-2.5-flash-lite` | 1,500, reasoning off |

Both use the same prompt. Since M29 (SPEC 3.52) the prompt asks for quotes of at most 12 words, at most 2 bullet ids an axis and a reason under 140 characters, and the ad is cut to `job_description_limit` (6,000 characters) for the score; `keywords.extract` still reads all of it. Reasoning has been off since 14 Nov: on the golden set it was cheaper and agreed more often.

Measured on the golden set after M29: agreement within ±1.5 of the hand scores 55%, the same side of the fit bar on 18 of 20 ads, p50 0.5–0.6 s, about $0.70 per 1,000 calls. Rough jobs cost $0.055–0.063 per 1,000 on the fast tier. See [Evals](Evals.md).

## The rubric version

`fit.RUBRIC` (now `"2026-11-18"`) is stored with each score's evidence. **Bump it when the prompt changes what a score means**: every stored score becomes stale and is re-scored by the next rescore pass, with its keywords reused. Don't bump it for wording that doesn't change meaning — a bump re-scores everything once, against the daily limit.

## The score cache (COST-04)

A job is never scored twice for the same reason. `fit.cached_evidence` returns a stored score only when all of these still hold:

| Part of the key | What it is | Changes when |
|---|---|---|
| CV | `cv_hash` = `scoring_fingerprint(cv)`: SHA-256 of the rubric plus exactly the CV text the prompt is given (`cv_text(cv, home=False)`). Falls back to `cv_version` for scores written before 18 Nov | A skill, bullet or skill level changes. A renamed alias or a note doesn't |
| Model | The scoring model, or the fast model for a rough job (`fit.current_model`) | The tier's model changes in Settings |
| Job | `job_hash`: title, company, raw location, remote mode, description and description status | The posting's text changes. A new `lastSeen` doesn't |
| Rubric | `RUBRIC` in the stored evidence | The rubric is bumped |

The row is `fit_reports` (`evidence`, `model`, `cv_version`, `cv_hash`, `job_hash`, `created_at`); totals are never stored there. `analytics.fit_totals` copies totals in after each scoring pass for SQL readers, stamped `refreshed_at`.

When the CV is saved, a rescore pass (scope `cv`) re-scores the jobs the person is acting on, then the board, then fit-hidden jobs, within the day's limit and the week's budget (SPEC 3.49). `wera jobs rescore` does the same from the command line.

## What gets scored, and in what order

`intake.judge` scores what `Store.jobs_needing_score` returns — every job whose score is missing or stale — best first after the embedding pre-filter. A search scores only the jobs it just read (`only_these`). Six jobs are scored at once (`scoring_workers`); on SQLite, one at a time. A job past the day's limit is stored `new` with no score and counted in `awaitingScore`, never shown with a placeholder.

Jobs scored under the **fit bar** (`surface.min_fit`, 4) are hidden with their score as the reason; "Unhide" brings one back. `wera jobs fit-bar --apply` applies the bar to jobs scored before it existed.

The shortlist's order can move by up to ±1.0 point from the person's past decisions (MATCH-12, `learnedRanking` in Settings). The total itself never changes; the card says why it moved.

## The daily limit (MATCH-05)

`max_scored_per_day` (100) jobs reach `fit.score` or `fit.rough` in **any 24 hours**, across every run and button.

- Counted from `llm_calls` (task in `fit.SCORE_TASKS`, first attempts only), from the later of 24 hours ago and the last "Clear jobs" reset. A retry is the same job.
- When it is spent, scoring stops and says when the next slot frees ("the next frees at 14:05").
- Settings can switch it off (`dailyScoreLimit`); the weekly budget then stops scoring.
- A person's own "Read the full ad" counts towards it and is refused when it is spent. A pasted ad on approving a summary-only job counts but isn't refused, since it belongs to a pack they asked for.

## The weekly budget (COST-01)

Every model call, not only scoring, is checked against the account's budget **before anything is sent** (`gateway._structured` → `pricing.budget`).

- The week is the last 7 days of `llm_calls.cost_usd`, committed and pending.
- `weekly_budget_usd: 1.5` in `config/wera.yaml` (M31; it was 5, which allowed ~$21.70 a month against a ~£10 price). The model's own default is still 5, so a config without the key gets $5. The person can change theirs in Settings (`weeklyBudgetUsd`). **Hosted (`WERA_HOSTED=true`), a saved budget is capped at $1.50**, the platform's figure, unless the account is an admin (`gateway.weekly_limit`, also used by `Store._assert_budget`).
- The demo's starting spend is 37% of the budget (as $1.84 was of $5), so a demo doesn't open with its budget used up.
- Warned at 80% (COST-02), refused at 100% with `BUDGET_REACHED`.
- With six scores in flight, the budget can be overshot by up to five calls.
- A call's cost is OpenRouter's own figure when it reports one; otherwise the price table in `config/wera.yaml` (`prices:`). An unlisted model is charged at the deliberately high `default`.

Spend has a third cap outside WERA: the per-key credit limit on the OpenRouter key itself. When that is spent, OpenRouter answers 403 "Key limit exceeded" and WERA reports `LLM_KEY_LIMIT` — see [Runbooks](Runbooks.md#openrouter-key-limit).

## Provider routing

`gateway.make_chat` builds each call (LangChain `ChatOpenAI` pointed at OpenRouter, temperature 0) with OpenRouter options in `extra_body`:

- `provider.data_collection: deny` on every call: no provider that trains on prompts.
- `provider.order` from `providers:` in `config/wera.yaml`. For `qwen/qwen3.8-27b` it is `[wafer, tenstorrent, nebius]`, chosen from 1,509 archived calls, with `allow_fallbacks` so any other host can still answer. A host that sent a runaway reply is skipped on the retry (`ignore`).
- `reasoning` from the task (`off` must be sent explicitly).
- A `trace` block (trace id, parent span, task, environment) so OpenRouter's broadcast record joins the call's own span in Logfire.

Failure handling, in order: a cut-off reply is retried once with double the room; a reply that fails Pydantic validation is retried once with the errors carried back; a transport error is retried `llm_max_retries` (1) times, then the tier's fallback models (`fallbacks:`; scoring falls back to `qwen/qwen3.7-flash`). Each call times out at `llm_timeout_seconds` (180); one task, across every attempt, stops at 300 s. Provider errors become WERA's own codes (`LLM_AUTH_FAILED`, `LLM_KEY_LIMIT`, `LLM_QUOTA`, `LLM_RATE_LIMITED`, `LLM_TIMEOUT`, `LLM_TRUNCATED`, `LLM_BAD_OUTPUT`, `LLM_UPSTREAM`); no provider body is passed through. A run stops scoring at the first account-level failure (auth, key limit, quota, budget, rate).

**Before changing a model id, run the golden eval** against it: `uv run wera eval --model <id>`.
