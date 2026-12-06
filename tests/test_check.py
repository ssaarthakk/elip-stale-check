import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from stale_check import browser, check, sources, vision
from stale_check.browser import BlockedURL, Page
from stale_check.check import Step
from stale_check.sources import Verdict
from tests.conftest import load_fixture

LINKEDIN_URL = "https://www.linkedin.com/jobs/view/react-dev-at-x-4012345678"
UNSTOP_URL = "https://unstop.com/jobs/python-intern-123456"
OTHER_URL = "https://example.com/careers/1"
SHOT = Path("data/shots/ab12cd34ef56ab78.jpg")


class Calls:
    def __init__(self) -> None:
        self.loads: list[str] = []
        self.vision_pages: list[Page] = []


@pytest.fixture
def db() -> sqlite3.Connection:
    return check.connect(Path(":memory:"))


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    recorded = Calls()

    def no_api(source: sources.Source, job_id: str | None) -> Verdict | None:
        return None

    monkeypatch.setattr(sources, "api_verdict", no_api)
    return recorded


def fake_load(monkeypatch: pytest.MonkeyPatch, calls: Calls, page: Page) -> None:
    def load(url: str) -> Page:
        calls.loads.append(url)
        return page

    monkeypatch.setattr(browser, "load", load)


def fake_vision(
    monkeypatch: pytest.MonkeyPatch, calls: Calls, verdict: Verdict, tokens: tuple[int, int]
) -> None:
    def ask(page: Page, client: object) -> tuple[Verdict, int, int]:
        calls.vision_pages.append(page)
        return verdict, tokens[0], tokens[1]

    monkeypatch.setattr(vision, "ask", ask)


def undecided_page() -> Page:
    return Page(200, OTHER_URL, "Senior Python Developer", "<html></html>", SHOT, b"jpeg")


def test_api_closed_still_loads_the_page_for_the_screenshot(
    db: sqlite3.Connection, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    def api(source: sources.Source, job_id: str | None) -> Verdict | None:
        assert (source, job_id) == ("unstop", "123456")
        return Verdict("closed", "registration finished", 0.95)

    monkeypatch.setattr(sources, "api_verdict", api)
    page = Page(200, UNSTOP_URL, "Python Intern", "<html></html>", SHOT, b"jpeg")
    fake_load(monkeypatch, calls, page)

    result = check.check(UNSTOP_URL, db, None, allow_vision=True)

    assert (result.status, result.step, result.reason) == (
        "closed",
        "api",
        "registration finished",
    )
    assert result.confidence == 0.95
    assert calls.loads == [UNSTOP_URL]
    assert result.screenshot == "shots/ab12cd34ef56ab78.jpg"
    assert [step.step for step in result.steps] == ["api", "page"]


def test_linkedin_closed_page_decides_at_the_page_step(
    db: sqlite3.Connection, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = replace(load_fixture("linkedin_closed"), screenshot=SHOT)
    fake_load(monkeypatch, calls, page)

    result = check.check(LINKEDIN_URL, db, None, allow_vision=True)

    assert (result.source, result.status, result.step) == ("linkedin", "closed", "page")
    assert result.confidence == 0.9
    assert result.screenshot == "shots/ab12cd34ef56ab78.jpg"
    assert calls.loads == ["https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4012345678"]
    assert result.steps[-1].outcome == "closed"
    assert result.cost_usd == 0.0
    assert calls.vision_pages == []


def test_undecided_page_goes_to_vision_and_saves_its_cost(
    db: sqlite3.Connection, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_load(monkeypatch, calls, undecided_page())
    fake_vision(monkeypatch, calls, Verdict("closed", "banner says closed", 0.6), (1500, 40))

    result = check.check(OTHER_URL, db, None, allow_vision=True)

    assert (result.status, result.step, result.reason) == ("closed", "vision", "banner says closed")
    assert result.confidence == 0.6
    assert result.cost_usd == vision.cost_usd(1500, 40)
    assert result.cost_usd > 0
    assert [(step.step, step.outcome) for step in result.steps] == [
        ("page", "undecided"),
        ("vision", "closed"),
    ]
    assert len(calls.vision_pages) == 1


def test_vision_skipped_gives_unknown_and_a_skipped_step(
    db: sqlite3.Connection, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_load(monkeypatch, calls, undecided_page())
    fake_vision(monkeypatch, calls, Verdict("closed", "should not run", 0.6), (1, 1))

    result = check.check(OTHER_URL, db, None, allow_vision=False)

    assert (result.status, result.reason) == ("unknown", "undecided, vision skipped")
    assert result.confidence == 0.0
    assert result.cost_usd == 0.0
    assert result.step != "vision"
    assert result.steps[-1].outcome == "skipped"
    assert calls.vision_pages == []


def test_blocked_url_propagates_and_saves_nothing(
    db: sqlite3.Connection, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(url: str) -> Page:
        raise BlockedURL(url)

    monkeypatch.setattr(browser, "load", refuse)

    with pytest.raises(BlockedURL):
        check.check("http://10.0.0.1/", db, None, allow_vision=True)

    assert check.latest(db, "http://10.0.0.1/") is None


def test_every_check_writes_one_row_and_latest_returns_the_newest(
    db: sqlite3.Connection, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert check.latest(db, LINKEDIN_URL) is None
    fake_load(monkeypatch, calls, replace(load_fixture("linkedin_closed"), screenshot=SHOT))
    first = check.check(LINKEDIN_URL, db, None, allow_vision=False)
    fake_load(monkeypatch, calls, replace(load_fixture("linkedin_open"), screenshot=SHOT))
    second = check.check(LINKEDIN_URL, db, None, allow_vision=False)

    rows = db.execute("SELECT COUNT(*) FROM checks").fetchone()[0]

    assert rows == 2
    assert first.status == "closed"
    assert check.latest(db, LINKEDIN_URL) == second
    assert second.status == "open"
    assert isinstance(second.steps[0], Step)


def test_cli_prints_the_result_as_json(
    calls: Calls,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    fake_load(monkeypatch, calls, replace(load_fixture("linkedin_closed"), screenshot=SHOT))

    check.main([LINKEDIN_URL, "--no-vision"])

    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "closed"
    assert printed["url"] == LINKEDIN_URL
    assert printed["steps"][0]["step"] == "page"
