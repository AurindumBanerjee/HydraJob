# HydraJob

A personal, self-hosted job discovery and application tracker that runs **locally**. It scans company career pages, pulls in job URLs you paste, checks your eligibility, ranks each job against your profile, and tracks your applications. Run `refresh` whenever you want an update.

Built with FastAPI, PostgreSQL, SQLAlchemy 2 / Alembic, Streamlit, Docker Compose and (optionally) Ollama.

> **v1 (current): local-first.** AWS hosting, live Gmail sync and scheduled orchestration are planned for v2. See [Roadmap](#roadmap).

---

## Quick Start

1. **Configure secrets**
   ```bash
   cp .env.example .env
   python scripts/generate_secrets.py   # paste output into .env
   ```
   Make sure `DATABASE_URL` uses the same password as `POSTGRES_PASSWORD`.

2. **Start the stack** (Postgres, backend, dashboard)
   ```bash
   docker compose up --build -d
   docker compose exec backend alembic upgrade head
   ```
   Optional local LLM:
   ```bash
   docker compose --profile llm up -d
   docker compose exec ollama ollama pull qwen2.5:7b-instruct
   ```

3. **Seed companies and searches** (needs PyYAML: `pip install pyyaml`)
   ```bash
   python scripts/seed_initial_data.py --apply --api-base-url http://127.0.0.1:8000 --api-key "<APP_API_KEY>"
   ```

4. **Check sources.** In the dashboard (`http://127.0.0.1:8501`), open **Career Sources** and test any company you add. `config/company_sources.yaml` lists about 144 companies; around 80 are verified and start active, and the rest are inactive with the reason in their notes (see [docs/sources.md](docs/sources.md)).

5. **Refresh for new jobs** (run as often as you like)
   ```bash
   docker compose exec backend python -m app.cli refresh
   docker compose exec backend python -m app.cli refresh --use-ollama --top 25
   ```
   It scans active sources, runs saved searches, scores the jobs first seen since the last refresh and prints a ranked digest. The first run reports everything; later runs report only what is new, and the Jobs page marks those with `NEW`. `--since 2026-12-01` and `--all` look back without moving that marker, and `--rescore` re-evaluates stored jobs after you tune the profile or the scoring rules.

   On Windows, `scripts/refresh.ps1` does the same and writes a markdown digest to `digests/YYYY-MM-DD.md` (starting and stopping the stack if needed). `scripts/backup.ps1` takes a database backup. [docs/scheduling_windows.md](docs/scheduling_windows.md) shows how to schedule both with Task Scheduler.

Local endpoints (bound to `127.0.0.1`): dashboard `:8501`, API `:8000` (Swagger at `/docs`).

`scripts/refresh.ps1` also writes `companies.txt` (every company covered), `roles.csv` (every role with company, location, work mode, stated pay and score) and `blocked_sites.txt` (sites that ban AI agents) in the repo root; all three are git-ignored. Scans follow only explicit AI-agent bans in robots.txt, because you start each one yourself (`SCRAPE_ROBOTS_MODE`, see [docs/sources.md](docs/sources.md)).

---

## Documentation

| Doc | What is in it |
|---|---|
| [docs/running-locally.md](docs/running-locally.md) | Start, refresh, read the digest, back up, stop; settings and troubleshooting |
| [docs/architecture.md](docs/architecture.md) | Topology, refresh flow, ingestion and evaluation pipeline, test layers |
| [docs/scoring.md](docs/scoring.md) | Profile, target titles (Quant first), scoring rules and caps, the 20-posting check, Ollama comparison |
| [docs/sources.md](docs/sources.md) | Source onboarding: adding and verifying a career page, the 25 active sources |
| [docs/testing.md](docs/testing.md) | Unit, integration (throwaway Postgres) and live tests, CI |
| [docs/scheduling_windows.md](docs/scheduling_windows.md) | Daily refresh and backup with Task Scheduler |
| [docs/setup.md](docs/setup.md), [docs/database_schema.md](docs/database_schema.md) | Setup details, data model |
| [CHANGELOG.md](CHANGELOG.md) | What v1.0.0 does and what is deferred to v2 |

---

## What It Does

- **Job URL intake:** extraction cascade JSON-LD → OpenGraph → HTML → optional Playwright → optional Ollama. Unknown fields stay empty.
- **Career-page registry:** `config/company_sources.yaml`; sources are tested before activation.
- **Discovery:** scans active sources; jobs close only after 3 consecutive successful scans that miss them.
- **Deduplication:** canonical URL → source ID → company/title/location match.
- **Eligibility & scoring:** hard criteria first, then `0.30E + 0.30T + 0.20P + 0.10R + 0.10L`; `INELIGIBLE` overrides score.
- **Application tracking:** 16 statuses with an immutable event log.
- **Dashboard:** 10 Streamlit pages, talking only to the API.

HydraJob never submits applications and never bypasses logins or CAPTCHAs.

---

## Repository Structure

```text
backend/        FastAPI app, models, migrations, domain engines, refresh CLI (app/cli.py), tests
dashboard/      Streamlit UI and tests
config/         company_sources.yaml, job_searches.yaml
infra/          postgres-init scripts
docs/           architecture, schema, setup, scoring, sources, testing, scheduling, UI style guide
figures/        diagrams; system_topology.svg is v1 (local), system_topology_v2.svg is the planned AWS design
deploy/aws/     v2: production compose override, Caddyfile, AWS deployment guide
scripts/         refresh.ps1, backup.ps1, generate_secrets.py, seed_initial_data.py, verify_compose.py
to_delete/      archived/superseded files (gitignored), incl. n8n workflows
```

---

## Roadmap

**v1.0.0 (local, done)**
- [x] Backend, scoring, dedup, dashboard, tests
- [x] Local-first stack with optional Ollama and a `refresh` CLI
- [x] Verify and activate real company sources: 25 of 35 verified and active (Greenhouse, Lever, Ashby, Workday, Amazon, Atlassian, Jane Street, Optiver)
- [x] Load real profile and resume; scoring tuned on 20 read postings (see [docs/scoring.md](docs/scoring.md))
- [x] End-to-end run against live sites; daily digest, `--since` / `--all` / `--rescore`
- [x] Unit, integration (throwaway Postgres) and live test layers, plus CI
- [ ] Playwright in the backend image for JavaScript-heavy career pages (deferred; those sources stay inactive)

**v2 (later)**
- AWS EC2 deployment: `deploy/aws/` (compose override, Caddy HTTPS + Basic Auth, guide)
- Live Gmail sync: `ReadOnlyGmailApiAdapter` in `backend/app/services/email/` (synthetic emails work today)
- Scheduled orchestration: n8n workflows archived in `to_delete/n8n/`

---

## REST API Reference & Example Requests

All `/api/v1/*` routes expect header `X-API-Key: <APP_API_KEY>` when `APP_API_KEY` is configured (`/health` and `/health/ready` remain open). Paginated list endpoints return `{"items": [...], "total": int, "limit": int, "offset": int}`.

### Implemented Endpoints

| Area | Endpoints |
| :--- | :--- |
| **Health & System** | `GET /health`, `GET /health/ready`, `GET /api/v1/system/status` |
| **Profile & Resumes** | `GET /api/v1/profile`, `PUT /api/v1/profile`, `GET/POST /api/v1/resumes`, `GET/PUT/DELETE /api/v1/resumes/{id}` |
| **Companies & Sources** | `GET/POST /api/v1/companies`, `GET/PUT/DELETE /api/v1/companies/{id}`, `GET/POST /api/v1/sources`, `GET/PUT/DELETE /api/v1/sources/{id}` |
| **Source Onboarding** | `POST /api/v1/sources/register`, `POST /api/v1/sources/{id}/test`, `POST /api/v1/sources/{id}/activate`, `POST /api/v1/sources/{id}/deactivate`, `GET /api/v1/sources/{id}/jobs`, `GET /api/v1/sources/{id}/scans` |
| **Jobs, Ingest & Match** | `GET/POST /api/v1/jobs`, `GET/PUT/DELETE /api/v1/jobs/{id}`, `POST /api/v1/jobs/ingest`, `GET /api/v1/jobs/ingest/{run_id}`, `POST /api/v1/jobs/ingest/{run_id}/reprocess`, `POST /api/v1/jobs/{id}/evaluate`, `GET /api/v1/jobs/{id}/evaluations` |
| **Applications & Events** | `GET/POST /api/v1/applications`, `GET/PUT/DELETE /api/v1/applications/{id}`, `PATCH /api/v1/applications/{id}/status`, `GET /api/v1/applications/{id}/events` |
| **Tasks** | `GET/POST /api/v1/tasks`, `GET/PUT/DELETE /api/v1/tasks/{id}`, `PATCH /api/v1/tasks/{id}/status` |
| **Searches & Discovery** | `GET/POST /api/v1/searches`, `GET/PUT/DELETE /api/v1/searches/{id}`, `POST /api/v1/discovery/scan-all`, `POST /api/v1/discovery/scan-source/{id}`, `POST /api/v1/discovery/run-search/{id}`, `GET /api/v1/discovery/runs`, `GET /api/v1/discovery/runs/{id}`, `POST /api/v1/discovery/runs/{id}/retry`, `GET /api/v1/discovery/new-jobs`, `GET /api/v1/discovery/failed-sources` |
| **Recruitment Emails** | `GET /api/v1/emails`, `POST /api/v1/emails/ingest-synthetic`, `POST /api/v1/emails/sync`, `POST /api/v1/emails/{id}/review` |

### Example Requests

```bash
export API="http://127.0.0.1:8000"
export KEY="your-app-api-key"

# 1. Check readiness and system status
curl -fsS "$API/health/ready"
curl -fsS -H "X-API-Key: $KEY" "$API/api/v1/system/status"

# 2. Fetch auto-seeded user profile
curl -fsS -H "X-API-Key: $KEY" "$API/api/v1/profile"

# 3. Create a company and a job manually
curl -fsS -X POST "$API/api/v1/companies" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"name":"Example AI","website":"https://example.ai","industry":"AI"}'

curl -fsS -X POST "$API/api/v1/jobs" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"company_id":"<COMPANY_UUID>","title":"ML Engineer","location":"Bengaluru","required_skills":["Python","PyTorch"]}'

# 4. Create an application and advance status (records immutable ApplicationEvent)
curl -fsS -X POST "$API/api/v1/applications" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"job_id":"<JOB_UUID>","status":"TO_APPLY","priority":"HIGH"}'

curl -fsS -X PATCH "$API/api/v1/applications/<APP_UUID>/status" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"status":"APPLIED","notes":"Submitted via company portal"}'
```

---

---

## Backup & Restore

```bash
# Back up the application database
mkdir -p backups
docker compose exec -T postgres pg_dump -U hydrajob -Fc hydrajob > backups/hydrajob.dump

# Or, on Windows: scripts/backup.ps1 (writes backups/hydrajob-YYYYMMDD-HHmm.dump)

# Restore
docker compose exec -T postgres pg_restore -U hydrajob --clean --if-exists -d hydrajob < backups/hydrajob.dump
```

---

Docs: [setup](docs/setup.md) · [scoring](docs/scoring.md) · [sources](docs/sources.md) · [scheduling](docs/scheduling_windows.md) · [architecture](docs/architecture.md) · [database schema](docs/database_schema.md) · [UI style guide](docs/ui_style_guide.md) · [AWS (v2)](deploy/aws/deployment_aws.md)
