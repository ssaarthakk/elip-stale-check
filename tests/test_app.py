import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stale_check import browser, check, sources
from stale_check.app import create_app
from stale_check.check import Result, Step

SHOT = "shots/ab12cd34ef56ab78.jpg"
FIRST_FORWARDED_IP = {"X-Forwarded-For": "203.0.113.7, 10.0.0.1"}
OTHER_FORWARDED_IP = {"X-Forwarded-For": "203.0.113.8"}


def now_iso(delta: timedelta = timedelta()) -> str:
    return (datetime.now(UTC) + delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_result(
    url: str,
    status: Any = "open",
    checked_at: str | None = None,
    step: Any = "page",
    screenshot: str | None = SHOT,
) -> Result:
    return Result(
        url=url,
        source=sources.identify(url)[0],
        status=status,
        reason=f"reason for {status}",
        confidence=0.9,
        step=step,
        checked_at=checked_at or now_iso(),
        screenshot=screenshot,
        steps=[Step("page", status, "x", 5)],
        ms=5,
        cost_usd=0.0,
    )


class FakeCheck:
    def __init__(self, statuses: dict[str, str] | None = None) -> None:
        self.statuses = statuses or {}
        self.calls: list[tuple[str, bool]] = []

    def __call__(
        self, url: str, db: sqlite3.Connection, client: object, allow_vision: bool
    ) -> Result:
        self.calls.append((url, allow_vision))
        return make_result(url, self.statuses.get(url, "open"))


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    (tmp_path / "shots").mkdir()
    return tmp_path


@pytest.fixture
def db(data_dir: Path) -> sqlite3.Connection:
    return check.connect(data_dir / "jobs.db")


@pytest.fixture
def api(data_dir: Path) -> TestClient:
    return TestClient(create_app(data_dir, None))


@pytest.fixture
def fake_check(monkeypatch: pytest.MonkeyPatch) -> FakeCheck:
    fake = FakeCheck()
    monkeypatch.setattr(check, "check", fake)
    return fake


@pytest.fixture
def public_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser, "is_public", lambda url: True)


def add_job(
    db: sqlite3.Connection,
    url: str,
    title: str,
    company: str = "Acme",
    location: str = "Pune",
    posted_at: str | None = None,
    elip_pick: int = 0,
) -> None:
    db.execute(
        "INSERT INTO jobs (url, source, title, company, location, posted_at, elip_pick)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (url, sources.identify(url)[0], title, company, location, posted_at, elip_pick),
    )
    db.commit()


def test_search_requires_every_word_in_title_company_or_location(
    api: TestClient, db: sqlite3.Connection
) -> None:
    add_job(db, "https://example.com/1", "React Native Developer")
    add_job(db, "https://example.com/2", "React Developer", company="Native Labs")
    add_job(db, "https://example.com/3", "React Developer", company="Other")
    add_job(db, "https://example.com/4", "Python Developer", location="Native Town")

    urls = [job["url"] for job in api.get("/search", params={"q": "react native"}).json()]

    assert sorted(urls) == ["https://example.com/1", "https://example.com/2"]


def test_search_is_case_insensitive(api: TestClient, db: sqlite3.Connection) -> None:
    add_job(db, "https://example.com/1", "React Native Developer")

    urls = [job["url"] for job in api.get("/search", params={"q": "REACT native"}).json()]

    assert urls == ["https://example.com/1"]


def test_empty_search_lists_elip_picks_first_then_newest(
    api: TestClient, db: sqlite3.Connection
) -> None:
    add_job(db, "https://example.com/old", "Old", posted_at="2026-11-01T00:00:00Z")
    add_job(db, "https://example.com/new", "New", posted_at="2026-12-05T00:00:00Z")
    add_job(db, "https://example.com/pick", "Pick", elip_pick=1)

    urls = [job["url"] for job in api.get("/search", params={"q": ""}).json()]

    assert urls == [
        "https://example.com/pick",
        "https://example.com/new",
        "https://example.com/old",
    ]


def test_search_returns_at_most_50_jobs(api: TestClient, db: sqlite3.Connection) -> None:
    for number in range(60):
        add_job(db, f"https://example.com/{number}", "Dev")

    assert len(api.get("/search").json()) == 50


def test_search_item_carries_badge_and_latest_verdict(
    api: TestClient, db: sqlite3.Connection
) -> None:
    url = "https://example.com/1"
    add_job(db, url, "Dev", company="Acme", location="Pune", elip_pick=1)
    check.save(db, make_result(url, "open", checked_at="2026-12-01T00:00:00Z"))
    check.save(db, make_result(url, "closed", checked_at="2026-12-08T10:00:00Z"))

    [job] = api.get("/search").json()

    assert job == {
        "url": url,
        "source": "other",
        "title": "Dev",
        "company": "Acme",
        "location": "Pune",
        "posted_at": None,
        "elip_pick": 1,
        "aggregator_badge": "Live (estimated)",
        "verdict": {
            "status": "closed",
            "reason": "reason for closed",
            "confidence": 0.9,
            "checked_at": "2026-12-08T10:00:00Z",
            "screenshot_url": "/shots/ab12cd34ef56ab78.jpg",
        },
    }


