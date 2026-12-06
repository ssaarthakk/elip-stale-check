---
name: feature
description: Build the next unchecked feature from docs/PLAN.md, test first, without committing. Run only when the user asks for /feature.
disable-model-invocation: true
argument-hint: "[feature name]"
---

# /feature: build the next feature, never commit

1. Pick the first unchecked feature in the current phase of `docs/PLAN.md`, or the one named in the arguments. If every feature in the current phase is ticked, tell the user to run `/ship` and stop.
2. Run `git status`. Uncommitted changes are expected (earlier features of this phase). If anything uncommitted doesn't belong to this phase, stop and tell the user.
3. If the feature depends on anything under `## Open questions`, or its card leaves a design decision open, don't decide it yourself: ask the user, record the answer in the card or in `docs/ARCHITECTURE.md`, and carry on. A card marked "needs a person" needs the user at the step it names.
4. Tell the user in one or two lines which feature you're starting and what you'll change.
5. Read only what the feature touches: the relevant part of `docs/ARCHITECTURE.md` and the nearest existing code. For the `anthropic`, `playwright`, `httpx` or `fastapi` APIs, check their current docs first. For `vision.py`, read the claude-api skill.
6. Write the tests first and nothing else: one or more per "Done when" line of the card. Run them and confirm each fails for the right reason.
7. Write the least code that makes them pass, following `AGENTS.md`. Never edit a test to make it pass.
8. Run `uv run poe check` and fix every failure.
9. If the feature changed the structure, contracts or signals, update `docs/ARCHITECTURE.md`. Tick the feature in `docs/PLAN.md`.
10. Give a short summary: what changed, which files, which tests. If that was the last feature of the phase, tell the user to run `/ship`. Otherwise tell them to start a fresh session and run `/feature`. Do not commit.

`/feature` runs no reviewers. `/ship` reviews the whole phase at once.
