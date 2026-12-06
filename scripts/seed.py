import html
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from stale_check import browser, check, sources

LINKEDIN_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
LINKEDIN_JOB_URL = "https://www.linkedin.com/jobs/view/{job_id}"
LINKEDIN_KEYWORDS = (
    "software engineer intern",
    "react native",
    "python developer",
    "full stack developer",
)
LINKEDIN_LOCATION = "India"
UNSTOP_URL = "https://unstop.com/api/public/opportunity/search-result"
UNSTOP_PAGES = (1, 400)
UNSTOP_PAGE_SIZE = 15
UNSTOP_DATE_FORMAT = "%Y-%m-%d %H:%M:%S GMT%z"
INSTAHYRE_URL = "https://www.instahyre.com/api/v1/job_search"
REQUEST_TIMEOUT_SECONDS = 15
LINKEDIN_CARD = re.compile(r"<li>.*?</li>", re.DOTALL)
LINKEDIN_ID = re.compile(r"urn:li:jobPosting:(\d+)")
LINKEDIN_DATE = re.compile(r'<time[^>]*datetime="([^"]+)"')
HTML_TAG = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class Job:
    url: str
    title: str
    company: str
    location: str | None
    posted_at: str | None
    applicants: int | None


def plain_text(fragment: str) -> str:
    return " ".join(html.unescape(HTML_TAG.sub("", fragment)).split())


def card_text(card: str, css_class: str) -> str | None:
    found = re.search(rf'class="{css_class}">(.*?)</(?:h3|h4|span)>', card, re.DOTALL)
    return plain_text(found.group(1)) if found else None


def linkedin_job(card: str) -> Job:
    job_id = LINKEDIN_ID.search(card)
    title = card_text(card, "base-search-card__title")
    company = card_text(card, "base-search-card__subtitle")
    if job_id is None or title is None or company is None:
        raise ValueError("unexpected linkedin card")
    posted = LINKEDIN_DATE.search(card)
    return Job(
        url=LINKEDIN_JOB_URL.format(job_id=job_id.group(1)),
        title=title,
        company=company,
        location=card_text(card, "job-search-card__location"),
        posted_at=posted.group(1) if posted else None,
        applicants=None,
    )


def parse_linkedin(page: str) -> list[Job]:
    return [linkedin_job(card) for card in LINKEDIN_CARD.findall(page)]


def unstop_job(item: Any) -> Job:
    cities = ", ".join(place["city"] for place in item["locations"] if place["city"])
    approved = item.get("approved_date")
    posted_at = (
        datetime.strptime(approved, UNSTOP_DATE_FORMAT)
        .astimezone(UTC)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
        if approved
        else None
    )
    return Job(
        url=item["seo_url"],
        title=item["title"].strip(),
        company=item["organisation"]["name"],
        location=cities or item["region"],
        posted_at=posted_at,
        applicants=item.get("registerCount"),
    )


def parse_unstop(body: Any) -> list[Job]:
    try:
        return [unstop_job(item) for item in body["data"]["data"]]
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError(f"unexpected unstop listing: {error!r}") from error


def parse_instahyre(body: Any) -> list[Job]:
    try:
        return [
            Job(
                url=item["public_url"],
                title=item["title"],
                company=item["employer"]["company_name"],
                location=item["locations"],
                posted_at=None,
                applicants=None,
            )
            for item in body["objects"]
        ]
    except (KeyError, TypeError) as error:
        raise ValueError(f"unexpected instahyre listing: {error!r}") from error


def wait_for_turn(request: httpx.Request) -> None:
    browser.throttle(request.url.host)


def raise_for_error(response: httpx.Response) -> None:
    response.raise_for_status()


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": browser.USER_AGENT},
        timeout=REQUEST_TIMEOUT_SECONDS,
        transport=transport,
        event_hooks={"request": [wait_for_turn], "response": [raise_for_error]},
    )


def save(db: sqlite3.Connection, jobs: list[Job], label: str) -> None:
    for job in jobs:
        db.execute(
            "INSERT INTO jobs (url, source, title, company, location, posted_at, applicants) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(url) DO UPDATE SET source = excluded.source, title = excluded.title, "
            "company = excluded.company, location = excluded.location, "
            "posted_at = excluded.posted_at, applicants = excluded.applicants",
            (
                job.url,
                sources.identify(job.url)[0],
                job.title,
                job.company,
                job.location,
                job.posted_at,
                job.applicants,
            ),
        )
    db.commit()
    print(f"{label}: {len(jobs)} jobs")


def seed(db: sqlite3.Connection, client: httpx.Client) -> None:
    for keyword in LINKEDIN_KEYWORDS:
        page = client.get(
            LINKEDIN_URL,
            params={"keywords": keyword, "location": LINKEDIN_LOCATION, "start": 0},
        ).text
        save(db, parse_linkedin(page), f"linkedin {keyword}")
    for number in UNSTOP_PAGES:
        body = client.get(
            UNSTOP_URL,
            params={"opportunity": "jobs", "per_page": UNSTOP_PAGE_SIZE, "page": number},
        ).json()
        save(db, parse_unstop(body), f"unstop page {number}")
    body = client.get(INSTAHYRE_URL, params={"job_type": 0, "company_size": 0}).json()
    save(db, parse_instahyre(body), "instahyre")


def main() -> None:
    db = check.connect()
    with make_client() as client:
        seed(db, client)
    total = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    print(f"{total} jobs in data/jobs.db")


if __name__ == "__main__":
    main()
