"""One smoke test per active source in config/company_sources.yaml: does it still list jobs?

Run before a release to catch boards that changed:

    cd backend && .venv/Scripts/python -m pytest -m live -q
    cd backend && .venv/Scripts/python -m pytest -m live -k Anthropic     # a single board

Each test registers the source in a throwaway SQLite database and runs the same "Test" action as
the dashboard's Career Sources page: the first page of listings, nothing is stored. The scrape
rules still apply (robots.txt, the per-site cooldown); nothing here weakens them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

CONFIG = Path(__file__).resolve().parents[3] / "config" / "company_sources.yaml"


def _active_sources() -> list[dict[str, Any]]:
    document = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    return [s for s in document["sources"] if s.get("active")]


ACTIVE = _active_sources()


def test_the_registry_lists_active_sources() -> None:
    assert len(ACTIVE) >= 20
    assert all(s["verified"] for s in ACTIVE)


@pytest.mark.parametrize("source", ACTIVE, ids=[s["name"] for s in ACTIVE])
def test_source_returns_at_least_one_job(client: TestClient, source: dict[str, Any]) -> None:
    company = client.post(
        "/api/v1/companies",
        json={
            "name": source["name"],
            "website": source["website"],
            "industry": source["industry"],
        },
    )
    assert company.status_code == 201, company.text
    created = client.post(
        "/api/v1/sources",
        json={
            "company_id": company.json()["id"],
            "source_name": f"{source['name']} Careers",
            "career_url": source["career_url"],
            "source_type": "career_page",
            "extraction_method": "auto",
            "adapter_name": source["adapter"],
            "status": source["status"],
            "is_active": True,
        },
    )
    assert created.status_code == 201, created.text

    tested = client.post(f"/api/v1/sources/{created.json()['id']}/test", timeout=300)
    assert tested.status_code == 200, tested.text
    result = tested.json()
    assert result["errors"] == [], f"{source['name']}: {result['errors']}"
    assert len(result["sample_jobs"]) >= 1, f"{source['name']} returned no jobs"
