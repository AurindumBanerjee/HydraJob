"""Lazy Workday descriptions: fetched during a scan, only for jobs that have none, capped."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.services.scraping import SafeFetchResult

SOURCE_URL = "https://acme.wd1.myworkdayjobs.com/Careers"


def _posting(number: int) -> dict:
    return {
        "title": f"Software Engineer {number}",
        "externalPath": f"/job/India---Pune/Software-Engineer-{number}_JR{number}",
        "locationsText": "India - Pune",
        "bulletFields": [f"JR{number}"],
    }


def _listing(*numbers: int) -> str:
    return json.dumps({"total": len(numbers), "jobPostings": [_posting(n) for n in numbers]})


class FakeWorkday:
    """Serves the list (POST) and each posting's JSON (GET); records the detail requests."""

    def __init__(self, listing: str, *, fail_details: bool = False) -> None:
        self.listing = listing
        self.fail_details = fail_details
        self.detail_urls: list[str] = []

    async def __call__(self, url: str, **kwargs) -> SafeFetchResult:
        if kwargs.get("method") == "POST":
            return self._ok(self.listing)
        self.detail_urls.append(url)
        if self.fail_details:
            raise RuntimeError("Posting returned HTTP 429")
        number = url.rsplit("_JR", 1)[1]
        body = {"jobPostingInfo": {"jobDescription": f"<p>Work number {number} in Python.</p>"}}
        return self._ok(json.dumps(body))

    @staticmethod
    def _ok(text: str) -> SafeFetchResult:
        return SafeFetchResult(
            url=SOURCE_URL, final_url=SOURCE_URL, status_code=200, headers={}, text=text
        )


def _register(client: TestClient, *numbers: int) -> str:
    source = client.post(
        "/api/v1/sources/register",
        json={
            "company_name": "Acme Labs",
            "career_url": SOURCE_URL,
            "sample_content": _listing(*numbers),
        },
    ).json()
    return source["id"]


def _scan(client: TestClient, monkeypatch, source_id: str, fake: FakeWorkday, **params) -> dict:
    monkeypatch.setattr("app.db.repositories.workflows.polite_fetch", fake)
    response = client.post(f"/api/v1/discovery/scan-source/{source_id}", params=params)
    return response.json()["runs"][0]


def _descriptions(client: TestClient, source_id: str) -> dict[str, str | None]:
    items = client.get(f"/api/v1/sources/{source_id}/jobs", params={"limit": 200}).json()["items"]
    return {job["title"]: job.get("description") for job in items}


def test_scan_fetches_a_description_once_per_job(client: TestClient, monkeypatch) -> None:
    source_id = _register(client, 1, 2)
    fake = FakeWorkday(_listing(1, 2))

    run = _scan(client, monkeypatch, source_id, fake)
    assert run["status"] == "COMPLETED"
    assert len(fake.detail_urls) == 2
    assert fake.detail_urls[0].startswith(
        "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Careers/job/"
    )
    assert _descriptions(client, source_id) == {
        "Software Engineer 1": "Work number 1 in Python.",
        "Software Engineer 2": "Work number 2 in Python.",
    }

    _scan(client, monkeypatch, source_id, fake)  # nothing is missing now
    assert len(fake.detail_urls) == 2


def test_only_jobs_without_a_description_are_fetched(client: TestClient, monkeypatch) -> None:
    source_id = _register(client, 1)
    first = FakeWorkday(_listing(1))
    _scan(client, monkeypatch, source_id, first)

    second = FakeWorkday(_listing(1, 2))  # job 2 is new
    run = _scan(client, monkeypatch, source_id, second)
    assert run["jobs_new"] == 1
    assert [url.rsplit("_JR", 1)[1] for url in second.detail_urls] == ["2"]


def test_the_per_scan_limit_spreads_the_backfill(client: TestClient, monkeypatch) -> None:
    source_id = _register(client, 1, 2, 3)
    fake = FakeWorkday(_listing(1, 2, 3))

    _scan(client, monkeypatch, source_id, fake, detail_limit=2)
    described = [d for d in _descriptions(client, source_id).values() if d]
    assert len(described) == 2 and len(fake.detail_urls) == 2

    _scan(client, monkeypatch, source_id, fake, detail_limit=2)
    assert all(_descriptions(client, source_id).values())
    assert len(fake.detail_urls) == 3  # only the one still missing was requested

    run = _scan(client, monkeypatch, source_id, fake, detail_limit=0)
    assert run["status"] == "COMPLETED"
    assert len(fake.detail_urls) == 3


def test_failing_details_do_not_fail_the_scan_and_stop_after_three(
    client: TestClient, monkeypatch
) -> None:
    source_id = _register(client, 1, 2, 3, 4, 5)
    fake = FakeWorkday(_listing(1, 2, 3, 4, 5), fail_details=True)

    run = _scan(client, monkeypatch, source_id, fake)
    assert run["status"] == "COMPLETED"
    assert run["jobs_discovered"] == 5
    assert len(fake.detail_urls) == 3  # gave up after three failures in a row
    assert not any(_descriptions(client, source_id).values())


def test_other_adapters_never_make_detail_requests(client: TestClient, monkeypatch) -> None:
    board = json.dumps(
        {
            "jobs": [
                {
                    "id": 7,
                    "title": "Software Engineer 7",
                    "absolute_url": "https://boards.greenhouse.io/acme/jobs/7",
                    "location": {"name": "Pune, India"},
                    "content": "",
                }
            ]
        }
    )
    source = client.post(
        "/api/v1/sources/register",
        json={
            "company_name": "Beta Labs",
            "career_url": "https://job-boards.greenhouse.io/beta",
            "sample_content": board,
        },
    ).json()
    calls: list[str] = []

    async def fetch(url: str, **kwargs) -> SafeFetchResult:
        calls.append(url)
        return SafeFetchResult(url=url, final_url=url, status_code=200, headers={}, text=board)

    monkeypatch.setattr("app.db.repositories.workflows.polite_fetch", fetch)
    client.post(f"/api/v1/discovery/scan-source/{source['id']}")
    assert len(calls) == 1  # the board itself, nothing per job
