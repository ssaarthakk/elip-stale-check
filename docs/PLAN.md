# Elip stale-job checker: plan

## Project

Elip (tryelip.ai, YC W25) is an AI job agent. Each morning it sends every user about 10 job picks with a green "Live job (estimated)" dot. In Sarthak's audit, 5 of 20 picks were already closed at the source, and Elip showed all 5 as live: Salesforce, Chevron and GoKwik on Instahyre, plus Weskill and examduo.ai. Weskill closed about 7 hours after it was posted.

The founder, Gaurav, said a small fix for stale jobs is welcome. Decisions come by email by 20 Dec, so the link should go out around Dec 12 to 14. The deliverable is a public GitHub repo plus a live demo, where Gaurav sees the problem and the fix in under a minute.

The fix: a staleness score decides which jobs need a fresh check. A check loads the job in headless Chrome, takes a screenshot as evidence, and reads the page with per-source rules. Claude Haiku looks at the screenshot only when the rules can't decide. A blocked page (login wall, captcha, 429) is "unknown", never "closed". The output drops into the one Elip field the badge depends on, `not_accepting`.

Out of scope: ATS board APIs (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Workable), dedicated Indeed, Wellfound and Naukri rules, and fitting the score's rates from data. The README lists them as next steps.

Stays private: the README describes only Elip's visible contract (`POST /api/v1/jobs/status` and `not_accepting`), no other Elip internals. Nothing is sent to Gaurav by an agent; Sarthak sends the link himself. Agents never create an online account, repo or Space, and never push.

Background (read-only): `C:\NoCodeHere\job-hunt\data\elip_audit\notes.md` and `elip_audit.html`. Contracts, file layout and per-source signals are in `docs/ARCHITECTURE.md`.

## Phase 1: The checker

