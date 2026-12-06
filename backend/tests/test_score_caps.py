"""Score caps: abroad roles and pay below the floor cannot outrank their band."""

from __future__ import annotations

from app.services.matching import JobRequirementsSnapshot, ProfileSnapshot, evaluate_job
from app.services.matching.scorer import ABROAD_SCORE_CAP, PAY_BELOW_FLOOR_SCORE_CAP

SKILLS = ["Python", "PyTorch", "FastAPI", "PostgreSQL", "Docker", "Machine Learning"]


def _profile() -> ProfileSnapshot:
    return ProfileSnapshot(
        name="Test",
        degree="B.Tech",
        branch="Computer Science and Engineering",
        graduation_year=2027,
        cgpa=9.1,
        experience_years=0.5,
        skills=SKILLS,
        preferred_roles=["Software Engineer", "Machine Learning Engineer"],
        preferred_locations=["Bengaluru", "Mumbai"],
        work_authorizations=["India"],
        min_salary_lpa=20.0,
        remote_in_india_ok=True,
    )


def _job(location: str, **extra) -> JobRequirementsSnapshot:
    return JobRequirementsSnapshot(
        job_id="j",
        title="Machine Learning Engineer, New Grad",
        company="Acme",
        location=location,
        graduation_year_requirement=2027,
        required_skills=SKILLS,
        description="Build ML systems with Python, PyTorch, FastAPI and Docker.",
        **extra,
    )


def test_preferred_city_scores_high_and_is_not_capped() -> None:
    result = evaluate_job(profile=_profile(), job=_job("Bengaluru, India"))
    assert result.overall_score > ABROAD_SCORE_CAP
    assert result.component_scores.location == 100


def test_onsite_abroad_is_held_to_review() -> None:
    result = evaluate_job(profile=_profile(), job=_job("San Francisco, CA, United States"))
    assert result.overall_score <= ABROAD_SCORE_CAP
    assert result.recommendation not in {"HIGH_PRIORITY", "GOOD"}


def test_remote_for_another_country_is_held_to_review() -> None:
    result = evaluate_job(profile=_profile(), job=_job("Remote - US"))
    assert result.overall_score <= ABROAD_SCORE_CAP


def test_remote_india_is_not_capped() -> None:
    result = evaluate_job(profile=_profile(), job=_job("Remote - India"))
    assert result.overall_score > ABROAD_SCORE_CAP


def test_pay_below_the_floor_is_capped_and_flagged() -> None:
    job = _job("Bengaluru, India", salary_text="₹10-14 LPA")
    result = evaluate_job(profile=_profile(), job=job)
    assert result.overall_score <= PAY_BELOW_FLOOR_SCORE_CAP
    assert any("20 LPA" in concern for concern in result.concerns)
    assert result.evidence["pay"]["status"] == "BELOW_FLOOR"


def test_pay_at_the_floor_is_not_capped() -> None:
    job = _job("Bengaluru, India", salary_text="₹22-30 LPA")
    result = evaluate_job(profile=_profile(), job=job)
    assert result.evidence["pay"]["status"] == "MEETS_FLOOR"
    assert result.overall_score > PAY_BELOW_FLOOR_SCORE_CAP
