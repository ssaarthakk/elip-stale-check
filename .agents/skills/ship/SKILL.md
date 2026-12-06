---
name: ship
description: Review the finished phase from docs/PLAN.md and commit it in one commit per functional area. Run only when the user asks for /ship.
disable-model-invocation: true
---

# /ship: review and commit the finished phase

Stop and report at the first step that fails.

1. Every feature in the current phase must be ticked. If not, list the unticked ones and stop.
2. Run `uv run poe check`. Fix every failure.
3. Show the phase's Gate passing, then ask the user to confirm. Stop if they don't.
4. Run the `ponytail-reviewer` and `structure-reviewer` (`.claude/agents/`) on all uncommitted changes together. Tell them to check each feature of the phase against its card (every "Done when" line has a test that would fail without it; nothing changed outside its "Touches"), and to look for what only shows across features: repeated code, drifted contracts, code a later feature made unused. Remove every bloat item unless that would break a feature (then keep it and say why in one line), fix every must-fix item, then run `uv run poe check` again.
5. Make sure `docs/ARCHITECTURE.md` matches the code.
6. Mark the phase heading in `docs/PLAN.md` with `(shipped)`.
7. Run `git status` and `git diff --stat`, and group the phase's files by functional area (for example browser, source rules, pipeline, scripts, API, page), not by feature. Each file goes in exactly one group, the area that owns most of its change, and tests and fixtures go with the code they test. Keep each group under about 400 changed lines, not counting `uv.lock`, fixtures, screenshots and `data/jobs.db`. Fold any group under about 30 lines into its closest related area; a phase that small overall gets one commit. Order groups so lower layers come first. `docs/PLAN.md` and `docs/ARCHITECTURE.md` go in the last commit.
8. Unstage everything with `git restore --staged .`, then for each group in order: stage only its files and commit with one line, `<type>: <summary>`, max 50 characters. No body, no trailers. Never stage `.env*`, playbook files, `CLAUDE.local.md` or anything gitignored.
9. Show every commit's hash and message. Do not push.
