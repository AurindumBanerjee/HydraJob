"""New-since-last-refresh tracking: the cut-off, the new-jobs list and the dashboard marker."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Job

NOW = datetime.now(UTC)


def _make_jobs(client: TestClient, db: Session) -> dict[str, str]:
    """Three jobs first seen 3 days, 2 days and 1 hour ago, keyed by title."""
    company = client.post("/api/v1/companies", json={"name": "Acme"}).json()
    ages = {"Old": timedelta(days=3), "Middle": timedelta(days=2), "Fresh": timedelta(hours=1)}
    ids: dict[str, str] = {}
    for title in ages:
        created = client.post(
            "/api/v1/jobs", json={"company_id": company["id"], "title": f"{title} Engineer"}
        ).json()
        ids[title] = created["id"]
    for job in db.scalars(select(Job)).all():
        job.first_seen_at = NOW - ages[job.title.split()[0]]
    db.commit()
    return ids


def _titles(response) -> set[str]:
    return {item["title"].split()[0] for item in response.json()["items"]}


def test_before_any_refresh_everything_is_new(client: TestClient, db_session: Session) -> None:
    _make_jobs(client, db_session)
    listing = client.get("/api/v1/discovery/new-jobs")
    assert _titles(listing) == {"Old", "Middle", "Fresh"}


def test_since_and_all_control_the_cutoff(client: TestClient, db_session: Session) -> None:
    _make_jobs(client, db_session)
    since = (NOW - timedelta(days=1)).isoformat()
    assert _titles(client.get("/api/v1/discovery/new-jobs", params={"since": since})) == {"Fresh"}
    everything = client.get("/api/v1/discovery/new-jobs", params={"since": since, "all": "true"})
    assert _titles(everything) == {"Old", "Middle", "Fresh"}


def test_marking_a_refresh_moves_the_default_cutoff(
    client: TestClient, db_session: Session
) -> None:
    _make_jobs(client, db_session)
    since = (NOW - timedelta(days=2, hours=12)).isoformat()
    marked = client.post("/api/v1/discovery/mark-refreshed", json={"since": since})
    assert marked.status_code == 200
    assert marked.json()["last_refresh_at"] is not None
    assert marked.json()["previous_refresh_at"] is not None

    # The default cut-off is now the end of that refresh, so nothing older shows up.
    assert _titles(client.get("/api/v1/discovery/new-jobs")) == set()


def test_jobs_list_marks_what_the_last_digest_reported(
    client: TestClient, db_session: Session
) -> None:
    _make_jobs(client, db_session)

    plain = client.get("/api/v1/jobs").json()["items"]
    assert not any(item["is_new"] for item in plain)  # no digest yet, so no marker

    client.post(
        "/api/v1/discovery/mark-refreshed",
        json={"since": (NOW - timedelta(days=1)).isoformat()},
    )
    items = {i["title"].split()[0]: i["is_new"] for i in client.get("/api/v1/jobs").json()["items"]}
    assert items == {"Old": False, "Middle": False, "Fresh": True}

    only_new = client.get("/api/v1/jobs", params={"new_only": "true"})
    assert _titles(only_new) == {"Fresh"}


def test_first_refresh_can_clear_the_cutoff(client: TestClient, db_session: Session) -> None:
    _make_jobs(client, db_session)
    marked = client.post("/api/v1/discovery/mark-refreshed", json={})
    assert marked.json()["previous_refresh_at"] is None
    assert marked.json()["last_refresh_at"] is not None
