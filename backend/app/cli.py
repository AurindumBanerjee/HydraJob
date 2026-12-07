"""HydraJob command-line entrypoint for periodic local refreshes.

Usage (inside the backend container):
    docker compose exec backend python -m app.cli refresh
    docker compose exec backend python -m app.cli refresh --use-ollama --top 20

Or from the host, against the published API (this is what scripts/refresh.ps1 does):
    python -m app.cli refresh --format markdown --out digests/2026-12-06.md

`refresh` scans every active company source, runs saved searches, evaluates the jobs first seen
since the last refresh, and prints a ranked digest (text, or a markdown file). It talks to the
running FastAPI app over HTTP so all business rules stay in the API layer.

Which jobs count as new:
    default         first seen after the previous refresh finished (everything, the first time)
    --since DATE    first seen after DATE (YYYY-MM-DD or an ISO timestamp); a look-back
    --all           every active job; a look-back
    --rescore       evaluate the reported jobs again instead of reusing stored evaluations
The default run records itself as the new "last refresh" when it finishes; look-backs do not.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx

from app.exports import render_blocked_txt, render_companies_txt, role_row, write_roles_csv
from app.services.matching.quant import is_quant_role
from app.services.matching.scorer import LOCATION_CATEGORY_SCORES

DEFAULT_API = os.environ.get("HYDRAJOB_API_URL", "http://127.0.0.1:8000")
DEFAULT_NOTES_DIR = os.environ.get("HYDRAJOB_NOTES_DIR", "")
PAGE_SIZE = 200
# Notes that say "the posting is vague", true of most postings and useless in a table cell.
_GENERIC_CONCERNS = ("Core academic and experience", "Eligibility is uncertain for")
# Digest sections: how much of each evaluation's text a table cell may carry.
_FLAG_WIDTH = 110


def _client(api: str, timeout: float) -> httpx.Client:
    headers = {}
    key = (os.environ.get("APP_API_KEY") or "").strip()
    if key:
        headers["X-API-Key"] = key
    return httpx.Client(base_url=f"{api.rstrip('/')}/api/v1", headers=headers, timeout=timeout)


def _items(client: httpx.Client, path: str, **params: Any) -> list[dict[str, Any]]:
    """One page (up to 200 rows) of a list endpoint."""
    resp = client.get(path, params={"limit": PAGE_SIZE, **params})
    resp.raise_for_status()
    return list(resp.json().get("items", []))


def _all_items(client: httpx.Client, path: str, **params: Any) -> list[dict[str, Any]]:
    """Every row of a paginated list endpoint."""
    rows: list[dict[str, Any]] = []
    while True:
        resp = client.get(path, params={**params, "limit": PAGE_SIZE, "offset": len(rows)})
        resp.raise_for_status()
        body = resp.json()
        page = list(body.get("items", []))
        rows.extend(page)
        if not page or len(rows) >= int(body.get("total", len(rows))):
            return rows


def parse_since(value: str) -> datetime:
    """``YYYY-MM-DD`` (local midnight) or an ISO timestamp, as an aware datetime."""
    text = value.strip()
    try:
        parsed = (
            datetime.combine(date.fromisoformat(text), datetime.min.time())
            if len(text) == 10
            else datetime.fromisoformat(text.replace("Z", "+00:00"))
        )
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"'{value}' is not a date; use YYYY-MM-DD or an ISO timestamp."
        ) from exc
    return parsed if parsed.tzinfo else parsed.astimezone()


def _scan_sources(
    client: httpx.Client, companies: dict[str, str], scan_timeout: float
) -> list[dict[str, Any]]:
    """Scan each active source in its own request; one slow or failing site cannot sink the rest."""
    sources = [
        s for s in _items(client, "/sources") if s.get("is_active") and not s.get("is_archived")
    ]
    runs: list[dict[str, Any]] = []
    for index, source in enumerate(sources, start=1):
        label = companies.get(source.get("company_id", ""), "") or source.get("source_name", "?")
        print(f"  [{index}/{len(sources)}] {label} ...", end=" ", flush=True)
        try:
            response = client.post(f"/discovery/scan-source/{source['id']}", timeout=scan_timeout)
            response.raise_for_status()
            result = (response.json().get("runs") or [{}])[0]
        except (httpx.TimeoutException, httpx.HTTPStatusError) as exc:
            result = {"status": "FAILED", "errors": [f"{type(exc).__name__}: {exc}"]}
        result = {**result, "source_id": source["id"], "label": label}
        runs.append(result)
        if result.get("status") == "FAILED":
            print("FAILED")
        else:
            print(f"{result.get('jobs_discovered', 0)} jobs, {result.get('jobs_new', 0)} new")
    return runs


def _evaluate_new_jobs(
    client: httpx.Client,
    new_jobs: list[dict[str, Any]],
    use_ollama: bool,
    rescore: bool = False,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each new job with its evaluation (reusing a stored one unless rescoring), best first."""
    scored: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for index, job in enumerate(new_jobs, start=1):
        if index % 100 == 0:
            print(f"  evaluated {index}/{len(new_jobs)}", flush=True)
        existing = [] if rescore else _items(client, f"/jobs/{job['id']}/evaluations", limit=1)
        if existing:
            evaluation = existing[0]
        else:
            r = client.post(f"/jobs/{job['id']}/evaluate", json={"use_ollama": use_ollama})
            if not r.is_success:
                continue
            evaluation = r.json()
        scored.append((job, evaluation))
    scored.sort(key=lambda pair: int(pair[1].get("overall_score", 0)), reverse=True)
    return scored