- [x] **Browser loader**: `browser.load(url)` opens a page in headless Chrome and returns a `Page` with a screenshot
  - Touches: `stale_check/browser.py`, `tests/test_browser.py`, `tests/conftest.py`; delete `tests/test_package.py`
  - Builds on: nothing
  - Done when:
    - Loading a local fixture page served on `127.0.0.1` with `is_public` patched to allow it returns `status=200`, its text, its HTML and a JPEG at `data/shots/<16 hex>.jpg` (use `tmp_path` as `shot_dir` in tests)
    - A page whose text contains "No longer accepting applications" gets a red outline on that element before the screenshot (assert the element's computed outline)
    - `load("http://127.0.0.1/")`, `load("http://10.0.0.1/")` and `load("file:///etc/passwd")` raise `BlockedURL` with the real `is_public`
    - Two loads of one host are at least 2 s apart (test `throttle` with a fake clock, not real sleeps); `www.linkedin.com` waits 5 s
    - A navigation timeout returns `Page(status=None, text="", html="", screenshot=None, viewport=b"")`
    - `python -m stale_check.browser <url> --save tests/fixtures/x` writes `x.html`, `x.txt`, `x.json`; `load_fixture("x")` in `conftest.py` rebuilds the `Page`
  - Not in this feature: any source rule

- [x] **Blocked and generic rules plus LinkedIn**: `identify`, `page_url`, `page_verdict` with the blocked rules, the generic rules and the LinkedIn rule
  - Touches: `stale_check/sources.py`, `tests/test_sources.py`, `tests/fixtures/linkedin_*`
  - Builds on: Browser loader
  - Done when:
    - `identify("https://www.linkedin.com/jobs/view/react-dev-at-x-4012345678")` → `("linkedin", "4012345678")`; `identify("https://example.com/careers/1")` → `("other", None)`
    - `page_url("linkedin", "4012345678", ...)` → `https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4012345678`
    - Saved real LinkedIn guest pages: closed → closed "no longer accepting applications"; open → open; a 404 → closed "deleted"; a 429 → unknown "rate limited (429)"
    - Status None, 403, 503, a `final_url` with `authwall`, or text "verify you are human" → unknown
    - On an `other` page: 410 → closed; `final_url` ending `?error=true` → closed; text "This position has been filled" → closed; JobPosting JSON-LD → open (0.7); none of these → None
  - Not in this feature: Instahyre, Unstop, Internshala, foundit

- [x] **Instahyre and Unstop rules**
  - Touches: `stale_check/sources.py`, `tests/test_sources.py`, `tests/fixtures/instahyre_*`, `tests/fixtures/unstop_*.json`
  - Builds on: Blocked and generic rules
  - Done when:
    - `identify` handles `instahyre.com/job-<id>-<slug>/` and `unstop.com/jobs/<slug>-<id>`
    - Saved real Instahyre pages (the closed one is the Chevron pick from Sarthak's Elip picks, since the search API returns only open jobs): closed → closed; open → open; a bogus id (redirect to `/search-jobs`) and a 404 → unknown
    - Saved real Unstop API bodies: finished → closed; `remain_days == "Ended"` with `regn_open: 1` → closed; a past `end_regn_dt` → closed; open → open; a bogus id (HTTP 200, `status_code: 404` in the body) → unknown "unknown job id". The exact JSON paths are recorded in `docs/ARCHITECTURE.md`
    - `api_verdict` returns None for every source except Unstop
    - Tests pass the API body to a pure function; only `api_verdict` touches the network
  - Not in this feature: the pipeline

- [x] **Internshala and foundit rules**
  - Touches: `stale_check/sources.py`, `tests/test_sources.py`, `tests/fixtures/internshala_*`, `tests/fixtures/foundit_*`, `docs/ARCHITECTURE.md`
  - Builds on: Blocked and generic rules
  - Done when:
    - For each site, one live closed and one live open posting are saved with the fixture saver, and the marker that tells them apart is recorded in the signals table in `docs/ARCHITECTURE.md`
    - `identify` handles both URL shapes; the closed fixture → closed and the open fixture → open
    - If a site blocks headless Chrome, its fixture shows that and the test asserts unknown, and the signals table says so
  - Not in this feature: seeding listings

- [x] **Vision fallback**: `vision.ask(page, client)` asks Claude Haiku when the rules can't decide
  - Touches: `stale_check/vision.py`, `tests/test_vision.py`
  - Builds on: Browser loader
  - Done when:
    - With a fake client returning `{"status": "closed", "evidence_text": "Applications closed", "reason": "banner says applications closed"}`, `ask` returns `Verdict("closed", "banner says applications closed", 0.6)` plus the fake's token counts
    - The request sent to the fake uses model `claude-haiku-5-5`, `effort: "low"`, the JSON schema from ARCHITECTURE, one image block (the viewport JPEG) and at most 3000 characters of text
    - `client=None` → `Verdict("unknown", "vision unavailable", 0.0)`, 0, 0
    - `python -m stale_check.vision --measure <jpg>` prints the input token count from `count_tokens` and the cost per check (needs `ANTHROPIC_API_KEY` in the shell)
  - Not in this feature: deciding when vision runs

- [x] **Pipeline, cache and CLI**: `check(url, db, client, allow_vision)` runs the three steps and saves the result
  - Touches: `stale_check/check.py`, `tests/test_check.py`
  - Builds on: all features above
  - Done when (tests use a fake `load`, fake `api_verdict` and fake vision, and an in-memory SQLite db):
    - An Unstop job whose API says finished → `status="closed"`, `step="api"`, and the page still loads for the screenshot
    - A LinkedIn closed page → `step="page"`, `confidence=0.9`, `screenshot="shots/<file>.jpg"`
    - An undecided page → vision is called and its cost is saved; with `allow_vision=False` → unknown "undecided, vision skipped" and a `skipped` step
    - `BlockedURL` from `load` propagates to the caller
    - Every call writes one `checks` row; `latest(db, url)` returns it as a `Result`
    - `python -m stale_check.check <url> [--no-vision]` prints the `Result` as JSON
  - Not in this feature: the staleness score

- [x] **Audit picks file** (needs a person): collect the 20 Elip pick URLs into `data/audit_picks.csv`
  - Touches: `data/audit_picks.csv`
  - Builds on: nothing
  - Done when:
    - The agent reads the picks read-only from Sarthak's Elip inbox in the Windows Chrome only (`list_connected_browsers`, then `select_browser` on the Windows one; if none is connected, stop and ask). It clicks nothing that changes anything in Elip
    - The file has 20 rows with the columns `company,source,apply_url,label`. Sarthak confirms each `label` (open or closed, as of today) before it is saved
    - The examduo.ai row settles its source (the plan said foundit, the review doc said LinkedIn)
  - Not in this feature: running the checker

- [x] **Audit script**: `scripts/audit.py` checks every pick and proves the 5 misses are caught
  - Touches: `scripts/audit.py`, `tests/test_audit.py`
  - Builds on: Pipeline, Audit picks file
  - Done when:
    - It upserts each pick into `jobs` with `elip_pick=1` and its label, runs `check` on it, and prints a table: company, label, verdict, reason
    - It prints `closed caught: X/N` (N = the `label=closed` picks, 9 as of 6 Dec) and `open marked closed: Y`, and exits 0 only when every `label=closed` pick is closed and no `label=open` pick is closed (tested on a fake check)
  - Not in this feature: seeding other jobs

- [x] **LinkedIn job card without an Apply button**: the Thermo Fisher pick's guest page has the job card but neither `closed-job` nor `apply-link`, so the audit missed it and Haiku called it a login wall
  - Touches: `stale_check/sources.py`, `tests/test_sources.py`, `tests/fixtures/linkedin_no_apply.*`, `docs/ARCHITECTURE.md`
  - Builds on: Blocked and generic rules plus LinkedIn
  - Done when:
    - The saved Thermo Fisher guest page → closed "no apply button on the job card" (0.7)
    - A LinkedIn page without the job card (`top-card-layout__title`) stays undecided, so an empty or half-loaded page is never closed
  - Not in this feature: other LinkedIn page types

**Gate:** `uv run poe check` passes and `uv run python -m scripts.audit` exits 0. Needs the audit picks file confirmed by Sarthak.

## Phase 2: Score and evidence

- [x] **Staleness score**: `stale_score` and `needs_check` in `score.py`, and `fresh_or_check` in `check.py`
  - Touches: `stale_check/score.py`, `stale_check/check.py`, `tests/test_score.py`, `tests/test_check.py`
  - Builds on: Pipeline
  - Done when:
    - `stale_score("linkedin", None, 1, 10) == 1.0`
    - `stale_score("linkedin", 2, 1, 10)` ≈ 0.0392 → `needs_check` is false; `stale_score("linkedin", 6, 1, 10)` ≈ 0.113 → true
    - `stale_score("unstop", 6, 20, 10)` ≈ 0.087 (0.0582 × 1.5); `applicants=150` gives the same ×1.5; the result never goes above 1.0
    - `fresh_or_check` returns the saved result without calling `check` when `needs_check` is false, and calls `check` when it is true or the job was never checked
  - Not in this feature: fitting rates from data

- [x] **Seed jobs**: `scripts/seed.py` collects about 100 real jobs into `jobs`
  - Touches: `scripts/seed.py`, `tests/test_seed.py`, `tests/fixtures/seed_*`
  - Builds on: Pipeline (for `connect` and `identify`)
  - Done when:
    - LinkedIn guest search (`https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=<kw>&location=India&start=<n>`) gives about 40 jobs with title, company, location and `posted_at` from `<time datetime>`
    - Unstop's and Instahyre's public listing APIs give about 30 jobs each. Find each endpoint from the site's own network calls and record it in `docs/ARCHITECTURE.md`
    - Keywords: "software engineer intern", "react native", "python developer", "full stack developer". Ages are mixed and include jobs over a week old
    - Each parser is tested on a saved listing fixture; requests go through the same per-host throttle
    - Running it twice adds no duplicate rows (url is the primary key)
  - Not in this feature: Internshala, foundit or Wellfound listings

- [x] **Check all**: `python -m stale_check.check --all` runs `fresh_or_check` on every job in `jobs` and prints progress
  - Touches: `stale_check/check.py`, `tests/test_check.py`
  - Builds on: Staleness score, Seed jobs
  - Done when: with 3 jobs, one checked an hour ago, it checks only the other 2 (fake `check`) and prints `2 checked, 1 fresh`
  - Not in this feature: labels

- [x] **Labels and eval** (labels need a person): `scripts/eval.py`
  - Touches: `scripts/eval.py`, `tests/test_eval.py`, `data/labels.csv`, `data/eval.json`
  - Builds on: Check all
  - Done when:
    - `eval.py --export` writes `data/labels.csv` with `url,title,company,screenshot,label` and an empty label column. It never shows the checker's verdict, so the labels stay unbiased
    - Sarthak fills `label` with open or closed (blank means skip)
    - `eval.py` imports the labels into `jobs.label`, prints the confusion matrix (rows: labelled open or closed; columns: verdict open, closed or unknown), the false-closed rate (closed verdicts among labelled open), the unknown rate, the stale share (labelled closed among labelled), the mean check time in ms and the cost per 1000 checks, and writes them to `data/eval.json`
    - Tested on a 4-job in-memory db with known numbers
  - Not in this feature: the demo page

**Gate:** `uv run poe check` passes and `uv run python scripts/eval.py` shows false-closed = 0 and unknown under 15%. Needs Sarthak's labels.

## Phase 3: Demo and ship

- [x] **API**: `app.py` with `/search`, `/stats`, `/check`, `/jobs/status` and static files, as specified in `docs/ARCHITECTURE.md`
  - Touches: `stale_check/app.py`, `tests/test_app.py`
  - Builds on: Staleness score, Labels and eval
  - Done when (FastAPI `TestClient`, fake `check`):
    - `GET /search?q=react native` returns only jobs whose title, company or location matches both words; `q=""` puts `elip_pick` jobs first
    - `POST /check {"url": "http://127.0.0.1/"}` → 400 `{"error": "url not allowed"}`
    - The 6th `POST /check` from one IP within 60 s → 429 `{"error": "too many checks, try again in a minute"}`
    - With 500 vision checks saved today, `/check` calls `check` with `allow_vision=False`
    - `POST /jobs/status` maps closed → `not_accepting: true`, open → `false`, unknown → `null`, with `evidence_url` `/shots/<file>.jpg`; 51 jobs → 400
  - Not in this feature: the HTML page

- [x] **Demo page**: `web/index.html`, one file, no framework
  - Touches: `web/index.html`, `tests/test_app.py`
  - Builds on: API
  - Done when:
    - The top banner reads "Of N jobs, X% were closed at the source. Elip showed all 5 of Sarthak's closed picks as live." with N and X from `/stats`
    - The search box lists results. Each row shows a grey "Live (estimated)" badge (what a plain aggregator shows), the checker's verdict badge (green open, red closed, grey unknown "checked Xh ago"), the reason and a screenshot thumbnail that opens full size. Only `elip_pick` rows carry an "Elip showed this as live" tag
    - The "Check any job URL" box calls `/check` and lists each step (api, page, vision) with its outcome and ms
    - A stats panel shows the stale share, false-closed rate, mean check time and cost per 1000 checks
    - Search results and a running check show skeleton rows while loading; errors show the API's `error` text
    - `GET /` returns the page (test)
  - Not in this feature: deployment

- [x] **Dockerfile and README**
  - Touches: `Dockerfile`, `README.md`
  - Builds on: Demo page
  - Done when:
    - `Dockerfile` starts `FROM mcr.microsoft.com/playwright/python:v1.65.3-noble` (matching the pinned `playwright`), installs with `uv sync --locked --no-dev`, copies `data/`, and runs `uvicorn stale_check.app:app --host 0.0.0.0 --port 7860`
    - The README has the Hugging Face front matter (`sdk: docker`, `app_port: 7860`) at the top, the 5 of 20 table, the pipeline diagram, the cost per check, "Drop-in: `POST /jobs/status` returns `not_accepting`", the limits (Indeed, Wellfound and LinkedIn throttling give unknown), next steps (ATS APIs, fitting the rates from data), and credits (career-ops `liveness-api.mjs`, JobNavigator `still_open.py`, python-jobspy, all MIT)
  - Not in this feature: creating the Space

- [x] **Simple demo page**: replace the page with one headline, the closed picks, "Try one" examples and the check box
  - Touches: `web/index.html`, `stale_check/app.py`, `tests/test_app.py`, `docs/ARCHITECTURE.md`, `README.md` (only where it describes the page)
  - Builds on: Demo page
  - Done when:
    - `GET /stats` no longer reads `data/eval.json` and works when it is missing. From each `elip_pick` job's `label` and latest check it returns: picks, picks labelled closed, labelled-closed picks the checker marked closed (split by the step that decided: api, page, vision), labelled-closed picks left unknown, and labelled-open picks marked closed. Tested on an in-memory db with known numbers
    - The headline is built from `/stats`, never typed into the page. With today's `data/jobs.db` it reads: "Elip showed 9 closed jobs as live. This checker marked 8 of them closed: 2 by the job board's API, 6 by reading the page. 1 stayed unknown (LinkedIn rate limit). It marked none of the 11 open picks closed." A line under it says Claude Haiku reads the screenshot only when the API and the page rules can't decide. A step with 0 jobs is left out of the sentence
    - Below the headline, a list of the labelled-closed picks only: company, source, the checker's verdict badge, its reason and a screenshot thumbnail that opens full size
    - A "Try one" row of 3 buttons fills the check box and runs the check: an Unstop job (decided by the API), a LinkedIn or Instahyre job (decided by the page rules), and a company careers page the rules can't decide, so vision decides. The third URL is a real page for which `uv run python -m stale_check.check <url> --no-vision` returns unknown "undecided, vision skipped"; record that run's output in the summary
    - A check result lists its steps with plain names, "1. Job board API", "2. Page rules", "3. AI vision (Claude Haiku)", each with its outcome and ms, and marks the step that decided
    - The search box, the job list and the stats panel are gone, and so is any code, route or test that only they used
    - Loading and error states stay: skeleton rows while a check runs, the API's `error` text on failure
  - Not in this feature: seeding more jobs, labels, deployment

- [ ] **Deploy** (needs a person): the demo runs on Sarthak's home server `surface` as one Docker Compose project, `elip-demo` in `~/elip-demo`, reached at `https://elip.ssaarthakk.me` through a Cloudflare Tunnel. Sarthak creates the tunnel and its public hostname (`http://app:7860`) and writes `~/elip-demo/.env` with `ANTHROPIC_API_KEY` (capped monthly spend) and `TUNNEL_TOKEN`; the agent never reads that file. The agent copies the committed code over SSH, writes `compose.yaml` (`app` built from the Dockerfile with a 2 GB memory cap and no host ports, `tunnel` running `cloudflared`) and starts it
  - Removal: `cd ~/elip-demo && docker compose down --rmi all --volumes && cd ~ && rm -rf ~/elip-demo`, then delete the tunnel and its DNS record in Cloudflare
  - Dropped hosts: Hugging Face Docker Spaces need a PRO subscription (402 Payment Required); Render Free (512 MB) crashed on live checks with Chromium
  - Done when: `https://elip.ssaarthakk.me` works in a clean browser; the headline and closed picks show; each "Try one" button works, and the vision one is decided by step 3; screenshots load

**Gate:** `uv run poe check` passes. `uv run uvicorn stale_check.app:app --port 8000` answers `GET /stats` with the pick counts, and `POST /jobs/status` with a known closed pick returns `not_accepting: true`. Docker isn't installed on this machine, so the image build runs on `surface`.

## Open questions

None.