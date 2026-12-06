import hashlib
import re
import time
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from stale_check import browser
from stale_check.browser import BlockedURL, Page, load
from tests.conftest import load_fixture

JOB_PAGE = "<html><body><h1>Senior Python Developer</h1><p>Apply now</p></body></html>"
CLOSED_PAGE = (
    "<html><body><h1>Python Developer</h1><p>No longer accepting applications</p></body></html>"
)


class SiteHandler(SimpleHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/slow":
            time.sleep(3)
        super().do_GET()

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    site_dir = tmp_path / "site"
    site_dir.mkdir()
    (site_dir / "job.html").write_text(JOB_PAGE, encoding="utf-8")
    (site_dir / "closed.html").write_text(CLOSED_PAGE, encoding="utf-8")
    (site_dir / "slow").write_text(JOB_PAGE, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SiteHandler, directory=str(site_dir)))
    Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(browser, "is_public", lambda url: True)
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_load_returns_status_text_html_and_jpegs(site: str, tmp_path: Path) -> None:
    url = f"{site}/job.html"
    shot_dir = tmp_path / "shots"

    page = load(url, shot_dir)

    assert page.status == 200
    assert page.final_url == url
    assert "Senior Python Developer" in page.text
    assert "<h1>Senior Python Developer</h1>" in page.html
    assert page.screenshot == shot_dir / f"{hashlib.sha1(url.encode()).hexdigest()[:16]}.jpg"
    assert re.fullmatch(r"[0-9a-f]{16}\.jpg", page.screenshot.name)
    assert page.screenshot.read_bytes().startswith(b"\xff\xd8")
    assert page.viewport.startswith(b"\xff\xd8")


def test_load_without_shot_dir_takes_no_screenshot(site: str) -> None:
    page = load(f"{site}/job.html", None)

    assert page.status == 200
    assert page.screenshot is None
    assert page.viewport == b""


def test_outline_marks_only_the_element_with_a_closed_phrase() -> None:
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        page = chromium.new_page()
        page.set_content(
            "<p id='open'>Senior role</p><p id='closed'>No longer accepting applications</p>"
        )

        browser.outline_closed_phrases(page)

        script = (
            "id => { const s = getComputedStyle(document.getElementById(id));"
            " return [s.outlineStyle, s.outlineWidth, s.outlineColor]; }"
        )
        assert page.evaluate(script, "closed") == ["solid", "3px", "rgb(255, 0, 0)"]
        assert page.evaluate(script, "open")[0] == "none"
        chromium.close()


def test_load_outlines_the_closed_text_before_the_screenshot(site: str, tmp_path: Path) -> None:
    closed = load(f"{site}/closed.html", tmp_path / "shots")
    open_job = load(f"{site}/job.html", tmp_path / "shots")

    assert "outline: 3px solid red" in closed.html
    assert "outline" not in open_job.html


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://10.0.0.1/", "file:///etc/passwd"])
def test_load_blocks_private_and_non_http_urls(url: str) -> None:
    with pytest.raises(BlockedURL):
        load(url)


def test_throttle_spaces_loads_of_one_host_by_two_seconds() -> None:
    clock = FakeClock()

    browser.throttle("jobs.example.com", clock.time, clock.sleep)
    first_start = clock.now
    browser.throttle("jobs.example.com", clock.time, clock.sleep)

    assert clock.now - first_start >= 2


def test_throttle_does_not_delay_a_different_host() -> None:
    clock = FakeClock()

    browser.throttle("jobs.example.com", clock.time, clock.sleep)
    browser.throttle("other.example.com", clock.time, clock.sleep)

    assert clock.now == 1000.0


def test_throttle_waits_five_seconds_for_linkedin() -> None:
    clock = FakeClock()

    browser.throttle("www.linkedin.com", clock.time, clock.sleep)
    first_start = clock.now
    browser.throttle("www.linkedin.com", clock.time, clock.sleep)

    assert clock.now - first_start >= 5


def test_navigation_timeout_returns_an_empty_page(
    site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser, "NAVIGATION_TIMEOUT_MS", 300)
    url = f"{site}/slow"

    page = load(url, None)

    assert page == Page(status=None, final_url=url, text="", html="", screenshot=None, viewport=b"")


def test_page_that_navigates_during_the_snapshot_keeps_its_status_and_nothing_else(
    site: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def navigated_away(page: object) -> None:
        raise PlaywrightError(
            "Execution context was destroyed, most likely because of a navigation"
        )

    monkeypatch.setattr(browser, "outline_closed_phrases", navigated_away)
    url = f"{site}/job.html"

    page = load(url, tmp_path / "shots")

    assert page.status == 200
    assert (page.text, page.html, page.screenshot, page.viewport) == ("", "", None, b"")


def test_saved_fixture_rebuilds_the_loaded_page(site: str, tmp_path: Path) -> None:
    url = f"{site}/job.html"

    browser.main([url, "--save", str(tmp_path / "x")])

    assert {path.name for path in tmp_path.iterdir() if path.name.startswith("x.")} == {
        "x.html",
        "x.txt",
        "x.json",
    }
    assert load_fixture("x", tmp_path) == load(url, None)
