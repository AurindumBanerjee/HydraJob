"""companies.txt and roles.csv: what they contain and that the export command writes them."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import cli, exports


def _job(**extra: Any) -> dict[str, Any]:
    return {
        "id": "j1",
        "company_id": "c1",
        "title": "Machine Learning Engineer",
        "location": "Bengaluru",
        "canonical_url": "https://example.com/j1",
        "first_seen_at": "2026-12-07T04:00:00Z",
        "last_seen_at": "2026-12-07T05:00:00Z",
        **extra,
    }


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        ({"workplace_type": "REMOTE"}, "remote"),
        ({"workplace_type": "Hybrid"}, "hybrid"),
        ({"workplace_type": "on-site"}, "onsite"),
        ({"title": "Data Analyst (Hybrid)"}, "hybrid"),
        ({"location": "Remote - India"}, "remote"),
        ({"location": "Pune, hybrid, remote Fridays"}, "hybrid"),
        ({"description": "We are remote friendly"}, "unspecified"),  # boilerplate is ignored
        ({}, "unspecified"),
    ],
)
def test_work_mode_is_only_what_the_posting_says(job: dict, expected: str) -> None:
    assert exports.work_mode(_job(**job)) == expected


def test_pay_is_only_filled_when_the_posting_states_it() -> None:
    row = exports.role_row(_job(description="Compensation: 18-24 LPA plus bonus."), None, "Acme")
    assert row["ctc_lpa_low"] == "18" and row["ctc_lpa_high"] == "24"
    assert "18" in row["ctc_stated"]

    blank = exports.role_row(_job(description="Build models."), None, "Acme")
    assert (blank["ctc_stated"], blank["ctc_lpa_low"], blank["ctc_lpa_high"]) == ("", "", "")


def test_roles_csv_is_best_score_first_with_all_columns(tmp_path: Path) -> None:
    rows = [
        exports.role_row(_job(title="B role"), {"overall_score": 60}, "Zeta"),
        exports.role_row(_job(title="A role"), {"overall_score": 90}, "Acme"),
        exports.role_row(_job(title="No eval"), None, "Acme"),
    ]
    path = tmp_path / "roles.csv"
    assert exports.write_roles_csv(path, rows) == 3
    with path.open(encoding="utf-8-sig", newline="") as handle:
        read = list(csv.DictReader(handle))
    assert list(read[0]) == exports.ROLE_COLUMNS
    assert [r["title"] for r in read] == ["A role", "B role", "No eval"]
    assert read[0]["first_seen"] == "2026-12-07"


def test_companies_txt_groups_by_scan_status() -> None:
    companies = [
        {"id": "c1", "name": "Acme", "industry": "Technology"},
        {"id": "c2", "name": "Bravo Bank", "industry": "Banking"},
        {"id": "c3", "name": "Cobalt", "industry": None},
        {"id": "c4", "name": "Old Co", "industry": "x", "is_archived": True},
    ]
    sources = [
        {"company_id": "c1", "adapter_name": "greenhouse", "is_active": True},
        {
            "company_id": "c2",
            "adapter_name": "workday",
            "is_active": False,
            "last_error": "robots.txt could not be read",
        },
    ]
    text = exports.render_companies_txt(companies, sources, {"c1": 12}, "2026-12-07")
    assert text.startswith("HydraJob companies, 2026-12-07: 3 covered")
    assert "Acme | Technology | greenhouse | 12 jobs" in text
    assert "Bravo Bank | Banking | workday | robots.txt could not be read" in text
    assert "Cobalt | -" in text and "Old Co" not in text
    assert text.index("Scanning (1)") < text.index("Registered, not scanning (1)")


def test_export_command_writes_both_files(tmp_path: Path, monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/companies"):
            body = {"items": [{"id": "c1", "name": "Acme", "industry": "Tech"}], "total": 1}
        elif path.endswith("/sources"):
            body = {"items": [{"company_id": "c1", "adapter_name": "lever", "is_active": True}],
                    "total": 1}
        elif path.endswith("/discovery/new-jobs"):
            body = {"items": [_job()], "total": 1}
        else:
            body = {"items": [{"overall_score": 88, "recommendation": "GOOD",
                               "eligibility_status": "ELIGIBLE"}], "total": 1}
        return httpx.Response(200, json=body)

    def fake_client(api: str, timeout: float) -> httpx.Client:
        return httpx.Client(
            base_url="http://test/api/v1", transport=httpx.MockTransport(handler)
        )

    monkeypatch.setattr(cli, "_client", fake_client)
    companies, roles = tmp_path / "companies.txt", tmp_path / "roles.csv"
    code = cli.main(["export", "--companies", str(companies), "--roles", str(roles)])
    assert code == 0
    assert "Acme | Tech | lever | 1 jobs" in companies.read_text(encoding="utf-8")
    with roles.open(encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
    assert (row["company"], row["score"], row["recommendation"]) == ("Acme", "88", "GOOD")


def test_blocked_sites_lists_ai_bans_from_scans_and_from_notes() -> None:
    companies = [
        {"id": "c1", "name": "Scanned Co", "notes": None},
        {"id": "c2", "name": "Noted Co", "notes": "AI-agent ban: robots.txt names GPTBot\nmore"},
        {"id": "c3", "name": "Fine Co", "notes": "Verified 2026-12-07"},
    ]
    sources = [
        {"company_id": "c1", "last_error": "AI-agent ban: robots.txt disallows /jobs for 'ccbot'"},
        {"company_id": "c3", "last_error": "HTTP 500"},
    ]
    text = exports.render_blocked_txt(companies, sources, "2026-12-07")
    assert "2 not scanned" in text
    assert "Scanned Co | AI-agent ban: robots.txt disallows /jobs for 'ccbot'" in text
    assert "Noted Co | AI-agent ban: robots.txt names GPTBot" in text
    assert "Fine Co" not in text
    assert "None so far." in exports.render_blocked_txt(companies[2:], [], "2026-12-07")
