# Career sources

How HydraJob reads company career pages, which companies work today, and how to add one.

## Ground rules

- Only public endpoints. No logins, no CAPTCHA workarounds, no spoofed browsers.
- Every automated request goes through `polite_fetch` (`backend/app/services/scraping/polite.py`):
  - **Robots policy (`SCRAPE_ROBOTS_MODE`, default `user_triggered`).** Every scan is started by you, so
    the general `User-agent: *` rules and an unreadable robots.txt (429, 5xx) do not stop it. A robots.txt
    group that names an AI agent (GPTBot, ClaudeBot, anthropic-ai, Google-Extended, CCBot, ... or HydraJob
    itself) and disallows the path is an explicit ban: the scan is refused with `AI-agent ban: ...`, and the
    company is listed with the reason in `blocked_sites.txt` (written by `python -m app.cli export`).
    `SCRAPE_ROBOTS_MODE=strict` obeys robots.txt in full (RFC 9309: longest rule wins, an unreadable file
    skips the scan). Nothing in either mode bypasses a login, a CAPTCHA or a 403/429 from the site itself.
  - A `Crawl-delay` in robots.txt still raises that site's wait.
  - At least `SCRAPE_COOLDOWN_SECONDS` (default 10) between requests to the same host.
  - Identified as `HydraJob-personal-job-tracker/0.1`.
- `SCRAPE_RESPECT_ROBOTS=false` skips the robots lookup entirely (local debugging).
- A job URL you paste yourself is a user-initiated request and is not routed through robots.txt.

## Adapters

| Adapter | Used for | Requests per scan |
|---|---|---|
| `greenhouse`, `lever`, `ashby` | Public ATS board APIs | 1 |
| `workday` | `*.myworkdayjobs.com` JSON search (POST, 20 per page) | 1 per 20 jobs |
| `json_api` | Sites with a known JSON API profile (`JSON_API_PROFILES` in `api_adapters.py`) | 1 or paged |
| `generic_json`, `json_ld`, `generic_html` | Pages that embed JSON-LD or plain job links | 1 |
| `browser_rendered` | Placeholder for JS-only sites. Not used by any active source. | - |

Paged adapters stop at the API's reported total, at a short page, or at a page cap.
`POST /sources/{id}/test` fetches only the first page.

## Status of the seeded companies

Active (25): Anthropic, OpenAI, IMC, Tower Research Capital, Hudson River Trading, Jump Trading,
Stripe, Razorpay, Groww, CRED, Coinbase, Meesho, Airbnb, Datadog, MongoDB, Rubrik, Figma, Notion,
Glean, Sarvam AI, Jane Street, Optiver, Atlassian, Amazon, Salesforce.

Inactive, with the reason recorded in `config/company_sources.yaml`:

| Company | Why |
|---|---|
| Google | robots.txt disallows the results page |
| D. E. Shaw | robots.txt disallows the open-roles page |
| Meta | robots.txt requires written permission for automated collection; GraphQL app |
| Quadeye | listings load from `/api/`, which robots.txt disallows |
| Microsoft | API is allowed by robots.txt but answers 429 |
| NVIDIA, Adobe, Qualcomm | Workday API works from curl but answers our HTTP client with 429 |
| Apple | JS-only search, robots.txt unreliable |
| Google DeepMind | no public ATS board found |

Paste individual job URLs for these (Add Job page or the API) to track a specific role.

## Adding a source

1. Find the public endpoint. For Greenhouse/Lever/Ashby the board token is in the careers URL;
   probe it once (`boards-api.greenhouse.io/v1/boards/<token>/jobs`,
   `api.lever.co/v0/postings/<token>?mode=json`, `api.ashbyhq.com/posting-api/job-board/<token>`).
2. Read the site's `robots.txt` and check the endpoint path is allowed.
3. Add an entry to `config/company_sources.yaml`. Set `verified: true` only for an endpoint you
   saw return jobs. Run `python scripts/seed_initial_data.py --apply`.
4. `POST /api/v1/sources/{id}/test`, then `/activate` if it returns sample jobs without errors.

For a new site with its own JSON API, add a `JsonApiProfile` (request URL, items path, field
mapping, paging) to `JSON_API_PROFILES` and a fixture from a trimmed real response with a test in
`backend/tests/test_api_adapters.py`.

## Known limits

- Workday lists carry only title, location and id. Descriptions would need one request per job.
- Workday searches the text "India" (override with `search_text` in the source config), so a
  few non-India roles that mention India appear.
- Jobs with the same company, title and location and a similar description are merged by the
  deduplicator, which can fold a new-grad and an experienced posting together.
- Playwright is not installed. No active source needs it; add it when a portal that robots.txt
  allows turns out to be JS-only.
