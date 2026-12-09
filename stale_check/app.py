import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anthropic
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from stale_check import browser, check

WEB_DIR = Path(__file__).parent.parent / "web"
MAX_STATUS_JOBS = 50
CHECKS_PER_WINDOW = 5
WINDOW_SECONDS = 60.0
DAILY_VISION_LIMIT = 500
NOT_ACCEPTING = {"closed": True, "open": False, "unknown": None}
LATEST_CHECK = "LEFT JOIN checks ON checks.id = (SELECT MAX(id) FROM checks WHERE url = jobs.url)"
DECIDING_STEPS = ("api", "page", "vision")


@dataclass
class CheckRequest:
    url: str


@dataclass
class JobRef:
    stable_job_id: str
    apply_url: str


@dataclass
class StatusRequest:
    jobs: list[JobRef]


class RateLimiter:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.recent: dict[str, list[float]] = {}

    def allow(self, ip: str) -> bool:
        now = time.monotonic()
        with self.lock:
            recent = [moment for moment in self.recent.get(ip, []) if now - moment < WINDOW_SECONDS]
            allowed = len(recent) < CHECKS_PER_WINDOW
            if allowed:
                recent.append(now)
            self.recent[ip] = recent
            return allowed


def error(message: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status_code)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def screenshot_url(screenshot: str | None) -> str | None:
    return f"/{screenshot}" if screenshot else None


def vision_allowed(db: sqlite3.Connection) -> bool:
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    used = db.execute(
        "SELECT COUNT(*) FROM checks WHERE step = 'vision' AND checked_at >= ?", (today,)
    ).fetchone()[0]
    return bool(used < DAILY_VISION_LIMIT)


def closed_pick(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "company": row["company"],
        "source": row["source"],
        "status": row["status"],
        "reason": row["reason"],
        "screenshot_url": screenshot_url(row["screenshot"]),
    }


def not_checked(reason: str) -> dict[str, Any]:
    return {
        "not_accepting": None,
        "confidence": 0.0,
        "reason": reason,
        "checked_at": None,
        "evidence_url": None,
    }


def create_app(data_dir: Path, client: anthropic.Anthropic | None) -> FastAPI:
    app = FastAPI()
    limiter = RateLimiter()
    db_path = data_dir / "jobs.db"

    def open_db() -> closing[sqlite3.Connection]:
        db = check.connect(db_path)
        db.row_factory = sqlite3.Row
        return closing(db)

    def job_status(url: str, db: sqlite3.Connection, ip: str, allow_vision: bool) -> dict[str, Any]:
        if not browser.is_public(url):
            return not_checked("url not allowed")
        if check.needs_fresh_check(url, db) and not limiter.allow(ip):
            return not_checked("not checked: rate limit")
        result = check.fresh_or_check(url, db, client, allow_vision)
        return {
            "not_accepting": NOT_ACCEPTING[result.status],
            "confidence": result.confidence,
            "reason": result.reason,
            "checked_at": result.checked_at,
            "evidence_url": screenshot_url(result.screenshot),
        }

    @app.get("/stats")
    def stats() -> dict[str, Any]:
        with open_db() as db:
            picks = db.execute(
                f"SELECT jobs.company, jobs.source, jobs.label, checks.status, checks.step,"
                f" checks.reason, checks.screenshot FROM jobs {LATEST_CHECK}"
                f" WHERE jobs.elip_pick = 1 ORDER BY jobs.company"
            ).fetchall()
        closed = [pick for pick in picks if pick["label"] == "closed"]
        opened = [pick for pick in picks if pick["label"] == "open"]
        return {
            "picks": len(picks),
            "labelled_closed": len(closed),
            "marked_closed": {
                step: sum(pick["status"] == "closed" and pick["step"] == step for pick in closed)
                for step in DECIDING_STEPS
            },
            "left_unknown": sum(pick["status"] == "unknown" for pick in closed),
            "labelled_open": len(opened),
            "open_marked_closed": sum(pick["status"] == "closed" for pick in opened),
            "closed_picks": [closed_pick(pick) for pick in closed],
        }

    @app.post("/check")
    def check_url(body: CheckRequest, request: Request) -> JSONResponse:
        if not browser.is_public(body.url):
            return error("url not allowed", 400)
        if not limiter.allow(client_ip(request)):
            return error("too many checks, try again in a minute", 429)
        with open_db() as db:
            result = check.check(body.url, db, client, vision_allowed(db))
        return JSONResponse(asdict(result))

    @app.post("/jobs/status")
    def jobs_status(body: StatusRequest, request: Request) -> JSONResponse:
        if len(body.jobs) > MAX_STATUS_JOBS:
            return error(f"too many jobs, send at most {MAX_STATUS_JOBS}", 400)
        ip = client_ip(request)
        with open_db() as db:
            allow_vision = vision_allowed(db)
            statuses = {
                job.stable_job_id: job_status(job.apply_url, db, ip, allow_vision)
                for job in body.jobs
            }
        return JSONResponse(statuses)

    app.mount("/shots", StaticFiles(directory=data_dir / "shots"), name="shots")
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


app = create_app(Path("data"), check.make_client())
