"""The refresh CLI: since/all windows, markdown digest, company-note links, refresh marking."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import cli

COMPANIES = {"c1": "Capgemini", "c2": "Acme"}


def _job(job_id: str, title: str, company: str = "c2", **extra: Any) -> dict[str, Any]:
    return {
        "id": job_id,
        "title": title,
        "company_id": company,
        "location": "Bengaluru",
        "canonical_url": f"https://example.com/{job_id}",
        **extra,
    }


def _evaluation(score: int, status: str = "ELIGIBLE", concerns: list[str] | None = None):
    return {"overall_score": score, "eligibility_status": status, "concerns": concerns or []}


def test_parse_since_accepts_dates_and_timestamps() -> None:
    day = cli.parse_since("2026-12-01")
    assert (day.year, day.month, day.day, day.hour) == (2026, 12, 1, 0)
    assert day.tzinfo is not None
    stamp = cli.parse_since("2026-12-01T10:30:00Z")
    assert stamp == datetime(2026, 12, 1, 10, 30, tzinfo=UTC)
    with pytest.raises(argparse.ArgumentTypeError):
        cli.parse_since("last tuesday")


def test_markdown_digest_sections_and_escaping() -> None:
    scored = [
        (_job("1", "ML Engineer | Platform"), _evaluation(88, concerns=["Pay below your 20 LPA"])),
        (_job("2", "Data Analyst"), _evaluation(61, "UNCERTAIN")),
        (_job("3", "Senior SWE"), _evaluation(30, "INELIGIBLE")),
    ]
    runs = [
        {"label": "Acme", "status": "SUCCESS"},
        {"label": "Bad", "status": "FAILED", "errors": ["HTTP 500"]},
    ]
    text = cli.render_markdown_digest(
        scored=scored,
        companies=COMPANIES,
        runs=runs,
        since=datetime(2026, 12, 1, tzinfo=UTC),
        top=10,
        today=date(2026, 12, 6),
    )
    assert text.startswith("# HydraJob digest, 2026-12-06")
    assert "**3** (1 eligible, 1 to check, 0 low relevance, 1 ineligible)" in text
    assert "## Worth a look (1 of 1)" in text and "## Needs checking (1 of 1)" in text
    assert "[ML Engineer / Platform](https://example.com/1)" in text  # a pipe would break the table
    assert "Pay below your 20 LPA" in text
    assert "Senior SWE" not in text  # ineligible roles are counted, not listed
    assert "## Sources that failed" in text and "Bad: HTTP 500" in text

    text = cli.render_markdown_digest(
        scored=[], companies=COMPANIES, runs=[], since=None, top=5, today=date(2026, 12, 6)
    )
    assert "all active jobs" in text and "Nothing new that fits." in text


def test_company_notes_are_linked_by_folder_name(tmp_path: Path) -> None:
    (tmp_path / "Capgemini").mkdir()
    (tmp_path / "LPL Finance").mkdir()
    links = cli._notes_links(str(tmp_path), {"Capgemini", "Acme", "LPL Finance Inc."})
    assert set(links) == {"Capgemini", "LPL Finance Inc."}
    assert links["Capgemini"].startswith("file:///")
    assert cli._notes_links("", {"Capgemini"}) == {}
    assert cli._notes_links(str(tmp_path / "missing"), {"Capgemini"}) == {}

    scored = [(_job("1", "SWE", company="c1"), _evaluation(80))]
    text = cli.render_markdown_digest(
        scored=scored,
        companies=COMPANIES,
        runs=[],
        since=None,
        top=5,
        notes_dir=str(tmp_path),
        today=date(2026, 12, 6),
    )
    assert "## Company notes" in text and "[Capgemini](file:///" in text


class FakeApi:
    """Just enough of the HydraJob API for ``refresh``."""

    def __init__(self, *, last_refresh_at: str | None, scan_status: str = "SUCCESS") -> None:
        self.last_refresh_at = last_refresh_at
        self.scan_status = scan_status
        self.new_jobs_params: dict[str, str] = {}
        self.marked: dict[str, Any] | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        page = lambda items: httpx.Response(200, json={"items": items, "total": len(items)})  # noqa: E731
        if path == "/profile":
            return httpx.Response(200, json={"last_refresh_at": self.last_refresh_at})
        if path == "/companies":
            return page([{"id": k, "name": v} for k, v in COMPANIES.items()])
        if path == "/sources":
            return page([{"id": "s1", "company_id": "c2", "is_active": True}])
        if path == "/searches":
            return page([])
        if path.startswith("/discovery/scan-source/"):
            run = {"status": self.scan_status, "jobs_discovered": 2, "jobs_new": 1}
            return httpx.Response(200, json={"runs": [run]})
        if path == "/discovery/new-jobs":
            self.new_jobs_params = dict(request.url.params)
            return page([_job("1", "ML Engineer")])
        if path.endswith("/evaluations"):
            return page([])
        if path.endswith("/evaluate"):
            return httpx.Response(200, json=_evaluation(90))
        if path == "/discovery/mark-refreshed":
            self.marked = json.loads(request.content)
            return httpx.Response(200, json={})
        return httpx.Response(404)


def _run_refresh(monkeypatch: pytest.MonkeyPatch, api: FakeApi, **kwargs: Any) -> None:
    def fake_client(base: str, timeout: float) -> httpx.Client:
        return httpx.Client(
            base_url="http://test/api/v1", transport=httpx.MockTransport(api.handle)
        )

    monkeypatch.setattr(cli, "_client", fake_client)
    cli.refresh("http://test", use_ollama=False, top=5, timeout=5, **kwargs)


def test_refresh_cutoff_and_marking(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi(last_refresh_at="2026-12-05T08:00:00Z")
    _run_refresh(monkeypatch, api)  # default: since the last refresh, then records itself
    assert api.new_jobs_params["since"].startswith("2026-12-05T08:00:00")
    assert api.marked is not None and api.marked["since"].startswith("2026-12-05T08:00:00")

    api = FakeApi(last_refresh_at=None)  # first refresh reports everything
    _run_refresh(monkeypatch, api)
    assert api.new_jobs_params == {"all": "true", "limit": "200", "offset": "0"}
    assert api.marked == {"since": None}

    api = FakeApi(last_refresh_at="2026-12-05T08:00:00Z")  # look-backs do not move the cutoff
    _run_refresh(monkeypatch, api, since=cli.parse_since("2026-11-01"))
    assert api.new_jobs_params["since"].startswith("2026-11-0") and api.marked is None
    _run_refresh(monkeypatch, api, all_jobs=True)
    assert api.new_jobs_params["all"] == "true" and api.marked is None

    api = FakeApi(last_refresh_at="2026-12-05T08:00:00Z", scan_status="FAILED")
    _run_refresh(monkeypatch, api)  # every source failed: nothing recorded
    assert api.marked is None


def test_markdown_digest_listing_rules() -> None:
    def render(scored: list) -> str:
        return cli.render_markdown_digest(
            scored=scored, companies=COMPANIES, runs=[], since=None, top=10, today=date(2026, 12, 6)
        )

    text = render(
        [
            (_job("1", "Associate Consultant"), _evaluation(70)),
            (_job("2", "Associate Consultant"), _evaluation(70)),
            (_job("3", "Associate Consultant", location="Pune"), _evaluation(70)),
        ]
    )
    assert text.count("Associate Consultant") == 2 and "(x2)" in text  # identical openings collapse
    assert "Worth a look (2 of 2)" in text

    text = render(
        [
            (_job("1", "ML Engineer"), {**_evaluation(88), "recommendation": "HIGH_PRIORITY"}),
            (_job("2", "HR Intern"), {**_evaluation(54), "recommendation": "LOW_RELEVANCE"}),
        ]
    )
    assert "ML Engineer" in text and "HR Intern" not in text and "1 low relevance" in text

    vague = [
        "Core academic and experience eligibility requirements are missing from the posting.",
        "Missing/unconfirmed skills: Kubernetes.",
    ]
    assert cli._flags(_evaluation(70, "UNCERTAIN", concerns=vague)) == vague[1]


def test_skip_scan_and_rescore(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi(last_refresh_at="2026-12-05T08:00:00Z")
    scans: list[str] = []
    posted: list[str] = []
    original = api.handle

    def spy(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "scan-source" in path:
            scans.append(path)
        if path.endswith("/evaluations"):
            return httpx.Response(200, json={"items": [_evaluation(50)], "total": 1})
        if path.endswith("/evaluate"):
            posted.append(path)
        return original(request)

    api.handle = spy  # type: ignore[method-assign]
    _run_refresh(monkeypatch, api, skip_scan=True)
    assert scans == [] and api.marked is None  # stored jobs reported, no refresh recorded
    assert posted == []  # a stored evaluation is reused

    _run_refresh(monkeypatch, api, skip_scan=True, rescore=True)
    assert len(posted) == 1


def test_markdown_output_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "digests" / "today.md"
    _run_refresh(
        monkeypatch, FakeApi(last_refresh_at=None), output_format="markdown", out=str(target)
    )
    assert "# HydraJob digest" in target.read_text(encoding="utf-8")

    monkeypatch.chdir(tmp_path / "digests")
    assert (
        _main_with_fake_api(monkeypatch, FakeApi(last_refresh_at=None), ["--format", "markdown"])
        == 0
    )
    written = list((tmp_path / "digests" / "digests").glob("*.md"))
    assert len(written) == 1 and written[0].stem == f"{date.today():%Y-%m-%d}"


def _main_with_fake_api(monkeypatch: pytest.MonkeyPatch, api: FakeApi, argv: list[str]) -> int:
    def fake_client(base: str, timeout: float) -> httpx.Client:
        return httpx.Client(
            base_url="http://test/api/v1", transport=httpx.MockTransport(api.handle)
        )

    monkeypatch.setattr(cli, "_client", fake_client)
    return cli.main(["refresh", "--api", "http://test", *argv])


def test_command_line_cutoffs_and_bad_arguments(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(argv: list[str]) -> FakeApi:
        api = FakeApi(last_refresh_at="2026-12-05T08:00:00Z")
        assert _main_with_fake_api(monkeypatch, api, argv) == 0
        return api

    api = run(["--since", "2026-11-20"])
    assert api.new_jobs_params["since"].startswith("2026-11-2") and api.marked is None
    api = run(["--all"])
    assert api.new_jobs_params["all"] == "true" and api.marked is None
    assert run([]).marked is not None

    api = FakeApi(last_refresh_at=None)
    with pytest.raises(SystemExit):
        _main_with_fake_api(monkeypatch, api, ["--since", "2026-11-20", "--all"])
    with pytest.raises(SystemExit):
        _main_with_fake_api(monkeypatch, api, ["--since", "last tuesday"])
    assert "not a date" in capsys.readouterr().err


def test_sources_failing_three_times_in_a_row_are_listed() -> None:
    sources = [
        {"company_id": "c2", "consecutive_failures": 3, "last_error": "HTTP 429"},
        {"company_id": "c2", "consecutive_failures": 2, "last_error": "HTTP 500"},
    ]
    lines = cli.failing_sources(sources, {"c2": "Acme"})
    assert lines == ["Acme: 3 failures in a row (HTTP 429)"]
    text = cli.render_markdown_digest(
        scored=[], companies={}, runs=[], since=None, top=5, failing=lines
    )
    assert "## Failing repeatedly (1)" in text and "Acme" in text
