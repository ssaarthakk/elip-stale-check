import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent


def pinned_playwright_version() -> str:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    dependencies: list[str] = project["dependencies"]
    (pin,) = [d for d in dependencies if d.startswith("playwright==")]
    return pin.removeprefix("playwright==")


def test_dockerfile_base_image_matches_pinned_playwright() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    first_line = dockerfile.splitlines()[0]
    assert first_line == (
        f"FROM mcr.microsoft.com/playwright/python:v{pinned_playwright_version()}-noble"
    )


def test_dockerfile_installs_locked_without_dev_and_copies_data() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "uv sync --locked --no-dev" in dockerfile
    assert re.search(r"^COPY .*\bdata\b", dockerfile, re.MULTILINE)


def test_dockerfile_serves_the_app_on_the_port_the_readme_declares() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    front_matter = readme.split("---\n")[1]
    assert "sdk: docker" in front_matter
    assert "app_port: 7860" in front_matter
    assert '"uvicorn", "stale_check.app:app", "--host", "0.0.0.0", "--port", "7860"' in dockerfile


def test_readme_has_the_sections_the_plan_requires() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("---\n")
    for required in (
        "POST /jobs/status",
        "not_accepting",
        "Salesforce",
        "Chevron",
        "GoKwik",
        "Weskill",
        "examduo.ai",
        "liveness-api.mjs",
        "still_open.py",
        "python-jobspy",
    ):
        assert required in readme
