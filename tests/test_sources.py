import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from stale_check import browser
from stale_check.browser import Page
from stale_check.sources import (
    Verdict,
    api_verdict,
    has_jobposting,
    identify,
    page_url,
    page_verdict,
    unstop_verdict,
)
from tests.conftest import FIXTURES, load_fixture

UNSTOP_NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
UNSTOP_API = "https://unstop.com/api/public/competition/1844762"

JOB_POSTING_HTML = (
    '<html><head><script type="application/ld+json">'
    '{"@context": "https://schema.org", "@type": "JobPosting", "title": "Dev"}'
    "</script></head><body>Dev</body></html>"
)


def make_page(
    status: int | None = 200,
    final_url: str = "https://example.com/careers/1",
    text: str = "",
    html: str = "",
) -> Page:
    return Page(status, final_url, text, html, None, b"")


def test_identify_linkedin_slug_url() -> None:
    url = "https://www.linkedin.com/jobs/view/react-dev-at-x-4012345678"
    assert identify(url) == ("linkedin", "4012345678")


def test_identify_linkedin_bare_id_and_regional_host() -> None:
    assert identify("https://in.linkedin.com/jobs/view/4012345678/") == ("linkedin", "4012345678")


def test_identify_linkedin_current_job_id_query() -> None:
    url = "https://www.linkedin.com/jobs/collections/recommended/?currentJobId=4012345678"
    assert identify(url) == ("linkedin", "4012345678")


def test_identify_linkedin_non_job_page_is_other() -> None:
    assert identify("https://www.linkedin.com/company/elip") == ("other", None)


def test_identify_unknown_host_is_other() -> None:
    assert identify("https://example.com/careers/1") == ("other", None)


def test_identify_host_must_be_linkedin_not_just_contain_it() -> None:
    assert identify("https://notlinkedin.com/jobs/view/4012345678") == ("other", None)


def test_page_url_linkedin_uses_guest_api() -> None:
    assert page_url(
        "linkedin", "4012345678", "https://www.linkedin.com/jobs/view/x-4012345678"
    ) == ("https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4012345678")


def test_page_url_other_keeps_original_url() -> None:
    assert page_url("other", None, "https://example.com/careers/1") == (
        "https://example.com/careers/1"
    )


def test_has_jobposting_true_for_json_ld_job_posting() -> None:
    assert has_jobposting(JOB_POSTING_HTML)


def test_has_jobposting_false_without_json_ld() -> None:
    assert not has_jobposting("<html><body>JobPosting</body></html>")


def test_has_jobposting_false_for_other_json_ld() -> None:
    other = '<script type="application/ld+json">{"@type": "Organization"}</script>'
    assert not has_jobposting(other)


def test_linkedin_closed_page_is_closed() -> None:
    verdict = page_verdict("linkedin", load_fixture("linkedin_closed"))
    assert verdict == Verdict("closed", "no longer accepting applications", 0.9)


def test_linkedin_open_page_is_open() -> None:
    verdict = page_verdict("linkedin", load_fixture("linkedin_open"))
    assert verdict is not None
    assert verdict.status == "open"
    assert verdict.confidence == 0.9


def test_linkedin_job_card_without_apply_button_is_closed() -> None:
    verdict = page_verdict("linkedin", load_fixture("linkedin_no_apply"))
    assert verdict == Verdict("closed", "no apply button on the job card", 0.7)


def test_linkedin_404_is_closed_deleted() -> None:
    verdict = page_verdict("linkedin", load_fixture("linkedin_deleted"))
    assert verdict == Verdict("closed", "deleted", 0.9)


def test_linkedin_429_is_unknown_rate_limited() -> None:
    verdict = page_verdict("linkedin", load_fixture("linkedin_rate_limited"))
    assert verdict == Verdict("unknown", "rate limited (429)", 0.0)


def test_linkedin_page_without_markers_is_undecided() -> None:
    assert page_verdict("linkedin", make_page(text="Some job", html="<p>Some job</p>")) is None


