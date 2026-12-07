"""Closure across real scans, and the migration round trip on a fresh database."""

from __future__ import annotations

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect

from alembic import command

from .conftest import (
    BACKEND_ROOT,
    ApiServer,
    Board,
    alembic_config,
    integration_database_url,
    make_job,
)
from .test_pipeline import ML, scan


def _job(api: ApiServer, ext_id: str) -> dict:
    rows = api.get("/jobs", params={"limit": 200}).json()["items"]
    return next(row for row in rows if row["external_job_id"] == ext_id)


def test_a_job_closes_after_three_successful_misses_and_reopens_when_it_returns(
    api: ApiServer, board: Board
) -> None:
    keep = make_job("keep", "Software Engineer, New Grad", "Pune, India", ML)
    gone = make_job("gone", "Machine Learning Engineer, New Grad", "Bengaluru, India", ML)
    board.serve("/jobs.json", [keep, gone])
    source = api.post(
        "/sources/register",
        json={
            "company_name": "Mock Corp",
            "career_url": board.url("/jobs.json"),
            "sample_content": '{"jobs": [{"id": "1", "title": "t", "url": "http://x/1"}]}',
        },
    ).json()
    assert scan(api, source["id"])["jobs_new"] == 2

    # The posting is pulled from the feed.
    board.serve("/jobs.json", [keep])
    assert scan(api, source["id"])["status"] == "COMPLETED"
    assert (_job(api, "gone")["status"], _job(api, "gone")["missing_scan_count"]) == ("ACTIVE", 1)

    # A scan that fails (the board is down) learns nothing and must not count as a miss.
    board.serve("/jobs.json", status=503)
    assert scan(api, source["id"])["status"] == "FAILED"
    assert _job(api, "gone")["missing_scan_count"] == 1

    board.serve("/jobs.json", [keep])
    scan(api, source["id"])
    assert (_job(api, "gone")["status"], _job(api, "gone")["missing_scan_count"]) == ("ACTIVE", 2)
    scan(api, source["id"])
    closed = _job(api, "gone")
    assert (closed["status"], closed["missing_scan_count"]) == ("CLOSED", 3)
    assert _job(api, "keep")["status"] == "ACTIVE"

    # It comes back on the feed: reopened, counter reset.
    board.serve("/jobs.json", [keep, gone])
    assert scan(api, source["id"])["jobs_new"] == 0
    reopened = _job(api, "gone")
    assert (reopened["status"], reopened["missing_scan_count"]) == ("ACTIVE", 0)


def _head() -> str:
    return ScriptDirectory(str(BACKEND_ROOT / "alembic")).get_current_head()


def _current(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def test_upgrade_downgrade_one_and_upgrade_again_on_a_fresh_database(fresh_db: Engine) -> None:
    config = alembic_config(integration_database_url())

    command.upgrade(config, "head")
    assert _current(fresh_db) == _head()
    tables = set(inspect(fresh_db).get_table_names())
    assert {"jobs", "company_sources", "user_profiles", "job_evaluations"} <= tables
    profile_columns = {c["name"] for c in inspect(fresh_db).get_columns("user_profiles")}
    assert "previous_refresh_at" in profile_columns

    command.downgrade(config, "-1")
    assert _current(fresh_db) != _head()
    profile_columns = {c["name"] for c in inspect(fresh_db).get_columns("user_profiles")}
    assert "previous_refresh_at" not in profile_columns

    command.upgrade(config, "head")
    assert _current(fresh_db) == _head()
    profile_columns = {c["name"] for c in inspect(fresh_db).get_columns("user_profiles")}
    assert "previous_refresh_at" in profile_columns


def test_the_migrations_match_the_models(migrated_db: Engine) -> None:
    """``alembic upgrade head`` must build the same tables the models describe."""
    from app.db.base import Base

    created = set(inspect(migrated_db).get_table_names()) - {"alembic_version"}
    assert created == set(Base.metadata.tables)
