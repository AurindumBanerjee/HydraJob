"""Tests for the `python -m app.cli refresh` command, using a mocked API."""

from __future__ import annotations

import httpx
import pytest

from app import cli

BASE = "http://testserver"


def _page(items: list[dict]) -> dict:
    return {"items": items, "total": len(items), "limit": 200, "offset": 0}


def _job(job_id: str, title: str, company_id: str = "c1") -> dict:
    return {
        "id": job_id,
        "title": title,
        "company_id": company_id,
        "canonical_url": f"https://example.com/jobs/{job_id}",
    }


def _evaluation(score: int, status: str = "ELIGIBLE") -> dict:
    return {"overall_score": score, "eligibility_status": status}


class FakeApi:
    """Tiny in-memory stand-in for the HydraJob API that records every request."""

    def __init__(self) -> None:
        self.sources: list[dict] = []
        self.scan_results: dict[str, dict | int] = {}  # source id -> run dict or HTTP status
        self.searches: list[dict] = []
        self.companies: list[dict] = [{"id": "c1", "name": "Acme"}]
        self.new_jobs: list[dict] = []
        self.evaluations: dict[str, list[dict]] = {}
        self.evaluate_results: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path.removeprefix("/api/v1")
        self.calls.append((method, path))

        if method == "GET" and path == "/sources":
            return httpx.Response(200, json=_page(self.sources))
        if method == "POST" and path.startswith("/discovery/scan-source/"):
            result = self.scan_results.get(path.rsplit("/", 1)[1], {"status": "COMPLETED"})
            if isinstance(result, int):
                return httpx.Response(result, json={"detail": "upstream error"})
            return httpx.Response(200, json={"runs": [result]})
        if method == "GET" and path == "/searches":
            return httpx.Response(200, json=_page(self.searches))
        if method == "POST" and path.startswith("/discovery/run-search/"):
            return httpx.Response(200, json={"runs": [], "total_new": 2})
        if method == "GET" and path == "/companies":
            return httpx.Response(200, json=_page(self.companies))
        if method == "GET" and path == "/discovery/new-jobs":
            return httpx.Response(200, json=_page(self.new_jobs))
        if method == "GET" and path.startswith("/jobs/") and path.endswith("/evaluations"):
            job_id = path.split("/")[2]
            return httpx.Response(200, json=_page(self.evaluations.get(job_id, [])))
        if method == "POST" and path.startswith("/jobs/") and path.endswith("/evaluate"):
            job_id = path.split("/")[2]
            return httpx.Response(200, json=self.evaluate_results[job_id])
        return httpx.Response(404, json={"detail": f"unmocked {method} {path}"})

    @property
    def evaluate_calls(self) -> list[tuple[str, str]]:
        return [c for c in self.calls if c[0] == "POST" and c[1].endswith("/evaluate")]


@pytest.fixture()
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    fake = FakeApi()

    def _fake_client(_api: str, timeout: float) -> httpx.Client:
        return httpx.Client(
            base_url=f"{BASE}/api/v1",
            transport=httpx.MockTransport(fake.handler),
            timeout=timeout,
        )

    monkeypatch.setattr(cli, "_client", _fake_client)
    return fake