@pytest.mark.parametrize("status", [None, 401, 403, 503])
def test_blocked_status_is_unknown(status: int | None) -> None:
    verdict = page_verdict("other", make_page(status=status))
    assert verdict is not None
    assert verdict.status == "unknown"
    assert verdict.confidence == 0.0


@pytest.mark.parametrize("word", ["authwall", "login", "signin", "checkpoint", "captcha"])
def test_blocked_final_url_is_unknown(word: str) -> None:
    page = make_page(final_url=f"https://www.linkedin.com/{word}?session_redirect=x")
    verdict = page_verdict("linkedin", page)
    assert verdict is not None
    assert verdict.status == "unknown"


@pytest.mark.parametrize(
    "text",
    [
        "Please Verify You Are Human",
        "unusual traffic from your network",
        "Are you a robot?",
        "Enable JavaScript and cookies to continue",
        "Access Denied",
    ],
)
def test_blocked_text_is_unknown(text: str) -> None:
    verdict = page_verdict("other", make_page(text=text))
    assert verdict is not None
    assert verdict.status == "unknown"


def test_blocked_beats_closed_phrase() -> None:
    page = make_page(status=403, text="No longer accepting applications")
    verdict = page_verdict("other", page)
    assert verdict is not None
    assert verdict.status == "unknown"


@pytest.mark.parametrize("status", [404, 410])
def test_other_page_gone_is_closed(status: int) -> None:
    verdict = page_verdict("other", make_page(status=status))
    assert verdict is not None
    assert verdict.status == "closed"
    assert verdict.confidence == 0.7


@pytest.mark.parametrize("suffix", ["?error=true", "?not_found=true", "?expJD=true"])
def test_other_page_error_redirect_is_closed(suffix: str) -> None:
    verdict = page_verdict("other", make_page(final_url=f"https://example.com/jobs{suffix}"))
    assert verdict is not None
    assert verdict.status == "closed"


def test_other_page_closed_phrase_is_closed() -> None:
    verdict = page_verdict("other", make_page(text="Sorry. This position has been filled."))
    assert verdict is not None
    assert verdict.status == "closed"
    assert verdict.confidence == 0.7
    assert "position has been filled" in verdict.reason


def test_other_page_job_posting_json_ld_is_open() -> None:
    verdict = page_verdict("other", make_page(text="Developer", html=JOB_POSTING_HTML))
    assert verdict == Verdict("open", "JobPosting data on the page", 0.7)


def test_other_page_closed_phrase_beats_job_posting_json_ld() -> None:
    page = make_page(text="This job is closed", html=JOB_POSTING_HTML)
    verdict = page_verdict("other", page)
    assert verdict is not None
    assert verdict.status == "closed"


def test_other_page_with_no_signal_is_undecided() -> None:
    assert page_verdict("other", make_page(text="Welcome", html="<p>Welcome</p>")) is None


def test_identify_instahyre_job_url() -> None:
    url = "https://www.instahyre.com/job-492197-university-hire-software-engineer-at-chevron/"
    assert identify(url) == ("instahyre", "492197")


def test_identify_instahyre_without_trailing_slash() -> None:
    url = "https://www.instahyre.com/job-492197-python-developer-at-x-bangalore"
    assert identify(url) == ("instahyre", "492197")


def test_identify_instahyre_non_job_page_is_other() -> None:
    assert identify("https://www.instahyre.com/entry-level-ansible-jobs/") == ("other", None)


def test_identify_unstop_job_url() -> None:
    url = "https://unstop.com/jobs/customer-support-executive-girnar-group-1846086"
    assert identify(url) == ("unstop", "1846086")


def test_identify_unstop_internship_url() -> None:
    url = "https://unstop.com/internships/software-engineer-internship-2027-agoda-1821519"
    assert identify(url) == ("unstop", "1821519")


def test_identify_unstop_non_job_page_is_other() -> None:
    assert identify("https://unstop.com/competitions/hackathon-1846086") == ("other", None)


