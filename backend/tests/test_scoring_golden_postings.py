"""Whole-pipeline scoring on postings modelled on real ones, with the real default profile.

Each case is a mistake the first Step 3 pass made on live data; the expectations are the
verdicts after the fixes. Wording is shortened from the live postings.
"""

from __future__ import annotations

import pytest

from app.db.default_profile import DEFAULT_PROFILE
from app.services.matching import JobRequirementsSnapshot, ProfileSnapshot, evaluate_job
from app.services.matching.scorer import (
    ABROAD_SCORE_CAP,
    ROLE_MISMATCH_SCORE_CAP,
)


def _profile() -> ProfileSnapshot:
    fields = set(ProfileSnapshot.model_fields)
    return ProfileSnapshot(**{k: v for k, v in DEFAULT_PROFILE.items() if k in fields})


def _evaluate(title: str, location: str, description: str, company: str = "Acme", **extra):
    job = JobRequirementsSnapshot(
        job_id="j",
        title=title,
        company=company,
        location=location,
        description=description,
        **extra,
    )
    return evaluate_job(profile=_profile(), job=job)


def test_the_default_profile_is_the_real_one() -> None:
    profile = _profile()
    assert profile.graduation_year == 2027
    assert profile.min_salary_lpa == 20.0
    assert profile.remote_in_india_ok is True


@pytest.mark.parametrize(
    ("title", "description"),
    [
        (
            "Software Development Engineer, RBS Tech",
            "Basic qualifications: 3+ years of non-internship professional software development "
            "experience. Experience programming in Java or C++.",
        ),
        (
            "Senior Applied Scientist, Search Relevance International",
            "6+ years of building machine learning models for business application experience.",
        ),
        (
            "Experienced Quantitative Trader",
            "Our firm has a 25+ year track record in trading. You will price risk.",
        ),
        ("Senior Manager, Regional Employee Experience", "Lead a team across the region."),
    ],
)
def test_seniority_wording_blocks_a_new_graduate(title: str, description: str) -> None:
    result = _evaluate(title, "Bengaluru, India", description)
    assert result.eligibility_status == "INELIGIBLE", title
    assert result.overall_score <= 40


@pytest.mark.parametrize(
    "title",
    [
        "Sales Specialist, Unstructured Data",
        "Recruitment Coordinator (Trainee)",
        "Research Counsel",
    ],
)
def test_non_engineering_roles_are_low_relevance_even_in_a_preferred_city(title: str) -> None:
    result = _evaluate(title, "Bangalore, India", "Work with Python data tools and customers.")
    assert result.recommendation == "LOW_RELEVANCE", title
    assert result.overall_score <= ROLE_MISMATCH_SCORE_CAP


@pytest.mark.parametrize("location", ["San Francisco, CA", "London, UK", "Remote - US"])
def test_good_engineering_roles_abroad_are_held_to_review(location: str) -> None:
    result = _evaluate(
        "Machine Learning Engineer, New Grad",
        location,
        "Build ML systems with Python and PyTorch. Class of 2027 welcome.",
    )
    assert result.overall_score <= ABROAD_SCORE_CAP
    assert result.recommendation not in {"HIGH_PRIORITY", "GOOD"}


def test_the_same_role_in_a_preferred_city_ranks_above_good() -> None:
    result = _evaluate(
        "Machine Learning Engineer, New Grad",
        "Bengaluru, India",
        "Build ML systems with Python, PyTorch, FastAPI and Docker. Class of 2027 welcome.",
    )
    assert result.recommendation in {"HIGH_PRIORITY", "GOOD"}
