# Elip stale-job checker

Elip is an AI job agent. It sends job picks and marks each one with a green "Live job (estimated)" dot. That dot is an estimate, and some of those jobs have already closed at the source.

This repo checks a job at its source before it is shown as live. It returns open, closed or unknown, with the reason and a screenshot of the page. The answer fits the one field Elip's badge already reads, `not_accepting`.

**Live demo:** https://elip.ssaarthakk.me

The demo lists the closed picks from the audit below with their screenshots. It also has a box where you paste a job URL, or pick one of three examples, and see which step decided.

## The problem

I took 20 picks from my own Elip inbox and checked each one at its source. 9 had already closed, and Elip showed all 9 as live. Weskill closed about 7 hours after it was posted.

| Pick | Source | Elip showed | At the source | This checker |
|---|---|---|---|---|
| Agoda | Unstop | Live (estimated) | Closed | Closed, by the Unstop API |
| Visa Inc. | Unstop | Live (estimated) | Closed | Closed, by the Unstop API |
| Salesforce | Instahyre | Live (estimated) | Closed | Closed, by the page rules |
| Chevron | Instahyre | Live (estimated) | Closed | Closed, by the page rules |
| GoKwik | Instahyre | Live (estimated) | Closed | Closed, by the page rules |
| Visa | Instahyre | Live (estimated) | Closed | Closed, by the page rules |
| Weskill | LinkedIn | Live (estimated) | Closed | Closed, by the page rules |
| Thermo Fisher Scientific | LinkedIn | Live (estimated) | Closed | Closed, by the page rules |
| examduo.ai | LinkedIn | Live (estimated) | Closed | Unknown, LinkedIn rate limit (429) |

The checker marked 8 of the 9 closed and none of the 11 open picks closed.

`uv run python -m scripts.audit` checks the 20 picks in `data/audit_picks.csv` again. It exits 0 only when every closed pick comes back closed and no open pick does.

## How it works

```
job URL
  -> staleness score: is a fresh check due?
  -> [1] source API          Unstop only
  -> [2] headless Chrome     always runs, saves a screenshot as evidence
         per-source rules read the page
  -> [3] Claude Haiku        only when steps 1 and 2 cannot decide
  -> open | closed | unknown, with the reason and the screenshot
```

- The score is `1 - exp(-rate * hours since the last check)`, times 1.5 for postings older than 14 days or with 100 or more applicants. A job is rechecked when the score is above 0.1. LinkedIn and Internshala are rechecked after about 5 hours, other sources after about 10.5 hours, and a job that was never checked is always checked.
- Rules cover LinkedIn, Instahyre, Unstop, Internshala and generic pages (404 or 410, "no longer accepting applications", JobPosting JSON-LD).
- A login wall, captcha, 403, 429, 5xx or timeout gives `unknown`. It never gives `closed`, so a blocked page can't hide a live job.
- Every URL goes through a public-address check before the browser or `httpx` sees it, and each host is throttled to one load every 2 seconds (5 seconds for LinkedIn).

## Drop-in for Elip

`POST /jobs/status` takes up to 50 jobs and returns the one field the badge depends on, `not_accepting`.

```
POST /jobs/status
{"jobs": [{"stable_job_id": "abc", "apply_url": "https://www.instahyre.com/job-492197-..."}]}

{"abc": {"not_accepting": true, "confidence": 0.9, "reason": "no longer accepting applications",
         "checked_at": "2026-12-08T10:00:00Z", "evidence_url": "/shots/ab12cd34ef56ab78.jpg"}}
```

`not_accepting` is `true` for closed, `false` for open and `null` for unknown. Treat `null` as "keep the current badge".

## Cost

Rule checks cost nothing. Only the Haiku fallback costs money, at $0.10 per million input tokens and $0.50 per million output tokens. The demo stops using Haiku after 500 vision checks a day.

## What is in the repo

| Path | What it holds |
|---|---|
| `stale_check/score.py` | The staleness score |
| `stale_check/sources.py` | Source detection from the URL, the Unstop API call and the per-source page rules |
| `stale_check/browser.py` | The headless Chrome loader, the public-address check, the per-host throttle and the screenshots |
| `stale_check/vision.py` | The Claude Haiku fallback that reads a screenshot |
| `stale_check/check.py` | Runs the three steps, saves each result to SQLite, and the `check <url>` command |
| `stale_check/app.py` | The FastAPI app: `POST /check`, `POST /jobs/status`, `GET /stats`, the screenshots and the demo page |
| `web/index.html` | The demo page |
| `scripts/` | `audit.py` for the 20-pick audit, `seed.py` to fill `data/jobs.db` with sample jobs, `eval.py` to label jobs and measure the checker |
| `data/` | The audit picks, the SQLite database and the screenshots the demo shows |
| `tests/` | Offline tests. Saved real pages and API bodies live in `tests/fixtures/` |
| `docs/ARCHITECTURE.md` | The stack, the data shapes, the database and the HTTP API in detail |

## Run it

Needs [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 itself. Vision checks need `ANTHROPIC_API_KEY` in the environment.

```
uv sync
uv run playwright install chromium
uv run python -m stale_check.check <url>
uv run uvicorn stale_check.app:app --reload
uv run poe check
```

`check` runs the format check, ruff, mypy, vulture and pytest. CI runs the same command on every push.

The Docker image uses the Playwright Python base image, which already has Chromium. It serves the demo on port 7860. Set `ANTHROPIC_API_KEY` in the container's environment to turn on the Haiku fallback.

## Limits

- The audit is 20 picks. A larger labelled set would give a firmer error rate.
- Indeed and Wellfound block headless Chrome, and foundit answers it with HTTP 403. All three give `unknown`.
- LinkedIn answers with 429 after a few fast requests. The throttle keeps the rate low, and a 429 gives `unknown`.
- A job that disappears from a site with no marker on the page needs the vision fallback, which reads one screenshot and can be wrong.

## Next steps

- Read the ATS board APIs directly (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Workable).
- Add rules for Indeed, Wellfound and Naukri.
- Fit the score's per-source rates from the saved checks instead of using the starting values.

## Credits

The rules borrow ideas from career-ops (`liveness-api.mjs`), JobNavigator (`still_open.py`) and python-jobspy, all MIT licensed.
