# Testing

Four layers, from fast to slow. Only the first two run by default and in CI's unit jobs.

| Layer | Command (from `backend/` unless noted) | Needs |
|---|---|---|
| Backend unit tests | `.venv/Scripts/python -m pytest` | nothing (SQLite) |
| Dashboard tests | `python -m pytest` in `dashboard/` | nothing (API mocked) |
| Integration | `python -m pytest -m integration` | the throwaway Postgres below |
| Live | `python -m pytest -m live` | internet; run before a release |

Lint: `ruff check .` in `backend/` and in `dashboard/`.

## Integration tests

They run migrate → seed → mock source → scan → evaluate → refresh against a real Postgres, plus the
3-miss closure rule across real scans and the `upgrade head` / `downgrade -1` / `upgrade head`
round trip. A local HTTP server plays the company job board; the real API runs under uvicorn.

```bash
docker compose -f docker-compose.test.yml up -d --wait     # Postgres on 127.0.0.1:55432, no volume
cd backend && .venv/Scripts/python -m pytest -m integration
docker compose -f docker-compose.test.yml down
```

The tests drop the whole `public` schema before each test, so they refuse to run against any
database not named `hydrajob_test`. They never use the live stack. CI points
`HYDRAJOB_TEST_DATABASE_URL` at its own Postgres service container.

The SSRF guard blocks loopback addresses, so the integration fixtures allow `127.0.0.1` for the
test process only; the guard itself is unchanged.

## Live tests

`tests/live` has one smoke test per source marked `active: true` in `config/company_sources.yaml`:
it runs the dashboard's "Test" action (first page of listings) and expects at least one job. They
respect robots.txt and the per-site cooldown, are never run by default or in CI, and take a while
(`-k Anthropic` runs one board).

## Scripts

`scripts/refresh.ps1 -DryRun` and `scripts/backup.ps1 -DryRun` print what they would do without
Docker or a stack. `backend/tests/test_powershell_scripts.py` runs both (skipped when PowerShell is
absent); `HYDRAJOB_LOCK_FILE` points the refresh script at a temporary lock for the tests.

## Repository hygiene

`backend/tests/test_repo_hygiene.py` checks `git ls-files`: no `.env` (except `.env.example`), no
`digests/`, `backups/`, `to_delete/`, virtualenvs, dumps or key files, no secret-shaped strings, and
(when a local `.env` exists) none of its values copied into a tracked file.

## CI

`.github/workflows/ci.yml`: ruff, backend and dashboard unit tests, integration tests with a
Postgres service container, and `docker compose config` for the base file, the `llm` profile,
`deploy/aws` and the test database. Live tests are not run there.
