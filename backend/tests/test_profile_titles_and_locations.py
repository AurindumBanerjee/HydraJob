"""The profile update: five target titles in order, variants, India-only with remote in India."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.db.default_profile import DEFAULT_PROFILE
from app.services.matching import JobRequirementsSnapshot, ProfileSnapshot, evaluate_job
from app.services.matching.scorer import ABROAD_SCORE_CAP, ROLE_MISMATCH_SCORE_CAP

CONFIG = Path(__file__).resolve().parents[2] / "config" / "job_searches.yaml"
DESCRIPTION = "Class of 2027 graduates welcome. Python, SQL and machine learning."


def _profile() -> ProfileSnapshot:
    fields = set(ProfileSnapshot.model_fields)
    return ProfileSnapshot(**{k: v for k, v in DEFAULT_PROFILE.items() if k in fields})


def _evaluate(title: str, location: str = "Bengaluru, India", **extra):
    job = JobRequirementsSnapshot(
        job_id="j",
        title=title,
        company="Acme",
        location=location,
        description=DESCRIPTION,
        **extra,
    )
    return evaluate_job(profile=_profile(), job=job)


def test_target_titles_are_the_five_in_order_of_preference() -> None:
    assert DEFAULT_PROFILE["preferred_roles"] == [
        "Machine Learning Engineer",
        "AI Engineer",
        "Software Engineer",
        "Data Analyst",
        "Data Scientist",
    ]
    assert DEFAULT_PROFILE["excluded_locations"] == []


@pytest.mark.parametrize(
    "location", ["Remote - India", "Remote, India", "India (Remote)", "Work from home - India"]
)
def test_remote_in_india_scores_like_a_preferred_city(location: str) -> None:
    remote = _evaluate("Software Engineer", location, workplace_type="REMOTE")
    metro = _evaluate("Software Engineer", "Bengaluru, India")
    assert remote.component_scores.location == metro.component_scores.location == 100
    assert remote.overall_score == metro.overall_score
    assert remote.overall_score > ABROAD_SCORE_CAP


def test_other_indian_cities_stay_below_the_preferred_places() -> None:
    other = _evaluate("Software Engineer", "Chennai, India")
    assert other.component_scores.location == 65


@pytest.mark.parametrize("location", ["Remote - US", "Remote - Canada", "Remote, United Kingdom"])
def test_a_remote_role_tied_to_a_foreign_country_is_still_abroad(location: str) -> None:
    result = _evaluate("Machine Learning Engineer", location, workplace_type="REMOTE")
    assert result.component_scores.location == 15
    assert result.overall_score <= ABROAD_SCORE_CAP
    assert result.recommendation not in {"GOOD", "HIGH_PRIORITY"}


def test_remote_with_no_country_is_not_treated_as_india() -> None:
    result = _evaluate("Software Engineer", "Remote", workplace_type="REMOTE")
    assert result.component_scores.location == 60


@pytest.mark.parametrize("title", ["Data Analyst", "Data Analyst, Growth"])
def test_data_analyst_is_relevant(title: str) -> None:
    result = _evaluate(title)
    assert result.component_scores.role_relevance >= 85
    assert result.recommendation != "LOW_RELEVANCE"


@pytest.mark.parametrize(
    "title",
    [
        "SDE",
        "SDE I",
        "Software Developer",
        "Software Development Engineer",
        "ML Engineer",
        "Applied Scientist",
        "GenAI Engineer",
        "Generative AI Engineer",
        "Data Engineer",
    ],
)
def test_close_variants_count_as_the_same_title(title: str) -> None:
    assert _evaluate(title).component_scores.role_relevance >= 85, title


def test_earlier_titles_score_higher_than_later_ones() -> None:
    by_title = {
        title: _evaluate(title).component_scores.role_relevance
        for title in (
            "Machine Learning Engineer",
            "AI Engineer",
            "Software Engineer",
            "Data Analyst",
            "Data Scientist",
        )
    }
    assert list(by_title.values()) == sorted(by_title.values(), reverse=True)
    assert len(set(by_title.values())) == 5
    assert min(by_title.values()) >= 85


def test_variants_match_whole_words_only() -> None:
    # "sde" inside another word is not an SDE, and "data engineering manager" is not a variant.
    assert _evaluate("Wasdex Coordinator").component_scores.role_relevance < 85


@pytest.mark.parametrize(
    "title",
    ["Sales Specialist", "Technical Recruiter", "Business Strategist", "Account Executive"],
)
def test_non_tech_roles_stay_visible_but_low(title: str) -> None:
    result = _evaluate(title)
    assert result.overall_score <= ROLE_MISMATCH_SCORE_CAP
    assert result.recommendation == "LOW_RELEVANCE"
    assert result.eligibility_status != "INELIGIBLE"  # nothing is hard-excluded


def test_saved_searches_cover_the_five_title_families() -> None:
    searches = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["searches"]
    roles = {role.lower() for search in searches for role in search["roles"]}
    for wanted in (
        "machine learning engineer",
        "ml engineer",
        "ai engineer",
        "genai engineer",
        "software engineer",
        "sde",
        "software developer",
        "data analyst",
        "data scientist",
        "data engineer",
        "applied scientist",
    ):
        assert wanted in roles, wanted


def test_saved_searches_are_india_only_and_do_not_pull_foreign_remote_roles() -> None:
    searches = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["searches"]
    for search in searches:
        locations = [loc.lower() for loc in search["locations"]]
        assert "india" in locations, search["name"]
        assert "remote" not in locations, search["name"]  # bare "Remote" matches Remote - US
        assert not {"united states", "usa", "london", "singapore"} & set(locations)


@pytest.mark.parametrize(
    "title",
    [
        "Procurement & Logistics Analyst",
        "Payments Analyst",
        "Research Analyst (Equities)",
        "Junior Analyst, Risk Management",
        "Monetization Operations Analyst",
        "Oracle Applications Functional Analyst",
    ],
)
def test_analyst_alone_is_not_a_data_analyst(title: str) -> None:
    result = _evaluate(title)
    assert result.component_scores.role_relevance <= 30, title
    assert result.recommendation == "LOW_RELEVANCE", title


@pytest.mark.parametrize(
    "title", ["Data Analyst", "Senior Data Analyst", "Data Analyst Intern", "Data Analyst II"]
)
def test_the_data_analyst_title_still_matches_with_other_words_around_it(title: str) -> None:
    assert _evaluate(title).component_scores.role_relevance >= 85, title


def test_quant_titles_get_only_the_technical_floor_not_a_title_match() -> None:
    # Quant roles are not among the five target titles; they are technical enough to stay
    # visible (floor) but do not score as a match.
    assert _evaluate("Quantitative Analyst").component_scores.role_relevance <= 60
