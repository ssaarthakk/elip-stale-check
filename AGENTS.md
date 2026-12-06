# AGENTS.md

A checker that finds closed jobs before an AI job agent (Elip) shows them as live: a staleness score, headless Chrome with a screenshot, per-source rules and a Claude Haiku fallback.

- `docs/PLAN.md`: background, the build plan, feature cards and gates. Read it before every feature.
- `docs/ARCHITECTURE.md`: stack, file layout, contracts, per-source signals, the database and the HTTP API. Read the parts your feature touches.

## Commands

- Install: `uv sync`, then `uv run playwright install chromium`
- Format: `uv run poe format`
- Full check (format check, lint, types, unused code, tests): `uv run poe check`
- Check one URL: `uv run python -m stale_check.check <url>`
- Dev server (Phase 3): `uv run uvicorn stale_check.app:app --reload`

## Code style

- KISS: the simplest thing that fully works. No abstractions "for later".
- DRY: don't repeat logic or content that changes together. Don't add tooling just to remove small, stable repetition; ask first.
- Simple, readable, complete. A beginner should understand every file.
- No comments anywhere in the codebase: none in code, markup, styles, shell, YAML or config. Clear names and structure explain the code. The only exception is a shebang line. When a comment would record a real constraint, enforce it with a test, a type or a lint rule instead.
- No dead code, no unused exports, files or dependencies.
- No new dependencies, frameworks or third-party scripts without asking first. The approved list is in `docs/ARCHITECTURE.md`.
- Type everything; mypy runs in strict mode. Use dataclasses for the shapes in `docs/ARCHITECTURE.md`.
- Validate external data at the boundary (HTTP request bodies, API JSON, page content) and never swallow errors. A blocked or failed fetch becomes an `unknown` result with its reason, never `closed`.
- Be polite to sites: go through the per-host throttle, use the normal user-agent, never log in, never solve captchas.
- No analytics or trackers.

## Testing

- Test first, always: write the tests for a feature before any of its code, and run them to confirm each fails for the right reason (the behaviour is missing, not a typo or import error).
- Tests check behaviour from the acceptance criteria, not implementation details. A test that would still pass if the feature broke is a fake test; delete it.
- Never edit a test just to make it pass. If a test is wrong, say why, then fix the test before the code.
- Tests run offline: saved pages and API bodies in `tests/fixtures/`, fake clients for the network, the browser and Claude. Only the browser loader's tests start Chromium, against a local page.

## Workflow

- Work follows `docs/PLAN.md`. Build one feature at a time with `/feature`.
- When every feature in a phase is ticked, run `/ship`. It reviews the whole phase and commits it in one commit per functional area. Never commit or push outside `/ship`.
- The steps for `/feature` and `/ship` are in `.agents/skills/feature/SKILL.md` and `.agents/skills/ship/SKILL.md`. If your agent has no slash commands, read that file and follow it when asked to build a feature or ship a phase. Do the same for the reviewers in `.claude/agents/`: when a step says to run a reviewer, apply its file as a review checklist.
- Run `uv run poe check` before saying anything is done.
- When a requirement is unclear, ask. Don't guess. Never build on an item in `## Open questions`; ask the owner to answer it first.
- Never create an online account, repo, Space or any other service, and never send anything to anyone. Ask the owner first.

## Git

- Commit message: one line, `type: summary`, max 50 characters, lowercase, no period. Types: feat, fix, chore, docs, refactor, test, ci.
- No commit body. No Co-Authored-By or any other trailer.
- Never push, force-push, `reset --hard`, or use `--no-verify`. The owner pushes.

## Writing

- Run prose that people read (README, `docs/`, PR descriptions) through `.agents/skills/unslop/SKILL.md` before finishing it. Commit messages follow the Git rules above.

## Security

- Never write secrets, API keys or personal data into the repo. The Anthropic key comes from the environment (`ANTHROPIC_API_KEY`) or the host's secret store.
- Never read or edit `.env*` files or `*playbook*` files.
- Every URL that reaches the browser or `httpx` from outside goes through `is_public` first, and redirects to private addresses are blocked (see `docs/ARCHITECTURE.md`).
- The README describes only Elip's visible contract (`not_accepting` from `POST /api/v1/jobs/status`), no other Elip internals.
