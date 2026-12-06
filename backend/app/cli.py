"""HydraJob command-line entrypoint for periodic local refreshes.

Usage (inside the backend container):
    docker compose exec backend python -m app.cli refresh
    docker compose exec backend python -m app.cli refresh --use-ollama --top 20

`refresh` scans every active company source, runs saved searches, evaluates
newly discovered jobs against the profile, and prints a ranked digest.
It talks to the running FastAPI app over HTTP so all business rules stay in
the API layer.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

import httpx

DEFAULT_API = os.environ.get("HYDRAJOB_API_URL", "http://127.0.0.1:8000")


def _client(api: str, timeout: float) -> httpx.Client:
    headers = {}
    key = (os.environ.get("APP_API_KEY") or "").strip()
    if key:
        headers["X-API-Key"] = key
    return httpx.Client(base_url=f"{api.rstrip('/')}/api/v1", headers=headers, timeout=timeout)


def _items(client: httpx.Client, path: str, **params: Any) -> list[dict[str, Any]]:
    resp = client.get(path, params={"limit": 200, **params})
    resp.raise_for_status()
    return list(resp.json().get("items", []))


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


def refresh(
    api: str,
    *,
    use_ollama: bool,
    top: int,
    timeout: float,
    scan_timeout: float = 1200.0,
) -> int:
    with _client(api, timeout) as client:
        print("HydraJob refresh")
        print("-" * 60)

        companies = {c["id"]: c.get("name", "") for c in _items(client, "/companies")}
        runs = _scan_sources(client, companies, scan_timeout)
        failed = [r for r in runs if r.get("status") == "FAILED"]
        print(
            f"Sources scanned: {len(runs)}"
            f"  |  discovered: {sum(r.get('jobs_discovered', 0) for r in runs)}"
            f"  new: {sum(r.get('jobs_new', 0) for r in runs)}"
            f"  updated: {sum(r.get('jobs_updated', 0) for r in runs)}"
            f"  failed: {len(failed)}"
        )
        if not runs:
            print("  No active sources. Activate some in the dashboard (Career Sources).")

        searches = [x for x in _items(client, "/searches") if x.get("is_active", True)]
        for search in searches:
            r = client.post(f"/discovery/run-search/{search['id']}")
            if r.is_success:
                print(f"Search '{search.get('name')}': {r.json().get('total_new', 0)} new")
            else:
                print(f"Search '{search.get('name')}': failed (HTTP {r.status_code})")

        new_jobs = _items(client, "/discovery/new-jobs")
        scored: list[tuple[int, str, dict[str, Any]]] = []
        for job in new_jobs:
            existing = _items(client, f"/jobs/{job['id']}/evaluations", limit=1)
            if existing:
                ev = existing[0]
            else:
                r = client.post(f"/jobs/{job['id']}/evaluate", json={"use_ollama": use_ollama})
                if not r.is_success:
                    continue
                ev = r.json()
            scored.append((int(ev.get("overall_score", 0)), ev.get("eligibility_status", "?"), job))

        scored.sort(key=lambda t: t[0], reverse=True)
        eligible = [t for t in scored if t[1] != "INELIGIBLE"]
        print("-" * 60)
        print(f"Top {min(top, len(eligible))} of {len(eligible)} eligible jobs:")
        for score, elig, job in eligible[:top]:
            company = companies.get(job.get("company_id"), "")
            print(f"  [{score:>3}] {elig:<10} {job.get('title', '?')} @ {company or '?'}")
            if job.get("canonical_url"):
                print(f"         {job['canonical_url']}")
        if failed:
            print("-" * 60)
            print("Failed sources (see dashboard > System Health):")
            for r in failed:
                print(f"  {r.get('source_id')}: {(r.get('errors') or ['unknown'])[0]}")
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
    args = parser.parse_args(argv)

    try:
        return refresh(
            args.api,
            use_ollama=args.use_ollama,
            top=args.top,
            timeout=args.timeout,
            scan_timeout=args.scan_timeout,
        )
    except httpx.HTTPError as exc:
        print(
            f"Refresh failed: {exc}. Is the stack running (docker compose up -d)?",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
