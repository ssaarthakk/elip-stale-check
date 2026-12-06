# Elip stale-job checker

Finds closed jobs before a job agent shows them as live. A staleness score picks the jobs that need a fresh check. Headless Chrome loads each one and saves a screenshot as evidence, per-source rules read the page, and Claude Haiku looks at the screenshot only when the rules can't decide. A blocked page comes back as "unknown", never "closed".

Work in progress. The plan is in `docs/PLAN.md` and the design is in `docs/ARCHITECTURE.md`.

## Install

Needs [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 itself.

```
uv sync
uv run playwright install chromium
```

Vision checks need `ANTHROPIC_API_KEY` in the environment.

## Run the checks

```
uv run poe format
uv run poe check
```

`check` runs the format check, ruff, mypy, vulture and pytest. CI runs the same command and a gitleaks secret scan.

## Deploy

The demo runs as a Docker image on a Hugging Face Space. The Dockerfile and the deploy steps arrive in Phase 3.
