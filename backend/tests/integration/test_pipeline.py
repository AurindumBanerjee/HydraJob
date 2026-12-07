"""migrate -> seed -> register a mock source -> scan -> evaluate -> refresh, on real Postgres."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app import cli

from .conftest import REPO_ROOT, ApiServer, Board, make_job

ML = (
    "Class of 2027 graduates welcome. Build machine learning systems with Python, PyTorch, "
    "FastAPI and Docker."
)
PAY = (
    "Support guests. India Annual Pay Range ₹1,090,000—₹1,340,000 INR "
    "Reasonable Accommodations: We are committed to equal opportunity."
)


def feed() -> list[dict]:
    return [
        make_job("m-1", "Machine Learning Engineer, New Grad", "Bengaluru, India", ML),
        # Same posting listed twice: the second link only differs by a tracking parameter.
        make_job("m-1", "Machine Learning Engineer, New Grad", "Bengaluru, India", ML)
        | {"url": "/jobs/m-1?utm_source=newsletter"},
        # A different id with identical text: a separate opening at the same company.
        make_job("m-7", "Machine Learning Engineer, New Grad", "Bengaluru, India", ML),
        make_job(
            "m-2",
            "Senior Software Engineer",
            "Bengaluru, India",
            "5+ years of professional software development experience with Java.",
        ),
        make_job("m-3", "Business Recruiter", "Bengaluru, India", "Recruit people for teams."),
        make_job("m-4", "Support Specialist", "Gurugram, India", PAY),
        make_job("m-5", "Machine Learning Engineer, New Grad", "San Francisco, CA", ML),
    ]


def run_refresh(api: ApiServer, out: Path, **options) -> int:
    """``python -m app.cli refresh --format markdown`` against the test API."""
    return cli.refresh(
        api.url, use_ollama=False, top=10, timeout=120, output_format="markdown", out=str(out),
        **options,
    )


def load_seed_script():
    path = REPO_ROOT / "scripts" / "seed_initial_data.py"
    spec = importlib.util.spec_from_file_location("seed_initial_data", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def register(api: ApiServer, board: Board, path: str = "/jobs.json") -> dict:
    board.serve(path, feed())
    response = api.post(
        "/sources/register",
        json={
            "company_name": "Mock Corp",
            "career_url": board.url(path),
            "sample_content": json.dumps({"jobs": feed()}),
        },
    )
    assert response.status_code == 201, response.text
    source = response.json()
    assert source["adapter_name"] == "generic_json" and source["is_active"] is True
    return source


def scan(api: ApiServer, source_id: str) -> dict:
    response = api.post(f"/discovery/scan-source/{source_id}")
    assert response.status_code == 200, response.text
    return response.json()["runs"][0]


def jobs_by_ext_id(api: ApiServer) -> dict[str, dict]:
    rows = api.get("/jobs", params={"limit": 200}).json()["items"]
    return {row["external_job_id"] or row["id"]: row for row in rows}


def evaluation(api: ApiServer, job_id: str) -> dict:
    items = api.get(f"/jobs/{job_id}/evaluations").json()["items"]
    assert items, "the job was not evaluated"
    return items[0]


def test_seed_config_is_applied_to_an_empty_database_and_is_idempotent(
    api: ApiServer, capsys: pytest.CaptureFixture[str]
) -> None:
    seed = load_seed_script()
    sources, searches = seed.validate_configs()

    seed.seed_to_api(sources, searches, api.url, None)
    seed.seed_to_api(sources, searches, api.url, None)

    companies = api.get("/companies", params={"limit": 200}).json()["total"]
    stored_sources = api.get("/sources", params={"limit": 200}).json()
    assert companies == len({s["name"].strip().lower() for s in sources})
    assert stored_sources["total"] == len(sources)
    assert api.get("/searches", params={"limit": 200}).json()["total"] == len(searches)
    assert "created 0 companies, 0 sources, 0 searches" in capsys.readouterr().out
    # Seeds that are not verified stay inactive: nothing gets scanned by accident.
    assert all(
        s["is_active"] == bool(seed_src["active"])
        for s, seed_src in zip(
            sorted(stored_sources["items"], key=lambda s: s["career_url"]),
            sorted(sources, key=lambda s: s["career_url"]),
            strict=True,
        )
    )


def test_scan_evaluate_and_refresh_end_to_end(
    api: ApiServer, board: Board, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = api.get("/profile").json()  # seeds the default profile on first access
    assert profile["last_refresh_at"] is None

    source = register(api, board)
    digest = tmp_path / "digest.md"
    assert run_refresh(api, digest) == 0

    # Jobs created; the repeated entry (same id, tracking-only link change) is one job.
    jobs = api.get("/jobs", params={"limit": 200}).json()
    assert jobs["total"] == 6
    runs = api.get("/discovery/runs", params={"limit": 50}).json()["items"]
    scan_run = next(r for r in runs if r["run_type"] == "SOURCE_SCAN")
    assert (scan_run["status"], scan_run["jobs_discovered"], scan_run["jobs_new"]) == (
        "COMPLETED",
        7,
        6,
    )

    by_title: dict[str, list[dict]] = {}
    for row in jobs["items"]:
        by_title.setdefault(row["title"], []).append(row)
    assert len(by_title["Machine Learning Engineer, New Grad"]) == 3  # m-1, m-7, San Francisco

    # Scores and eligibility on the known postings.
    senior = evaluation(api, by_title["Senior Software Engineer"][0]["id"])
    assert senior["eligibility_status"] == "INELIGIBLE" and senior["overall_score"] <= 40

    recruiter = evaluation(api, by_title["Business Recruiter"][0]["id"])
    assert recruiter["recommendation"] == "LOW_RELEVANCE"

    support = evaluation(api, by_title["Support Specialist"][0]["id"])
    assert support["overall_score"] <= 69
    assert any("20 LPA" in c for c in support["concerns"])

    ml_rows = {row["location"]: row for row in by_title["Machine Learning Engineer, New Grad"]}
    bengaluru = evaluation(api, ml_rows["Bengaluru, India"]["id"])
    abroad = evaluation(api, ml_rows["San Francisco, CA"]["id"])
    assert bengaluru["recommendation"] in {"HIGH_PRIORITY", "GOOD"}
    assert abroad["overall_score"] <= 64 < bengaluru["overall_score"]

    # The digest: the good job once with (x2), nothing ineligible or low relevance listed.
    text = digest.read_text(encoding="utf-8")
    assert "# HydraJob digest" in text
    assert text.count("Machine Learning Engineer, New Grad") >= 2  # Bengaluru (x2), San Francisco
    assert "(x2)" in text
    assert "Mock Corp" in text
    assert "Senior Software Engineer" not in text and "Business Recruiter" not in text

    # The last-run marker moved. The first refresh reports everything, so it has no earlier
    # cut-off to mark jobs against and nothing is flagged NEW yet.
    after = api.get("/profile").json()
    assert after["last_refresh_at"] is not None
    assert after["previous_refresh_at"] is None
    assert source["id"]
    assert not any(row["is_new"] for row in api.get("/jobs", params={"limit": 200}).json()["items"])
    capsys.readouterr()


def test_second_refresh_reports_only_what_is_new(
    api: ApiServer, board: Board, tmp_path: Path
) -> None:
    register(api, board)
    first = tmp_path / "first.md"
    assert run_refresh(api, first) == 0
    marker = api.get("/profile").json()["last_refresh_at"]

    board.serve(
        "/jobs.json",
        [
            *feed(),
            make_job(
                "m-9",
                "Backend Engineer, New Grad",
                "Hyderabad, India",
                "Class of 2027. Python, FastAPI, PostgreSQL and Docker.",
            ),
        ],
    )
    second = tmp_path / "second.md"
    assert run_refresh(api, second) == 0

    text = second.read_text(encoding="utf-8")
    assert "Backend Engineer, New Grad" in text
    assert "Machine Learning Engineer" not in text  # already reported yesterday
    profile = api.get("/profile").json()
    assert profile["previous_refresh_at"] == marker
    assert profile["last_refresh_at"] > marker

    # Look-backs list old jobs again without moving the marker.
    lookback = tmp_path / "all.md"
    assert run_refresh(api, lookback, all_jobs=True) == 0
    assert "Machine Learning Engineer" in lookback.read_text(encoding="utf-8")
    assert api.get("/profile").json()["last_refresh_at"] == profile["last_refresh_at"]

    listed = api.get("/jobs", params={"limit": 200}).json()["items"]
    new_flags = {row["title"]: row["is_new"] for row in listed}
    assert new_flags["Backend Engineer, New Grad"] is True
    assert new_flags["Business Recruiter"] is False


def test_the_same_posting_from_a_second_source_is_not_a_second_job(
    api: ApiServer, board: Board
) -> None:
    first = register(api, board, "/jobs.json")
    scan(api, first["id"])
    before = api.get("/jobs", params={"limit": 200}).json()["total"]

    # A second feed for the same company repeating one posting under a different id.
    board.serve(
        "/more.json",
        [
            make_job("other-77", "Machine Learning Engineer, New Grad", "San Francisco, CA", ML)
            | {"url": "/jobs/m-5"}
        ],
    )
    second = api.post(
        "/sources/register",
        json={
            "company_name": "Mock Corp",
            "career_url": board.url("/more.json"),
            "sample_content": json.dumps({"jobs": [make_job("x", "t", "l", "d")]}),
        },
    ).json()
    run = scan(api, second["id"])

    assert run["status"] == "COMPLETED" and run["jobs_new"] == 0
    assert api.get("/jobs", params={"limit": 200}).json()["total"] == before
