"""Listing fetches use per-adapter size and time limits (ATS feeds are large)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.services.scraping import SafeFetchResult, get_adapter

FIXTURES = Path(__file__).parent / "fixtures"
FIVE_MB = 5_000_000


@pytest.mark.parametrize("name", ["greenhouse", "lever", "ashby"])
def test_ats_adapters_allow_large_listing_feeds(name: str) -> None:
    adapter = get_adapter(name)
    assert adapter.listing_max_bytes > 10_000_000
    assert adapter.listing_timeout > 15.0


@pytest.mark.parametrize("name", ["generic_html", "browser_rendered"])
def test_other_adapters_keep_the_default_limits(name: str) -> None:
    adapter = get_adapter(name)
    assert adapter.listing_max_bytes == FIVE_MB
    assert adapter.listing_timeout == 15.0


def _fetch_result(url: str, text: str) -> SafeFetchResult:
    return SafeFetchResult(
        url=url,
        final_url=url,
        status_code=200,
        headers={"content-type": "application/json"},
        text=text,
    )


def _register_greenhouse_source(client: TestClient, sample: str) -> dict:
    response = client.post(
        "/api/v1/sources/register",
        json={
            "company_name": "Acme Labs",
            "career_url": "https://job-boards.greenhouse.io/acme",
            "sample_content": sample,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_scan_passes_adapter_limits_to_fetch(client: TestClient) -> None:
    sample = (FIXTURES / "greenhouse_jobs.json").read_text(encoding="utf-8")
    source = _register_greenhouse_source(client, sample)
    fetch = AsyncMock(side_effect=lambda url, **_kw: _fetch_result(url, sample))

    with patch("app.db.repositories.workflows.safe_fetch_url", new=fetch):
        response = client.post(f"/api/v1/discovery/scan-source/{source['id']}")

    assert response.status_code == 200, response.text
    kwargs = fetch.call_args.kwargs
    assert kwargs["max_bytes"] == get_adapter("greenhouse").listing_max_bytes
    assert kwargs["timeout"] == get_adapter("greenhouse").listing_timeout
    assert "boards-api.greenhouse.io/v1/boards/acme/jobs" in fetch.call_args.args[0]


def test_source_test_passes_adapter_limits_to_fetch(client: TestClient) -> None:
    sample = (FIXTURES / "greenhouse_jobs.json").read_text(encoding="utf-8")
    source = _register_greenhouse_source(client, sample)
    fetch = AsyncMock(side_effect=lambda url, **_kw: _fetch_result(url, sample))

    with patch("app.api.routes.sources_lifecycle.safe_fetch_url", new=fetch):
        response = client.post(f"/api/v1/sources/{source['id']}/test", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["errors"] == []
    assert len(body["sample_jobs"]) > 0
    kwargs = fetch.call_args.kwargs
    assert kwargs["max_bytes"] == get_adapter("greenhouse").listing_max_bytes
    assert kwargs["timeout"] == get_adapter("greenhouse").listing_timeout
