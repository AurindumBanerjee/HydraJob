"""Quant as the top target family: specific titles, quant firms, and what must NOT match."""

from __future__ import annotations

import pytest

from app.db.default_profile import DEFAULT_PROFILE
from app.services.matching import JobRequirementsSnapshot, ProfileSnapshot, evaluate_job
from app.services.matching.quant import (
    QUANT_FIRM_BONUS,
    firm_bonus,
    is_quant_firm,
    is_quant_role,
    is_quant_title,
)
from app.services.matching.scorer import ABROAD_SCORE_CAP, ROLE_MISMATCH_SCORE_CAP
from app.services.matching.snapshots import job_snapshot

QUANT_INDUSTRY = "Quantitative Finance"
DESCRIPTION = (
    "Class of 2027 graduates welcome. Build trading research tools in Python and C++ with SQL, "
    "algorithms, statistics and machine learning."
)


def _profile() -> ProfileSnapshot:
    fields = set(ProfileSnapshot.model_fields)
    return ProfileSnapshot(**{k: v for k, v in DEFAULT_PROFILE.items() if k in fields})


def _evaluate(
    title: str,
    *,
    company: str = "Acme",
    industry: str | None = "Technology",
    location: str = "Gurgaon, India",
    description: str = DESCRIPTION,
):
    job = JobRequirementsSnapshot(
        job_id="j",
        title=title,
        company=company,
        company_industry=industry,
        location=location,
        description=description,
    )
    return evaluate_job(profile=_profile(), job=job)


def _relevance(title: str, **kwargs) -> int:
    return _evaluate(title, **kwargs).component_scores.role_relevance


QUANT_TITLES = [
    "Quantitative Researcher",
    "Quant Researcher",
    "Quantitative Developer",
    "Quant Developer",
    "Quantitative Analyst",
    "Quantitative Engineer",
    "Quant Trader",
    "Quantitative Trader",
    "Quantitative Trader / Researcher - 2027",
    "Algorithmic Trading Engineer",
    "Algorithmic Trading Developer",
    "Trading Systems Engineer",
    "Low Latency Software Engineer",
    "Low-Latency Developer",
    "HFT Software Engineer",
]


@pytest.mark.parametrize("title", QUANT_TITLES)
def test_quant_titles_score_at_the_top_tier(title: str) -> None:
    assert _relevance(title) == 97, title


@pytest.mark.parametrize(
    "title",
    [
        "Quantitative Researcher Intern - Summer 2027",
        "Quant Developer Intern",
        "Quantitative Trader Intern, Bachelor's or Master's",
        "Quantitative Research Internship - 6 Months",
        "Quantitative Developer, New Grad 2027",
    ],
)
def test_quant_intern_and_new_grad_titles_are_relevant(title: str) -> None:
    result = _evaluate(title)
    assert result.component_scores.role_relevance == 97, title
    assert result.recommendation != "LOW_RELEVANCE"


@pytest.mark.parametrize(
    "title",
    [
        "Payments Analyst",
        "Risk Analyst",
        "Operations Trader",
        "Trader",
        "Operations Coordinator",
        "Trade Operations Analyst",
        "Market Operations",
        "Analyst",
    ],
)
@pytest.mark.parametrize("industry", ["Technology", QUANT_INDUSTRY])
def test_analyst_trader_and_operations_do_not_inherit_the_quant_score(
    title: str, industry: str
) -> None:
    result = _evaluate(title, industry=industry, company="Jump Trading")
    assert result.component_scores.role_relevance <= 30, (title, industry)
    assert result.recommendation == "LOW_RELEVANCE", (title, industry)
    assert result.overall_score <= ROLE_MISMATCH_SCORE_CAP


def test_a_word_that_merely_starts_with_quant_is_not_a_quant_role() -> None:
    assert not is_quant_title("Quantitative Risk Manager")
    assert not is_quant_title("Quantum Software Engineer")
    assert _relevance("Quantitative Risk Manager") < 85
    assert _relevance("Quantum Software Engineer") < 97


def test_the_six_targets_score_97_to_87_in_order() -> None:
    scores = [
        _relevance(title)
        for title in (
            "Quantitative Researcher",
            "Machine Learning Engineer",
            "AI Engineer",
            "Software Engineer",
            "Data Analyst",
            "Data Scientist",
        )
    ]
    assert scores == [97, 95, 93, 91, 89, 87]


# --- quant firms --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Software Engineer",
        "Software Engineer Intern 2027",
        "Software Engineer (Trading)",
        "Software Engineer, Trading Infrastructure - New Grad",
        "Core Developer",
        "Software Developer Intern",
        "SDE I",
    ],
)
def test_software_roles_at_quant_firms_count_as_quant(title: str) -> None:
    assert _relevance(title, company="Jane Street", industry=QUANT_INDUSTRY) == 97, title


