import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from stale_check import browser
from stale_check.browser import Page

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str, directory: Path = FIXTURES) -> Page:
    meta = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
    return Page(
        status=meta["status"],
        final_url=meta["final_url"],
        text=(directory / f"{name}.txt").read_text(encoding="utf-8"),
        html=(directory / f"{name}.html").read_text(encoding="utf-8"),
        screenshot=None,
        viewport=b"",
    )


@pytest.fixture(autouse=True)
def fresh_throttle() -> Iterator[None]:
    browser.next_allowed.clear()
    yield
    browser.next_allowed.clear()
