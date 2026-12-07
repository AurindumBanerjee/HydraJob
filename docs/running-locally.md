# Running HydraJob locally

HydraJob runs on your own machine: Postgres, the API and the dashboard in Docker, plus a
command that fetches new jobs and writes a ranked digest. Nothing is exposed beyond
`127.0.0.1`, and nothing is ever applied to on your behalf.

## What you need

- Docker Desktop (Compose v2) running
- Python 3.11+ on the host, only for the helper scripts (`pip install pyyaml httpx`)
- Git

## First run

From the repository root:

```bash
# 1. Secrets
cp .env.example .env
python scripts/generate_secrets.py        # paste the three values into .env
```

In `.env`, set `APP_SECRET_KEY`, `APP_API_KEY` and `POSTGRES_PASSWORD` from that output, and make
the password inside `DATABASE_URL` the same as `POSTGRES_PASSWORD`. Never commit `.env`.

```bash
# 2. Start Postgres, the API and the dashboard, then create the tables
docker compose up --build -d
docker compose exec backend alembic upgrade head

# 3. Load the companies, career sources and saved searches (config/*.yaml)
python scripts/seed_initial_data.py --apply --api-base-url http://127.0.0.1:8000 --api-key "<APP_API_KEY>"

# 4. Fetch jobs, score them, print the digest
docker compose exec backend python -m app.cli refresh
```

The first refresh scans every active source and reports everything it found, so it takes a while
(Workday sources wait 10 seconds between requests). Later refreshes report only jobs first seen
since the previous one.

| Where | Address |
|---|---|
| Dashboard | http://127.0.0.1:8501 |
| API | http://127.0.0.1:8000 (Swagger at `/docs`) |

## Everyday use

**Refresh and read the digest.** On Windows, `scripts/refresh.ps1` does the whole thing: starts the
stack if it is down, refreshes, writes `digests/YYYY-MM-DD.md` and stops what it started.

```powershell
.\scripts\refresh.ps1                  # new jobs since the last refresh
.\scripts\refresh.ps1 -Since 2026-12-01 # look back without moving the marker
.\scripts\refresh.ps1 -All              # everything stored
.\scripts\refresh.ps1 -DryRun           # show the plan, run nothing
```

Without PowerShell, run the command directly:

```bash
docker compose exec backend python -m app.cli refresh --format markdown
docker compose exec backend python -m app.cli refresh --top 25
```

Useful flags: `--since YYYY-MM-DD` and `--all` look back without moving the "last refresh" marker,
`--skip-scan` scores what is already stored, `--rescore` evaluates stored jobs again after you
change the profile or scoring rules (about 25 minutes for ~6,000 jobs), `--use-ollama` adds a local
LLM opinion (optional, slow on CPU).

**Read the digest.** `digests/YYYY-MM-DD.md` has these sections: *Worth a look* (eligible, ranked),
*Needs checking* (eligibility unclear), *Quant (abroad)* (quant roles outside India, scored as
usual but listed apart), company notes and any sources that failed. Ineligible and low-relevance
roles are counted, not listed.

**Dashboard.** Jobs (with a `NEW` marker), Submit Job URL, Companies, Career Sources (test,
activate, scan), Profile and Resumes, Applications, Tasks, Search Configuration, Recruitment Emails
and System Health. Add a company by registering its careers page under Career Sources and
pressing *Test* before activating it. See [sources.md](sources.md).

**Track what is covered.** `python -m app.cli export` writes `companies.txt` (every company, and whether its careers page 
is scanned) and `roles.csv` (every active role with company, location, work mode, job type, stated pay, score) to the repo 
root. `scripts/refresh.ps1` runs it after each refresh. Both files are git-ignored. Pay and work mode are filled only when the 
posting states them (otherwise empty or `unspecified`).

**Back up the database.**

```powershell
.\scripts\backup.ps1 -Keep 14           # backups\hydrajob-YYYYMMDD-HHmm.dump
```

Restore steps are at the top of `scripts/backup.ps1`. To run both scripts daily, see
[scheduling_windows.md](scheduling_windows.md).

**Stop and start.**

```bash
docker compose stop                      # keeps the data
docker compose up -d                     # back again
docker compose down                      # removes containers, keeps the data volume
docker compose down -v                   # also deletes the database: only for a clean slate
```

## Optional: local LLM

Rules score every job; the LLM is only a second opinion.

```bash
docker compose --profile llm up -d
docker compose exec ollama ollama pull qwen2.5:7b-instruct
docker compose exec backend python -m app.cli refresh --use-ollama
```

## Development

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build   # hot reload
```

Tests (details in [testing.md](testing.md)):

```bash
cd backend
uv venv .venv && uv pip install --python .venv/Scripts/python.exe -e ".[dev]"   # once
.venv/Scripts/python -m pytest                      # unit tests, no services needed
ruff check .

docker compose -f docker-compose.test.yml up -d --wait                          # throwaway Postgres
.venv/Scripts/python -m pytest -m integration
docker compose -f docker-compose.test.yml down
```

The dashboard tests run with `python -m pytest` inside `dashboard/`.

## Settings you may touch

| Variable (`.env`) | Default | Meaning |
|---|---|---|
| `APP_API_KEY` | blank | When set, the API, dashboard and CLI send and require `X-API-Key` |
| `SCRAPE_COOLDOWN_SECONDS` | 10 | Pause between requests to the same site |
| `SCRAPE_ROBOTS_MODE` | user_triggered | `user_triggered`: only explicit AI-agent bans in robots.txt stop a scan (listed in `blocked_sites.txt`); `strict`: obey robots.txt fully |
| `SCRAPE_DETAIL_LIMIT_PER_SCAN` | 40 | Workday descriptions fetched per scan, for jobs that have none yet |
| `OLLAMA_MODEL` | blank | Model name for `--use-ollama` |

Your profile (target titles, preferred cities, salary floor) lives in the database and is edited on
the dashboard's Profile and Resumes page; how it turns into scores is in [scoring.md](scoring.md).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Refresh failed ... Is the stack running` | `docker compose up -d`, then `docker compose ps` until all are healthy |
| Postgres never becomes healthy on a Windows clone | `.gitattributes` keeps `*.sh` as LF; re-clone if the init script has CRLF endings |
| `401` from the API | `APP_API_KEY` in `.env` differs from what the script or dashboard sends; restart the stack after editing `.env` |
| A source shows *failed* with HTTP 429 or a robots message | The site is rate limiting or forbids scans. A 429 is retried once; after that the source is skipped, not worked around. The digest lists sources with 3 failures in a row; try later |
| Digest is empty after the first refresh | Check that sources are active (Career Sources) and that `refresh` printed discovered jobs |
| Scores look wrong after a profile change | Run `refresh --skip-scan --all --rescore` |