def test_the_same_software_titles_elsewhere_stay_software_engineer_or_below() -> None:
    assert _relevance("Software Engineer", industry="Technology") == 91
    assert _relevance("Core Developer", industry="Technology") < 85
    assert _relevance("Software Engineer Intern 2027", industry="Technology") == 91


def test_quant_firm_detection_comes_from_the_company_industry() -> None:
    assert is_quant_firm("Quantitative Finance")
    assert is_quant_firm("quant trading")
    assert not is_quant_firm("Technology")
    assert not is_quant_firm(None)
    assert is_quant_role("Software Engineer", "Quantitative Finance")
    assert not is_quant_role("Software Engineer", "Technology")


def test_the_snapshot_carries_the_company_industry() -> None:
    class Job:
        id = "1"
        title = "Software Engineer"
        description = None
        location = "Mumbai"
        country = None
        employment_type = None
        workplace_type = None
        experience_requirement = None
        graduation_year_requirement = None
        degree_requirement = None
        salary = None
        currency = None
        required_skills: list[str] = []
        preferred_skills: list[str] = []
        responsibilities: list[str] = []
        qualifications: list[str] = []

    snap = job_snapshot(Job(), "Optiver", "Quantitative Finance")
    assert snap.company_industry == "Quantitative Finance"
    assert job_snapshot(Job(), "Optiver").company_industry is None


# --- the company-category bonus ---------------------------------------------------------------


def test_tower_quantitative_analyst_in_gift_city_scores_at_least_90() -> None:
    result = _evaluate(
        "Quantitative Analyst",
        company="Tower Research Capital",
        industry=QUANT_INDUSTRY,
        location="Gift City",
    )
    assert result.overall_score >= 90, result.component_scores
    assert result.recommendation == "HIGH_PRIORITY"
    assert any("quant firm" in s.lower() for s in result.strengths)


def test_the_bonus_is_only_for_quant_roles_at_quant_firms() -> None:
    at_firm = _evaluate("Quantitative Analyst", industry=QUANT_INDUSTRY, location="Gift City")
    elsewhere = _evaluate("Quantitative Analyst", industry="Technology", location="Gift City")
    assert at_firm.overall_score - elsewhere.overall_score == QUANT_FIRM_BONUS
    assert firm_bonus("Payments Analyst", QUANT_INDUSTRY) == 0
    assert firm_bonus("Quantitative Analyst", "Technology") == 0


def test_the_bonus_cannot_lift_a_capped_role() -> None:
    abroad = _evaluate(
        "Quantitative Researcher", industry=QUANT_INDUSTRY, location="New York, NY"
    )
    assert abroad.overall_score <= ABROAD_SCORE_CAP

    senior = _evaluate(
        "Quantitative Researcher",
        industry=QUANT_INDUSTRY,
        description="Minimum of 6 years of experience in quantitative research.",
    )
    assert senior.eligibility_status == "INELIGIBLE" and senior.overall_score <= 40


def test_no_bonus_without_quant_in_the_profile() -> None:
    profile = _profile()
    profile.preferred_roles = [r for r in profile.preferred_roles if r != "Quant"]
    job = JobRequirementsSnapshot(
        job_id="j",
        title="Quantitative Analyst",
        company="Tower",
        company_industry=QUANT_INDUSTRY,
        location="Gift City",
        description=DESCRIPTION,
    )
    result = evaluate_job(profile=profile, job=job)
    assert not any("quant firm" in s.lower() for s in result.strengths)


def test_there_is_a_quant_saved_search_for_india_new_grad_and_interns() -> None:
    from pathlib import Path

    import yaml

    config = Path(__file__).resolve().parents[2] / "config" / "job_searches.yaml"
    searches = yaml.safe_load(config.read_text(encoding="utf-8"))["searches"]
    quant = next(s for s in searches if s["name"].startswith("Quant"))
    roles = {r.lower() for r in quant["roles"]}
    assert {
        "quantitative researcher",
        "quant developer",
        "quantitative analyst",
        "quant trader",
        "algorithmic trading engineer",
        "trading systems engineer",
        "low latency software engineer",
    } <= roles
    locations = [loc.lower() for loc in quant["locations"]]
    assert "india" in locations and "remote" not in locations
    assert quant["graduation_year"] == 2027
    assert "intern" in quant["experience_level"].lower()
    assert quant["is_active"] is True
    # None of the quant titles is a bare Analyst/Trader.
    assert all(is_quant_title(role) for role in quant["roles"])
