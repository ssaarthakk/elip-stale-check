import csv
import os
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path

import anthropic

from stale_check import check as checker
from stale_check.check import Result

PICKS_PATH = Path("data/audit_picks.csv")


def run(picks_path: Path, db: sqlite3.Connection, check: Callable[[str], Result]) -> int:
    with picks_path.open(encoding="utf-8", newline="") as file:
        picks = list(csv.DictReader(file))

    closed_caught = 0
    open_marked_closed = 0
    for pick in picks:
        db.execute(
            "INSERT INTO jobs (url, source, company, elip_pick, label) VALUES (?, ?, ?, 1, ?) "
            "ON CONFLICT(url) DO UPDATE SET source = excluded.source, company = excluded.company, "
            "elip_pick = 1, label = excluded.label",
            (pick["apply_url"], pick["source"], pick["company"], pick["label"]),
        )
        db.commit()
        result = check(pick["apply_url"])
        print(f"{pick['company']:<40} {pick['label']:<7} {result.status:<8} {result.reason}")
        closed_caught += pick["label"] == "closed" and result.status == "closed"
        open_marked_closed += pick["label"] == "open" and result.status == "closed"

    closed_total = sum(pick["label"] == "closed" for pick in picks)
    print(f"closed caught: {closed_caught}/{closed_total}")
    print(f"open marked closed: {open_marked_closed}")
    return 0 if closed_caught == closed_total and open_marked_closed == 0 else 1


def main() -> int:
    db = checker.connect()
    client = anthropic.Anthropic() if os.environ.get("ANTHROPIC_API_KEY") else None
    return run(PICKS_PATH, db, lambda url: checker.check(url, db, client, allow_vision=True))


if __name__ == "__main__":
    sys.exit(main())
