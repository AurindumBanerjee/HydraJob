"""JSON-API adapters (Amazon, Atlassian, Jane Street, Optiver, Workday) on real payloads."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.scraping import SafeFetchResult, get_adapter
from app.services.scraping.adapters import inspect_and_recommend_adapter

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _response(payload: object, status: int = 200) -> SafeFetchResult:
    return SafeFetchResult(
        url="https://example.com",
        final_url="https://example.com",
        status_code=status,
        headers={},
        text=json.dumps(payload),
    )


class PagedFetch:
    """Fake fetch that serves a list of payloads in order and records each request."""

    def __init__(self, *payloads: object) -> None:
        self.payloads = list(payloads)
        self.calls: list[dict] = []

    async def __call__(self, url: str, **kwargs) -> SafeFetchResult:
        self.calls.append({"url": url, **kwargs})
        return _response(self.payloads[min(len(self.calls), len(self.payloads)) - 1])


def test_jane_street_maps_offices_and_programs() -> None:
    jobs = get_adapter("json_api").parse_listings(
        _read("real_jane_street.json"),
        "https://www.janestreet.com/join-jane-street/open-roles/",
        company_name="Jane Street",
    )

    assert len(jobs) == 4
    first = jobs[0]
    assert first.url == f"https://www.janestreet.com/join-jane-street/position/{first.external_id}/"
    assert {job.location for job in jobs} <= {
        "New York", "London", "Hong Kong", "Singapore", "Chicago", "Austin",
    }
    assert all("<" not in (job.description or "") for job in jobs)
    assert any("Internship" in (job.employment_type or "") for job in jobs)


def test_amazon_page_maps_qualifications_into_the_description() -> None:
    jobs = get_adapter("json_api").parse_listings(
        _read("real_amazon_page.json"),
        "https://www.amazon.jobs/",
        company_name="Amazon",
    )

    assert len(jobs) == 4
    job = jobs[0]
    assert job.url.startswith("https://www.amazon.jobs/en/jobs/")
    assert job.external_id and job.external_id.isdigit()
    assert job.location and job.location.endswith("IND")
    assert "qualifications" in (job.description or "").lower() or len(job.description or "") > 50
    assert "<br" not in (job.description or "")


def test_atlassian_feed_keeps_every_location_and_portal_link() -> None:
    jobs = get_adapter("json_api").parse_listings(
        _read("real_atlassian.json"),
        "https://www.atlassian.com/company/careers/all-jobs",
        company_name="Atlassian",
    )

    assert len(jobs) == 4
    india = [job for job in jobs if "India" in (job.location or "")]
    assert india
    assert "Bengaluru" in india[0].location
    assert all(job.url.startswith("https://") for job in jobs)
    assert all(job.description for job in jobs)


def test_optiver_jobs_resolve_to_absolute_urls_with_city() -> None:
    jobs = get_adapter("json_api").parse_listings(
        _read("real_optiver_mumbai.json"),
        "https://optiver.com/working-at-optiver/career-opportunities/",
        company_name="Optiver",
    )

    assert len(jobs) == 3
    assert all(job.url.startswith("https://www.optiver.com/join-us/jobs/") for job in jobs)
    assert {job.location for job in jobs} == {"Mumbai"}


def test_workday_multi_location_postings_get_a_readable_primary_location() -> None:
    url = "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
    jobs = get_adapter("workday").parse_listings(
        _read("real_workday_nvidia.json"), url, company_name="NVIDIA"
    )

    by_title = {job.title: job for job in jobs}
    assert len(jobs) == 5
    assert by_title["Research Scientist - Nemotron India"].location == "India, Bengaluru (+2 more)"
    assert by_title["System Specialist - Trade Compliance"].location == "India, Pune"
    first = jobs[0]
    assert first.external_id and first.external_id.startswith("JR")
    assert first.url.startswith(
        "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/India-Bengaluru/"
    )


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite", "workday"),
        ("https://adobe.wd5.myworkdayjobs.com/en-US/external_experienced", "workday"),
        ("https://www.janestreet.com/join-jane-street/open-roles/", "json_api"),
        ("https://www.amazon.jobs/", "json_api"),
        ("https://optiver.com/working-at-optiver/career-opportunities/", "json_api"),
        ("https://job-boards.greenhouse.io/anthropic", "greenhouse"),
    ],
)
def test_urls_are_routed_to_the_right_adapter(url: str, expected: str) -> None:
    result = inspect_and_recommend_adapter(url)
    assert result.recommended_adapter == expected
    assert result.status == "READY"


async def test_workday_posts_pages_of_twenty_until_total_is_reached() -> None:
    def page(count: int, total: int) -> dict:
        return {
            "total": total,
            "jobPostings": [
                {
                    "title": f"Job {i}",
                    "externalPath": f"/job/India-Pune/Job-{i}_JR{i}",
                    "locationsText": "India, Pune",
                    "bulletFields": [f"JR{i}"],
                }
                for i in range(count)
            ],
        }

    first, second = page(20, 25), page(5, 0)  # Workday reports total=0 after page 1
    second["jobPostings"] = [
        {**job, "title": f"Later {n}", "bulletFields": [f"JR9{n}"]}
        for n, job in enumerate(second["jobPostings"])
    ]
    fetch = PagedFetch(first, second)

    jobs = await get_adapter("workday").fetch_listings(
        "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite",
        fetch,
        company_name="NVIDIA",
    )

    assert len(jobs) == 25
    assert len(fetch.calls) == 2
    assert fetch.calls[0]["method"] == "POST"
    assert fetch.calls[0]["url"].endswith("/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs")
    assert fetch.calls[0]["json_body"] == {
        "appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "India",
    }
    assert fetch.calls[1]["json_body"]["offset"] == 20


async def test_amazon_pages_by_offset_and_stops_at_hits() -> None:
    template = json.loads(_read("real_amazon_page.json"))

    def page(start: int, count: int) -> dict:
        jobs = [
            {
                **template["jobs"][0],
                "id_icims": str(start + i),
                "job_path": f"/en/jobs/{start + i}/x",
            }
            for i in range(count)
        ]
        return {"hits": 130, "jobs": jobs}

    fetch = PagedFetch(page(0, 100), page(100, 30))
    jobs = await get_adapter("json_api").fetch_listings(
        "https://www.amazon.jobs/", fetch, company_name="Amazon"
    )

    assert len(jobs) == 130
    assert "offset=0" in fetch.calls[0]["url"] and "result_limit=100" in fetch.calls[0]["url"]
    assert "offset=100" in fetch.calls[1]["url"]


async def test_max_pages_limits_a_trial_run() -> None:
    template = json.loads(_read("real_amazon_page.json"))
    full_page = {"hits": 5000, "jobs": [dict(template["jobs"][0], id_icims=str(i),
                 job_path=f"/en/jobs/{i}/x") for i in range(100)]}
    fetch = PagedFetch(full_page)

    jobs = await get_adapter("json_api").fetch_listings(
        "https://www.amazon.jobs/", fetch, max_pages=1
    )

    assert len(fetch.calls) == 1
    assert len(jobs) == 100


async def test_http_errors_and_non_json_fail_loudly() -> None:
    adapter = get_adapter("workday")
    url = "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"

    async def forbidden(_url: str, **_kw) -> SafeFetchResult:
        return _response({}, status=403)

    async def html(_url: str, **_kw) -> SafeFetchResult:
        return SafeFetchResult(url=_url, final_url=_url, status_code=200, headers={}, text="<html>")

    with pytest.raises(RuntimeError, match="HTTP 403"):
        await adapter.fetch_listings(url, forbidden)
    with pytest.raises(RuntimeError, match="did not return JSON"):
        await adapter.fetch_listings(url, html)


WORKDAY_SOURCE = "https://salesforce.wd12.myworkdayjobs.com/External_Career_Site"
WORKDAY_POSTING = {
    "title": "Software Engineering, MTS (Backend)",
    "externalPath": "/job/India---Hyderabad/Software-Engineering--MTS--Backend-_JR350272",
    "locationsText": "India - Hyderabad",
    "bulletFields": ["JR350272"],
}


def _workday_summary(posting: dict = WORKDAY_POSTING):
    listing = json.dumps({"total": 1, "jobPostings": [posting]})
    jobs = get_adapter("workday").parse_listings(listing, WORKDAY_SOURCE, company_name="Salesforce")
    return jobs[0]


@pytest.mark.asyncio
async def test_workday_description_comes_from_the_postings_own_json() -> None:
    html = "<p>Build <b>Python</b> services.</p><ul><li>3+ years</li></ul>"
    fetch = PagedFetch({"jobPostingInfo": {"jobDescription": html}})
    text = await get_adapter("workday").fetch_description(
        _workday_summary(), fetch, source_url=WORKDAY_SOURCE
    )
    assert fetch.calls[0]["url"] == (
        "https://salesforce.wd12.myworkdayjobs.com/wday/cxs/salesforce/External_Career_Site"
        "/job/India---Hyderabad/Software-Engineering--MTS--Backend-_JR350272"
    )
    assert "Build Python services." in text
    assert "3+ years" in text and "<" not in text


@pytest.mark.asyncio
async def test_workday_description_is_none_without_text_or_a_job_path() -> None:
    adapter = get_adapter("workday")
    empty = PagedFetch({"jobPostingInfo": {"jobDescription": ""}})
    summary = _workday_summary()
    assert await adapter.fetch_description(summary, empty, source_url=WORKDAY_SOURCE) is None

    odd = _workday_summary({**WORKDAY_POSTING, "externalPath": "/somewhere/else"})
    never = PagedFetch({})
    assert await adapter.fetch_description(odd, never, source_url=WORKDAY_SOURCE) is None
    assert never.calls == []


@pytest.mark.asyncio
async def test_workday_description_raises_on_http_errors() -> None:
    async def failing(url: str, **kwargs):
        return _response({}, status=429)

    with pytest.raises(RuntimeError, match="429"):
        await get_adapter("workday").fetch_description(
            _workday_summary(), failing, source_url=WORKDAY_SOURCE
        )


def test_only_known_adapters_ask_for_descriptions() -> None:
    from app.services.scraping.adapters import ADAPTER_REGISTRY

    wanting = {name for name, adapter in ADAPTER_REGISTRY.items() if adapter.fetches_descriptions}
    assert wanting == {"workday", "phenom", "ripplehire", "sap_careers", "standard_chartered"}
