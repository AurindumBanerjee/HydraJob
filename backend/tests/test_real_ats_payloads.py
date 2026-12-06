"""Adapters against trimmed real payloads from public Greenhouse and Ashby boards."""

from __future__ import annotations

from pathlib import Path

from app.services.scraping import get_adapter

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_greenhouse_real_payload_parses_india_and_multi_location_jobs() -> None:
    jobs = get_adapter("greenhouse").parse_listings(
        _read("real_greenhouse_anthropic.json"),
        "https://job-boards.greenhouse.io/anthropic",
        company_name="Anthropic",
    )

    assert len(jobs) == 4
    assert all(job.external_id and job.title and job.canonical_url for job in jobs)
    by_location = {job.location for job in jobs}
    assert "Bangalore, India" in by_location
    assert "Mumbai, India" in by_location
    # Multi-location strings from Greenhouse are kept intact for later city matching.
    assert any("|" in (job.location or "") or ";" in (job.location or "") for job in jobs)
    assert all(job.description for job in jobs)
    assert all("<" not in (job.description or "") for job in jobs)


def test_ashby_real_payload_keeps_secondary_locations() -> None:
    jobs = get_adapter("ashby").parse_listings(
        _read("real_ashby_openai.json"),
        "https://jobs.ashbyhq.com/openai",
        company_name="OpenAI",
    )

    assert len(jobs) == 4
    by_title = {job.title: job for job in jobs}

    engineer = by_title["Applied AI Engineer"]
    assert engineer.location == "Delhi, India | Mumbai, India | Bangalore - Remote"
    assert engineer.employment_type == "FullTime"
    assert engineer.workplace_type == "REMOTE"

    sf_job = by_title["Research Engineer"]
    assert sf_job.location == "San Francisco"
    assert sf_job.workplace_type is None


def test_lever_real_payload_keeps_requirements_and_posting_date() -> None:
    jobs = get_adapter("lever").parse_listings(
        _read("real_lever_cred.json"),
        "https://jobs.lever.co/cred",
        company_name="CRED",
    )

    assert len(jobs) == 4
    assert all(job.external_id and job.title and job.canonical_url for job in jobs)
    assert {job.location for job in jobs} >= {"hyderabad", "bengaluru"}
    assert all(job.workplace_type == "ONSITE" for job in jobs)
    assert all(job.posted_at and job.posted_at.startswith("20") for job in jobs)
    # The duties/requirements blocks live in `lists`, not in descriptionPlain.
    first = jobs[0]
    assert first.description
    assert "what will you do" in first.description.lower()
    assert "<" not in first.description


def test_lever_lists_every_location_of_a_posting() -> None:
    import json

    payload = json.loads(_read("real_lever_cred.json"))
    payload[0]["categories"]["allLocations"] = ["Bengaluru", "Mumbai", "Bengaluru"]
    jobs = get_adapter("lever").parse_listings(
        json.dumps(payload),
        "https://jobs.lever.co/cred",
        company_name="CRED",
    )

    assert jobs[0].location == "Bengaluru | Mumbai | tamil nadu"
