"""Radancy and SuccessFactors HTML-list adapters on trimmed real pages (no network)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.services.scraping import SafeFetchResult
from app.services.scraping.adapters import ADAPTER_REGISTRY
from app.services.scraping.html_list_adapters import (
    MAX_PAGES,
    RADANCY_HOSTS,
    RadancyAdapter,
    SuccessFactorsAdapter,
)

FIXTURES = Path(__file__).parent / "fixtures"
UHG = "https://careers.unitedhealthgroup.com/search-jobs/India/"
EXXON = "https://jobs.exxonmobil.com/search/?q=&locationsearch=India"
EY = "https://careers.ey.com/ey/search/?q=data&locationsearch=India"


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
    """Fake fetch: ``handler(url)`` returns (status, text); every URL is recorded."""

    def __init__(self, handler) -> None:
        self.handler = handler
        self.urls: list[str] = []

    async def __call__(self, url: str, **kwargs) -> SafeFetchResult:
        self.urls.append(url)
        status, text = self.handler(url)
        return _response(text, status)


def _radancy_fragment(start: int, count: int, total: int, pages: int) -> str:
    items = "".join(
        f'<li><a href="/job/pune/role-{n}/1/{n}" data-job-id="{n}"><h2>Role {n}</h2>'
        f'<span class="job-location">Pune, MH</span></a></li>'
        for n in range(start, start + count)
    )
    return (
        f'<section id="search-results" data-total-results="{total}" data-total-pages="{pages}">'
        f'<section id="search-results-list"><ul>{items}</ul></section></section>'
    )


def test_registered_adapters() -> None:
    assert isinstance(ADAPTER_REGISTRY["radancy"], RadancyAdapter)
    assert isinstance(ADAPTER_REGISTRY["successfactors"], SuccessFactorsAdapter)


def test_radancy_parsing() -> None:
    adapter = RadancyAdapter()
    jobs = adapter.parse_listings(_read("html_list_radancy_page.html"), UHG, company_name="UHG")
    assert len(jobs) == 3
    assert jobs[0].title == "Senior Site Reliability Engineer"
    assert jobs[0].external_id == "101719652336"
    assert jobs[0].url == (
        "https://careers.unitedhealthgroup.com/job/gurgaon/"
        "senior-site-reliability-engineer/34088/101719652336"
    )
    assert (jobs[0].location, jobs[0].company) == ("Gurgaon, Haryana", "UHG")

    wrapped = adapter.parse_listings(
        _read("html_list_radancy_results.json"), "https://careers.blackrock.com/search-jobs/India"
    )
    assert len(wrapped) == 3
    assert (wrapped[0].title, wrapped[0].external_id, wrapped[0].posted_at) == (
        "Vice President, India Payroll",
        "98695872896",
        "08/03/2026",
    )

    html = '<ul><li><a href="/job/new-delhi/analyst/5/99"><h2>Analyst</h2></a></li></ul>'
    fallback = adapter.parse_listings(html, UHG)
    assert [(j.title, j.location, j.external_id) for j in fallback] == [
        ("Analyst", "New Delhi", "99")
    ]

    assert adapter.parse_total(_read("html_list_radancy_page.html")) == (197, 14)
    assert adapter.parse_total(_read("html_list_radancy_results.json")) == (41, 1)
    assert adapter.parse_total("<html></html>") == (None, None)


def test_radancy_urls_and_hosts() -> None:
    adapter = RadancyAdapter()
    json_url = adapter.build_json_url(UHG, page=2)
    assert json_url.startswith("https://careers.unitedhealthgroup.com/search-jobs/results?")
    assert "CurrentPage=2" in json_url and "Keywords=India" in json_url
    assert "Keywords=data" in adapter.build_json_url(UHG, config={"keywords": "data"})
    assert adapter.build_listing_url(UHG, page=3) == UHG + "?p=3"
    assert adapter.build_listing_url(UHG + "?k=x&p=2", page=4) == UHG + "?k=x&p=4"
    for host in RADANCY_HOSTS:
        assert adapter.can_handle(f"https://{host}/search-jobs/India")
    assert not adapter.can_handle("https://careers.unitedhealthgroup.com/about")
    assert not adapter.can_handle("https://example.com/search-jobs/India")


def test_radancy_fetch_pages_json_then_html_fallback() -> None:
    def json_pages(url: str) -> tuple[int, str]:
        page = int(url.split("CurrentPage=")[1].split("&")[0])
        fragment = _radancy_fragment(1 + (page - 1) * 3, 3 if page == 1 else 2, total=5, pages=2)
        return 200, json.dumps({"results": fragment})

    fetch = FakeFetch(json_pages)
    jobs = asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch))
    assert [j.external_id for j in jobs] == ["1", "2", "3", "4", "5"]
    assert len(fetch.urls) == 2

    def html_only(url: str) -> tuple[int, str]:
        if "/search-jobs/results" in url:
            return 404, "not found"
        page = int(url.split("p=")[1]) if "p=" in url else 1
        return 200, _radancy_fragment(1 + (page - 1) * 2, 2, total=4, pages=2)

    fetch = FakeFetch(html_only)
    jobs = asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch))
    assert [j.external_id for j in jobs] == ["1", "2", "3", "4"]
    assert fetch.urls[1:] == [UHG, UHG + "?p=2"]


def test_radancy_stops_on_blocks_and_caps_pages() -> None:
    fetch = FakeFetch(lambda url: (403, "challenge"))
    with pytest.raises(RuntimeError, match="403"):
        asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch))
    assert len(fetch.urls) == 1

    def endless(url: str) -> tuple[int, str]:
        page = int(url.split("CurrentPage=")[1].split("&")[0])
        return 200, json.dumps({"results": _radancy_fragment(page * 10, 2, 10_000, 5000)})

    fetch = FakeFetch(endless)
    jobs = asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch))
    assert len(fetch.urls) == MAX_PAGES == 40
    assert len(jobs) == 2 * 40

    fetch = FakeFetch(endless)
    asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch, max_pages=3))
    assert len(fetch.urls) == 3


def test_successfactors_parsing_and_totals() -> None:
    adapter = SuccessFactorsAdapter()
    exxon_page = _read("html_list_successfactors_exxon.html")
    jobs = adapter.parse_listings(exxon_page, EXXON, company_name="ExxonMobil")
    assert len(jobs) == 3
    assert jobs[0].title == "Data Architect"
    assert jobs[0].external_id == "1335515000"
    assert jobs[0].url == (
        "https://jobs.exxonmobil.com/ExxonMobil/job/Bengaluru-Data-Architect-KA/1335515000/"
    )
    assert (jobs[0].location, jobs[0].department) == ("Bengaluru, KA, IN", "Information technology")
    assert jobs[0].posted_at == "Nov 9, 2026"
    assert jobs[2].title == "Bangalore Career Fair 21st & 22nd Nov - Construction Manager"

    ey_page = _read("html_list_successfactors_ey.html")
    ey_jobs = adapter.parse_listings(ey_page, EY)
    assert len(ey_jobs) == 3
    assert ey_jobs[0].location == "Bengaluru, KA, IN, 560048"
    assert ey_jobs[0].department is None

    assert adapter.parse_total(exxon_page) == 126
    assert adapter.parse_total(ey_page) == 2463
    assert adapter.parse_total("<html>none</html>") is None
    assert adapter.parse_total('<table aria-label="Page 1 of 6, Results 1 to 25 of 1,126">') == 1126


def test_successfactors_urls_and_can_handle() -> None:
    adapter = SuccessFactorsAdapter()
    assert adapter.build_listing_url(EXXON, page=2) == EXXON + "&startrow=25"
    assert adapter.build_listing_url(EXXON + "&startrow=50", page=5) == EXXON + "&startrow=100"
    assert adapter.build_listing_url(EY, page=3, config={"page_size": 10}) == EY + "&startrow=20"
    page = _read("html_list_successfactors_exxon.html")
    assert adapter.can_handle(EXXON, page)
    assert not adapter.can_handle(EXXON, "<html>nothing</html>")
    assert not adapter.can_handle("https://jobs.exxonmobil.com/about", page)


def _sf_page(start: int, count: int, total: int) -> str:
    rows = "".join(
        f'<tr class="data-row"><td><a class="jobTitle-link" href="/co/job/x-{n}/{n}/">Job {n}</a>'
        f'</td><td><span class="jobLocation"> Pune, IN </span></td></tr>'
        for n in range(start, start + count)
    )
    return (
        f'<span class="paginationLabel">Results <b>{start + 1} - {start + count}</b> of '
        f"<b>{total}</b></span><table><tbody>{rows}</tbody></table>"
    )


def test_successfactors_fetch_pages_caps_and_errors() -> None:
    def seven(url: str) -> tuple[int, str]:
        offset = int(url.split("startrow=")[1]) if "startrow=" in url else 0
        return 200, _sf_page(offset, min(3, 7 - offset), total=7)

    fetch = FakeFetch(seven)
    jobs = asyncio.run(SuccessFactorsAdapter().fetch_listings(EXXON, fetch))
    assert [j.external_id for j in jobs] == [str(n) for n in range(7)]
    assert fetch.urls == [EXXON, EXXON + "&startrow=3", EXXON + "&startrow=6"]
    assert jobs[0].location == "Pune, IN"

    def endless(url: str) -> tuple[int, str]:
        offset = int(url.split("startrow=")[1]) if "startrow=" in url else 0
        return 200, _sf_page(offset, 2, total=100_000)

    fetch = FakeFetch(endless)
    assert len(asyncio.run(SuccessFactorsAdapter().fetch_listings(EXXON, fetch))) == 2 * MAX_PAGES
    assert len(fetch.urls) == MAX_PAGES

    fetch = FakeFetch(lambda url: (200, "<html>no results</html>"))
    assert asyncio.run(SuccessFactorsAdapter().fetch_listings(EXXON, fetch)) == []
    assert len(fetch.urls) == 1

    fetch = FakeFetch(lambda url: (429, "slow down"))
    with pytest.raises(RuntimeError, match="429"):
        asyncio.run(SuccessFactorsAdapter().fetch_listings(EXXON, fetch))
