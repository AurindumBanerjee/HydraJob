"""Simulated scan history for the closure rule: 3 consecutive successful scans that miss a job."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient


def _board(*job_ids: int) -> str:
    return json.dumps(
        {
            "jobs": [
                {
                    "id": job_id,
                    "title": f"Software Engineer {job_id}",
                    "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{job_id}",
                    "location": {"name": "Bengaluru, India"},
                    "content": f"Build services number {job_id} with Python.",
                }
                for job_id in job_ids
            ]
        }
    )


def _state(client: TestClient, source_id: str) -> dict[int, tuple[str, int]]:
    items = client.get(f"/api/v1/sources/{source_id}/jobs", params={"limit": 200}).json()["items"]
    return {
        int(job["title"].rsplit(" ", 1)[1]): (job["status"], job["missing_scan_count"])
        for job in items
    }


def test_closure_needs_three_consecutive_successful_misses(client: TestClient) -> None:
    source = client.post(
        "/api/v1/sources/register",
        json={
            "company_name": "Acme Labs",
            "career_url": "https://job-boards.greenhouse.io/acme",
            "sample_content": _board(1, 2),
        },
    ).json()
    scan_url = f"/api/v1/discovery/scan-source/{source['id']}"

    def scan(listing: str) -> dict:
        return client.post(scan_url, json={"sample_content": listing}).json()["runs"][0]

    def failing_scan() -> dict:
        boom = AsyncMock(side_effect=RuntimeError("site down"))
        with patch("app.db.repositories.workflows.polite_fetch", new=boom):
            return client.post(scan_url).json()["runs"][0]

    assert scan(_board(1, 2))["jobs_new"] == 2
    assert _state(client, source["id"]) == {1: ("ACTIVE", 0), 2: ("ACTIVE", 0)}

    scan(_board(1))  # job 2 missed once
    assert _state(client, source["id"])[2] == ("ACTIVE", 1)

    assert failing_scan()["status"] == "FAILED"  # a failed scan proves nothing
    assert _state(client, source["id"])[2] == ("ACTIVE", 1)

    scan(_board(1))  # missed twice
    assert _state(client, source["id"])[2] == ("ACTIVE", 2)

    scan(_board(1, 2))  # it came back: the count starts over
    assert _state(client, source["id"]) == {1: ("ACTIVE", 0), 2: ("ACTIVE", 0)}

    for expected in (1, 2):
        scan(_board(1))
        assert _state(client, source["id"])[2] == ("ACTIVE", expected)
    scan(_board(1))  # third miss in a row
    assert _state(client, source["id"]) == {1: ("ACTIVE", 0), 2: ("CLOSED", 3)}

    # A closed job that is listed again reopens, and is not reported as new.
    run = scan(_board(1, 2))
    assert run["jobs_new"] == 0
    assert _state(client, source["id"]) == {1: ("ACTIVE", 0), 2: ("ACTIVE", 0)}
