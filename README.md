---
title: Elip stale-job checker
sdk: docker
app_port: 7860
---

# Elip stale-job checker

Finds closed jobs before a job agent shows them as live.

In an audit of 20 Elip picks, 5 were already closed at the source. Elip showed all 5 with the green "Live job (estimated)" dot. Weskill closed about 7 hours after it was posted.

| Pick | Source | Elip showed | At the source |
|---|---|---|---|
| Salesforce | Instahyre | Live (estimated) | Closed |
| Chevron | Instahyre | Live (estimated) | Closed |
| GoKwik | Instahyre | Live (estimated) | Closed |
| Weskill | LinkedIn | Live (estimated) | Closed |
| examduo.ai | LinkedIn | Live (estimated) | Closed |

`uv run python -m scripts.audit` checks all 20 picks and exits 0 only when every closed pick comes back closed and no open pick does.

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
- A login wall, captcha, 403, 429, 5xx or timeout gives `unknown`. It never gives `closed`.
- Every URL goes through a public-address check before the browser or `httpx` sees it, and each host is throttled to one load every 2 seconds (5 seconds for LinkedIn).

## Cost

Rule checks cost nothing. Only the Haiku fallback costs money, at $0.10 per million input tokens and $0.50 per million output tokens. The demo stops using Haiku after 500 vision checks a day.

## Drop-in for Elip

`POST /jobs/status` takes up to 50 jobs and returns the one field the badge depends on, `not_accepting`.

```
POST /jobs/status
{"jobs": [{"stable_job_id": "abc", "apply_url": "https://www.instahyre.com/job-492197-..."}]}

{"abc": {"not_accepting": true, "confidence": 0.9, "reason": "no longer accepting applications",
         "checked_at": "2026-12-08T10:00:00Z", "evidence_url": "/shots/ab12cd34ef56ab78.jpg"}}
```

`not_accepting` is `true` for closed, `false` for open and `null` for unknown. Treat `null` as "keep the current badge".

## Run it

Needs [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 itself. Vision checks need `ANTHROPIC_API_KEY` in the environment.

```
uv sync
uv run playwright install chromium
uv run python -m stale_check.check <url>
uv run uvicorn stale_check.app:app --reload
uv run poe check
```

`check` runs the format check, ruff, mypy, vulture and pytest.

The Docker image uses the Playwright Python base image, which already has Chromium. It serves the demo on port 7860. The demo runs as a Render web service built from this Dockerfile, with `PORT=7860` set in its environment. Add `ANTHROPIC_API_KEY` as a secret there to turn on the Haiku fallback.

## Limits

- Indeed and Wellfound block headless Chrome, and foundit answers it with HTTP 403. All three give `unknown`.
- LinkedIn answers with 429 after a few fast requests. The throttle keeps the rate low, and a 429 gives `unknown`.
- A job that disappears from a site with no marker on the page needs the vision fallback, which reads one screenshot and can be wrong.

## Next steps

- Read the ATS board APIs directly (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Workable).
- Add rules for Indeed, Wellfound and Naukri.
- Fit the score's per-source rates from the saved checks instead of using the starting values.

## Credits

The rules borrow ideas from career-ops (`liveness-api.mjs`), JobNavigator (`still_open.py`) and python-jobspy, all MIT licensed.
