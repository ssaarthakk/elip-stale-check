from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import parse_qs, urlsplit

import httpx

if TYPE_CHECKING:
    from stale_check.browser import Page

Source = Literal["linkedin", "instahyre", "unstop", "internshala", "foundit", "other"]
Status = Literal["open", "closed", "unknown"]

CLOSED_PHRASES = (
    "no longer accepting applications",
    "no longer accepting",
    "position has been filled",
    "job has expired",
    "applications closed",
    "this job is closed",
)
BLOCKED_STATUSES = (401, 403, 429)
BLOCKED_URL_WORDS = ("authwall", "login", "signin", "checkpoint", "captcha")
BLOCKED_TEXT = (
    "verify you are human",
    "unusual traffic",
    "are you a robot",
    "enable javascript and cookies",
    "access denied",
)
GONE_URL_MARKERS = ("?error=true", "not_found=true", "expJD=true")
SOURCE_CONFIDENCE = 0.9
GENERIC_CONFIDENCE = 0.7
LINKEDIN_JOB_PATH = re.compile(r"^/jobs/view/(?:.*-)?(\d+)/?$")
LINKEDIN_GUEST_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
INSTAHYRE_JOB_PATH = re.compile(r"^/job-(\d+)-[^/]+/?$")
INSTAHYRE_SEARCH_PATH = "/search-jobs"
UNSTOP_JOB_PATH = re.compile(r"^/(?:jobs|internships)/.+-(\d+)/?$")
INTERNSHALA_DETAIL_PATH = re.compile(r"^/(?:job|internship)/detail/[^/]*?(\d+)/?$")
FOUNDIT_JOB_PATH = re.compile(r"^/job/.+-(\d+)/?$")
UNSTOP_API_URL = "https://unstop.com/api/public/competition/{job_id}"
API_CONFIDENCE = 0.95
API_TIMEOUT_SECONDS = 15
JSON_LD_SCRIPT = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE
)


@dataclass(frozen=True)
class Verdict:
    status: Status
    reason: str
    confidence: float


def identify(url: str) -> tuple[Source, str | None]:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if is_host(host, "linkedin.com"):
        job_id = linkedin_job_id(parts.path, parts.query)
        if job_id:
            return "linkedin", job_id
    if is_host(host, "instahyre.com"):
        match = INSTAHYRE_JOB_PATH.match(parts.path)
        if match:
            return "instahyre", match.group(1)
    if is_host(host, "unstop.com"):
        match = UNSTOP_JOB_PATH.match(parts.path)
        if match:
            return "unstop", match.group(1)
    if is_host(host, "internshala.com"):
        match = INTERNSHALA_DETAIL_PATH.match(parts.path)
        if match:
            return "internshala", match.group(1)
    if is_host(host, "foundit.in"):
        match = FOUNDIT_JOB_PATH.match(parts.path)
        if match:
            return "foundit", match.group(1)
    return "other", None


