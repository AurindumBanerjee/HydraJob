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

The SVG in `figures/system_topology.svg` still shows the v2 (AWS + Caddy + n8n) topology.

---

## Ingestion, Extraction & Evaluation Pipeline

![HydraJob Ingestion & Evaluation Pipeline](../figures/ingestion_evaluation_pipeline.svg)

1. **Safe Retrieval:** URLs pass `validate_safe_url()` and `canonicalize_job_url()`, with `DomainRateLimiter` enforcing per-domain cooldowns.
2. **Extraction Cascade:** `JobPosting` JSON-LD -> OpenGraph/meta -> visible HTML structure -> optional Playwright rendering -> optional Ollama structured extraction (`PROMPT_VERSION = "v1.0"`). Unknown fields remain `null` or `[]`.
3. **Deduplication:** Matches canonical URL, `(source_type, external_id)`, or `(normalized_company, normalized_title, normalized_location)` with description similarity, preserving all `JobSourceReference` entries.
4. **Eligibility & Scoring:** Mandatory eligibility criteria (`graduation_year`, `degree_branch`, `min_cgpa`, `experience_years`, `location`, `work_authorization`) are evaluated before relevance scoring (`0.30*E + 0.30*T + 0.20*P + 0.10*R + 0.10*L`). Mandatory `INELIGIBLE` overrides high relevance scores.
5. **Task Policy & Audit:** Idempotent internal tasks are generated according to configurable score thresholds (`85+`, `70–84`, `55–69`, `<55`) and tracked alongside immutable `ApplicationEvent` records.

---

## Data Model & UI Style

- **Schema & Deduplication Details:** [docs/database_schema.md](database_schema.md) (with [figures/data_model_er.svg](../figures/data_model_er.svg))
- **UI & Diagram Conventions:** [docs/ui_style_guide.md](ui_style_guide.md)
