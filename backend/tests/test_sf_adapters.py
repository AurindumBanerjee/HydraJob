"""SAP and Standard Chartered SuccessFactors adapters on trimmed real pages (no network)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.services.scraping import SafeFetchResult
from app.services.scraping.adapters import ADAPTER_REGISTRY
from app.services.scraping.sf_adapters import (
    SapCareersAdapter,
    StandardCharteredAdapter,
)

FIXTURES = Path(__file__).parent / "fixtures"
SAP = "https://jobs.sap.com/en/jobs/?country=India"
SC = "https://jobs.standardchartered.com/"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _response(text: str, status: int = 200) -> SafeFetchResult:
    return SafeFetchResult(
        url="https://example.com",
        final_url="https://example.com",
        status_code=status,
        headers={},
        text=text,
    )


class FakeFetch:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.urls: list[str] = []

    async def __call__(self, url: str, **kwargs) -> SafeFetchResult:
        self.urls.append(url)
        status, text = self.handler(url)
        return _response(text, status)


# ------------------------------------------------------------------------------- SAP


def test_sap_registered_and_pinned() -> None:
    adapter = ADAPTER_REGISTRY["sap_careers"]
    assert isinstance(adapter, SapCareersAdapter)
    assert adapter.pinned and adapter.fetches_descriptions
    assert adapter.can_handle(SAP)
    assert not adapter.can_handle("https://jobs.exxonmobil.com/search/")


def test_sap_parse_listings() -> None:
    jobs = SapCareersAdapter().parse_listings(
        _read("sf_sap_jobs_page.html"), SAP, company_name="SAP"
    )
    assert len(jobs) == 4
    first = jobs[0]
    assert first.title == "Senior Data and Applied Scientist"
    assert first.external_id == "744000165692912"
    assert first.url == (
        "https://jobs.sap.com/en/jobs/744000165692912/senior-data-and-applied-scientist/"
    )
    assert first.location == "Bengaluru, India"
    assert first.department == "Administrative"
    assert first.workplace_type == "Hybrid"
    assert first.employment_type == "Full-time"
    assert first.posted_at.startswith("2026-")
    assert first.company == "SAP"
    assert jobs[3].title == 'Associate "Cloud" Consultant & Architect'


def test_sap_totals_and_empty() -> None:
    adapter = SapCareersAdapter()
    assert adapter.parse_totals(_read("sf_sap_jobs_page.html")) == (61, 6)
    assert adapter.parse_listings("<html></html>", SAP) == []
    assert adapter.parse_totals("<html></html>") == (None, None)


def test_sap_urls() -> None:
    adapter = SapCareersAdapter()
    assert adapter.build_listing_url(SAP) == SAP
    assert adapter.build_listing_url(SAP, page=3) == f"{SAP}&page=3"
    # Old-style URL is rewritten; the robots-disallowed q param is never sent.
    old = "https://jobs.sap.com/search/?q=&locationsearch=India"
    assert adapter.build_listing_url(old) == SAP
    assert "q=" not in adapter.build_listing_url(
        "https://jobs.sap.com/search/?q=ai&locationsearch=India"
    )
    assert (
        adapter.build_listing_url("https://jobs.sap.com/en/jobs/", config={"country": "India"})
        == SAP
    )


def test_sap_fetch_listings_pages_until_total_pages() -> None:
    page = _read("sf_sap_jobs_page.html")
    seen = []

    def handler(url: str):
        seen.append(url)
        # Distinct ids per page so paging does not stop on duplicates.
        n = len(seen)
        return 200, page.replace("7440001650", f"7440001{n}50").replace("744000165", f"74400{n}165")

    fetch = FakeFetch(handler)
    jobs = asyncio.run(SapCareersAdapter().fetch_listings(SAP, fetch, max_pages=3))
    assert len(fetch.urls) == 3
    assert fetch.urls[1].endswith("&page=2")
    assert len(jobs) == 12


def test_sap_stops_on_repeated_page_and_filters_locations() -> None:
    page = _read("sf_sap_jobs_page.html")
    fetch = FakeFetch(lambda url: (200, page))
    jobs = asyncio.run(SapCareersAdapter().fetch_listings(SAP, fetch))
    assert len(fetch.urls) == 2  # second page adds nothing new
    assert len(jobs) == 4
    fetch = FakeFetch(lambda url: (200, page))
    jobs = asyncio.run(
        SapCareersAdapter().fetch_listings(SAP, fetch, config={"location_contains": "Bangalore"})
    )
    assert jobs and all(j.location == "Bangalore, India" for j in jobs)
    assert len(jobs) < 4


@pytest.mark.parametrize("status", [403, 429, 500])
def test_sap_http_errors_raise(status: int) -> None:
    fetch = FakeFetch(lambda url: (status, ""))
    with pytest.raises(RuntimeError, match=str(status)):
        asyncio.run(SapCareersAdapter().fetch_listings(SAP, fetch))
    assert len(fetch.urls) == 1


def test_sap_fetch_description_from_json_ld() -> None:
    adapter = SapCareersAdapter()
    summary = adapter.parse_listings(_read("sf_sap_jobs_page.html"), SAP)[0]
    fetch = FakeFetch(lambda url: (200, _read("sf_sap_job.html")))
    text = asyncio.run(adapter.fetch_description(summary, fetch, source_url=SAP))
    assert fetch.urls == [summary.url]
    assert text and "architect end-to-end solutions" in text
    assert "<h3>" not in text


def test_sap_fetch_description_error_raises() -> None:
    adapter = SapCareersAdapter()
    summary = adapter.parse_listings(_read("sf_sap_jobs_page.html"), SAP)[0]
    with pytest.raises(RuntimeError, match="403"):
        asyncio.run(
            adapter.fetch_description(summary, FakeFetch(lambda u: (403, "")), source_url=SAP)
        )


# --------------------------------------------------------------------- Standard Chartered


def test_sc_registered_and_pinned() -> None:
    adapter = ADAPTER_REGISTRY["standard_chartered"]
    assert isinstance(adapter, StandardCharteredAdapter)
    assert adapter.pinned and adapter.fetches_descriptions
    assert adapter.can_handle(SC)
    assert adapter.sitemap_url(
        "https://jobs.standardchartered.com/search/?q=&locationsearch=India"
    ) == ("https://jobs.standardchartered.com/sitemap.xml")


def test_sc_parse_listings_keeps_only_india() -> None:
    jobs = StandardCharteredAdapter().parse_listings(
        _read("sf_sc_sitemap.xml"), SC, company_name="Standard Chartered"
    )
    assert [j.external_id for j in jobs] == [
        "1357916057",
        "1360585857",
        "1378179757",
        "1379138857",
        "1378756057",
        "1378925857",
    ]
    first = jobs[0]
    assert first.title == "Vice President, Deal Advisory & Research COE"
    assert first.location == "Bangalore, India"
    assert first.url == (
        "https://jobs.standardchartered.com/job/Bangalore-Vice-President%2C-Deal-Advisory-&-Research-COE/1357916057/"
    )
    assert first.posted_at == "2026-12-05"
    assert first.company == "Standard Chartered"
    delhi = jobs[4]
    assert delhi.location == "New Delhi, India"
    assert delhi.title == "Portfolio Manager Branch"


def test_sc_cities_config_and_dedup() -> None:
    adapter = StandardCharteredAdapter()
    jobs = adapter.parse_listings(_read("sf_sc_sitemap.xml"), SC, config={"cities": ["Singapore"]})
    assert [j.location for j in jobs] == ["Singapore, India"]
    assert adapter.parse_listings("<urlset></urlset>", SC) == []


def test_sc_fetch_listings_single_request_and_cap() -> None:
    fetch = FakeFetch(lambda url: (200, _read("sf_sc_sitemap.xml")))
    jobs = asyncio.run(StandardCharteredAdapter().fetch_listings(SC, fetch))
    assert fetch.urls == ["https://jobs.standardchartered.com/sitemap.xml"]
    assert len(jobs) == 6
    fetch = FakeFetch(lambda url: (200, _read("sf_sc_sitemap.xml")))
    capped = asyncio.run(
        StandardCharteredAdapter().fetch_listings(SC, fetch, config={"max_jobs": 2})
    )
    assert len(capped) == 2


@pytest.mark.parametrize("status", [403, 429, 503])
def test_sc_sitemap_errors_raise(status: int) -> None:
    fetch = FakeFetch(lambda url: (status, ""))
    with pytest.raises(RuntimeError, match=str(status)):
        asyncio.run(StandardCharteredAdapter().fetch_listings(SC, fetch))


def test_sc_parse_job_detail_microdata() -> None:
    data = StandardCharteredAdapter().parse_job_detail(
        _read("sf_sc_job.html"),
        "https://jobs.standardchartered.com/job/x/1/",
        company_name="Standard Chartered",
    )
    assert data.title == "Vice President, Deal Advisory & Research COE"
    assert data.location == "Bangalore, IND"
    assert data.external_job_id == "52399"
    assert data.company == "Standard Chartered"
    assert data.description
    assert "M&A COE hub in Bangalore" in data.description
    assert "Python and SQL skills" in data.description
    assert "itemprop" not in data.description and "<" not in data.description


def test_sc_fetch_description_one_request() -> None:
    adapter = StandardCharteredAdapter()
    summary = adapter.parse_listings(_read("sf_sc_sitemap.xml"), SC)[0]
    fetch = FakeFetch(lambda url: (200, _read("sf_sc_job.html")))
    text = asyncio.run(adapter.fetch_description(summary, fetch, source_url=SC))
    assert fetch.urls == [summary.url]
    assert text and "corporate finance advisory" in text
