import math

RATE_PER_HOUR = {"linkedin": 0.02, "internshala": 0.02}
DEFAULT_RATE_PER_HOUR = 0.01
OLD_POSTING_DAYS = 14
MANY_APPLICANTS = 100
RISKY_POSTING_FACTOR = 1.5
CHECK_THRESHOLD = 0.1


def stale_score(
    source: str,
    hours_since_check: float | None,
    posting_age_days: float | None,
    applicants: int | None,
) -> float:
    if hours_since_check is None:
        return 1.0
    rate = RATE_PER_HOUR.get(source, DEFAULT_RATE_PER_HOUR)
    score = 1 - math.exp(-rate * hours_since_check)
    old = posting_age_days is not None and posting_age_days > OLD_POSTING_DAYS
    busy = applicants is not None and applicants >= MANY_APPLICANTS
    if old or busy:
        score *= RISKY_POSTING_FACTOR
    return min(score, 1.0)


def needs_check(score: float) -> bool:
    return score > CHECK_THRESHOLD
