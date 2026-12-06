import argparse
import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

from stale_check import check as checker

LABELS_PATH = Path("data/labels.csv")
EVAL_PATH = Path("data/eval.json")
LABELS = ("open", "closed")
STATUSES = ("open", "closed", "unknown")
LATEST_CHECK = "JOIN checks ON checks.id = (SELECT MAX(id) FROM checks WHERE url = jobs.url)"


def export_labels(db: sqlite3.Connection, path: Path) -> None:
    rows = db.execute(
        f"SELECT jobs.url, jobs.title, jobs.company, checks.screenshot FROM jobs {LATEST_CHECK} "
        "WHERE jobs.elip_pick = 0 ORDER BY jobs.url"
    ).fetchall()
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["url", "title", "company", "screenshot", "label"])
        for url, title, company, screenshot in rows:
            writer.writerow([url, title or "", company or "", screenshot or "", ""])


def import_labels(db: sqlite3.Connection, path: Path) -> None:
    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    for row in rows:
        label = row["label"].strip().lower()
        if not label:
            continue
        if label not in LABELS:
            raise ValueError(f"label must be open or closed, got {label!r}: {row['url']}")
        updated = db.execute("UPDATE jobs SET label = ? WHERE url = ?", (label, row["url"]))
        if updated.rowcount == 0:
            raise ValueError(f"url not in jobs: {row['url']}")
    db.commit()


def share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def evaluate(db: sqlite3.Connection) -> dict[str, Any]:
    rows = db.execute(
        f"SELECT jobs.label, checks.status, checks.ms, checks.cost_usd FROM jobs {LATEST_CHECK} "
        "WHERE jobs.elip_pick = 0 AND jobs.label IN ('open', 'closed')"
    ).fetchall()
    if not rows:
        raise ValueError("no labelled jobs: fill the label column in data/labels.csv")
    confusion = {label: dict.fromkeys(STATUSES, 0) for label in LABELS}
    for label, status, _, _ in rows:
        confusion[label][status] += 1
    labelled_open = sum(confusion["open"].values())
    labelled_closed = sum(confusion["closed"].values())
    unknown = confusion["open"]["unknown"] + confusion["closed"]["unknown"]
    return {
        "labelled": len(rows),
        "confusion": confusion,
        "false_closed_rate": share(confusion["open"]["closed"], labelled_open),
        "unknown_rate": share(unknown, len(rows)),
        "stale_share": share(labelled_closed, len(rows)),
        "mean_check_ms": sum(row[2] for row in rows) / len(rows),
        "cost_per_1000_checks_usd": sum(row[3] for row in rows) / len(rows) * 1000,
    }


def run(db: sqlite3.Connection, labels_path: Path, eval_path: Path) -> None:
    import_labels(db, labels_path)
    stats = evaluate(db)
    eval_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(f"{'labelled':<10}" + "".join(f"{status:>9}" for status in STATUSES))
    for label in LABELS:
        counts = stats["confusion"][label]
        print(f"{label:<10}" + "".join(f"{counts[status]:>9}" for status in STATUSES))
    print(f"false-closed rate: {stats['false_closed_rate'] * 100:.1f}%")
    print(f"unknown rate: {stats['unknown_rate'] * 100:.1f}%")
    print(f"stale share: {stats['stale_share'] * 100:.1f}%")
    print(f"mean check time: {stats['mean_check_ms']:.0f} ms")
    print(f"cost per 1000 checks: ${stats['cost_per_1000_checks_usd']:.2f}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Label jobs and measure the checker")
    parser.add_argument("--export", action="store_true")
    args = parser.parse_args(argv)
    db = checker.connect()
    if args.export:
        export_labels(db, LABELS_PATH)
        print(f"wrote {LABELS_PATH}: fill the label column with open or closed")
        return
    run(db, LABELS_PATH, EVAL_PATH)


if __name__ == "__main__":
    main()