def test_identify_host_must_be_instahyre_or_unstop() -> None:
    assert identify("https://notinstahyre.com/job-492197-x/") == ("other", None)
    assert identify("https://notunstop.com/jobs/x-1846086") == ("other", None)


def test_instahyre_closed_page_is_closed() -> None:
    verdict = page_verdict("instahyre", load_fixture("instahyre_closed"))
    assert verdict == Verdict("closed", "no longer accepting applications", 0.9)


def test_instahyre_open_page_is_open() -> None:
    verdict = page_verdict("instahyre", load_fixture("instahyre_open"))
    assert verdict == Verdict("open", "JobPosting data on the page", 0.9)


def test_instahyre_redirect_to_search_is_unknown() -> None:
    verdict = page_verdict("instahyre", load_fixture("instahyre_not_found"))
    assert verdict == Verdict("unknown", "job not found", 0.0)


def test_instahyre_404_is_unknown_not_closed() -> None:
    page = make_page(status=404, final_url="https://www.instahyre.com/job-1-x/")
    assert page_verdict("instahyre", page) == Verdict("unknown", "job not found", 0.0)


def test_instahyre_closed_text_with_job_posting_is_left_to_generic_rules() -> None:
    page = make_page(text="This job is no longer accepting applications", html=JOB_POSTING_HTML)
    verdict = page_verdict("instahyre", page)
    assert verdict is not None
    assert verdict.status == "closed"
    assert verdict.confidence == 0.7


def test_instahyre_page_without_markers_is_undecided() -> None:
    assert page_verdict("instahyre", make_page(text="Welcome", html="<p>Welcome</p>")) is None


def unstop_body(name: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return body


def test_unstop_finished_job_is_closed() -> None:
    verdict = unstop_verdict(unstop_body("unstop_finished"), UNSTOP_NOW)
    assert verdict == Verdict("closed", "registration finished", 0.95)


def test_unstop_ended_with_regn_open_still_set_is_closed() -> None:
    body = unstop_body("unstop_finished")
    competition = body["data"]["competition"]
    competition["status"] = "LIVE"
    assert competition["regn_open"] == 1
    assert unstop_verdict(body, UNSTOP_NOW) == Verdict("closed", "registration ended", 0.95)


def test_unstop_past_end_date_is_closed() -> None:
    body = unstop_body("unstop_open")
    assert unstop_verdict(body, UNSTOP_NOW).status == "open"
    after_deadline = datetime(2026, 12, 25, tzinfo=UTC)
    assert unstop_verdict(body, after_deadline) == Verdict("closed", "deadline passed", 0.95)


def test_unstop_open_job_is_open() -> None:
    assert unstop_verdict(unstop_body("unstop_open"), UNSTOP_NOW) == Verdict(
        "open", "registration open", 0.95
    )


def test_unstop_bogus_id_is_unknown() -> None:
    verdict = unstop_verdict(unstop_body("unstop_bogus"), UNSTOP_NOW)
    assert verdict == Verdict("unknown", "unknown job id", 0.0)


@pytest.mark.parametrize("body", [{}, {"data": None}, {"data": {"competition": "x"}}, []])
def test_unstop_unexpected_body_is_unknown(body: Any) -> None:
    verdict = unstop_verdict(body, UNSTOP_NOW)
    assert verdict == Verdict("unknown", "unexpected response", 0.0)


def test_unstop_missing_end_date_is_not_closed() -> None:
    body = unstop_body("unstop_open")
    body["data"]["competition"]["regnRequirements"]["end_regn_dt"] = None
    assert unstop_verdict(body, datetime(2030, 1, 1, tzinfo=UTC)).status == "open"


def fake_get(
    response: httpx.Response | Exception, calls: list[tuple[str, dict[str, str], float]]
) -> Any:
    def get(url: str, headers: dict[str, str], timeout: float) -> httpx.Response:
        calls.append((url, headers, timeout))
        if isinstance(response, Exception):
            raise response
        return response

    return get


def test_api_verdict_unstop_reads_the_public_api(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, str], float]] = []
    body = unstop_body("unstop_finished")
    monkeypatch.setattr(httpx, "get", fake_get(httpx.Response(200, json=body), calls))
    assert api_verdict("unstop", "1844762") == Verdict("closed", "registration finished", 0.95)
    assert calls == [(UNSTOP_API, {"User-Agent": browser.USER_AGENT}, 15)]
    assert "unstop.com" in browser.next_allowed


