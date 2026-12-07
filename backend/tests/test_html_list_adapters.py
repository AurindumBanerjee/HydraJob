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


def test_radancy_parses_html_page_rows() -> None:
    adapter = RadancyAdapter()
    jobs = adapter.parse_listings(_read("html_list_radancy_page.html"), UHG, company_name="UHG")

    assert len(jobs) == 3
    first = jobs[0]
    assert first.title == "Senior Site Reliability Engineer"
    assert first.external_id == "101719652336"
    assert first.url == (
        "https://careers.unitedhealthgroup.com/job/gurgaon/"
        "senior-site-reliability-engineer/34088/101719652336"
    )
    assert first.location == "Gurgaon, Haryana"
    assert first.company == "UHG"
    assert all(job.url.startswith("https://careers.unitedhealthgroup.com/job/") for job in jobs)


def test_radancy_total_and_pages() -> None:
    assert RadancyAdapter.parse_total(_read("html_list_radancy_page.html")) == (197, 14)
    assert RadancyAdapter.parse_total(_read("html_list_radancy_results.json")) == (41, 1)
    assert RadancyAdapter.parse_total("<html></html>") == (None, None)


def test_radancy_parses_json_wrapped_fragment() -> None:
    jobs = RadancyAdapter().parse_listings(
        _read("html_list_radancy_results.json"), "https://careers.blackrock.com/search-jobs/India"
    )

    assert len(jobs) == 3
    assert jobs[0].title == "Vice President, India Payroll"
    assert jobs[0].external_id == "98695872896"
    assert jobs[0].location == "Gurgaon, Haryana"
    assert jobs[0].posted_at == "08/03/2026"
    assert jobs[0].url.startswith("https://careers.blackrock.com/job/gurgaon/")


def test_radancy_location_falls_back_to_url_city() -> None:
    html = '<ul><li><a href="/job/new-delhi/analyst/5/99"><h2>Analyst</h2></a></li></ul>'
    jobs = RadancyAdapter().parse_listings(html, UHG)

    assert [(j.title, j.location, j.external_id) for j in jobs] == [
        ("Analyst", "New Delhi", "99")
    ]


def test_radancy_urls() -> None:
    adapter = RadancyAdapter()
    json_url = adapter.build_json_url(UHG, page=2)
    assert json_url.startswith("https://careers.unitedhealthgroup.com/search-jobs/results?")
    assert "CurrentPage=2" in json_url
    assert "RecordsPerPage=100" in json_url
    assert "Keywords=India" in json_url
    assert "Keywords=data" in adapter.build_json_url(UHG, config={"keywords": "data"})
    assert adapter.build_listing_url(UHG) == UHG
    assert adapter.build_listing_url(UHG, page=3) == UHG + "?p=3"
    assert adapter.build_listing_url(UHG + "?k=x&p=2", page=4) == UHG + "?k=x&p=4"


def test_radancy_can_handle() -> None:
    adapter = RadancyAdapter()
    assert len(RADANCY_HOSTS) == 5
    for host in RADANCY_HOSTS:
        assert adapter.can_handle(f"https://{host}/search-jobs/India")
    assert not adapter.can_handle("https://careers.unitedhealthgroup.com/about")
    assert not adapter.can_handle("https://example.com/search-jobs/India")


def test_radancy_fetch_listings_uses_json_pages_until_total() -> None:
    def handler(url: str) -> tuple[int, str]:
        page = int(url.split("CurrentPage=")[1].split("&")[0])
        count = 3 if page == 1 else 2
        fragment = _radancy_fragment(1 + (page - 1) * 3, count, total=5, pages=2)
        return 200, json.dumps({"results": fragment})

    fetch = FakeFetch(handler)
    jobs = asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch))

    assert [j.external_id for j in jobs] == ["1", "2", "3", "4", "5"]
    assert len(fetch.urls) == 2
    assert all("/search-jobs/results?" in url for url in fetch.urls)


def test_radancy_falls_back_to_html_pages_when_json_missing() -> None:
    def handler(url: str) -> tuple[int, str]:
        if "/search-jobs/results" in url:
            return 404, "not found"
        page = int(url.split("p=")[1]) if "p=" in url else 1
        return 200, _radancy_fragment(1 + (page - 1) * 2, 2, total=4, pages=2)

    fetch = FakeFetch(handler)
    jobs = asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch))

    assert [j.external_id for j in jobs] == ["1", "2", "3", "4"]
    assert fetch.urls[1:] == [UHG, UHG + "?p=2"]


def test_radancy_does_not_work_around_blocks() -> None:
    fetch = FakeFetch(lambda url: (403, "challenge"))
    with pytest.raises(RuntimeError, match="403"):
        asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch))
    assert len(fetch.urls) == 1


