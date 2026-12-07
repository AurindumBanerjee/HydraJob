"""PhonePe and Swiggy JSON-feed adapters on trimmed real feeds (no network)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.services.scraping import SafeFetchResult
from app.services.scraping.adapters import ADAPTER_REGISTRY
from app.services.scraping.js_app_adapters import (
    PHONEPE_FEED_URL,
    SWIGGY_FEED_URL,
    PhonePeAdapter,
    SwiggyAdapter,
)

FIXTURES = Path(__file__).parent / "fixtures"
PHONEPE = "https://www.phonepe.com/careers/job-openings/"
SWIGGY = "https://careers.swiggy.in/explore-jobs"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeFetch:
    def __init__(self, status: int, text: str) -> None:
        self.status, self.text = status, text
        self.urls: list[str] = []

    async def __call__(self, url: str, **kwargs) -> SafeFetchResult:
        self.urls.append(url)
        return SafeFetchResult(
            url=url, final_url=url, status_code=self.status, headers={}, text=self.text
        )


def test_registered_and_can_handle() -> None:
    assert isinstance(ADAPTER_REGISTRY["phonepe"], PhonePeAdapter)
    assert isinstance(ADAPTER_REGISTRY["swiggy"], SwiggyAdapter)
    assert ADAPTER_REGISTRY["phonepe"].can_handle(PHONEPE)
    assert not ADAPTER_REGISTRY["phonepe"].can_handle(SWIGGY)
    assert ADAPTER_REGISTRY["swiggy"].can_handle("https://careers.swiggy.in")


def test_phonepe_keeps_only_public_deduplicated_rows() -> None:
    jobs = PhonePeAdapter().parse_listings(
        _read("jsapp_phonepe_latest.json"), PHONEPE, company_name="PhonePe"
    )

    assert [j.title for j in jobs] == [
        "CCM - Tirupati",
        "Claims Executive",
        "Talent Acquisition Lead",
    ]
    first = jobs[0]
    assert first.external_id == "1000000000001173"
    assert (
        first.url == "https://jobs.smartrecruiters.com/PHONEPELIMITED/1000000000001173-ccm-tirupati"
    )
    assert first.location == "Tirupati"
    assert first.department == "Lending Business"
    assert first.employment_type == "Full-time"
    assert first.company == "PhonePe"
    assert first.posted_at == "2026-08-31"
    assert jobs[1].employment_type == "Contract"


@pytest.mark.parametrize("content", ["", "not json", "[]", '{"results": null}', '{"x": 1}'])
def test_phonepe_bad_payloads_give_no_jobs(content: str) -> None:
    assert PhonePeAdapter().parse_listings(content, PHONEPE) == []


def test_phonepe_fetch_uses_feed_url() -> None:
    fetch = FakeFetch(200, _read("jsapp_phonepe_latest.json"))
    jobs = asyncio.run(PhonePeAdapter().fetch_listings(PHONEPE, fetch))
    assert fetch.urls == [PHONEPE_FEED_URL]
    assert len(jobs) == 3


@pytest.mark.parametrize("status", [403, 429, 500])
def test_phonepe_http_error_raises(status: int) -> None:
    with pytest.raises(RuntimeError, match=str(status)):
        asyncio.run(PhonePeAdapter().fetch_listings(PHONEPE, FakeFetch(status, "")))


def test_swiggy_parses_feed_and_strips_tracking_query() -> None:
    jobs = SwiggyAdapter().parse_listings(
        _read("jsapp_swiggy_jobs.json"), SWIGGY, company_name="Swiggy"
    )

    assert len(jobs) == 6
    first = jobs[0]
    assert first.title == "Senior Product Designer"
    assert first.url == (
        "https://jobs.smartrecruiters.com/SWIGGY/6000000001633445-senior-product-designer"
    )
    assert first.external_id == "6000000001633445"
    assert first.location == "Bengaluru, India"
    assert first.department == "Technology"
    assert first.employment_type == "Permanent"
    assert first.company == "Swiggy"
    assert first.posted_at == "2026-12-07"
    assert all("trid" not in j.url for j in jobs)


@pytest.mark.parametrize("content", ["", "nope", "{}", '{"jobs": "x"}'])
def test_swiggy_bad_payloads_give_no_jobs(content: str) -> None:
    assert SwiggyAdapter().parse_listings(content, SWIGGY) == []


def test_swiggy_fetch_uses_feed_url_and_raises_on_error() -> None:
    fetch = FakeFetch(200, _read("jsapp_swiggy_jobs.json"))
    assert len(asyncio.run(SwiggyAdapter().fetch_listings(SWIGGY, fetch))) == 6
    assert fetch.urls == [SWIGGY_FEED_URL]
    with pytest.raises(RuntimeError, match="429"):
        asyncio.run(SwiggyAdapter().fetch_listings(SWIGGY, FakeFetch(429, "")))