def test_search_item_without_a_check_has_no_verdict(
    api: TestClient, db: sqlite3.Connection
) -> None:
    add_job(db, "https://example.com/1", "Dev")

    [job] = api.get("/search").json()

    assert job["verdict"] is None


def test_search_verdict_without_screenshot_has_no_screenshot_url(
    api: TestClient, db: sqlite3.Connection
) -> None:
    url = "https://example.com/1"
    add_job(db, url, "Dev")
    check.save(db, make_result(url, "unknown", screenshot=None))

    [job] = api.get("/search").json()

    assert job["verdict"]["screenshot_url"] is None


def test_stats_merges_eval_numbers_with_pick_counts(
    api: TestClient, db: sqlite3.Connection, data_dir: Path
) -> None:
    (data_dir / "eval.json").write_text(json.dumps({"labelled": 80, "stale_share": 0.1}))
    for number, status in enumerate(["closed", "closed", "open"]):
        url = f"https://example.com/pick{number}"
        add_job(db, url, "Pick", elip_pick=1)
        check.save(db, make_result(url, status))
    add_job(db, "https://example.com/seeded", "Seeded")
    check.save(db, make_result("https://example.com/seeded", "closed"))

    assert api.get("/stats").json() == {
        "labelled": 80,
        "stale_share": 0.1,
        "picks": 3,
        "picks_closed": 2,
    }


def test_shots_are_served(api: TestClient, data_dir: Path) -> None:
    (data_dir / "shots" / "ab12cd34ef56ab78.jpg").write_bytes(b"jpeg-bytes")

    response = api.get("/shots/ab12cd34ef56ab78.jpg")

    assert response.status_code == 200
    assert response.content == b"jpeg-bytes"


def test_check_rejects_a_private_url(api: TestClient, fake_check: FakeCheck) -> None:
    response = api.post("/check", json={"url": "http://127.0.0.1/"})

    assert response.status_code == 400
    assert response.json() == {"error": "url not allowed"}
    assert fake_check.calls == []


@pytest.mark.usefixtures("public_urls")
def test_check_returns_the_result_as_json(api: TestClient, fake_check: FakeCheck) -> None:
    fake_check.statuses["https://example.com/1"] = "closed"

    response = api.post("/check", json={"url": "https://example.com/1"})

    assert response.status_code == 200
    body = response.json()
    assert body["url"] == "https://example.com/1"
    assert body["status"] == "closed"
    assert body["steps"] == [{"step": "page", "outcome": "closed", "detail": "x", "ms": 5}]


@pytest.mark.usefixtures("public_urls")
def test_sixth_check_from_one_ip_in_a_minute_is_refused(
    api: TestClient, fake_check: FakeCheck
) -> None:
    codes = [
        api.post("/check", json={"url": "https://example.com/1"}, headers=FIRST_FORWARDED_IP)
        for _ in range(6)
    ]

    assert [response.status_code for response in codes] == [200, 200, 200, 200, 200, 429]
    assert codes[5].json() == {"error": "too many checks, try again in a minute"}
    assert len(fake_check.calls) == 5


@pytest.mark.usefixtures("public_urls")
def test_check_limit_is_per_first_forwarded_ip(api: TestClient, fake_check: FakeCheck) -> None:
    for _ in range(5):
        api.post("/check", json={"url": "https://example.com/1"}, headers=FIRST_FORWARDED_IP)

    other = api.post("/check", json={"url": "https://example.com/1"}, headers=OTHER_FORWARDED_IP)

    assert other.status_code == 200