def is_host(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def linkedin_job_id(path: str, query: str) -> str | None:
    match = LINKEDIN_JOB_PATH.match(path)
    if match:
        return match.group(1)
    current = parse_qs(query).get("currentJobId", [""])[0]
    return current if current.isdigit() else None


def page_url(source: Source, job_id: str | None, url: str) -> str:
    if source == "linkedin" and job_id:
        return LINKEDIN_GUEST_URL.format(job_id=job_id)
    return url


def has_jobposting(html: str) -> bool:
    return any('"JobPosting"' in block for block in JSON_LD_SCRIPT.findall(html))


def blocked_status_verdict(status: int) -> Verdict | None:
    if status == 429:
        return Verdict("unknown", "rate limited (429)", 0.0)
    if status in BLOCKED_STATUSES or status >= 500:
        return Verdict("unknown", f"blocked (HTTP {status})", 0.0)
    return None


def blocked_verdict(page: Page) -> Verdict | None:
    if page.status is None:
        return Verdict("unknown", "page did not load", 0.0)
    blocked = blocked_status_verdict(page.status)
    if blocked:
        return blocked
    if any(word in page.final_url for word in BLOCKED_URL_WORDS):
        return Verdict("unknown", "login wall or captcha", 0.0)
    text = page.text.lower()
    if any(phrase in text for phrase in BLOCKED_TEXT):
        return Verdict("unknown", "bot check page", 0.0)
    return None


def linkedin_verdict(page: Page) -> Verdict | None:
    if page.status == 404:
        return Verdict("closed", "deleted", SOURCE_CONFIDENCE)
    if "closed-job" in page.html or "no longer accepting applications" in page.text.lower():
        return Verdict("closed", "no longer accepting applications", SOURCE_CONFIDENCE)
    if "apply-link" in page.html:
        return Verdict("open", "apply button on the page", SOURCE_CONFIDENCE)
    if "top-card-layout__title" in page.html:
        return Verdict("closed", "no apply button on the job card", GENERIC_CONFIDENCE)
    return None


def instahyre_verdict(page: Page) -> Verdict | None:
    if page.status == 404 or urlsplit(page.final_url).path == INSTAHYRE_SEARCH_PATH:
        return Verdict("unknown", "job not found", 0.0)
    posting = has_jobposting(page.html)
    closed_text = "no longer accepting applications" in page.text.lower()
    if closed_text and not posting:
        return Verdict("closed", "no longer accepting applications", SOURCE_CONFIDENCE)
    if posting and not closed_text:
        return Verdict("open", "JobPosting data on the page", SOURCE_CONFIDENCE)
    return None


def internshala_verdict(page: Page) -> Verdict | None:
    if "applications are closed for this job" in page.text.lower():
        return Verdict("closed", "applications closed", SOURCE_CONFIDENCE)
    if has_jobposting(page.html):
        return Verdict("open", "JobPosting data on the page", SOURCE_CONFIDENCE)
    return None


def generic_verdict(page: Page) -> Verdict | None:
    if page.status in (404, 410):
        return Verdict("closed", f"page gone ({page.status})", GENERIC_CONFIDENCE)
    if any(marker in page.final_url for marker in GONE_URL_MARKERS):
        return Verdict("closed", "redirected to an error page", GENERIC_CONFIDENCE)
    text = page.text.lower()
    for phrase in CLOSED_PHRASES:
        if phrase in text:
            return Verdict("closed", f'page says "{phrase}"', GENERIC_CONFIDENCE)
    if has_jobposting(page.html):
        return Verdict("open", "JobPosting data on the page", GENERIC_CONFIDENCE)
    return None


SOURCE_RULES: dict[str, Callable[[Page], Verdict | None]] = {
    "linkedin": linkedin_verdict,
    "instahyre": instahyre_verdict,
    "internshala": internshala_verdict,
}


def page_verdict(source: Source, page: Page) -> Verdict | None:
    blocked = blocked_verdict(page)
    if blocked:
        return blocked
    rule = SOURCE_RULES.get(source)
    return (rule(page) if rule else None) or generic_verdict(page)


def unstop_verdict(body: Any, now: datetime) -> Verdict:
    unexpected = Verdict("unknown", "unexpected response", 0.0)
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return unexpected
    if data.get("status_code") == 404:
        return Verdict("unknown", "unknown job id", 0.0)
    competition = data.get("competition")
    requirements = competition.get("regnRequirements") if isinstance(competition, dict) else None
    if not isinstance(competition, dict) or not isinstance(requirements, dict):
        return unexpected
    if competition.get("status") == "FINISHED":
        return Verdict("closed", "registration finished", API_CONFIDENCE)
    if requirements.get("remain_days") == "Ended":
        return Verdict("closed", "registration ended", API_CONFIDENCE)
    deadline = requirements.get("end_regn_dt")
    if deadline is None:
        return Verdict("open", "registration open", API_CONFIDENCE)
    try:
        deadline_at = datetime.fromisoformat(str(deadline))
    except ValueError:
        return unexpected
    if deadline_at.tzinfo is None:
        return unexpected
    if deadline_at < now:
        return Verdict("closed", "deadline passed", API_CONFIDENCE)
    return Verdict("open", "registration open", API_CONFIDENCE)


def api_verdict(source: Source, job_id: str | None) -> Verdict | None:
    if source != "unstop" or job_id is None:
        return None
    from stale_check import browser

    browser.throttle("unstop.com")
    try:
        response = httpx.get(
            UNSTOP_API_URL.format(job_id=job_id),
            headers={"User-Agent": browser.USER_AGENT},
            timeout=API_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError:
        return Verdict("unknown", "api did not respond", 0.0)
    blocked = blocked_status_verdict(response.status_code)
    if blocked:
        return blocked
    try:
        body = response.json()
    except ValueError:
        return Verdict("unknown", "unexpected response", 0.0)
    return unstop_verdict(body, datetime.now(UTC))
