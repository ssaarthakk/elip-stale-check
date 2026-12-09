# Architecture

## Stack

- Python 3.12, managed with uv (default). Dependencies are pinned in `pyproject.toml` and `uv.lock`.
- Approved runtime dependencies: `playwright`, `httpx`, `anthropic`, `fastapi`, `uvicorn`, and `sqlite3` from the standard library. Nothing else without asking.
- Dev tools (default): ruff (format and lint), mypy (strict), vulture (unused code), pytest, poethepoet (tasks).
- Hosting: a Docker Compose project on a home server: the app image (`mcr.microsoft.com/playwright/python`) on port 7860 with no host ports, and `cloudflared` serving it at `https://elip.ssaarthakk.me` through a Cloudflare Tunnel.
- First-time setup also needs `uv run playwright install chromium`.

## Folder layout

```
stale_check/
  browser.py   load(url) -> Page; per-host throttle; private-URL block; fixture saver CLI
  sources.py   identify(url); api_verdict(); page_verdict(); closed phrases
  vision.py    ask(page, client) -> Verdict + token usage (Claude Haiku)
  score.py     stale_score(); needs_check()
  check.py     check(); fresh_or_check(); check_all(); SQLite helpers; CLI
  app.py       FastAPI: /stats, /check, /jobs/status, static files
web/index.html one page, no framework, no build step: the headline, the closed picks, "Try one" examples and the check box
scripts/audit.py, scripts/seed.py, scripts/eval.py
data/audit_picks.csv, data/labels.csv, data/jobs.db, data/shots/*.jpg, data/eval.json
Dockerfile   playwright base image, uv sync --locked --no-dev, runs as user 1000, who owns data/
tests/ with tests/fixtures/ (saved pages and API bodies) and tests/conftest.py
```

`data/` is committed: the demo and the Docker image run from it.

## How a check runs

```
url -> identify(url) -> source, job_id
    -> [1] api_verdict(source, job_id)       only Unstop has one today
    -> [2] browser.load(page_url)            always runs: the screenshot is the evidence
           page_verdict(source, page)        if step 1 gave no verdict
    -> [3] vision.ask(page)                  only if steps 1 and 2 gave no verdict
    -> Result saved to the checks table
```

The staleness score sits in front of this. `fresh_or_check(url)` returns the latest saved result when `needs_check(stale_score(...))` is false, and runs a new check otherwise. A job that was never checked always gets checked. `python -m stale_check.check --all` runs this decision over every row in `jobs`, prints one line per job and ends with `N checked, M fresh`.

Step records: `api` appears only when the source has an API rule and it answered. `page` always appears: its outcome is the page verdict, `undecided` when no rule matched, or `skipped` ("screenshot only") when the API had decided. `vision` appears only when steps 1 and 2 gave no verdict: its outcome is the answer, or `skipped` when `allow_vision` is false (the result is then unknown "undecided, vision skipped" with `step="page"`, so it does not count against the daily vision budget). An API verdict of any status, `unknown` included, decides; the page is then loaded for the screenshot only. `BlockedURL` from `browser.load` propagates and saves nothing.

Safety rule: a login wall, captcha, 401/403/429, 5xx, timeout or network error is `unknown`, never `closed` and never `open`.

## Contracts

### Page (`browser.py`)

```python
@dataclass(frozen=True)
class Page:
    status: int | None  # main document HTTP status; None on timeout or network error
    final_url: str  # URL after redirects
    text: str  # document.body.innerText, first 20000 characters
    html: str  # page.content()
    screenshot: Path | None  # full-page JPEG, quality 60, data/shots/<sha1 of url, 16 hex>.jpg
    viewport: bytes  # 1280x800 JPEG (quality 60) of the first screen, for vision; b"" on error
```

