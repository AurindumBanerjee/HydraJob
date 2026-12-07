"""Adapter fixtures for company-hosted boards and the generic feeds (one trimmed payload each)."""

from __future__ import annotations

from pathlib import Path

from app.services.scraping import get_adapter

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_company_hosted_greenhouse_keeps_each_job_id_in_the_link() -> None:
    jobs = get_adapter("greenhouse").parse_listings(
        _read("greenhouse_company_hosted.json"),
        "https://job-boards.greenhouse.io/exampledb",
        company_name="ExampleDB",
    )

    assert [job.external_id for job in jobs] == ["7001001", "7001002", "7001003"]
    urls = [job.canonical_url for job in jobs]
    # Without the id every posting would collapse onto ".../careers/job" (the Step 3 bug).
    assert len(set(urls)) == 3
    assert urls[0] == "https://www.example-db.com/careers/job?gh_jid=7001001"
    # Tracking parameters go, the id stays.
    assert urls[1] == "https://www.example-db.com/careers/job?gh_jid=7001002"
    assert all("utm_source" not in url for url in urls)


def test_identically_titled_company_hosted_jobs_stay_separate_postings() -> None:
    jobs = get_adapter("greenhouse").parse_listings(
        _read("greenhouse_company_hosted.json"),
        "https://job-boards.greenhouse.io/exampledb",
        company_name="ExampleDB",
    )
    core = [job for job in jobs if job.title == "Software Engineer, Core Server"]
    assert {job.location for job in core} == {"Gurugram, India", "Bengaluru, India"}
    assert len({job.canonical_url for job in core}) == 2


def test_generic_json_feed_maps_the_common_fields() -> None:
    jobs = get_adapter("generic_json").parse_listings(
        _read("generic_jobs.json"), "https://careers.visioncore.example/api/jobs"
    )
    assert len(jobs) == 1
    job = jobs[0]
    assert job.title == "Computer Vision Engineer"
    assert job.location == "Pune, India"
    assert job.canonical_url == "https://careers.visioncore.example/jobs/cv-engineer"
    assert "PyTorch" in (job.description or "")


def test_generic_html_list_merges_tracking_variants_and_skips_navigation() -> None:
    jobs = get_adapter("generic_html").parse_listings(
        _read("career_list_generic.html"),
        "https://careers.helios.example/careers",
        company_name="Helios",
    )
    titles = sorted(job.title for job in jobs)
    assert titles == ["AI Research Intern", "Computer Vision Engineer"]
    assert all("utm_" not in (job.canonical_url or "") for job in jobs)
