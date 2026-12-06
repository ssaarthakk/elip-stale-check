import pytest

from stale_check.score import needs_check, stale_score


def test_never_checked_is_fully_stale() -> None:
    assert stale_score("linkedin", None, 1, 10) == 1.0


def test_linkedin_two_hours_after_a_check_is_still_fresh() -> None:
    score = stale_score("linkedin", 2, 1, 10)

    assert score == pytest.approx(0.0392, abs=1e-4)
    assert not needs_check(score)


def test_linkedin_six_hours_after_a_check_needs_a_new_one() -> None:
    score = stale_score("linkedin", 6, 1, 10)

    assert score == pytest.approx(0.113, abs=1e-3)
    assert needs_check(score)


def test_internshala_goes_stale_as_fast_as_linkedin() -> None:
    assert stale_score("internshala", 6, 1, 10) == stale_score("linkedin", 6, 1, 10)


def test_old_posting_raises_the_score_by_half() -> None:
    assert stale_score("unstop", 6, 20, 10) == pytest.approx(0.087, abs=1e-3)


def test_many_applicants_raise_the_score_by_half() -> None:
    assert stale_score("unstop", 6, 1, 150) == stale_score("unstop", 6, 20, 10)


def test_old_posting_with_many_applicants_is_still_only_times_one_and_a_half() -> None:
    assert stale_score("unstop", 6, 20, 150) == stale_score("unstop", 6, 20, 10)


def test_unknown_age_and_applicants_add_nothing() -> None:
    assert stale_score("unstop", 6, None, None) == pytest.approx(0.0582, abs=1e-4)


def test_score_never_goes_above_one() -> None:
    assert stale_score("linkedin", 10000, 20, 150) == 1.0
