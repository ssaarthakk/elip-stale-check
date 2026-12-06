import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from scripts import audit
from stale_check import check
from stale_check.check import Result
from stale_check.sources import Status

PICKS = (
    "company,source,apply_url,label\n"
    "Weskill,linkedin,https://www.linkedin.com/jobs/view/weskill-1,closed\n"
    "Chevron,instahyre,https://www.instahyre.com/job-2-chevron/,closed\n"
    "Alaan,linkedin,https://www.linkedin.com/jobs/view/alaan-3,open\n"
)


@pytest.fixture
def db() -> sqlite3.Connection:
    return check.connect(Path(":memory:"))


@pytest.fixture
def picks_file(tmp_path: Path) -> Path:
    path = tmp_path / "picks.csv"
    path.write_text(PICKS, encoding="utf-8")
    return path


def fake_check(statuses: dict[str, Status]) -> Callable[[str], Result]:
    def run(url: str) -> Result:
        status = next(value for key, value in statuses.items() if key in url)
        return Result(
            url=url,
            source="other",
            status=status,
            reason=f"{status} reason",
            confidence=0.9,
            step="page",
            checked_at="2026-12-06T00:00:00Z",
            screenshot=None,
            steps=[],
            ms=1,
            cost_usd=0.0,
        )

    return run


ALL_RIGHT: dict[str, Status] = {"weskill": "closed", "chevron": "closed", "alaan": "open"}


def test_exits_zero_when_every_closed_pick_is_caught_and_no_open_pick_is_closed(
    db: sqlite3.Connection, picks_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = audit.run(picks_file, db, fake_check(ALL_RIGHT))

    out = capsys.readouterr().out
    assert code == 0
    assert "closed caught: 2/2" in out
    assert "open marked closed: 0" in out


def test_prints_company_label_verdict_and_reason_for_each_pick(
    db: sqlite3.Connection, picks_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit.run(picks_file, db, fake_check(ALL_RIGHT))

    lines = capsys.readouterr().out.splitlines()
    weskill = next(line for line in lines if "Weskill" in line)
    assert "closed" in weskill and "closed reason" in weskill
    alaan = next(line for line in lines if "Alaan" in line)
    assert "open" in alaan and "open reason" in alaan


def test_exits_one_when_a_closed_pick_is_missed(
    db: sqlite3.Connection, picks_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = audit.run(picks_file, db, fake_check({**ALL_RIGHT, "chevron": "unknown"}))

    assert code == 1
    assert "closed caught: 1/2" in capsys.readouterr().out


def test_exits_one_when_an_open_pick_is_marked_closed(
    db: sqlite3.Connection, picks_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = audit.run(picks_file, db, fake_check({**ALL_RIGHT, "alaan": "closed"}))

    assert code == 1
    assert "open marked closed: 1" in capsys.readouterr().out


def test_an_unknown_open_pick_does_not_fail_the_audit(
    db: sqlite3.Connection, picks_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = audit.run(picks_file, db, fake_check({**ALL_RIGHT, "alaan": "unknown"}))

    assert code == 0
    assert "open marked closed: 0" in capsys.readouterr().out


def test_upserts_each_pick_as_an_elip_pick_with_its_label(
    db: sqlite3.Connection, picks_file: Path
) -> None:
    audit.run(picks_file, db, fake_check(ALL_RIGHT))
    audit.run(picks_file, db, fake_check(ALL_RIGHT))

    rows = db.execute(
        "SELECT url, source, company, elip_pick, label FROM jobs ORDER BY company"
    ).fetchall()
    assert rows == [
        ("https://www.linkedin.com/jobs/view/alaan-3", "linkedin", "Alaan", 1, "open"),
        ("https://www.instahyre.com/job-2-chevron/", "instahyre", "Chevron", 1, "closed"),
        ("https://www.linkedin.com/jobs/view/weskill-1", "linkedin", "Weskill", 1, "closed"),
    ]