def test_radancy_caps_pages() -> None:
    def handler(url: str) -> tuple[int, str]:
        page = int(url.split("CurrentPage=")[1].split("&")[0])
        return 200, json.dumps({"results": _radancy_fragment(page * 10, 2, 10_000, 5000)})

    fetch = FakeFetch(handler)
    jobs = asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch))
    assert len(fetch.urls) == MAX_PAGES == 40
    assert len(jobs) == 2 * 40  # ids page*10 and page*10+1 never overlap

    fetch = FakeFetch(handler)
    asyncio.run(RadancyAdapter().fetch_listings(UHG, fetch, max_pages=3))
    assert len(fetch.urls) == 3


def test_successfactors_parses_exxon_rows() -> None:
    adapter = SuccessFactorsAdapter()
    jobs = adapter.parse_listings(
        _read("html_list_successfactors_exxon.html"), EXXON, company_name="ExxonMobil"
    )

    assert len(jobs) == 3
    first = jobs[0]
    assert first.title == "Data Architect"
    assert first.external_id == "1335515000"
    assert first.url == (
        "https://jobs.exxonmobil.com/ExxonMobil/job/Bengaluru-Data-Architect-KA/1335515000/"
    )
    assert first.location == "Bengaluru, KA, IN"
    assert first.department == "Information technology"
    assert first.posted_at == "Nov 9, 2026"
    assert jobs[2].title == "Bangalore Career Fair 21st & 22nd Nov - Construction Manager"
    assert len({job.external_id for job in jobs}) == 3


def test_successfactors_parses_ey_rows() -> None:
    jobs = SuccessFactorsAdapter().parse_listings(_read("html_list_successfactors_ey.html"), EY)

    assert len(jobs) == 3
    assert jobs[0].title == "Data Governance- Manager"
    assert jobs[0].external_id == "1454246933"
    assert jobs[0].url.startswith("https://careers.ey.com/ey/job/Bengaluru-Data-Governance")
    assert jobs[0].location == "Bengaluru, KA, IN, 560048"
    assert jobs[0].department is None


def test_successfactors_total() -> None:
    assert SuccessFactorsAdapter.parse_total(_read("html_list_successfactors_exxon.html")) == 126
    assert SuccessFactorsAdapter.parse_total(_read("html_list_successfactors_ey.html")) == 2463
    assert SuccessFactorsAdapter.parse_total("<html>none</html>") is None
    label = '<table aria-label="Page 1 of 6, Results 1 to 25 of 1,126">'
    assert SuccessFactorsAdapter.parse_total(label) == 1126


def test_successfactors_paging_urls() -> None:
    adapter = SuccessFactorsAdapter()
    assert adapter.build_listing_url(EXXON) == EXXON
    assert adapter.build_listing_url(EXXON, page=2) == EXXON + "&startrow=25"
    assert adapter.build_listing_url(EXXON + "&startrow=50", page=5) == EXXON + "&startrow=100"
    assert adapter.build_listing_url(EY, page=3, config={"page_size": 10}) == EY + "&startrow=20"


def test_successfactors_can_handle() -> None:
    adapter = SuccessFactorsAdapter()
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


def test_successfactors_fetch_listings_pages_until_total() -> None:
    def handler(url: str) -> tuple[int, str]:
        offset = int(url.split("startrow=")[1]) if "startrow=" in url else 0
        return 200, _sf_page(offset, min(3, 7 - offset), total=7)

    fetch = FakeFetch(handler)
    jobs = asyncio.run(SuccessFactorsAdapter().fetch_listings(EXXON, fetch))

    assert [j.external_id for j in jobs] == [str(n) for n in range(7)]
    assert fetch.urls == [EXXON, EXXON + "&startrow=3", EXXON + "&startrow=6"]
    assert jobs[0].location == "Pune, IN"


def test_successfactors_caps_pages_and_stops_on_empty() -> None:
    def endless(url: str) -> tuple[int, str]:
        offset = int(url.split("startrow=")[1]) if "startrow=" in url else 0
        return 200, _sf_page(offset, 2, total=100_000)

    fetch = FakeFetch(endless)
    jobs = asyncio.run(SuccessFactorsAdapter().fetch_listings(EXXON, fetch))
    assert len(fetch.urls) == MAX_PAGES
    assert len(jobs) == 2 * MAX_PAGES

    fetch = FakeFetch(lambda url: (200, "<html>no results</html>"))
    assert asyncio.run(SuccessFactorsAdapter().fetch_listings(EXXON, fetch)) == []
    assert len(fetch.urls) == 1


def test_successfactors_raises_on_http_error() -> None:
    fetch = FakeFetch(lambda url: (429, "slow down"))
    with pytest.raises(RuntimeError, match="429"):
        asyncio.run(SuccessFactorsAdapter().fetch_listings(EXXON, fetch))
