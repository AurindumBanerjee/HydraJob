"""Experience-year and seniority detection, from wording seen on real career pages."""

from __future__ import annotations

import pytest

from app.services.matching import JobRequirementsSnapshot, ProfileSnapshot
from app.services.matching.eligibility import _check_experience_years


def _profile() -> ProfileSnapshot:
    return ProfileSnapshot(name="Test", graduation_year=2027, experience_years=0.5)


def _check(title: str, description: str = "", employment_type: str | None = None):
    job = JobRequirementsSnapshot(
        job_id="j", title=title, description=description, employment_type=employment_type
    )
    return _check_experience_years(_profile(), job, f"{title}\n{description}")


@pytest.mark.parametrize(
    "description",
    [
        "Basic qualifications: 3+ years of non-internship professional software development "
        "experience",
        "You have 5 years of relevant industry experience building backend systems.",
        "Experience of 4+ years in distributed systems.",
        "At least 2 yrs' hands-on production experience with Python.",
    ],
)
def test_stated_years_above_the_candidate_fail(description: str) -> None:
    result = _check("Software Engineer", description)
    assert result.status == "FAIL", result.reason


def test_entry_level_range_passes() -> None:
    result = _check("Software Engineer", "0-2 years of experience is welcome.")
    assert result.status == "PASS"


def test_smallest_alternative_wins() -> None:
    text = "3 years of experience, or 0 years of experience with a Master's degree."
    assert _check("Engineer", text).status == "PASS"


def test_preferred_years_do_not_block() -> None:
    result = _check("Engineer", "Preferred: 5+ years of experience with Kubernetes.")
    assert result.status == "NOT_SPECIFIED"


def test_company_history_is_not_a_requirement() -> None:
    text = "Our founders have 20 years of experience in trading. You will build tools."
    assert _check("Engineer", text).status == "NOT_SPECIFIED"


@pytest.mark.parametrize(
    "title",
    [
        "Senior Software Development Engineer",
        "Sr. Backend Engineer",
        "Software Development Engineer II",
        "Staff Machine Learning Engineer",
        "Principal Engineer",
        "Engineering Manager, Infrastructure",
        "Experienced Quantitative Trader",
    ],
)
def test_senior_titles_without_stated_years_fail(title: str) -> None:
    result = _check(title)
    assert result.status == "FAIL", result.reason
    assert "Senior-level title" in (result.required_value or "")


@pytest.mark.parametrize(
    "title",
    ["Software Engineer", "Software Engineer, New Grad", "Machine Learning Intern", "SDE I"],
)
def test_entry_titles_are_not_senior(title: str) -> None:
    assert _check(title).status in {"NOT_SPECIFIED", "PASS"}


def test_stated_years_beat_the_title_guess() -> None:
    result = _check("Senior Engineer", "0-1 years of experience.")
    assert result.status == "PASS"


def _auth(location: str, description: str, explicit: str | None = None):
    from app.services.matching.eligibility import _check_work_authorization

    profile = ProfileSnapshot(name="T", work_authorizations=["India"])
    job = JobRequirementsSnapshot(
        job_id="j",
        title="Engineer",
        location=location,
        description=description,
        work_authorization_requirement=explicit,
    )
    return _check_work_authorization(profile, job, description)


def test_no_sponsorship_boilerplate_only_blocks_roles_outside_india() -> None:
    boilerplate = "We are unable to sponsor visas for this role."
    assert _auth("London, UK", boilerplate).status == "FAIL"
    assert _auth("Bengaluru, India", boilerplate).status == "NOT_SPECIFIED"


def test_an_explicit_citizenship_requirement_blocks_even_in_india() -> None:
    result = _auth("Bengaluru, India", "", explicit="Must be a US Citizen")
    assert result.status == "FAIL"


def test_member_of_technical_staff_is_not_a_senior_title() -> None:
    assert _check("Member of Technical Staff").status == "NOT_SPECIFIED"
    assert _check("Staff Software Engineer").status == "FAIL"


def test_international_is_not_an_internship() -> None:
    result = _check(
        "Senior Applied Scientist, Search Relevance International",
        "- 6+ years of building machine learning models for business application experience",
    )
    assert result.status == "FAIL"
    assert _check("Machine Learning Intern, International Team").status == "PASS"


def test_long_requirement_phrases_are_read() -> None:
    text = "6+ years of building machine learning models for business application experience"
    assert _check("Applied Scientist", text).status == "FAIL"
