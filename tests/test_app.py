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


def add_pick(
    db: sqlite3.Connection,
    url: str,
    label: str,
    status: str | None,
    step: str = "page",
    company: str = "Acme",
) -> None:
    add_job(db, url, "Dev", company=company, elip_pick=1)
    db.execute("UPDATE jobs SET label = ? WHERE url = ?", (label, url))
    db.commit()
    if status:
        check.save(db, make_result(url, "open", checked_at="2026-12-01T00:00:00Z"))
        check.save(db, make_result(url, status, step=step))


def test_stats_counts_picks_by_label_and_latest_check(
    api: TestClient, db: sqlite3.Connection
) -> None:
    add_pick(db, "https://unstop.com/jobs/a-1", "closed", "closed", step="api")
    add_pick(db, "https://example.com/p1", "closed", "closed", step="page")
    add_pick(db, "https://example.com/p2", "closed", "closed", step="page")
    add_pick(db, "https://example.com/p3", "closed", "closed", step="page")
    add_pick(db, "https://example.com/v1", "closed", "closed", step="vision")
    add_pick(db, "https://example.com/u1", "closed", "unknown")
    add_pick(db, "https://example.com/o1", "closed", "open")
    add_pick(db, "https://example.com/never", "closed", None)
    add_pick(db, "https://example.com/open1", "open", "open")
    add_pick(db, "https://example.com/open2", "open", "closed")
    add_pick(db, "https://example.com/open3", "open", "unknown")
    add_job(db, "https://example.com/seeded", "Seeded")
    check.save(db, make_result("https://example.com/seeded", "closed"))

    body = api.get("/stats").json()

    assert {key: value for key, value in body.items() if key != "closed_picks"} == {
        "picks": 11,
        "labelled_closed": 8,
        "marked_closed": {"api": 1, "page": 3, "vision": 1},
        "left_unknown": 1,
        "labelled_open": 3,
        "open_marked_closed": 1,
    }


def test_stats_works_without_eval_json(api: TestClient, data_dir: Path) -> None:
    assert not (data_dir / "eval.json").exists()

    response = api.get("/stats")

    assert response.status_code == 200
    assert response.json()["picks"] == 0


def test_stats_lists_only_the_labelled_closed_picks_with_their_latest_verdict(
    api: TestClient, db: sqlite3.Connection
) -> None:
    add_pick(db, "https://www.linkedin.com/jobs/view/123", "closed", "unknown", company="Weskill")
    add_pick(db, "https://example.com/open1", "open", "closed", company="OpenCo")
    db.execute("UPDATE checks SET screenshot = NULL")
    db.commit()
    add_pick(db, "https://example.com/c1", "closed", "closed", company="Chevron")
    add_pick(db, "https://example.com/never", "closed", None, company="Never")

    assert api.get("/stats").json()["closed_picks"] == [
        {
            "company": "Chevron",
            "source": "other",
            "status": "closed",
            "reason": "reason for closed",
            "screenshot_url": "/shots/ab12cd34ef56ab78.jpg",
        },
        {
            "company": "Never",
            "source": "other",
            "status": None,
            "reason": None,
            "screenshot_url": None,
        },
        {
            "company": "Weskill",
            "source": "linkedin",
            "status": "unknown",
            "reason": "reason for unknown",
            "screenshot_url": None,
        },
    ]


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
    response = api.get("/stats")

    assert response.headers["content-type"] == "application/json"


def test_search_route_is_gone(api: TestClient) -> None:
    assert api.get("/search", params={"q": "intern"}).status_code == 404


def test_demo_page_has_no_search_box_job_list_or_stats_panel(api: TestClient) -> None:
    page = api.get("/").text

    assert 'type="search"' not in page
    assert "/search" not in page
    assert "stale_share" not in page
    assert "Live (estimated)" not in page


def test_demo_page_names_the_steps_plainly(api: TestClient) -> None:
    page = api.get("/").text

    for name in ("1. Job board API", "2. Page rules", "3. AI vision (Claude Haiku)"):
        assert name in page


def test_demo_page_offers_three_example_urls(api: TestClient) -> None:
    page = api.get("/").text

    assert "Try one" in page
    assert "https://unstop.com/internships/software-engineer-internship-visa-inc-1819764" in page
    assert "https://www.instahyre.com/job-492197-" in page
    assert "https://careers.zerodha.com/" in page
    assert page.count('class="example"') == 3


def test_demo_page_builds_the_headline_from_stats(api: TestClient) -> None:
    page = api.get("/").text

    assert 'getJson("/stats")' in page
    assert "Elip showed 9" not in page
    assert "of the 11 open picks" not in page
