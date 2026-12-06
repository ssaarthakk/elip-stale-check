import csv
import json
import sqlite3
from pathlib import Path

import pytest

from scripts import eval as evaluation
from stale_check import check
from stale_check.check import Result
from stale_check.sources import Status

URL = "https://example.com/jobs/"


def add_job(
    db: sqlite3.Connection,
    name: str,
    label: str | None,
    *verdicts: tuple[Status, int, float],
    elip_pick: int = 0,
) -> None:
    db.execute(
        "INSERT INTO jobs (url, source, title, company, elip_pick, label) "
        "VALUES (?, 'other', ?, ?, ?, ?)",
        (URL + name, f"Title {name}", f"Company {name}", elip_pick, label),
    )
    for status, ms, cost_usd in verdicts:
        check.save(
            db,
            Result(
                url=URL + name,
                source="other",
                status=status,
                reason=f"{status} reason",
                confidence=0.9,
                step="page",
                checked_at="2026-12-06T00:00:00Z",
                screenshot=f"shots/{name}.jpg",
                steps=[],
                ms=ms,
                cost_usd=cost_usd,
            ),
        )


@pytest.fixture
def db() -> sqlite3.Connection:
    return check.connect(Path(":memory:"))


@pytest.fixture
def labelled_db(db: sqlite3.Connection) -> sqlite3.Connection:
    add_job(db, "a", "open", ("closed", 50, 0.0), ("open", 100, 0.0))
    add_job(db, "b", "open", ("closed", 200, 0.0))
    add_job(db, "c", "closed", ("closed", 300, 0.002))
    add_job(db, "d", "closed", ("unknown", 400, 0.002))
    add_job(db, "pick", "closed", ("open", 999, 9.0), elip_pick=1)
    add_job(db, "skipped", None, ("open", 999, 9.0))
    add_job(db, "unchecked", "closed")
    return db


def test_export_writes_one_row_per_checked_seeded_job_with_an_empty_label(
    labelled_db: sqlite3.Connection, tmp_path: Path
) -> None:
    path = tmp_path / "labels.csv"

    evaluation.export_labels(labelled_db, path)

    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert list(rows[0]) == ["url", "title", "company", "screenshot", "label"]
    assert [row["url"] for row in rows] == [URL + name for name in ("a", "b", "c", "d", "skipped")]
    assert rows[0]["title"] == "Title a"
    assert rows[0]["company"] == "Company a"
    assert rows[0]["screenshot"] == "shots/a.jpg"
    assert all(row["label"] == "" for row in rows)


def test_export_never_shows_the_checkers_verdict(
    labelled_db: sqlite3.Connection, tmp_path: Path
) -> None:
    path = tmp_path / "labels.csv"

    evaluation.export_labels(labelled_db, path)

    text = path.read_text(encoding="utf-8")
    assert "reason" not in text
    assert "unknown" not in text


def test_export_refuses_to_overwrite_a_labels_file(
    labelled_db: sqlite3.Connection, tmp_path: Path
) -> None:
    path = tmp_path / "labels.csv"
    path.write_text("url,title,company,screenshot,label\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        evaluation.export_labels(labelled_db, path)


def write_labels(path: Path, *rows: tuple[str, str]) -> None:
    lines = ["url,title,company,screenshot,label"]
    lines += [f"{URL}{name},t,c,shots/{name}.jpg,{label}" for name, label in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def label_of(db: sqlite3.Connection, name: str) -> str | None:
    label: str | None = db.execute(
        "SELECT label FROM jobs WHERE url = ?", (URL + name,)
    ).fetchone()[0]
    return label


def test_import_sets_filled_labels_and_skips_blank_ones(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    add_job(db, "a", None)
    add_job(db, "b", "closed")
    add_job(db, "c", None)
    path = tmp_path / "labels.csv"
    write_labels(path, ("a", "open"), ("b", ""), ("c", " Closed "))

    evaluation.import_labels(db, path)

    assert label_of(db, "a") == "open"
    assert label_of(db, "b") == "closed"
    assert label_of(db, "c") == "closed"


def test_import_rejects_a_label_that_is_not_open_or_closed(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    add_job(db, "a", None)
    path = tmp_path / "labels.csv"
    write_labels(path, ("a", "maybe"))

    with pytest.raises(ValueError, match="maybe"):
        evaluation.import_labels(db, path)

    assert label_of(db, "a") is None


def test_import_rejects_a_url_that_is_not_in_jobs(db: sqlite3.Connection, tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    write_labels(path, ("ghost", "open"))

    with pytest.raises(ValueError, match="ghost"):
        evaluation.import_labels(db, path)


def test_evaluate_counts_the_latest_check_of_each_labelled_seeded_job(
    labelled_db: sqlite3.Connection,
) -> None:
    stats = evaluation.evaluate(labelled_db)

    assert stats["labelled"] == 4
    assert stats["confusion"] == {
        "open": {"open": 1, "closed": 1, "unknown": 0},
        "closed": {"open": 0, "closed": 1, "unknown": 1},
    }
    assert stats["false_closed_rate"] == 0.5
    assert stats["unknown_rate"] == 0.25
    assert stats["stale_share"] == 0.5
    assert stats["mean_check_ms"] == 250
    assert stats["cost_per_1000_checks_usd"] == pytest.approx(1.0)


def test_evaluate_without_labels_says_what_is_missing(db: sqlite3.Connection) -> None:
    add_job(db, "a", None, ("open", 1, 0.0))

    with pytest.raises(ValueError, match="no labelled jobs"):
        evaluation.evaluate(db)


def test_run_imports_labels_prints_the_numbers_and_writes_eval_json(
    db: sqlite3.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_job(db, "a", None, ("open", 100, 0.0))
    add_job(db, "b", None, ("closed", 300, 0.002))
    labels_path = tmp_path / "labels.csv"
    eval_path = tmp_path / "eval.json"
    write_labels(labels_path, ("a", "open"), ("b", "closed"))

    evaluation.run(db, labels_path, eval_path)

    saved = json.loads(eval_path.read_text(encoding="utf-8"))
    assert saved["labelled"] == 2
    assert saved["false_closed_rate"] == 0.0
    assert saved["stale_share"] == 0.5
    out = capsys.readouterr().out
    assert "false-closed rate: 0.0%" in out
    assert "stale share: 50.0%" in out
    assert "mean check time: 200 ms" in out
    assert "cost per 1000 checks: $1.00" in out
