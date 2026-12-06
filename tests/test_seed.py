import json
import sqlite3
from collections import Counter
from pathlib import Path

import httpx
import pytest

from scripts import seed
from scripts.seed import Job
from stale_check import browser, check

FIXTURES = Path(__file__).parent / "fixtures"
LINKEDIN_PAGE = (FIXTURES / "seed_linkedin.html").read_text(encoding="utf-8")
UNSTOP_BODY = json.loads((FIXTURES / "seed_unstop.json").read_text(encoding="utf-8"))
INSTAHYRE_BODY = json.loads((FIXTURES / "seed_instahyre.json").read_text(encoding="utf-8"))


@pytest.fixture
def db() -> sqlite3.Connection:
    return check.connect(Path(":memory:"))


@pytest.fixture
def throttled_hosts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    hosts: list[str] = []
    monkeypatch.setattr(browser, "throttle", hosts.append)
    return hosts


def listing_site(requests: list[httpx.Request], failing_host: str | None = None) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host == failing_host:
            return httpx.Response(429)
        if request.url.host == "www.linkedin.com":
            return httpx.Response(200, text=LINKEDIN_PAGE)
        if request.url.host == "unstop.com":
            return httpx.Response(200, json=UNSTOP_BODY)
        return httpx.Response(200, json=INSTAHYRE_BODY)

    return seed.make_client(httpx.MockTransport(handle))


def test_linkedin_cards_become_jobs() -> None:
    jobs = seed.parse_linkedin(LINKEDIN_PAGE)

    assert len(jobs) == 4
    assert jobs[0] == Job(
        url="https://www.linkedin.com/jobs/view/4492573591",
        title="Python Developer",
        company="V2 Retail Ltd",
        location="Gurugram, Haryana, India",
        posted_at="2026-11-20",
        applicants=None,
    )
    assert jobs[3].title == "Python Developer | SDE 2 | JCP"
    assert jobs[3].location == "Mumbai Metropolitan Region"
    assert jobs[1].posted_at == "2026-08-31"


def test_unstop_listing_becomes_jobs_with_utc_posted_time_and_applicants() -> None:
    jobs = seed.parse_unstop(UNSTOP_BODY)

    assert jobs[0] == Job(
        url="https://unstop.com/jobs/customer-support-executive-girnar-group-1846086",
        title="Customer Support Executive",
        company="Girnar Group",
        location="Jaipur",
        posted_at="2026-12-06T11:40:12Z",
        applicants=12,
    )
    assert jobs[1].title == "Sales Executive"
    assert jobs[1].location == "online"
    assert jobs[2].location == "Chandigarh, Mohali"
    assert jobs[2].posted_at == "2026-10-13T12:45:42Z"


def test_instahyre_listing_becomes_jobs_without_posted_time() -> None:
    jobs = seed.parse_instahyre(INSTAHYRE_BODY)

    assert jobs[0] == Job(
        url="https://www.instahyre.com/job-447488-sr-manager-software-engineering-at-roku-bangalore/",
        title="Sr. Manager - Software Engineering",
        company="Roku",
        location="Bangalore",
        posted_at=None,
        applicants=None,
    )
    assert len(jobs) == 3


def test_a_listing_of_another_shape_is_rejected() -> None:
    with pytest.raises(ValueError, match="unstop"):
        seed.parse_unstop({"data": {}})
    with pytest.raises(ValueError, match="instahyre"):
        seed.parse_instahyre({"results": []})


def test_seed_asks_each_site_for_its_pages(
    db: sqlite3.Connection, throttled_hosts: list[str]
) -> None:
    requests: list[httpx.Request] = []

    seed.seed(db, listing_site(requests))

    linkedin = [r for r in requests if r.url.host == "www.linkedin.com"]
    assert [r.url.params["keywords"] for r in linkedin] == [
        "software engineer intern",
        "react native",
        "python developer",
        "full stack developer",
    ]
    assert {r.url.params["location"] for r in linkedin} == {"India"}
    assert {r.url.params["start"] for r in linkedin} == {"0"}
    unstop = [r for r in requests if r.url.host == "unstop.com"]
    assert [r.url.params["page"] for r in unstop] == ["1", "400"]
    assert Counter(throttled_hosts) == {
        "www.linkedin.com": 4,
        "unstop.com": 2,
        "www.instahyre.com": 1,
    }


def test_seed_twice_adds_no_duplicate_rows(
    db: sqlite3.Connection, throttled_hosts: list[str]
) -> None:
    seed.seed(db, listing_site([]))
    seed.seed(db, listing_site([]))

    rows = db.execute("SELECT url, source FROM jobs ORDER BY url").fetchall()
    assert len(rows) == 10
    assert len({url for url, _ in rows}) == 10
    assert Counter(source for _, source in rows) == {"linkedin": 4, "unstop": 3, "instahyre": 3}


def test_seed_updates_a_known_job_and_keeps_its_pick_flag_and_label(
    db: sqlite3.Connection, throttled_hosts: list[str]
) -> None:
    url = "https://unstop.com/jobs/customer-support-executive-girnar-group-1846086"
    db.execute(
        "INSERT INTO jobs (url, source, title, elip_pick, label) "
        "VALUES (?, 'unstop', 'old', 1, 'closed')",
        (url,),
    )

    seed.seed(db, listing_site([]))

    row = db.execute(
        "SELECT title, company, posted_at, applicants, elip_pick, label FROM jobs WHERE url = ?",
        (url,),
    ).fetchone()
    assert row == (
        "Customer Support Executive",
        "Girnar Group",
        "2026-12-06T11:40:12Z",
        12,
        1,
        "closed",
    )


def test_a_failing_site_stops_the_seed_with_its_error(
    db: sqlite3.Connection, throttled_hosts: list[str]
) -> None:
    with pytest.raises(httpx.HTTPStatusError):
        seed.seed(db, listing_site([], failing_host="www.linkedin.com"))