- `load(url: str, shot_dir: Path | None = Path("data/shots")) -> Page`. `shot_dir=None` takes no screenshot and no viewport image (`screenshot=None`, `viewport=b""`). A navigation timeout or network error returns `Page(None, url, "", "", None, b"")`. A page that navigates away during the snapshot (LinkedIn's 429 page redirects to its home page) keeps its status and final URL, with empty text and HTML and no screenshot.
- Chromium headless, viewport 1280x800, `USER_AGENT` is a current desktop Chrome on Windows string, `goto` with `wait_until="domcontentloaded"` and a 20 s timeout, then a 1.5 s wait.
- Throttle: `throttle(host, now=time.monotonic, sleep=time.sleep)` keeps at least 2 s between loads of one host, 5 s for `www.linkedin.com`. A module-level `dict[str, float]` (`next_allowed`) of next-allowed times behind a `threading.Lock`.
- `is_public(url) -> bool`: scheme is http or https, and every IP the host resolves to has `ip_address(...).is_global`. `load` raises `BlockedURL` when it is false. A `page.route("**/*")` handler aborts any request whose host is not public, so a redirect cannot reach a private address.
- Before the screenshots (so only when `shot_dir` is set), `outline_closed_phrases(page)` gives every element whose own text holds a phrase from `sources.CLOSED_PHRASES` the style `outline: 3px solid red`. `text` and `html` are read after that, so `html` carries the inline style.
- `python -m stale_check.browser <url> --save tests/fixtures/<name>` writes `<name>.html`, `<name>.txt` (the text) and `<name>.json` (`{"status", "final_url"}`). Tests build a `Page` from these with `load_fixture(name)` in `tests/conftest.py`.

### Verdict and Result

```python
Status = Literal["open", "closed", "unknown"]


@dataclass(frozen=True)
class Verdict:  # sources.py
    status: Status
    reason: str  # short, for people: "no longer accepting applications"
    confidence: float


@dataclass(frozen=True)
class Step:  # check.py
    step: Literal["api", "page", "vision"]
    outcome: Literal["open", "closed", "unknown", "undecided", "skipped"]
    detail: str
    ms: int


@dataclass(frozen=True)
class Result:  # check.py
    url: str
    source: str
    status: Status
    reason: str
    confidence: float
    step: Literal["api", "page", "vision"]  # the step that decided
    checked_at: str  # ISO 8601 UTC, seconds
    screenshot: str | None  # "shots/<file>.jpg", relative to data/
    steps: list[Step]
    ms: int
    cost_usd: float
```

Confidence (default): API answer 0.95, source-specific page rule 0.9, generic page rule 0.7, vision 0.6, unknown 0.0.

### `sources.py`

- `Source = Literal["linkedin", "instahyre", "unstop", "internshala", "foundit", "other"]`
- `identify(url) -> tuple[Source, str | None]` returns the source and job id.
  - LinkedIn: `linkedin.com/jobs/view/<slug>-<id>` or `/jobs/view/<id>`, or a `currentJobId=<id>` query. The id is the digits.
  - Instahyre: `instahyre.com/job-<id>-<slug>/`.
  - Unstop: `unstop.com/jobs/<slug>-<id>` or `unstop.com/internships/<slug>-<id>`, the id is the trailing digits. Both use the same API.
  - Internshala: `internshala.com/job/detail/<slug>` or `/internship/detail/<slug>`. The id is the trailing digits, glued to the company slug with no dash (`...-at-talentxo1796121493`). Tracking queries are ignored.
  - foundit: `foundit.in/job/<slug>-<id>`, the id is the trailing digits.
  - Anything else: `("other", None)`.
- `page_url(source, job_id, url) -> str`: LinkedIn loads `https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/<id>`; every other source loads the original URL.
- `api_verdict(source, job_id) -> Verdict | None` uses `httpx` with `browser.USER_AGENT`, a 15 s timeout and `browser.throttle`. Only Unstop has an API rule. `unstop_verdict(body, now)` is the pure part; 429, 401, 403 and 5xx, a network error and a body that is not JSON give unknown.
- `page_verdict(source, page) -> Verdict | None`, in this order:
  1. Blocked → unknown: `status` is None, 401, 403, 429 or 5xx; `final_url` contains `authwall`, `login`, `signin`, `checkpoint` or `captcha`; or the lowercased text contains "verify you are human", "unusual traffic", "are you a robot", "enable javascript and cookies" or "access denied".
  2. The source's own rule (table below).
  3. Generic rules: 404 or 410 → closed; `final_url` contains `?error=true`, `not_found=true` or `expJD=true` → closed; the lowercased text contains a `CLOSED_PHRASES` entry → closed; JobPosting JSON-LD present → open.
  4. Otherwise None (undecided, goes to vision).
- `CLOSED_PHRASES = ("no longer accepting applications", "no longer accepting", "position has been filled", "job has expired", "applications closed", "this job is closed")`
- `has_jobposting(html) -> bool`: some `<script type="application/ld+json">` block contains `"JobPosting"`.
- A missing Apply button never decides closed on its own. It goes to vision.

### Closed-job signals per source (verified by live fetches on Dec 6, 2026)

| Source | Rule | Trap |
|---|---|---|
| Instahyre | A 404, or a redirect to `/search-jobs` (what a bogus id does: HTTP 200 and the search page) → unknown "job not found". "no longer accepting applications" in the text and no JobPosting JSON-LD → closed. JobPosting JSON-LD and no such text → open. Anything else → generic rules | Its search API returned only open jobs on Dec 6, but a closed job (Chevron, id 492197) keeps its page, with the Apply button and the closed text. Its JSON-LD block has no JobPosting |
| LinkedIn (guest `jobPosting/<id>`) | `closed-job` in the HTML or "no longer accepting applications" in the text → closed. 404 → closed ("deleted"). An `apply-link` tracking name in the HTML (the Apply button) → open. The job card (`top-card-layout__title`) with neither marker → closed "no apply button on the job card" (0.7); the Thermo Fisher pick looks like this. No job card → generic rules | 429 after about 3 fast requests → unknown. Throttle |
| Unstop (`GET https://unstop.com/api/public/competition/<id>`) | In the body, `data.competition.status == "FINISHED"` → closed "registration finished"; `data.competition.regnRequirements.remain_days == "Ended"` → closed "registration ended"; `data.competition.regnRequirements.end_regn_dt` (ISO 8601 with offset) before now → closed "deadline passed". Otherwise open. A body of another shape → unknown "unexpected response" | `regn_open` stays 1 after close. A bogus id returns HTTP 200 with `data.status_code == 404` and `data.competition == null` → unknown "unknown job id". Its listing API (`/api/public/opportunity/search-result`) still shows `status: LIVE` for jobs whose deadline passed |
| Internshala (`job/detail/...`, `internship/detail/...`) | "applications are closed for this job" in the text → closed "applications closed". JobPosting JSON-LD → open. Anything else → generic rules | A closed page keeps HTTP 200 and its Apply button, now `disabled` and with no JobPosting JSON-LD. The company careers page shows "Applications Closed" per job, but only the detail page is checked |
| foundit (`job/<slug>-<id>`) | No rule. Akamai answers headless Chrome with HTTP 403 "Access Denied" for open and closed jobs alike, so the blocked rule gives unknown "blocked (HTTP 403)" | Search snippets show "This job is no longer accepting applications" on closed jobs, but a real browser session never sees it. Don't read foundit through any other route |
| Other hosts | Generic rules, then vision | Indeed and Wellfound bot walls → unknown |

### Vision (`vision.py`)

- `ask(page, client: anthropic.Anthropic | None) -> tuple[Verdict, int, int]`, returning the verdict, input tokens and output tokens.
- Model `claude-haiku-5-5` through the official `anthropic` SDK. Structured output (`output_config.format`) with the schema `{status: "open"|"closed"|"unknown", evidence_text: string, reason: string}`, and `effort: "low"`. Read the claude-api skill before writing it.
- Input: the viewport JPEG plus the first 3000 characters of `page.text`.
- Prompt: "Is this job posting still accepting applications? Answer unknown if the page is a login wall, captcha, or error."
- `client is None` (no API key) → `Verdict("unknown", "vision unavailable", 0.0)`, 0, 0.
- The answer's `status` and `reason` become the verdict. Confidence is 0.6 for open and closed, 0.0 for unknown. An answer that is not JSON, or has a `status` outside the enum or no string `reason`, gives `Verdict("unknown", ...)` with the real token counts. `evidence_text` is in the schema so the model must quote the page, but it is not saved. An API error from the SDK (which already retries) propagates to the caller.
- Cost: `cost_usd(input_tokens, output_tokens)` = `input_tokens * 0.10 / 1e6 + output_tokens * 0.50 / 1e6` dollars.
- `python -m stale_check.vision --measure <jpg>` sends the JPEG plus 3000 characters of filler text to `count_tokens` and prints the input tokens and the cost per check, assuming 200 output tokens (`ASSUMED_OUTPUT_TOKENS`). It needs credentials for the SDK in the shell.

### Staleness score (`score.py`)

```
stale_score = 1 - exp(-rate * hours_since_check)
              x 1.5 if the posting is older than 14 days or has 100+ applicants, capped at 1.0
              = 1.0 if never checked
needs_check = stale_score > 0.1
```

`stale_score(source, hours_since_check, posting_age_days, applicants)` takes `None` for an unknown age or applicant count, which adds no factor. `fresh_or_check(url, db, client, allow_vision)` reads `posted_at` and `applicants` from the job's `jobs` row, if there is one, and the age of the latest check from `checks`.

`RATE_PER_HOUR = {"linkedin": 0.02, "internshala": 0.02}`, every other source 0.01 (default). So LinkedIn and Internshala are rechecked after about 5 hours and other sources after about 10.5 hours.

### SQLite (`data/jobs.db`)

```sql
CREATE TABLE IF NOT EXISTS jobs (
  url TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT, company TEXT, location TEXT,
  posted_at TEXT, applicants INTEGER, elip_pick INTEGER NOT NULL DEFAULT 0, label TEXT
);
CREATE TABLE IF NOT EXISTS checks (
  id INTEGER PRIMARY KEY, url TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
  confidence REAL NOT NULL, step TEXT NOT NULL, checked_at TEXT NOT NULL, screenshot TEXT,
  steps_json TEXT NOT NULL, ms INTEGER NOT NULL, cost_usd REAL NOT NULL
);
```

`check.py` owns the helpers: `connect(path=Path("data/jobs.db"))` (creates the tables), `save(db, result)`, `latest(db, url) -> Result | None`.

### Seeding (`scripts/seed.py`)

`python -m scripts.seed` fills `jobs` with about 105 real listings through one `httpx.Client` (`browser.USER_AGENT`, 15 s timeout). Every request waits on `browser.throttle`, and a non-2xx answer raises. A listing of another shape raises `ValueError`. `save` upserts by url and never touches `elip_pick` or `label`; `source` comes from `identify`. Verified on Dec 6, 2026.

| Source | Request | Fields |
|---|---|---|
| LinkedIn | `GET https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=<kw>&location=India&start=0` returns HTML with 10 `<li>` cards per `start`, one request per keyword (software engineer intern, react native, python developer, full stack developer) | url `https://www.linkedin.com/jobs/view/<id>` with `<id>` from `urn:li:jobPosting:<id>`; title `base-search-card__title`; company `base-search-card__subtitle`; location `job-search-card__location`; `posted_at` is the `<time datetime>` date (no time of day) |
| Unstop | `GET https://unstop.com/api/public/opportunity/search-result?opportunity=jobs&per_page=15&page=<n>` for pages 1 and 400 (page 400 holds jobs about two months old that still say `LIVE`) | `data.data[]`: url `seo_url`; `title`; company `organisation.name`; location the `locations[].city` values joined, else `region`; `posted_at` from `approved_date` (`2026-12-06 17:10:12 GMT+0530`), stored as UTC; `applicants` is `registerCount` |
| Instahyre | `GET https://www.instahyre.com/api/v1/job_search?job_type=0&company_size=0` returns 35 jobs and ignores `limit` | `objects[]`: url `public_url`; `title`; company `employer.company_name`; `locations`. No posted date and no applicant count, so both stay empty |

### Labels and eval (`scripts/eval.py`)

Eval covers only seeded jobs (`elip_pick = 0`) that have a check and a label. The Elip picks are reported apart (in `/stats`, which does not read `eval.json`), so hand-picked closed jobs don't inflate the stale share. Each job counts once, with its latest check.

- `python -m scripts.eval --export` writes `data/labels.csv` with `url,title,company,screenshot,label` for every seeded job that has a check. `label` is empty and the checker's verdict is never written, so the labels stay unbiased. It refuses to overwrite an existing file, so hand-filled labels are never lost: move the old file first.
- Sarthak fills `label` with `open` or `closed` from the screenshot and the live page. Blank means skip and leaves the job's label as it is. Any other label, or a url not in `jobs`, raises `ValueError`.
- `python -m scripts.eval` imports the labels into `jobs.label`, prints the confusion matrix and the numbers below, and writes them to `data/eval.json`. With no labelled job it raises `ValueError`.

```json
{"labelled": 80,
 "confusion": {"open": {"open": 0, "closed": 0, "unknown": 0}, "closed": {"open": 0, "closed": 0, "unknown": 0}},
 "false_closed_rate": 0.0, "unknown_rate": 0.0, "stale_share": 0.0,
 "mean_check_ms": 0.0, "cost_per_1000_checks_usd": 0.0}
```

`false_closed_rate` is closed verdicts among jobs labelled open. `unknown_rate` is unknown verdicts among all labelled jobs. `stale_share` is jobs labelled closed among all labelled jobs. Cost per 1000 is the mean `cost_usd` of the checks times 1000. A rate whose group is empty is 0.0.

### HTTP API (`app.py`)

- `create_app(data_dir, client)` builds the app; `app = create_app(Path("data"), check.make_client())` is what uvicorn runs. Every request opens its own SQLite connection (the endpoints run in a thread pool). Request bodies are dataclasses.
- `GET /shots/<file>` serves `data/shots/`. `GET /` serves `web/` (so `web/index.html`), mounted last so the API routes win.
- `GET /stats` counts the `elip_pick` jobs from their `label` and their latest check. It does not read `data/eval.json`. `marked_closed` splits the labelled-closed picks the checker marked closed by the step that decided. `closed_picks` lists the labelled-closed picks by company, with `status`, `reason` and `screenshot_url` from the latest check (all `null` when never checked).

```json
{"picks": 20, "labelled_closed": 9, "marked_closed": {"api": 2, "page": 6, "vision": 0},
 "left_unknown": 1, "labelled_open": 11, "open_marked_closed": 0,
 "closed_picks": [{"company": "Agoda", "source": "unstop", "status": "closed",
                   "reason": "registration finished", "screenshot_url": "/shots/dd37dbc4a192e7eb.jpg"}]}
```

- The page builds its headline from `/stats`. A step with 0 jobs is left out of the sentence. An unknown pick is named by its source and reason, with "rate limited (429)" shortened to "rate limit". A check result names the steps "1. Job board API", "2. Page rules" and "3. AI vision (Claude Haiku)" and marks the one that decided. The "Try one" buttons check an Unstop job (the API decides), an Instahyre job (the page rules decide) and `https://careers.zerodha.com/` (the rules can't decide, so vision does).
- `POST /check {"url": "..."}` returns the `Result` as JSON. It always runs a fresh check.
  - A non-public or non-http URL → 400 `{"error": "url not allowed"}`.
  - The 6th check from one client IP within 60 s → 429 `{"error": "too many checks, try again in a minute"}`. Client IP is the first `X-Forwarded-For` value, else `request.client.host`.
  - Vision runs only while fewer than 500 checks with `step = "vision"` were saved today (UTC).
- `POST /jobs/status {"jobs": [{"stable_job_id": "...", "apply_url": "..."}]}` (at most 50, else 400) uses `fresh_or_check` and returns Elip's contract:

```json
{"<stable_job_id>": {"not_accepting": true, "confidence": 0.9, "reason": "no longer accepting applications",
                     "checked_at": "2026-12-08T10:00:00Z", "evidence_url": "/shots/ab12cd34ef56ab78.jpg"}}
```

  `not_accepting` is `true` for closed, `false` for open, and `null` for unknown. Fresh checks count against the same per-IP limit; past it, a job returns `null` with reason "not checked: rate limit". A non-public `apply_url` returns `null` with reason "url not allowed". Saved results that are still fresh never count against the limit.
- Endpoints are plain `def` functions, so FastAPI runs them in its thread pool and the sync Playwright API works.
