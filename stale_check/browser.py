import argparse
import hashlib
import json
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page as BrowserPage
from playwright.sync_api import Route, ViewportSize, sync_playwright

from stale_check.sources import CLOSED_PHRASES

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
)
VIEWPORT = ViewportSize(width=1280, height=800)
NAVIGATION_TIMEOUT_MS = 20_000
SETTLE_MS = 1500
TEXT_LIMIT = 20_000
JPEG_QUALITY = 60
DEFAULT_GAP_SECONDS = 2.0
HOST_GAP_SECONDS = {"www.linkedin.com": 5.0}
OUTLINE_SCRIPT = """
phrases => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const text = walker.currentNode.textContent.toLowerCase();
        if (phrases.some(phrase => text.includes(phrase))) {
            walker.currentNode.parentElement.style.outline = "3px solid red";
        }
    }
}
"""

next_allowed: dict[str, float] = {}
next_allowed_lock = Lock()


class BlockedURL(Exception):
    pass


@dataclass(frozen=True)
class Page:
    status: int | None
    final_url: str
    text: str
    html: str
    screenshot: Path | None
    viewport: bytes


def is_public(url: str) -> bool:
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not host:
        return False
    try:
        addresses = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    return all(ip_address(str(address[4][0])).is_global for address in addresses)


def throttle(
    host: str,
    now: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    with next_allowed_lock:
        current = now()
        start = max(current, next_allowed.get(host, current))
        next_allowed[host] = start + HOST_GAP_SECONDS.get(host, DEFAULT_GAP_SECONDS)
    if start > current:
        sleep(start - current)


def outline_closed_phrases(page: BrowserPage) -> None:
    page.evaluate(OUTLINE_SCRIPT, list(CLOSED_PHRASES))


def allow_public_only(route: Route) -> None:
    if is_public(route.request.url):
        route.continue_()
    else:
        route.abort()


def snapshot(page: BrowserPage, status: int | None, url: str, shot_dir: Path | None) -> Page:
    if shot_dir is None:
        return Page(status, page.url, read_text(page), page.content(), None, b"")
    outline_closed_phrases(page)
    shot_dir.mkdir(parents=True, exist_ok=True)
    screenshot = shot_dir / f"{hashlib.sha1(url.encode()).hexdigest()[:16]}.jpg"
    page.screenshot(path=screenshot, type="jpeg", quality=JPEG_QUALITY, full_page=True)
    viewport = page.screenshot(type="jpeg", quality=JPEG_QUALITY)
    return Page(status, page.url, read_text(page), page.content(), screenshot, viewport)


def read_text(page: BrowserPage) -> str:
    text: str = page.evaluate("document.body ? document.body.innerText : ''")
    return text[:TEXT_LIMIT]


def load(url: str, shot_dir: Path | None = Path("data/shots")) -> Page:
    if not is_public(url):
        raise BlockedURL(url)
    throttle(urlsplit(url).hostname or "")
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        try:
            context = chromium.new_context(user_agent=USER_AGENT, viewport=VIEWPORT)
            page = context.new_page()
            page.route("**/*", allow_public_only)
            try:
                response = page.goto(
                    url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS
                )
            except PlaywrightError:
                return Page(None, url, "", "", None, b"")
            page.wait_for_timeout(SETTLE_MS)
            status = response.status if response else None
            try:
                return snapshot(page, status, url, shot_dir)
            except PlaywrightError:
                return Page(status, page.url, "", "", None, b"")
        finally:
            chromium.close()


def save_fixture(page: Page, base: Path) -> None:
    base.parent.mkdir(parents=True, exist_ok=True)
    meta = {"status": page.status, "final_url": page.final_url}
    (base.parent / f"{base.name}.html").write_text(page.html, encoding="utf-8")
    (base.parent / f"{base.name}.txt").write_text(page.text, encoding="utf-8")
    (base.parent / f"{base.name}.json").write_text(json.dumps(meta), encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Save a loaded page as a test fixture")
    parser.add_argument("url")
    parser.add_argument("--save", type=Path, required=True)
    args = parser.parse_args(argv)
    save_fixture(load(args.url, shot_dir=None), args.save)


if __name__ == "__main__":
    main()
