import argparse
import json
import os
import sqlite3
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

import anthropic

from stale_check import browser, sources, vision
from stale_check.sources import Status, Verdict

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  url TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT, company TEXT, location TEXT,
  posted_at TEXT, applicants INTEGER, elip_pick INTEGER NOT NULL DEFAULT 0, label TEXT
);
CREATE TABLE IF NOT EXISTS checks (
  id INTEGER PRIMARY KEY, url TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
  confidence REAL NOT NULL, step TEXT NOT NULL, checked_at TEXT NOT NULL, screenshot TEXT,
  steps_json TEXT NOT NULL, ms INTEGER NOT NULL, cost_usd REAL NOT NULL
);
"""
CHECKS_COLUMNS = (
    "url, status, reason, confidence, step, checked_at, screenshot, steps_json, ms, cost_usd"
)
UNDECIDED_VERDICT = Verdict("unknown", "undecided, vision skipped", 0.0)


@dataclass(frozen=True)
class Step:
    step: Literal["api", "page", "vision"]
    outcome: Literal["open", "closed", "unknown", "undecided", "skipped"]
    detail: str
    ms: int


@dataclass(frozen=True)
class Result:
    url: str
    source: str
    status: Status
    reason: str
    confidence: float
    step: Literal["api", "page", "vision"]
    checked_at: str
    screenshot: str | None
    steps: list[Step]
    ms: int
    cost_usd: float


def connect(path: Path = Path("data/jobs.db")) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    return db


def save(db: sqlite3.Connection, result: Result) -> None:
    db.execute(
        f"INSERT INTO checks ({CHECKS_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            result.url,
            result.status,
            result.reason,
            result.confidence,
            result.step,
            result.checked_at,
            result.screenshot,
            json.dumps([asdict(step) for step in result.steps]),
            result.ms,
            result.cost_usd,
        ),
    )
    db.commit()


def latest(db: sqlite3.Connection, url: str) -> Result | None:
    row = db.execute(
        f"SELECT {CHECKS_COLUMNS} FROM checks WHERE url = ? ORDER BY id DESC LIMIT 1", (url,)
    ).fetchone()
    if row is None:
        return None
    url, status, reason, confidence, step, checked_at, screenshot, steps_json, ms, cost = row
    return Result(
        url=url,
        source=sources.identify(url)[0],
        status=cast(Status, status),
        reason=reason,
        confidence=confidence,
        step=cast(Literal["api", "page", "vision"], step),
        checked_at=checked_at,
        screenshot=screenshot,
        steps=[Step(**fields) for fields in json.loads(steps_json)],
        ms=ms,
        cost_usd=cost,
    )


def elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def verdict_step(step: Literal["api", "page", "vision"], verdict: Verdict, started: float) -> Step:
    return Step(step, verdict.status, verdict.reason, elapsed_ms(started))


def check(
    url: str, db: sqlite3.Connection, client: anthropic.Anthropic | None, allow_vision: bool
) -> Result:
    started = time.monotonic()
    source, job_id = sources.identify(url)
    steps: list[Step] = []
    cost_usd = 0.0

    api_started = time.monotonic()
    verdict = sources.api_verdict(source, job_id)
    decided_by: Literal["api", "page", "vision"] = "api"
    if verdict:
        steps.append(verdict_step("api", verdict, api_started))

    page_started = time.monotonic()
    page = browser.load(sources.page_url(source, job_id, url))
    if verdict:
        steps.append(
            Step("page", "skipped", "api decided, screenshot only", elapsed_ms(page_started))
        )
    else:
        verdict = sources.page_verdict(source, page)
        decided_by = "page"
        if verdict:
            steps.append(verdict_step("page", verdict, page_started))
        else:
            steps.append(Step("page", "undecided", "no rule matched", elapsed_ms(page_started)))

    if verdict is None and allow_vision:
        vision_started = time.monotonic()
        verdict, input_tokens, output_tokens = vision.ask(page, client)
        decided_by = "vision"
        cost_usd = vision.cost_usd(input_tokens, output_tokens)
        steps.append(verdict_step("vision", verdict, vision_started))
    elif verdict is None:
        verdict = UNDECIDED_VERDICT
        steps.append(Step("vision", "skipped", verdict.reason, 0))

    result = Result(
        url=url,
        source=source,
        status=verdict.status,
        reason=verdict.reason,
        confidence=verdict.confidence,
        step=decided_by,
        checked_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        screenshot=f"shots/{page.screenshot.name}" if page.screenshot else None,
        steps=steps,
        ms=elapsed_ms(started),
        cost_usd=cost_usd,
    )
    save(db, result)
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Check whether one job is still open")
    parser.add_argument("url")
    parser.add_argument("--no-vision", action="store_true")
    args = parser.parse_args(argv)
    client = anthropic.Anthropic() if os.environ.get("ANTHROPIC_API_KEY") else None
    result = check(args.url, connect(), client, allow_vision=not args.no_vision)
    print(json.dumps(asdict(result), indent=2))


if __name__ == "__main__":
    main()
