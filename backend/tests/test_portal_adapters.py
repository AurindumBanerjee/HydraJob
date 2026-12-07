"""RippleHire adapter on trimmed real API responses (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from app.services.scraping import SafeFetchResult
from app.services.scraping.adapters import ADAPTER_REGISTRY
from app.services.scraping.portal_adapters import RippleHireAdapter

FIXTURES = Path(__file__).parent / "fixtures"
TREDENCE = "https://tredence.ripplehire.com/candidate/?token=rzuz0vttMaz0VxxVzDiY&source=CAREERSITE#list"
HDFC = "https://hdfcbank.ripplehire.com/candidate/careers"
HDFC_FINAL = "https://hdfcbank.ripplehire.com/candidate/?token=pvB5iAMcmu4ydUh2IW2O&source=CAREERSITE"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _response(
    text: str, status: int = 200, final_url: str = "https://example.com"
) -> SafeFetchResult:
    return SafeFetchResult(
        url=final_url, final_url=final_url, status_code=status, headers={}, text=text
    )


class FakeFetch:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.urls: list[str] = []

    async def __call__(self, url: str, **kwargs) -> SafeFetchResult:
        self.urls.append(url)
        status, text, final = self.handler(url)
        return _response(text, status, final or url)


def _rows(start: int, count: int) -> list[dict]:
    return [
        {"jobSeq": str(n), "jobTitle": f"Role {n}", "locations": "Pune", "jobDesc": None}
        for n in range(start, start + count)
    ]


def test_registered_and_can_handle() -> None:
    adapter = ADAPTER_REGISTRY["ripplehire"]
    assert isinstance(adapter, RippleHireAdapter)
    assert adapter.can_handle(TREDENCE)
    assert adapter.can_handle(HDFC)
    assert not adapter.can_handle("https://example.com/candidate/")


def test_parse_listings_real_rows() -> None:
    jobs = RippleHireAdapter().parse_listings(
        _read("portal_ripplehire_search.json"), TREDENCE, company_name="Tredence"
    )

    assert len(jobs) == 3
    first = jobs[0]
    assert first.title == "Information Security Engineer_ GRC"
    assert first.external_id == "928372"
    assert first.location == "Bangalore"
    assert first.company == "Tredence"
    assert first.url == (
        "https://tredence.ripplehire.com/candidate/"
        "?token=rzuz0vttMaz0VxxVzDiY&source=CAREERSITE#detail/job/928372"
    )
    assert len({j.canonical_url for j in jobs}) == 3
    assert "#" not in first.canonical_url
    assert first.description is None


def test_parse_listings_bare_page_list_and_location_fallback() -> None:
    adapter = RippleHireAdapter()
    jobs = adapter.parse_listings(_read("portal_ripplehire_page.json"), TREDENCE)
    assert [j.external_id for j in jobs] == ["923128", "922257"]

    hdfc = adapter.parse_listings(_read("portal_ripplehire_hdfc.json"), HDFC_FINAL)
    assert hdfc[0].location == "Mumbai"
    assert adapter.parse_listings("not json", TREDENCE) == []


def test_parse_total_and_job_detail() -> None:
    adapter = RippleHireAdapter()
    assert adapter.parse_total(_read("portal_ripplehire_search.json")) == 66
    assert adapter.parse_total(_read("portal_ripplehire_page.json")) is None

    data = adapter.parse_job_detail(_read("portal_ripplehire_detail.json"), TREDENCE)
    assert data.title == "Scrum Master"
    assert data.company == "Tredence"
    assert data.external_job_id == "923128"
    assert data.description and "scrum" in data.description.lower()
    assert "<p>" not in data.description


def test_listing_urls() -> None:
    adapter = RippleHireAdapter()
    first = urlsplit(adapter.build_listing_url(TREDENCE))
    assert first.path == "/candidate/candidatejobsearch"
    params = json.loads(parse_qs(first.query)["careerSiteUrlParams"][0])
    assert params == {
        "page": 0,
        "search": "*:*",
        "token": "rzuz0vttMaz0VxxVzDiY",
        "source": "CAREERSITE",
        "pagesize": 100,
    }

    later = urlsplit(adapter.build_listing_url(TREDENCE, page=3, config={"page_size": 50}))
    assert later.path == "/candidate/candidatejobsearchpage"
    params = json.loads(parse_qs(later.query)["careerSiteUrlParams"][0])
    assert (params["page"], params["pagesize"]) == (2, 50)


async def test_fetch_listings_pages_until_total() -> None:
    def handler(url: str):
        path = urlsplit(url).path
        params = json.loads(parse_qs(urlsplit(url).query)["careerSiteUrlParams"][0])
        if path.endswith("candidatejobsearch"):
            body = {"totalJobCount": 5, "jobVoList": _rows(1, 2)}
        else:
            body = _rows(1 + params["page"] * 2, 2 if params["page"] < 2 else 1)
        return 200, json.dumps(body), None

    fetch = FakeFetch(handler)
    jobs = await RippleHireAdapter().fetch_listings(
        TREDENCE, fetch, company_name="Tredence", config={"page_size": 2}
    )

    assert [j.external_id for j in jobs] == ["1", "2", "3", "4", "5"]
    assert len(fetch.urls) == 3


async def test_fetch_listings_respects_max_pages_and_stops_on_repeat() -> None:
    def handler(url: str):
        if urlsplit(url).path.endswith("candidatejobsearch"):
            return 200, json.dumps({"totalJobCount": 999, "jobVoList": _rows(1, 2)}), None
        return 200, json.dumps(_rows(1, 2)), None  # repeats page one: no new jobs

    fetch = FakeFetch(handler)
    jobs = await RippleHireAdapter().fetch_listings(TREDENCE, fetch, max_pages=5)
    assert len(jobs) == 2
    assert len(fetch.urls) == 2


async def test_fetch_listings_resolves_token_from_redirect() -> None:
    def handler(url: str):
        if "candidatejobsearch" not in url:
            return 200, "<html></html>", HDFC_FINAL
        return 200, _read("portal_ripplehire_hdfc.json"), None

    fetch = FakeFetch(handler)
    jobs = await RippleHireAdapter().fetch_listings(HDFC, fetch, company_name="HDFC Bank")

    assert fetch.urls[0] == HDFC
    assert "pvB5iAMcmu4ydUh2IW2O" in fetch.urls[1]
    assert jobs[0].url.startswith(
        "https://hdfcbank.ripplehire.com/candidate/?token=pvB5iAMcmu4ydUh2IW2O&source=CAREERSITE#"
    )


async def test_fetch_listings_blocked_raises() -> None:
    fetch = FakeFetch(lambda url: (429, "", None))
    with pytest.raises(RuntimeError, match="429"):
        await RippleHireAdapter().fetch_listings(TREDENCE, fetch)


async def test_fetch_description_uses_detail_endpoint() -> None:
    adapter = RippleHireAdapter()
    jobs = adapter.parse_listings(_read("portal_ripplehire_search.json"), TREDENCE)
    fetch = FakeFetch(lambda url: (200, _read("portal_ripplehire_detail.json"), None))

    text = await adapter.fetch_description(jobs[0], fetch, source_url=TREDENCE)

    assert text and "Scrum" in text
    query = parse_qs(urlsplit(fetch.urls[0]).query)
    assert urlsplit(fetch.urls[0]).path == "/candidate/candidatejobdetail"
    assert query["jobSeq"] == ["928372"]
    assert query["token"] == ["rzuz0vttMaz0VxxVzDiY"]
