"""Two plain files that track what HydraJob covers: ``companies.txt`` and ``roles.csv``.

``companies.txt`` lists every company in the registry and whether its careers page is being
scanned. ``roles.csv`` has one row per active role, with its latest score. Both are written by
``python -m app.cli export`` (the Windows ``refresh.ps1`` runs it after each refresh) and are
git-ignored because they are generated from the database.

Pay is only what the posting states; an empty ``ctc_stated`` means the posting gave none.
``work_mode`` is only filled when the posting says so; otherwise it reads ``unspecified``.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from app.services.matching.salary import find_salary
from app.services.scraping.polite import AI_BAN_PREFIX

ROLE_COLUMNS = [
    "company",
    "title",
    "location",
    "work_mode",
    "job_type",
    "ctc_stated",
    "ctc_lpa_low",
    "ctc_lpa_high",
    "score",
    "recommendation",
    "eligibility",
    "first_seen",
    "last_seen",
    "url",
]

# Checked in this order: "hybrid, remote Fridays" is hybrid.
_MODES = (
    ("hybrid", re.compile(r"\bhybrid\b", re.I)),
    ("remote", re.compile(r"\bremote\b", re.I)),
    ("onsite", re.compile(r"\b(?:on[- ]?site|in[- ]office|work from office)\b", re.I)),
)
_MODE_WORDS = {"REMOTE": "remote", "HYBRID": "hybrid", "ONSITE": "onsite", "ON_SITE": "onsite"}


def work_mode(job: dict[str, Any]) -> str:
    """remote / hybrid / onsite when the posting says so, else ``unspecified``."""
    stated = str(job.get("workplace_type") or "").upper().replace("-", "_").replace(" ", "_")
    if stated in _MODE_WORDS:
        return _MODE_WORDS[stated]
    # Only the title and location are searched: descriptions mention remote work in boilerplate.
    text = f"{job.get('title') or ''} {job.get('location') or ''}"
    return next((name for name, pattern in _MODES if pattern.search(text)), "unspecified")


def stated_pay(job: dict[str, Any]) -> tuple[str, str, str]:
    """(text as posted, low LPA, high LPA); empty strings when no pay is stated."""
    figure = find_salary(job.get("salary"), job.get("currency")) or find_salary(
        job.get("description")
    )
    if figure is None:
        return (str(job.get("salary") or ""), "", "")
    return (figure.raw, f"{figure.low_lpa:g}", f"{figure.high_lpa:g}")


def role_row(
    job: dict[str, Any], evaluation: dict[str, Any] | None, company: str
) -> dict[str, Any]:
    raw, low, high = stated_pay(job)
    evaluation = evaluation or {}
    return {
        "company": company,
        "title": job.get("title") or "",
        "location": job.get("location") or "",
        "work_mode": work_mode(job),
        "job_type": job.get("employment_type") or "",
        "ctc_stated": raw,
        "ctc_lpa_low": low,
        "ctc_lpa_high": high,
        "score": evaluation.get("overall_score", ""),
        "recommendation": evaluation.get("recommendation", ""),
        "eligibility": evaluation.get("eligibility_status", ""),
        "first_seen": str(job.get("first_seen_at") or "")[:10],
        "last_seen": str(job.get("last_seen_at") or "")[:10],
        "url": job.get("canonical_url") or job.get("application_url") or "",
    }


def write_roles_csv(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    """Write rows best score first, then company and title; returns the row count."""
    ordered = sorted(
        rows,
        key=lambda r: (
            -(int(r["score"]) if str(r["score"]).lstrip("-").isdigit() else -1),
            str(r["company"]).lower(),
            str(r["title"]).lower(),
        ),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:  # BOM: Excel reads UTF-8
        writer = csv.DictWriter(handle, fieldnames=ROLE_COLUMNS)
        writer.writeheader()
        writer.writerows(ordered)
    return len(ordered)


def render_companies_txt(
    companies: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    job_counts: dict[str, int],
    today: str,
) -> str:
    """Companies grouped by whether their careers page is scanned."""
    by_company: dict[str, list[dict[str, Any]]] = {}
    for source in sources:
        if not source.get("is_archived"):
            by_company.setdefault(source["company_id"], []).append(source)

    groups: dict[str, list[str]] = {"Scanning": [], "Registered, not scanning": [], "No source": []}
    for company in sorted(companies, key=lambda c: str(c.get("name", "")).lower()):
        if company.get("is_archived"):
            continue
        own = by_company.get(company["id"], [])
        count = job_counts.get(company["id"], 0)
        industry = company.get("industry") or "-"
        if any(s.get("is_active") for s in own):
            adapters = ", ".join(sorted({s["adapter_name"] for s in own if s.get("is_active")}))
            line = f"{company['name']} | {industry} | {adapters} | {count} jobs"
            groups["Scanning"].append(line)
        elif own:
            reason = (own[0].get("last_error") or own[0].get("status") or "inactive").strip()
            line = f"{company['name']} | {industry} | {own[0]['adapter_name']} | {reason[:80]}"
            groups["Registered, not scanning"].append(line)
        else:
            groups["No source"].append(f"{company['name']} | {industry}")

    total = sum(len(v) for v in groups.values())
    out = [f"HydraJob companies, {today}: {total} covered", ""]
    for title, lines in groups.items():
        if lines:
            out += [f"{title} ({len(lines)})", "-" * 40, *lines, ""]
    return "\n".join(out)


def render_blocked_txt(
    companies: list[dict[str, Any]], sources: list[dict[str, Any]], today: str
) -> str:
    """Sites that explicitly ban AI agents, with the reason; HydraJob does not scan them.

    A company is listed when a scan was refused for that reason (the source's last error starts
    with ``AI-agent ban``) or when its notes record one found during onboarding.
    """
    names = {c["id"]: c for c in companies}
    reasons: dict[str, str] = {}
    for source in sources:
        error = str(source.get("last_error") or "")
        company = names.get(source.get("company_id", ""))
        if company and error.startswith(AI_BAN_PREFIX):
            reasons[company["name"]] = error
    for company in companies:
        notes = str(company.get("notes") or "")
        if notes.startswith(AI_BAN_PREFIX) and company["name"] not in reasons:
            reasons[company["name"]] = notes.splitlines()[0]

    out = [f"HydraJob: sites that ban AI agents, {today}: {len(reasons)} not scanned", ""]
    if not reasons:
        out.append("None so far.")
    for name in sorted(reasons, key=str.lower):
        out.append(f"{name} | {reasons[name]}")
    out.append("")
    return "\n".join(out)
