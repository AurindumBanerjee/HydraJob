"""Score caps: abroad roles and pay below the floor cannot outrank their band."""

from __future__ import annotations

from app.services.matching import JobRequirementsSnapshot, ProfileSnapshot, evaluate_job
from app.services.matching.scorer import (
    ABROAD_SCORE_CAP,
    PAY_BELOW_FLOOR_SCORE_CAP,
    ROLE_MISMATCH_SCORE_CAP,
)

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


def _titled(title: str, location: str = "Bengaluru, India") -> JobRequirementsSnapshot:
    return JobRequirementsSnapshot(
        job_id="j",
        title=title,
        company="Acme",
        location=location,
        graduation_year_requirement=2027,
        description="Work with Python, machine learning and algorithms.",
    )


def test_a_title_unlike_any_preferred_role_is_held_to_low_relevance() -> None:
    for title in ("Business Strategist", "Business Recruiter", "GTM Strategy"):
        result = evaluate_job(profile=_profile(), job=_titled(title))
        assert result.overall_score <= ROLE_MISMATCH_SCORE_CAP, title
        assert result.recommendation == "LOW_RELEVANCE", title


def test_engineering_titles_are_not_mistaken_for_other_kinds_of_job() -> None:
    for title in (
        "Member of Technical Staff",
        "Forward Deployed Engineer",
        "Research Scientist",
        "Quant Developer",
    ):
        result = evaluate_job(profile=_profile(), job=_titled(title))
        assert result.component_scores.role_relevance > 30, title
        assert result.overall_score > ROLE_MISMATCH_SCORE_CAP, title


def test_a_stem_matches_the_full_word() -> None:
    profile = _profile()
    profile.preferred_roles = ["Quantitative Researcher"]
    result = evaluate_job(profile=profile, job=_titled("Quant Researcher"))
    assert result.component_scores.role_relevance >= 60


def test_pay_concern_quotes_only_the_figure() -> None:
    text = "India Annual Pay Range ₹1,090,000—₹1,340,000 INR Reasonable Accommodations: We are"
    result = evaluate_job(
        profile=_profile(),
        job=_job("Bengaluru, India", salary_text=None).model_copy(update={"description": text}),
    )
    pay = result.evidence["pay"]
    assert pay["status"] == "BELOW_FLOOR"
    assert "Reasonable" not in pay["raw"]


def test_a_shared_generic_word_does_not_make_a_sales_role_relevant() -> None:
    profile = _profile()
    profile.preferred_roles = ["Software Development Engineer"]
    result = evaluate_job(profile=profile, job=_titled("Sales Development Representative"))
    assert result.component_scores.role_relevance <= 30
    assert result.recommendation == "LOW_RELEVANCE"


def test_data_or_research_alone_do_not_make_a_role_relevant() -> None:
    profile = _profile()
    profile.preferred_roles = ["Data Scientist", "Research Engineer"]
    for title in ("Sales Specialist, Unstructured Data", "Research Counsel"):
        result = evaluate_job(profile=profile, job=_titled(title))
        assert result.component_scores.role_relevance <= 30, title
    # The full phrase still matches.
    assert (
        evaluate_job(
            profile=profile, job=_titled("Data Scientist, Ads")
        ).component_scores.role_relevance
        == 95
    )
