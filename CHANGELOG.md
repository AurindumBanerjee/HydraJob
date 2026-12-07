# Changelog

## Unreleased (after v1.0.0, 2026-12-07)

### Added
- Company list grown from 35 to 144, 82 of them active.
- Feed profiles for Oracle HCM, Eightfold and others, and parsers for Radancy, SuccessFactors,
  Phenom, RippleHire, Avature, RSS feeds, SAP, Standard Chartered, Apple, D. E. Shaw, AlphaGrep,
  Tiger Analytics, PhonePe and Swiggy.
- Job descriptions fetched lazily where the list has none (Workday, Phenom, RippleHire, SAP,
  Standard Chartered), up to 40 per source per scan.
- `export` command: `companies.txt`, `roles.csv` and `blocked_sites.txt`.
- "Quant (abroad)" and "Failing repeatedly" digest sections.
- A 429 is retried once, after 60 s or the site's `Retry-After` (not waited past 5 minutes).

### Changed
- robots.txt: scans are user-triggered, so only explicit AI-agent bans stop them
  (`SCRAPE_ROBOTS_MODE=strict` restores full obedience).
- Python and YAML files are stored with LF endings.
- Unit tests trimmed.

### Fixed
- Years written into a job title ("12+ years") now count towards eligibility.

### Known issues
- Hardware engineering roles (chip design and verification) score like software roles.
- Many Workday sites answered 429 in the last scan and need a later retry.

## v1.0.0 (2026-12-07)

The local-first release: scan company career pages, score every job against one profile, and read a
daily digest. Nothing is submitted for you.

### What v1 does
- **Discovery:** 25 verified sources (of 35 seeded), scanned politely (robots.txt, per-site
  cooldown): Greenhouse (including company-hosted boards with `?gh_jid=`), Lever, Ashby, Workday,
  and company JSON endpoints for Amazon, Atlassian, Jane Street and Optiver. Jobs close after 3
  consecutive successful scans miss them and reopen if they return. Dedupe: canonical URL, then
  (source, id), then company/title/location with description similarity.
- **Scoring:** hard eligibility checks first, then `0.30E + 0.30T + 0.20P + 0.10R + 0.10L`.
  Caps: ineligible 40, onsite or foreign-remote abroad 64, pay below the 20 LPA floor 69,
  non-engineering titles 54. Senior and experience wording is read; stipends, loans and funding
  figures are not treated as pay. Remote within India scores like a preferred city.
- **Target titles, in order:** Quant (97), Machine Learning Engineer (95), AI Engineer (93),
  Software Engineer (91), Data Analyst (89), Data Scientist (87), with close variants. Quant
  matches only quant-specific titles; software roles at quant firms count as quant, and a
  quant role at a quant firm gets a +5 company-category bonus.
- **Daily use:** `refresh` reports jobs new since the last refresh (`--since`, `--all`,
  `--skip-scan`, `--rescore`), writes `digests/YYYY-MM-DD.md`, and the Jobs page marks `NEW`.
  `scripts/refresh.ps1`, `scripts/backup.ps1` and a Task Scheduler guide cover scheduling and
  backups; both scripts have `-DryRun`.
- **Tracking:** applications with an immutable event log, internal tasks, recruitment-email
  classification on synthetic emails, a 10-page Streamlit dashboard that only calls the API.
- **Optional local LLM:** Ollama as a second opinion on a few jobs (about 2.5 minutes per job on
  CPU); the deterministic rules score everything and are the default.
- **Quality gates:** unit tests (SQLite), integration tests on a throwaway Postgres, live smoke
  tests per source (never in CI), dashboard AppTest for every page, a repository hygiene test, and
  GitHub Actions CI (ruff, unit, integration, `docker compose config`).

### Fixed on the way (found by reading real postings)
- Company-hosted Greenhouse boards collapsed to one job each because `gh_jid` was stripped.
- Seniority phrases ("3+ years of non-internship professional experience") were not read.
- "International" was read as an internship; "Member of Technical Staff" as senior.
- Non-engineering roles, and roles abroad, ranked next to Bengaluru engineering roles.
- A Windows clone turned `infra/postgres-init/*.sh` into CRLF and broke Postgres startup
  (`.gitattributes` now forces LF on shell scripts).
- The README Quick Start pointed at gitignored scripts; they now live in `scripts/`.

### Deferred to v2
- AWS EC2 deployment (`deploy/aws/`: compose override, Caddy HTTPS, guide), kept but unused.
- Live Gmail sync (`ReadOnlyGmailApiAdapter` exists; v1 uses synthetic emails only).
- Scheduled orchestration beyond Task Scheduler (n8n workflows are archived).
- Playwright in the backend image for JavaScript-heavy career pages; sources that need it
  (and ones whose robots.txt forbids automated access: Google, D. E. Shaw, Meta, Quadeye,
  Microsoft) stay inactive.
- Lazy fetch of Workday job descriptions (about 260 Salesforce and Optiver jobs have none).