def test_refresh_without_active_sources_prints_friendly_message(
    api: FakeApi, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["refresh"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Sources scanned: 0" in out
    assert "No active sources" in out
    assert "Top 0 of 0 eligible jobs" in out


def test_refresh_reports_failed_source_and_still_succeeds(
    api: FakeApi, capsys: pytest.CaptureFixture[str]
) -> None:
    api.sources = [
        {"id": "s-ok", "company_id": "c1", "is_active": True},
        {"id": "s-bad", "company_id": "c1", "is_active": True},
    ]
    api.scan_results = {
        "s-ok": {"status": "COMPLETED", "jobs_discovered": 4, "jobs_new": 3, "jobs_updated": 1},
        "s-bad": {"status": "FAILED", "errors": ["HTTP 503 from careers page"]},
    }

    code = cli.main(["refresh"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Sources scanned: 2" in out
    assert "failed: 1" in out
    assert "discovered: 4  new: 3  updated: 1" in out
    assert "Failed sources" in out
    assert "s-bad: HTTP 503 from careers page" in out
    assert "s-ok:" not in out


def test_refresh_scans_each_source_separately_and_shows_progress(
    api: FakeApi, capsys: pytest.CaptureFixture[str]
) -> None:
    api.sources = [
        {"id": "a", "company_id": "c1", "is_active": True},
        {"id": "b", "company_id": "c2", "is_active": True},
        {"id": "off", "company_id": "c1", "is_active": False},
        {"id": "gone", "company_id": "c1", "is_active": True, "is_archived": True},
    ]
    api.companies = [{"id": "c1", "name": "Acme"}, {"id": "c2", "name": "Globex"}]
    api.scan_results = {"a": {"status": "COMPLETED", "jobs_discovered": 7, "jobs_new": 7}}

    cli.main(["refresh"])

    out = capsys.readouterr().out
    scans = [c for c in api.calls if c[1].startswith("/discovery/scan-source/")]
    assert scans == [("POST", "/discovery/scan-source/a"), ("POST", "/discovery/scan-source/b")]
    assert "[1/2] Acme ... 7 jobs, 7 new" in out
    assert "[2/2] Globex ..." in out


def test_a_source_that_errors_or_times_out_does_not_stop_the_refresh(
    api: FakeApi, capsys: pytest.CaptureFixture[str]
) -> None:
    api.sources = [
        {"id": "boom", "company_id": "c1", "is_active": True},
        {"id": "fine", "company_id": "c1", "is_active": True},
    ]
    api.scan_results = {
        "boom": 500,
        "fine": {"status": "COMPLETED", "jobs_discovered": 2, "jobs_new": 2},
    }

    code = cli.main(["refresh"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Sources scanned: 2" in out and "failed: 1" in out
    assert "boom: HTTPStatusError" in out


def test_refresh_does_not_reevaluate_already_evaluated_jobs(
    api: FakeApi, capsys: pytest.CaptureFixture[str]
) -> None:
    api.new_jobs = [_job("j1", "Backend Engineer")]
    api.evaluations = {"j1": [_evaluation(81)]}

    code = cli.main(["refresh"])

    out = capsys.readouterr().out
    assert code == 0
    assert api.evaluate_calls == []
    assert "[ 81] ELIGIBLE" in out
    assert "Backend Engineer @ Acme" in out


def test_refresh_evaluates_unscored_jobs_and_ranks_by_score(
    api: FakeApi, capsys: pytest.CaptureFixture[str]
) -> None:
    api.new_jobs = [_job("low", "QA Analyst"), _job("high", "ML Engineer")]
    api.evaluate_results = {"low": _evaluation(40, "UNCERTAIN"), "high": _evaluation(92)}

    code = cli.main(["refresh", "--use-ollama"])

    out = capsys.readouterr().out
    assert code == 0
    assert len(api.evaluate_calls) == 2
    assert out.index("ML Engineer") < out.index("QA Analyst")


def test_refresh_leaves_ineligible_jobs_out_of_the_digest(
    api: FakeApi, capsys: pytest.CaptureFixture[str]
) -> None:
    api.new_jobs = [_job("ok", "Data Engineer"), _job("no", "Senior Staff Architect")]
    api.evaluations = {
        "ok": [_evaluation(75)],
        "no": [_evaluation(99, "INELIGIBLE")],
    }

    code = cli.main(["refresh"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Data Engineer" in out
    assert "Senior Staff Architect" not in out
    assert "Top 1 of 1 eligible jobs" in out


def test_refresh_respects_top_limit(api: FakeApi, capsys: pytest.CaptureFixture[str]) -> None:
    api.new_jobs = [_job(f"j{i}", f"Role {i}") for i in range(5)]
    api.evaluations = {f"j{i}": [_evaluation(50 + i)] for i in range(5)}

    cli.main(["refresh", "--top", "2"])

    out = capsys.readouterr().out
    assert "Top 2 of 5 eligible jobs" in out
    assert "Role 4" in out and "Role 3" in out
    assert "Role 0" not in out


def test_refresh_runs_only_active_searches(
    api: FakeApi, capsys: pytest.CaptureFixture[str]
) -> None:
    api.searches = [
        {"id": "s1", "name": "ML roles", "is_active": True},
        {"id": "s2", "name": "Paused", "is_active": False},
    ]

    cli.main(["refresh"])

    out = capsys.readouterr().out
    assert "Search 'ML roles': 2 new" in out
    assert "Paused" not in out
    assert ("POST", "/discovery/run-search/s2") not in api.calls


def test_refresh_returns_1_when_api_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    def _fake_client(_api: str, timeout: float) -> httpx.Client:
        return httpx.Client(
            base_url=f"{BASE}/api/v1", transport=httpx.MockTransport(_refuse), timeout=timeout
        )

    monkeypatch.setattr(cli, "_client", _fake_client)

    code = cli.main(["refresh"])

    captured = capsys.readouterr()
    assert code == 1
    assert "Refresh failed" in captured.err
    assert "docker compose up" in captured.err


def test_refresh_returns_1_on_http_error_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _boom(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "Invalid or missing API key."})

    def _fake_client(_api: str, timeout: float) -> httpx.Client:
        return httpx.Client(
            base_url=f"{BASE}/api/v1", transport=httpx.MockTransport(_boom), timeout=timeout
        )

    monkeypatch.setattr(cli, "_client", _fake_client)

    assert cli.main(["refresh"]) == 1
    assert "Refresh failed" in capsys.readouterr().err


def test_client_sends_api_key_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_API_KEY", "  secret-key  ")
    seen: dict[str, str | None] = {}

    def _capture(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers.get("X-API-Key")
        return httpx.Response(200, json={})

    real_client = httpx.Client
    monkeypatch.setattr(
        cli.httpx,
        "Client",
        lambda **kw: real_client(transport=httpx.MockTransport(_capture), **kw),
    )

    with cli._client("http://api.local/", 5.0) as client:
        client.get("/ping")

    assert seen["key"] == "secret-key"