@pytest.mark.parametrize("source", ["linkedin", "instahyre", "internshala", "foundit", "other"])
def test_api_verdict_is_none_for_every_other_source(
    monkeypatch: pytest.MonkeyPatch, source: Any
) -> None:
    calls: list[tuple[str, dict[str, str], float]] = []
    monkeypatch.setattr(httpx, "get", fake_get(httpx.Response(200, json={}), calls))
    assert api_verdict(source, "123") is None
    assert calls == []


def test_api_verdict_unstop_without_job_id_is_none() -> None:
    assert api_verdict("unstop", None) is None


def test_api_verdict_rate_limited_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", fake_get(httpx.Response(429), []))
    assert api_verdict("unstop", "1") == Verdict("unknown", "rate limited (429)", 0.0)


def test_api_verdict_server_error_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", fake_get(httpx.Response(503), []))
    assert api_verdict("unstop", "1") == Verdict("unknown", "blocked (HTTP 503)", 0.0)


def test_api_verdict_network_error_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", fake_get(httpx.ConnectError("no route"), []))
    assert api_verdict("unstop", "1") == Verdict("unknown", "api did not respond", 0.0)


def test_api_verdict_invalid_json_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", fake_get(httpx.Response(200, text="<html>"), []))
    assert api_verdict("unstop", "1") == Verdict("unknown", "unexpected response", 0.0)


def test_identify_internshala_job_url() -> None:
    url = "https://internshala.com/job/detail/fresher-founders-office-sales-growth-job-in-bangalore-at-talentxo1796121493"
    assert identify(url) == ("internshala", "1796121493")


def test_identify_internshala_internship_url_ignores_tracking_query() -> None:
    url = "https://internshala.com/internship/detail/work-from-home-data-entry-internship-at-talentxo1763382808?utm_source=company_pages"
    assert identify(url) == ("internshala", "1763382808")


def test_identify_internshala_non_detail_page_is_other() -> None:
    assert identify("https://internshala.com/jobs/job-at-talentxo/") == ("other", None)
    assert identify("https://internshala.com/company/talentxo-1721219524/careers/") == (
        "other",
        None,
    )


def test_identify_foundit_job_url() -> None:
    url = "https://www.foundit.in/job/data-analyst-shestarts-india-65272894"
    assert identify(url) == ("foundit", "65272894")


def test_identify_foundit_non_job_page_is_other() -> None:
    assert identify("https://www.foundit.in/search/software-engineer-jobs") == ("other", None)


def test_identify_host_must_be_internshala_or_foundit() -> None:
    assert identify("https://notinternshala.com/job/detail/x-at-y1796121493") == ("other", None)
    assert identify("https://notfoundit.in/job/x-65272894") == ("other", None)


def test_internshala_closed_page_is_closed() -> None:
    verdict = page_verdict("internshala", load_fixture("internshala_closed"))
    assert verdict == Verdict("closed", "applications closed", 0.9)


def test_internshala_open_page_is_open() -> None:
    verdict = page_verdict("internshala", load_fixture("internshala_open"))
    assert verdict == Verdict("open", "JobPosting data on the page", 0.9)


def test_internshala_page_without_markers_is_undecided() -> None:
    page = make_page(text="Welcome", html="<p>Welcome</p>")
    assert page_verdict("internshala", page) is None


@pytest.mark.parametrize("name", ["foundit_closed", "foundit_open"])
def test_foundit_blocks_headless_chrome_so_both_pages_are_unknown(name: str) -> None:
    verdict = page_verdict("foundit", load_fixture(name))
    assert verdict == Verdict("unknown", "blocked (HTTP 403)", 0.0)
