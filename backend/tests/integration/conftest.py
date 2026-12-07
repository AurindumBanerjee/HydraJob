"""Fixtures for the integration tests: a throwaway Postgres, the real API, a fixture job board.

Run with ``pytest -m integration`` after starting the database:

    docker compose -f docker-compose.test.yml up -d --wait

CI points ``HYDRAJOB_TEST_DATABASE_URL`` at its Postgres service container instead. The schema of
the database is dropped before every test, so the fixtures refuse to touch any database that is
not named ``hydrajob_test``.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.api.dependencies import get_db
from app.main import create_app
from app.services.scraping import ssrf

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent
TEST_DATABASE_NAME = "hydrajob_test"
DEFAULT_TEST_DATABASE_URL = (
    f"postgresql+psycopg://hydrajob_test:hydrajob_test@127.0.0.1:55432/{TEST_DATABASE_NAME}"
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Everything under tests/integration is an integration test."""
    here = Path(__file__).parent
    for item in items:
        if here in Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.integration)


def integration_database_url() -> str:
    url = os.environ.get("HYDRAJOB_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    name = make_url(url).database
    if name != TEST_DATABASE_NAME:
        pytest.exit(
            f"Refusing to run integration tests against database {name!r}: they drop the whole "
            f"schema, so only a database named {TEST_DATABASE_NAME!r} is allowed.",
            returncode=2,
        )
    return url


@pytest.fixture(scope="session")
def pg_engine() -> Generator[Engine, None, None]:
    engine = create_engine(integration_database_url(), pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        engine.dispose()
        pytest.fail(
            "The test Postgres is not reachable. Start it with "
            "'docker compose -f docker-compose.test.yml up -d --wait' "
            f"(or set HYDRAJOB_TEST_DATABASE_URL). Error: {type(exc).__name__}",
            pytrace=False,
        )
    yield engine
    engine.dispose()


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


@pytest.fixture()
def fresh_db(pg_engine: Engine) -> Engine:
    """The test database with an empty ``public`` schema."""
    with pg_engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    return pg_engine


@pytest.fixture()
def migrated_db(fresh_db: Engine) -> Engine:
    """The test database after ``alembic upgrade head``."""
    command.upgrade(alembic_config(integration_database_url()), "head")
    return fresh_db


# --- The fixture job board -------------------------------------------------------------------


@dataclass
class Board:
    """A tiny HTTP server standing in for a company's job feed (generic JSON)."""

    base_url: str
    routes: dict[str, tuple[int, str]] = field(default_factory=dict)
    hits: list[str] = field(default_factory=list)

    def serve(self, path: str, jobs: list[dict[str, Any]] | None = None, *, status: int = 200):
        body = json.dumps({"jobs": jobs or []})
        self.routes[path] = (status, body)

    def url(self, path: str) -> str:
        return f"{self.base_url}{path}"


@pytest.fixture()
def board() -> Generator[Board, None, None]:
    state: Board

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            state.hits.append(self.path)
            status, body = state.routes.get(self.path.split("?")[0], (404, "{}"))
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state = Board(base_url=f"http://127.0.0.1:{server.server_address[1]}")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def allow_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    """The SSRF guard blocks 127.0.0.1; let the tests reach their own fixture board only."""
    original = ssrf.is_safe_ip
    monkeypatch.setattr(ssrf, "is_safe_ip", lambda ip: ip == "127.0.0.1" or original(ip))


# --- The real API over real HTTP ---------------------------------------------------------------


@dataclass
class ApiServer:
    url: str
    http: httpx.Client

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.http.get(path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.http.post(path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.http.put(path, **kwargs)


@pytest.fixture()
def api(migrated_db: Engine, allow_loopback: None) -> Generator[ApiServer, None, None]:
    """uvicorn on a free port, serving the app from the migrated test database."""
    sessions = sessionmaker(autocommit=False, autoflush=False, bind=migrated_db, class_=Session)

    def override_get_db() -> Generator[Session, None, None]:
        session = sessions()
        try:
            yield session
        finally:
            session.close()

    application = create_app()
    application.dependency_overrides[get_db] = override_get_db

    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(application, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            pytest.fail("The API server did not start.")
        time.sleep(0.05)

    url = f"http://127.0.0.1:{port}"
    http = httpx.Client(base_url=f"{url}/api/v1", timeout=120)
    try:
        yield ApiServer(url=url, http=http)
    finally:
        http.close()
        server.should_exit = True
        thread.join(timeout=10)


# --- Helpers shared by the tests ----------------------------------------------------------------


def make_job(job_id: str, title: str, location: str, description: str, **extra: Any):
    """One entry of the generic JSON feed."""
    return {
        "id": job_id,
        "title": title,
        "company": "Mock Corp",
        "location": location,
        "url": f"/jobs/{job_id}",
        "description": description,
        **extra,
    }


ScanFn = Callable[[str], dict[str, Any]]
