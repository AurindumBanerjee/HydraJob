# HydraJob Architecture

## Overview

HydraJob is a personal job discovery and application tracker that runs **locally** with Docker Compose. You start it, run `refresh` whenever you want an update, and review ranked jobs in the dashboard.

**v1 (current): local-first.** Postgres, FastAPI backend, Streamlit dashboard, and optional Ollama.
**v2 (planned):** AWS EC2 hosting (`deploy/aws/`), live Gmail sync, and scheduled orchestration (n8n workflows archived in `to_delete/n8n/`).

## Core Principles

1. **PostgreSQL is the single source of truth.** All data lives in the `hydrajob` database; `hydrajob_test` is used for tests. See [database_schema.md](database_schema.md).
2. **Python implements all business logic.** Scraping, matching and persistence live in `backend/`. The `refresh` CLI (`python -m app.cli refresh`) only calls the API.
3. **Streamlit communicates exclusively with FastAPI** over HTTP, never directly with PostgreSQL.
4. **Local/private AI via Ollama, optional.** Started with `--profile llm`. Every LLM output is validated with Pydantic; deterministic fallbacks run when Ollama is off.
5. **Safe by default.** All ports bind to `127.0.0.1`; Ollama is never published. `/api/v1/*` routes enforce `X-API-Key`. Submitted URLs pass SSRF validation.
6. **Timezones.** UTC in storage; `Asia/Kolkata` in the UI.
7. **Human-in-the-loop.** HydraJob never submits applications and never bypasses logins or CAPTCHAs.

---

## Service Topology (v1)

```text
You (browser :8501, or terminal `refresh`)
    |
    +---> dashboard (Streamlit :8501) ---> backend (FastAPI :8000)
    +---> refresh CLI (inside backend) ---> backend (FastAPI :8000)

Private Docker network (hydrajob_internal):
    backend ---> postgres (:5432)  [hydrajob, hydrajob_test]
    backend ---> ollama   (:11434) [optional, --profile llm, never published]
```

![HydraJob v1 local topology](../figures/system_topology.svg)

The planned v2 design (AWS + Caddy + n8n) is kept in [figures/system_topology_v2.svg](../figures/system_topology_v2.svg).

---

## Ingestion, Extraction & Evaluation Pipeline

![HydraJob Ingestion & Evaluation Pipeline](../figures/ingestion_evaluation_pipeline.svg)

1. **Safe Retrieval:** URLs pass `validate_safe_url()` and `canonicalize_job_url()`, with `DomainRateLimiter` enforcing per-domain cooldowns.
2. **Extraction Cascade:** `JobPosting` JSON-LD -> OpenGraph/meta -> visible HTML structure -> optional Playwright rendering -> optional Ollama structured extraction (`PROMPT_VERSION = "v1.0"`). Unknown fields remain `null` or `[]`.
3. **Deduplication:** Matches canonical URL, `(source_type, external_id)`, or `(normalized_company, normalized_title, normalized_location)` with description similarity, preserving all `JobSourceReference` entries.
4. **Eligibility & Scoring:** Mandatory eligibility criteria (`graduation_year`, `degree_branch`, `min_cgpa`, `experience_years`, `location`, `work_authorization`) are evaluated before relevance scoring (`0.30*E + 0.30*T + 0.20*P + 0.10*R + 0.10*L`). Mandatory `INELIGIBLE` overrides high relevance scores.
5. **Task Policy & Audit:** Idempotent internal tasks are generated according to configurable score thresholds (`85+`, `70–84`, `55–69`, `<55`) and tracked alongside immutable `ApplicationEvent` records.

---

## Source Adapters

A source is a company career page plus an adapter that knows how to list its jobs
(`backend/app/services/scraping/adapters.py`, `api_adapters.py`). Every request goes through
`polite_fetch`: explicit AI-agent bans in robots.txt are honoured (general rules are not, scans are user-triggered), each domain has a cooldown, and nothing bypasses logins or CAPTCHAs.

| Adapter | Used for |
|---|---|
| `greenhouse`, `lever`, `ashby` | Public ATS board APIs, including company-hosted boards whose links carry `?gh_jid=` (the id stays in the canonical URL) |
| `workday` | Workday `cxs` search API, POSTed in pages of 20 (Salesforce, NVIDIA and others) |
| `json_api` | Company-specific JSON endpoints, set per source in `config_json`: Amazon (amazon.jobs search, paged by offset, qualifications merged into the description), Atlassian (listing feed, every location kept), Jane Street and Optiver (own JSON, offices mapped to city names) |
| `phenom`, `ripplehire`, `radancy`, `successfactors`, `avature`, RSS and one-company parsers | Platforms and sites without a public ATS API; see [sources.md](sources.md) |
| `generic_json`, `json_ld`, `generic_html`, `browser_rendered` | Fallbacks; JavaScript-heavy pages stay inactive until Playwright is added (v2) |

Adding a source is covered in [sources.md](sources.md). Endpoints are never guessed: a source is
marked `verified` only after it was seen to return jobs.

---

## Refresh Flow

`python -m app.cli refresh` (or `scripts/refresh.ps1` on Windows) talks only to the API:

1. Scan each active source in its own request, then run active saved searches. A failed source
   never counts as a miss; a job closes only after 3 consecutive *successful* scans that lack it,
   and reopens if it returns.
2. Pick the jobs to report. Default: first seen after the **last-refresh marker** (everything, the
   first time). `--since DATE` and `--all` are look-backs. `--skip-scan` reports on what is stored.
3. Evaluate those jobs (a stored evaluation is reused unless `--rescore`), rank them, and write the
   digest: text, or `digests/YYYY-MM-DD.md` with `--format markdown`. Identical openings collapse to
   one row "(xN)"; low-relevance roles are counted, not listed; company notes folders are linked.
4. Move the marker (`mark-refreshed`): `previous_refresh_at` becomes the cut-off just used,
   `last_refresh_at` becomes now. The Jobs page marks `NEW` for jobs first seen after
   `previous_refresh_at`. Look-backs, `--skip-scan` and a run where every source failed do not move it.

Scoring, target titles (Quant first, then ML, AI, Software, Data Analyst, Data Scientist), the quant
firm bonus and all caps are described in [scoring.md](scoring.md).

---

## Test Layers

| Layer | Marker | Runs where |
|---|---|---|
| Unit | none (default) | SQLite, mocked HTTP; locally and in CI |
| Integration | `integration` | A throwaway Postgres (`docker-compose.test.yml`, database `hydrajob_test`), the real API under uvicorn and a local fixture job board; locally and in CI with a Postgres service |
| Live | `live` | Real career sites, one smoke test per active source; before releases, never in CI |

See [testing.md](testing.md).

---

## Data Model & UI Style

- **Schema & Deduplication Details:** [docs/database_schema.md](database_schema.md) (with [figures/data_model_er.svg](../figures/data_model_er.svg))
- **UI & Diagram Conventions:** [docs/ui_style_guide.md](ui_style_guide.md)
