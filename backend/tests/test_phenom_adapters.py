"""Phenom adapter on trimmed real /widgets payloads and a real posting page (no network)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.services.scraping import SafeFetchResult
from app.services.scraping.adapters import ADAPTER_REGISTRY
from app.services.scraping.phenom_adapters import (
    PHENOM_HOSTS,
    PhenomAdapter,
    slugify_title,
)

FIXTURES = Path(__file__).parent / "fixtures"
MC = "https://careers.mastercard.com/us/en/search-results"
BH = "https://careers.brevanhoward.com/gb/en/search-results"
BCG = "https://careers.bcg.com/global/en/"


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
        self.calls: list[tuple[str, dict]] = []

    async def __call__(self, url: str, **kwargs) -> SafeFetchResult:
        self.calls.append((url, kwargs))
        status, text = self.handler(url, kwargs)
        return _response(text, status)


def _page(start: int, count: int, total: int) -> str:
    jobs = [
        {"jobId": f"R-{n}", "title": f"Role {n}", "cityStateCountry": "Pune, Maharashtra, India"}
        for n in range(start, start + count)
    ]
    return json.dumps({"refineSearch": {"totalHits": total, "data": {"jobs": jobs}}})


def test_registered() -> None:
    assert isinstance(ADAPTER_REGISTRY["phenom"], PhenomAdapter)
    assert PhenomAdapter().can_handle(MC)
    assert PhenomAdapter().can_handle(BCG)
    assert not PhenomAdapter().can_handle("https://example.com/us/en/search-results")
    assert set(PHENOM_HOSTS) == {
        "careers.mastercard.com",
        "careers.brevanhoward.com",
        "careers.bcg.com",
    }


def test_slug_rule() -> None:
    assert slugify_title("Director, Payments Strategy & Execution") == (
        "Director-Payments-Strategy-Execution"
    )
    assert slugify_title("Senior Data Engineer-4") == "Senior-Data-Engineer-4"
    assert slugify_title("2027 Summer Internship Program – Trading, Singapore") == (
        "2027-Summer-Internship-Program-Trading-Singapore"
    )


def test_mastercard_urls_unique_per_job() -> None:
    jobs = PhenomAdapter().parse_listings(
        _read("phenom_widgets_mastercard.json"), MC, company_name="Mastercard"
    )
    assert len(jobs) == 4
    first, second = jobs[0], jobs[1]
    assert first.title == second.title == "Lead Data Engineer"
    assert first.url == "https://careers.mastercard.com/us/en/job/R-292041/Lead-Data-Engineer"
    assert second.url == "https://careers.mastercard.com/us/en/job/R-292042/Lead-Data-Engineer"
    assert len({job.canonical_url for job in jobs}) == 4
    assert first.external_id == "R-292041"
    assert first.company == "Mastercard"
    assert first.location == "Hyderabad, Andhra Pradesh, India"
    assert first.department == "AI & Data"
    assert first.posted_at.startswith("2026-11-30")
    assert first.raw_payload["applyUrl"].startswith("https://mastercard.wd1.myworkdayjobs.com/")
    # Multi-location job lists its extra places.
    singapore = next(j for j in jobs if j.external_id == "R-293075")
    assert singapore.url.endswith("/job/R-293075/Director-Payments-Strategy-Execution")
    assert "(+1 more)" in (singapore.location or "")


def test_brevan_howard_uses_job_seq_no() -> None:
    jobs = PhenomAdapter().parse_listings(_read("phenom_widgets_brevan.json"), BH)
    assert len(jobs) == 3
    assert jobs[0].external_id == "BHABHAGBJR101587EXTERNALENGB"
    assert jobs[0].url == (
        "https://careers.brevanhoward.com/gb/en/job/BHABHAGBJR101587EXTERNALENGB/"
        "2027-Summer-Internship-Program-Trading-Singapore"
    )
    assert any(job.title == "Lead Developer" for job in jobs)


def test_bcg_uses_numeric_job_id() -> None:
    jobs = PhenomAdapter().parse_listings(_read("phenom_widgets_bcg.json"), BCG)
    assert [j.external_id for j in jobs] == ["59993", "60007", "57594"]
    assert jobs[0].url == (
        "https://careers.bcg.com/global/en/job/59993/Senior-Executive-Assistant-Chennai"
    )
    assert jobs[2].url.endswith("/job/57594/PLA-Manager-IT-Consulting")


def test_body_locale_and_country_filter() -> None:
    adapter = PhenomAdapter()
    mc = adapter.build_body(MC, offset=100)
    assert (mc["lang"], mc["country"], mc["from"], mc["size"]) == ("en_us", "us", 100, 100)
    assert mc["selected_fields"] == {"country": ["India"]}
    assert mc["location"] == "India"
    bh = adapter.build_body(BH)
    assert (bh["lang"], bh["country"]) == ("en_gb", "gb")
    assert "selected_fields" not in bh
    assert adapter.build_body(BCG)["lang"] == "en_global"
    assert "selected_fields" not in adapter.build_body(MC, config={"country": None})
    assert adapter.build_body(BH, config={"country": "India"})["location"] == "India"
    assert adapter.build_listing_url(BH) == "https://careers.brevanhoward.com/widgets"


def test_fetch_listings_pages_with_post_until_total() -> None:
    def handler(url: str, kwargs: dict) -> tuple[int, str]:
        offset = kwargs["json_body"]["from"]
        return 200, _page(offset, min(100, 130 - offset), 130)

    fetch = FakeFetch(handler)
    jobs = asyncio.run(PhenomAdapter().fetch_listings(MC, fetch, company_name="Mastercard"))

    assert len(jobs) == 130
    assert len({job.url for job in jobs}) == 130
    assert [kw["json_body"]["from"] for _, kw in fetch.calls] == [0, 100]
    assert all(url == "https://careers.mastercard.com/widgets" for url, _ in fetch.calls)
    assert all(kw["method"] == "POST" for _, kw in fetch.calls)


def test_fetch_listings_stops_on_empty_or_repeated_page() -> None:
    fetch = FakeFetch(lambda url, kwargs: (200, _page(0, 3, 999)))
    jobs = asyncio.run(PhenomAdapter().fetch_listings(MC, fetch))
    assert len(jobs) == 3
    assert len(fetch.calls) == 2  # second page repeats the first, so it stops


def test_fetch_listings_respects_max_pages() -> None:
    fetch = FakeFetch(lambda url, kwargs: (200, _page(kwargs["json_body"]["from"], 100, 900)))
    asyncio.run(PhenomAdapter().fetch_listings(MC, fetch, max_pages=2))
    assert len(fetch.calls) == 2


@pytest.mark.parametrize("status", [403, 429, 500])
def test_blocked_or_failed_listing_raises_without_retry(status: int) -> None:
    fetch = FakeFetch(lambda url, kwargs: (status, ""))
    with pytest.raises(RuntimeError, match=str(status)):
        asyncio.run(PhenomAdapter().fetch_listings(MC, fetch))
    assert len(fetch.calls) == 1


def test_non_json_listing_raises() -> None:
    fetch = FakeFetch(lambda url, kwargs: (200, "<html>blocked</html>"))
    with pytest.raises(RuntimeError, match="JSON"):
        asyncio.run(PhenomAdapter().fetch_listings(MC, fetch))


def test_unknown_host_raises() -> None:
    fetch = FakeFetch(lambda url, kwargs: (200, "{}"))
    with pytest.raises(RuntimeError, match="No phenom"):
        asyncio.run(PhenomAdapter().fetch_listings("https://example.com/us/en/x", fetch))
    assert fetch.calls == []


def test_parse_job_detail_from_ddo() -> None:
    url = "https://careers.mastercard.com/us/en/job/R-292041/Lead-Data-Engineer"
    data = PhenomAdapter().parse_job_detail(
        _read("phenom_job_mastercard.html"), url, company_name="Mastercard"
    )
    assert data.title == "Lead Data Engineer"
    assert data.company == "Mastercard"
    assert data.external_job_id == "R-292041"
    assert data.application_url == url
    assert data.location == "Hyderabad, Andhra Pradesh, India"
    assert "Mastercard powers economies" in (data.description or "")
    assert "<p>" not in (data.description or "")


def test_fetch_description_reads_posting_page() -> None:
    adapter = PhenomAdapter()
    summary = adapter.parse_listings(_read("phenom_widgets_mastercard.json"), MC)[0]
    fetch = FakeFetch(lambda url, kwargs: (200, _read("phenom_job_mastercard.html")))
    text = asyncio.run(adapter.fetch_description(summary, fetch, source_url=MC))

    assert fetch.calls[0][0] == summary.url
    assert text and "Mastercard powers economies" in text

    missing = FakeFetch(lambda url, kwargs: (200, "<html></html>"))
    assert asyncio.run(adapter.fetch_description(summary, missing, source_url=MC)) is None
    gone = FakeFetch(lambda url, kwargs: (404, ""))
    with pytest.raises(RuntimeError, match="404"):
        asyncio.run(adapter.fetch_description(summary, gone, source_url=MC))