@pytest.mark.usefixtures("public_urls")
def test_invalid_urls_do_not_use_up_the_check_limit(
    api: TestClient, fake_check: FakeCheck, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(browser, "is_public", lambda url: False)
        for _ in range(6):
            api.post("/check", json={"url": "http://10.0.0.1/"})

    assert api.post("/check", json={"url": "https://example.com/1"}).status_code == 200


def save_vision_checks(db: sqlite3.Connection, today: int, yesterday: int) -> None:
    for number in range(today):
        check.save(db, make_result(f"https://example.com/t{number}", step="vision"))
    for number in range(yesterday):
        stamp = now_iso(timedelta(days=-1))
        check.save(
            db, make_result(f"https://example.com/y{number}", step="vision", checked_at=stamp)
        )


@pytest.mark.usefixtures("public_urls")
def test_check_allows_vision_while_under_500_vision_checks_today(
    api: TestClient, db: sqlite3.Connection, fake_check: FakeCheck
) -> None:
    save_vision_checks(db, today=499, yesterday=5)

    api.post("/check", json={"url": "https://example.com/1"})

    assert fake_check.calls == [("https://example.com/1", True)]


@pytest.mark.usefixtures("public_urls")
def test_check_skips_vision_after_500_vision_checks_today(
    api: TestClient, db: sqlite3.Connection, fake_check: FakeCheck
) -> None:
    save_vision_checks(db, today=500, yesterday=0)

    api.post("/check", json={"url": "https://example.com/1"})

    assert fake_check.calls == [("https://example.com/1", False)]


def status_request(*urls: str) -> dict[str, Any]:
    return {
        "jobs": [
            {"stable_job_id": f"id{number}", "apply_url": url} for number, url in enumerate(urls)
        ]
    }


@pytest.mark.usefixtures("public_urls")
def test_jobs_status_maps_verdicts_to_not_accepting(api: TestClient, fake_check: FakeCheck) -> None:
    fake_check.statuses = {
        "https://example.com/closed": "closed",
        "https://example.com/open": "open",
        "https://example.com/unknown": "unknown",
    }

    response = api.post(
        "/jobs/status",
        json=status_request(
            "https://example.com/closed", "https://example.com/open", "https://example.com/unknown"
        ),
    )

    body = response.json()
    assert response.status_code == 200
    assert [body[key]["not_accepting"] for key in ("id0", "id1", "id2")] == [True, False, None]
    assert body["id0"] == {
        "not_accepting": True,
        "confidence": 0.9,
        "reason": "reason for closed",
        "checked_at": body["id0"]["checked_at"],
        "evidence_url": "/shots/ab12cd34ef56ab78.jpg",
    }


def test_jobs_status_refuses_more_than_50_jobs(api: TestClient, fake_check: FakeCheck) -> None:
    urls = [f"https://example.com/{number}" for number in range(51)]

    response = api.post("/jobs/status", json=status_request(*urls))

    assert response.status_code == 400
    assert fake_check.calls == []


@pytest.mark.usefixtures("public_urls")
def test_jobs_status_accepts_exactly_50_jobs(api: TestClient, fake_check: FakeCheck) -> None:
    urls = [f"https://example.com/{number}" for number in range(50)]

    response = api.post("/jobs/status", json=status_request(*urls), headers=FIRST_FORWARDED_IP)

    assert response.status_code == 200
    assert len(response.json()) == 50


@pytest.mark.usefixtures("public_urls")
def test_jobs_status_returns_a_fresh_saved_result_without_checking(
    api: TestClient, db: sqlite3.Connection, fake_check: FakeCheck
) -> None:
    url = "https://example.com/1"
    check.save(db, make_result(url, "closed"))

    body = api.post("/jobs/status", json=status_request(url)).json()

    assert body["id0"]["not_accepting"] is True
    assert fake_check.calls == []


def test_jobs_status_gives_null_for_a_url_that_is_not_allowed(
    api: TestClient, fake_check: FakeCheck
) -> None:
    body = api.post("/jobs/status", json=status_request("http://127.0.0.1/")).json()

    assert body["id0"]["not_accepting"] is None
    assert body["id0"]["reason"] == "url not allowed"
    assert fake_check.calls == []


@pytest.mark.usefixtures("public_urls")
def test_jobs_status_stops_fresh_checks_past_the_ip_limit_but_still_serves_saved_ones(
    api: TestClient, db: sqlite3.Connection, fake_check: FakeCheck
) -> None:
    saved_url = "https://example.com/saved"
    check.save(db, make_result(saved_url, "closed"))
    urls = [f"https://example.com/{number}" for number in range(7)]

    body = api.post(
        "/jobs/status", json=status_request(*urls, saved_url), headers=FIRST_FORWARDED_IP
    ).json()

    assert len(fake_check.calls) == 5
    assert body["id4"]["not_accepting"] is False
    assert body["id5"]["not_accepting"] is None
    assert body["id5"]["reason"] == "not checked: rate limit"
    assert body["id5"]["evidence_url"] is None
    assert body["id7"]["not_accepting"] is True


@pytest.mark.usefixtures("public_urls")
def test_jobs_status_shares_the_limit_with_check(api: TestClient, fake_check: FakeCheck) -> None:
    for _ in range(5):
        api.post("/check", json={"url": "https://example.com/1"}, headers=FIRST_FORWARDED_IP)

    body = api.post(
        "/jobs/status", json=status_request("https://example.com/2"), headers=FIRST_FORWARDED_IP
    ).json()

    assert body["id0"]["reason"] == "not checked: rate limit"


def test_root_serves_the_demo_page(api: TestClient) -> None:
    response = api.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Check any job URL" in response.text


def test_api_routes_still_win_over_the_demo_page(api: TestClient) -> None:
    assert api.get("/search").status_code == 200