def _score(evaluation: dict[str, Any]) -> int:
    return int(evaluation.get("overall_score", 0))


def _flags(evaluation: dict[str, Any]) -> str:
    """The first concerns of an evaluation (pay below the floor, unverified skills ...)."""
    concerns = [
        str(c)
        for c in (evaluation.get("concerns") or [])
        if c and not str(c).startswith(_GENERIC_CONCERNS)
    ]
    text = " ".join(concerns[:2])
    return text if len(text) <= _FLAG_WIDTH else text[: _FLAG_WIDTH - 1].rstrip() + "…"


def _print_text_digest(
    scored: list[tuple[dict[str, Any], dict[str, Any]]],
    companies: dict[str, str],
    top: int,
    industries: dict[str, str] | None = None,
) -> None:
    eligible = [p for p in scored if p[1].get("eligibility_status") != "INELIGIBLE"]
    eligible, quant_abroad = _split_quant_abroad(eligible, industries or {})

    def show(pairs: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
        for job, evaluation in pairs:
            company = companies.get(job.get("company_id"), "")
            print(
                f"  [{_score(evaluation):>3}] {evaluation.get('eligibility_status', '?'):<10} "
                f"{job.get('title', '?')} @ {company or '?'}"
            )
            if job.get("canonical_url"):
                print(f"         {job['canonical_url']}")

    print("-" * 60)
    print(f"Top {min(top, len(eligible))} of {len(eligible)} eligible jobs:")
    show(eligible[:top])
    if quant_abroad:
        print(f"Quant (abroad), {min(top, len(quant_abroad))} of {len(quant_abroad)}:")
        show(quant_abroad[:top])


def _notes_links(notes_dir: str, company_names: set[str]) -> dict[str, str]:
    """Company -> file URI of its notes folder, for folders whose name matches the company."""
    root = Path(notes_dir) if notes_dir else None
    if root is None or not root.is_dir():
        return {}
    folders = [p for p in root.iterdir() if p.is_dir()]
    links: dict[str, str] = {}
    for company in company_names:
        wanted = "".join(ch for ch in company.lower() if ch.isalnum())
        for folder in folders:
            name = "".join(ch for ch in folder.name.lower() if ch.isalnum())
            if name and wanted and (name == wanted or name in wanted or wanted in name):
                links[company] = folder.resolve().as_uri()
                break
    return links


def _collapse_repeats(
    pairs: list[tuple[dict[str, Any], dict[str, Any]]], companies: dict[str, str]
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], dict[int, int]]:
    """One row per company, title and location; boards often list the same opening several times."""
    first: dict[tuple[str, str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
    counts: dict[tuple[str, str, str], int] = {}
    for job, evaluation in pairs:
        key = (
            companies.get(job.get("company_id"), ""),
            str(job.get("title", "")).strip().lower(),
            str(job.get("location") or "").strip().lower(),
        )
        counts[key] = counts.get(key, 0) + 1
        first.setdefault(key, (job, evaluation))
    kept = list(first.values())
    repeats = {id(first[key][0]): count for key, count in counts.items() if count > 1}
    return kept, repeats


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ").strip()


def is_quant_abroad(
    job: dict[str, Any], evaluation: dict[str, Any], industries: dict[str, str]
) -> bool:
    """A quant role that is not ineligible and sits outside India (its score is capped at 64)."""
    if evaluation.get("eligibility_status") == "INELIGIBLE":
        return False
    if evaluation.get("recommendation") == "LOW_RELEVANCE":
        return False
    location = (evaluation.get("component_scores") or {}).get("location")
    if location != LOCATION_CATEGORY_SCORES["ABROAD"]:
        return False
    return is_quant_role(job.get("title"), industries.get(job.get("company_id", "")))


def _split_quant_abroad(
    pairs: list[tuple[dict[str, Any], dict[str, Any]]], industries: dict[str, str]
) -> tuple[
    list[tuple[dict[str, Any], dict[str, Any]]], list[tuple[dict[str, Any], dict[str, Any]]]
]:
    """(everything else, quant roles abroad); scores are untouched, only the listing differs."""
    abroad = [p for p in pairs if is_quant_abroad(p[0], p[1], industries)]
    taken = {id(p[0]) for p in abroad}
    return [p for p in pairs if id(p[0]) not in taken], abroad


def render_markdown_digest(
    *,
    scored: list[tuple[dict[str, Any], dict[str, Any]]],
    companies: dict[str, str],
    runs: list[dict[str, Any]],
    since: datetime | None,
    top: int,
    notes_dir: str = "",
    today: date | None = None,
    industries: dict[str, str] | None = None,
    failing: list[str] | None = None,
) -> str:
    """The digest as a markdown document (what ``--format markdown`` writes).

    Quant roles outside India keep their (capped) score but get their own section, so they do
    not crowd the roles that can be taken from India.
    """
    today = today or date.today()
    relevant = [p for p in scored if p[1].get("recommendation") != "LOW_RELEVANCE"]
    relevant, quant_abroad = _split_quant_abroad(relevant, industries or {})
    eligible = [p for p in relevant if p[1].get("eligibility_status") == "ELIGIBLE"]
    uncertain = [
        p for p in relevant if p[1].get("eligibility_status") not in {"ELIGIBLE", "INELIGIBLE"}
    ]
    ineligible = [p for p in scored if p[1].get("eligibility_status") == "INELIGIBLE"]
    n_low = sum(
        1
        for p in scored
        if p[1].get("recommendation") == "LOW_RELEVANCE"
        and p[1].get("eligibility_status") != "INELIGIBLE"
    )
    n_quant_abroad = len(quant_abroad)
    quant_abroad, quant_repeats = _collapse_repeats(quant_abroad, companies)
    failed = [r for r in runs if r.get("status") == "FAILED"]
    when = f"since {since.astimezone():%Y-%m-%d %H:%M}" if since else "all active jobs"

    def company_of(job: dict[str, Any]) -> str:
        return companies.get(job.get("company_id"), "") or "?"

    n_eligible, n_uncertain, n_ineligible = len(eligible), len(uncertain), len(ineligible)
    eligible, repeats = _collapse_repeats(eligible, companies)
    uncertain, more_repeats = _collapse_repeats(uncertain, companies)
    repeats.update(more_repeats)
    repeats.update(quant_repeats)

    def table(pairs: list[tuple[dict[str, Any], dict[str, Any]]]) -> list[str]:
        lines = ["| Score | Role | Company | Location | Flags |", "|---:|---|---|---|---|"]
        for job, evaluation in pairs:
            title = _cell(job.get("title", "?"))
            url = job.get("canonical_url") or job.get("application_url")
            role = f"[{title}]({url})" if url else title
            if id(job) in repeats:
                role += f" (x{repeats[id(job)]})"
            lines.append(
                f"| {_score(evaluation)} | {role} | {_cell(company_of(job))} | "
                f"{_cell(job.get('location') or '')} | {_cell(_flags(evaluation))} |"
            )
        return lines

    out = [
        f"# HydraJob digest, {today:%Y-%m-%d}",
        "",
        f"New jobs {when}: **{len(scored)}** "
        f"({n_eligible} eligible, {n_uncertain} to check, "
        + (f"{n_quant_abroad} quant abroad, " if n_quant_abroad else "")
        + f"{n_low} low relevance, {n_ineligible} ineligible). "
        f"Sources scanned: {len(runs)}, failed: {len(failed)}.",
        "",
    ]
    if eligible:
        out += [f"## Worth a look ({min(top, len(eligible))} of {len(eligible)})", ""]
        out += table(eligible[:top]) + [""]
    if uncertain:
        out += [f"## Needs checking ({min(top, len(uncertain))} of {len(uncertain)})", ""]
        out += table(uncertain[:top]) + [""]
    if quant_abroad:
        out += [
            f"## Quant (abroad) ({min(top, len(quant_abroad))} of {len(quant_abroad)})",
            "",
            "Scored like any other role, but held at the abroad cap (64), so they are listed "
            "here instead of among the roles you can take from India.",
            "",
        ]
        out += table(quant_abroad[:top]) + [""]
    if not eligible and not uncertain and not quant_abroad:
        out += ["Nothing new that fits.", ""]

    shown = {company_of(j) for j, _ in eligible[:top] + uncertain[:top] + quant_abroad[:top]}
    links = _notes_links(notes_dir, shown)
    if links:
        out += ["## Company notes", ""]
        out += [f"- [{name}]({uri})" for name, uri in sorted(links.items())]
        out.append("")
    if failed:
        out += ["## Sources that failed", ""]
        for run in failed:
            error = (run.get("errors") or ["unknown error"])[0]
            out.append(f"- {run.get('label') or run.get('source_id')}: {_cell(str(error))}")
        out.append("")
    if failing:
        out += [f"## Failing repeatedly ({len(failing)})", ""]
        out += [f"- {_cell(line)}" for line in failing] + [""]
    return "\n".join(out)


REPEATED_FAILURES = 3


def failing_sources(sources: list[dict[str, Any]], companies: dict[str, str]) -> list[str]:
    """One line per source that has failed ``REPEATED_FAILURES`` or more scans in a row."""
    bad = [s for s in sources if (s.get("consecutive_failures") or 0) >= REPEATED_FAILURES]
    bad.sort(key=lambda s: -s["consecutive_failures"])
    return [
        f"{companies.get(s.get('company_id')) or s.get('career_url')}: "
        f"{s['consecutive_failures']} failures in a row "
        f"({(s.get('last_error') or 'unknown error')[:160]})"
        for s in bad
    ]


def refresh(
    api: str,
    *,
    use_ollama: bool,
    top: int,
    timeout: float,
    scan_timeout: float = 1200.0,
    since: datetime | None = None,
    all_jobs: bool = False,
    output_format: str = "text",
    out: str | None = None,
    notes_dir: str = "",
    skip_scan: bool = False,
    rescore: bool = False,
) -> int:
    look_back = all_jobs or since is not None
    with _client(api, timeout) as client:
        print("HydraJob refresh")
        print("-" * 60)

        if all_jobs:
            cutoff = None
        elif since is not None:
            cutoff = since
        else:
            last = client.get("/profile").json().get("last_refresh_at")
            cutoff = parse_since(last) if last else None
        print(
            f"New jobs: {'all active jobs' if cutoff is None else f'since {cutoff:%Y-%m-%d %H:%M}'}"
        )

        company_rows = _all_items(client, "/companies")
        companies = {c["id"]: c.get("name", "") for c in company_rows}
        industries = {c["id"]: c.get("industry") or "" for c in company_rows}
        runs = [] if skip_scan else _scan_sources(client, companies, scan_timeout)
        failed = [r for r in runs if r.get("status") == "FAILED"]
        print(
            f"Sources scanned: {len(runs)}"
            f"  |  discovered: {sum(r.get('jobs_discovered', 0) for r in runs)}"
            f"  new: {sum(r.get('jobs_new', 0) for r in runs)}"
            f"  updated: {sum(r.get('jobs_updated', 0) for r in runs)}"
            f"  failed: {len(failed)}"
        )
        if skip_scan:
            print("  Scanning skipped; reporting on what is already stored.")
        elif not runs:
            print("  No active sources. Activate some in the dashboard (Career Sources).")

        searches = (
            []
            if skip_scan
            else [x for x in _items(client, "/searches") if x.get("is_active", True)]
        )
        for search in searches:
            r = client.post(f"/discovery/run-search/{search['id']}")
            if r.is_success:
                print(f"Search '{search.get('name')}': {r.json().get('total_new', 0)} new")
            else:
                print(f"Search '{search.get('name')}': failed (HTTP {r.status_code})")

        params: dict[str, Any] = (
            {"all": "true"} if cutoff is None else {"since": cutoff.isoformat()}
        )
        failing = failing_sources(_all_items(client, "/sources"), companies)
        new_jobs = _all_items(client, "/discovery/new-jobs", **params)
        print(f"New jobs to evaluate: {len(new_jobs)}")
        scored = _evaluate_new_jobs(client, new_jobs, use_ollama, rescore=rescore)

        if output_format == "markdown":
            text = render_markdown_digest(
                scored=scored,
                companies=companies,
                runs=runs,
                since=cutoff,
                top=top,
                notes_dir=notes_dir,
                industries=industries,
                failing=failing,
            )
            target =Path(out) if out else Path("digests") / f"{date.today():%Y-%m-%d}.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            print(f"Digest written to {target}")
        else:
            _print_text_digest(scored, companies, top, industries)
        if failed:
            print("-" * 60)
            print("Failed sources (see dashboard > System Health):")
            for r in failed:
                print(f"  {r.get('source_id')}: {(r.get('errors') or ['unknown'])[0]}")

        if failing:
            print("-" * 60)
            print("Failing 3 or more scans in a row:")
            for line in failing:
                print(f"  {line}")

        # A run where every source failed learned nothing, so it must not move the cut-off.
        if not look_back and not skip_scan and not (runs and len(failed) == len(runs)):
            client.post(
                "/discovery/mark-refreshed", json={"since": cutoff.isoformat() if cutoff else None}
            )
    return 0


def export_tracking(
    api: str,
    *,
    companies_path: Path,
    roles_path: Path,
    timeout: float,
    blocked_path: Path | None = None,
) -> int:
    """Write companies.txt, roles.csv and blocked_sites.txt from what the API holds."""
    with _client(api, timeout) as client:
        companies = _all_items(client, "/companies")
        sources = _all_items(client, "/sources")
        jobs = _all_items(client, "/discovery/new-jobs", all="true")
        names = {c["id"]: c.get("name", "") for c in companies}
        counts: dict[str, int] = {}
        rows = []
        for index, job in enumerate(jobs, start=1):
            if index % 1000 == 0:
                print(f"  read {index}/{len(jobs)}", flush=True)
            company_id = job["company_id"]
            counts[company_id] = counts.get(company_id, 0) + 1
            latest = _items(client, f"/jobs/{job['id']}/evaluations", limit=1)
            rows.append(role_row(job, latest[0] if latest else None, names.get(company_id, "?")))
    companies_path.write_text(
        render_companies_txt(companies, sources, counts, f"{date.today():%Y-%m-%d}"),
        encoding="utf-8",
    )
    written = write_roles_csv(roles_path, rows)
    blocked = blocked_path or companies_path.with_name("blocked_sites.txt")
    blocked.write_text(
        render_blocked_txt(companies, sources, f"{date.today():%Y-%m-%d}"), encoding="utf-8"
    )
    print(f"Wrote {companies_path} ({len(companies)} companies) and {roles_path} ({written} roles)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hydrajob")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("refresh", help="Scan sources, run searches, evaluate and print a digest")
    p.add_argument("--api", default=DEFAULT_API)
    p.add_argument("--use-ollama", action="store_true", help="Use the local LLM when scoring")
    p.add_argument("--top", type=int, default=15)
    p.add_argument("--timeout", type=float, default=300.0, help="Seconds for ordinary API calls")
    p.add_argument(
        "--scan-timeout",
        type=float,
        default=1200.0,
        help="Seconds allowed for scanning one source (big boards take minutes)",
    )
    window = p.add_mutually_exclusive_group()
    window.add_argument(
        "--since",
        type=parse_since,
        help="Report jobs first seen after this date (YYYY-MM-DD or ISO); a look-back",
    )
    window.add_argument(
        "--all", dest="all_jobs", action="store_true", help="Report every active job; a look-back"
    )
    p.add_argument(
        "--skip-scan",
        action="store_true",
        help="Do not scan sources or run searches; just score and report what is stored",
    )
    p.add_argument(
        "--rescore",
        action="store_true",
        help="Evaluate every reported job again instead of reusing its stored evaluation "
        "(after tuning the profile or the scoring rules)",
    )
    p.add_argument("--format", dest="output_format", choices=["text", "markdown"], default="text")
    p.add_argument(
        "--out",
        help="Markdown file to write (default digests/YYYY-MM-DD.md with --format markdown)",
    )
    p.add_argument(
        "--notes-dir",
        default=DEFAULT_NOTES_DIR,
        help="Folder of per-company notes to link from the markdown digest "
        "(also HYDRAJOB_NOTES_DIR)",
    )
    e = sub.add_parser("export", help="Write companies.txt and roles.csv for every active role")
    e.add_argument("--api", default=DEFAULT_API)
    e.add_argument("--timeout", type=float, default=300.0)
    e.add_argument("--companies", default="companies.txt", help="Company list file")
    e.add_argument("--roles", default="roles.csv", help="Roles file (CSV)")
    e.add_argument("--blocked", help="Sites that ban AI agents (default: next to --companies)")
    args = parser.parse_args(argv)

    if args.command == "export":
        try:
            return export_tracking(
                args.api,
                companies_path=Path(args.companies),
                roles_path=Path(args.roles),
                timeout=args.timeout,
                blocked_path=Path(args.blocked) if args.blocked else None,
            )
        except httpx.HTTPError as exc:
            print(f"Export failed: {exc}. Is the stack running?", file=sys.stderr)
            return 1

    try:
        return refresh(
            args.api,
            use_ollama=args.use_ollama,
            top=args.top,
            timeout=args.timeout,
            scan_timeout=args.scan_timeout,
            since=args.since,
            all_jobs=args.all_jobs,
            output_format=args.output_format,
            out=args.out,
            notes_dir=args.notes_dir,
            skip_scan=args.skip_scan,
            rescore=args.rescore,
        )
    except httpx.HTTPError as exc:
        print(
            f"Refresh failed: {exc}. Is the stack running (docker compose up -d)?",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
