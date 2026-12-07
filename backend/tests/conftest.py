"""Shared pytest fixtures for HydraJob backend tests."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.api.dependencies import get_db
from app.core.config import get_settings
from app.db import models  # noqa: F401
from app.db.base import Base
from app.main import create_app
from app.services.scraping.polite import reset_polite_state


@pytest.fixture(autouse=True)
def _reset_settings_cache(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Generator[None, None, None]:
    """Keep settings isolated per test and clear lru_cache before/after."""
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.delenv("APP_API_KEY", raising=False)
    monkeypatch.delenv("APP_SECRET_KEY", raising=False)
    if request.node.get_closest_marker("live"):
        # Live tests reach real sites, so robots.txt and the per-site cooldown stay on.
        monkeypatch.delenv("SCRAPE_COOLDOWN_SECONDS", raising=False)
        monkeypatch.delenv("SCRAPE_RESPECT_ROBOTS", raising=False)
    else:
        # Scans in tests are mocked: no waiting between requests, no robots.txt lookups.
        monkeypatch.setenv("SCRAPE_COOLDOWN_SECONDS", "0")
        monkeypatch.setenv("SCRAPE_RESPECT_ROBOTS", "false")
    get_settings.cache_clear()
    reset_polite_state()
    yield
    get_settings.cache_clear()
    reset_polite_state()


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    """Provide an isolated per-test SQLite database session with all tables."""
    db_file = tmp_path / "test_hydrajob.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def app(db_session: Session):
    """Return a fresh FastAPI app instance wired to the isolated test DB."""
    application = create_app()

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    application.dependency_overrides[get_db] = _override_get_db
    try:
        yield application
    finally:
        application.dependency_overrides.clear()


@pytest.fixture()
def client(app) -> Generator[TestClient, None, None]:
    """Return a TestClient bound to the test FastAPI app."""
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
