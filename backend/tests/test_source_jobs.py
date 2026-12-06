"""GET /sources/{id}/jobs lists each job of a source exactly once."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.services.scraping import SafeFetchResult

FIXTURES = Path(__file__).parent / "fixtures"


def test_source_jobs_listed_once_after_repeated_scans(client: TestClient) -> None:
    sample = (FIXTURES / "greenhouse_jobs.json").read_text(encoding="utf-8")
    source = client.post(
        "/api/v1/sources/register",
        json={
            "company_name": "Acme Labs",
            "career_url": "https://job-boards.greenhouse.io/acme",
            "sample_content": sample,
        },
    ).json()

    async def fake_fetch(url: str, **_kwargs) -> SafeFetchResult:
        return SafeFetchResult(
            url=url,
            final_url=url,
            status_code=200,
            headers={"content-type": "application/json"},
            text=sample,
        )

    with patch(
        "app.db.repositories.workflows.safe_fetch_url",
        new=AsyncMock(side_effect=fake_fetch),
    ):
        first = client.post(f"/api/v1/discovery/scan-source/{source['id']}").json()
        second = client.post(f"/api/v1/discovery/scan-source/{source['id']}").json()

    discovered = first["runs"][0]["jobs_discovered"]
    assert discovered > 0
    assert second["runs"][0]["jobs_new"] == 0

    page = client.get(f"/api/v1/sources/{source['id']}/jobs", params={"limit": 200}).json()
    ids = [job["id"] for job in page["items"]]
    assert page["total"] == discovered
    assert len(ids) == len(set(ids)) == discovered
