"""Avature adapter on trimmed real Deloitte and Two Sigma list pages (no network)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.services.scraping import SafeFetchResult
from app.services.scraping.adapters import ADAPTER_REGISTRY
from app.services.scraping.avature_adapters import AvatureAdapter, is_india_location

FIXTURES = Path(__file__).parent / "fixtures"
DELOITTE = "https://apply.deloitte.com/en_US/careers/SearchJobs/India"
TWOSIGMA = "https://careers.twosigma.com/careers/OpenRoles"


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


def _page(rows: list[tuple[int, str]], next_url: str | None) -> str:
    arts = "".join(
        f'<article class="article--result "><div class="article__header__text">'
        f'<h3><a href="https://x.test/careers/JobDetail/Role-{n}/{n}">Role {n}</a></h3>'
        f'<div class="article__header__text__subtitle"><span>Firm</span> | '
        f"<span>{loc}</span></div></div></article>"
        for n, loc in rows
    )
    nxt = (
        f'<a class="list-controls__pagination__item paginationNextLink" href="{next_url}">Next</a>'
        if next_url
        else ""
    )
    return f"<html><body>{nxt}{arts}</body></html>"


def test_registered() -> None:
    assert isinstance(ADAPTER_REGISTRY["avature"], AvatureAdapter)
    adapter = AvatureAdapter()
    assert adapter.can_handle(DELOITTE) and adapter.can_handle(TWOSIGMA)
    assert not adapter.can_handle("https://example.com/careers")


def test_deloitte_rows_and_total() -> None:
    adapter = AvatureAdapter()
    html = _read("avature_deloitte_search.html")
    assert adapter.parse_total(html) == 598
    jobs = adapter.parse_listings(html, DELOITTE, company_name="Deloitte", india_only=False)
    assert len(jobs) == 4
    assert jobs[0].title == "Cyber Advanced Threat Response & Forensics Consultant"
    assert jobs[0].external_id == "352373"
    assert jobs[0].location == "Multiple Locations"
    assert jobs[0].company == "Deloitte"
    # Default India filter drops "Multiple Locations" rows.
    assert adapter.parse_listings(html, DELOITTE) == []
    assert len(adapter.parse_listings(html, DELOITTE, keep_unknown_location=True)) == 4


def test_deloitte_next_link() -> None:
    nxt = AvatureAdapter.parse_next_url(_read("avature_deloitte_search.html"), DELOITTE)
    assert nxt == (
        "https://apply.deloitte.com/en_US/careers/SearchJobs/India/"
        "?jobRecordsPerPage=10&jobOffset=10"
    )


def test_twosigma_rows_and_next_link() -> None:
    adapter = AvatureAdapter()
    html = _read("avature_twosigma_openroles.html")
    jobs = adapter.parse_listings(html, TWOSIGMA, india_only=False)
    assert len(jobs) == 4
    assert jobs[0].title == "AI Fluency: Program Manager"
    assert jobs[0].location == "United States - NY New York"
    assert jobs[0].url.startswith("https://careers.twosigma.com/careers/JobDetail/")
    assert adapter.parse_listings(html, TWOSIGMA) == []
    assert AvatureAdapter.parse_next_url(html, TWOSIGMA).endswith("jobOffset=10")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("India - Hyderabad", True),
        ("Bengaluru", True),
        ("United States - NY New York", False),
        ("Multiple Locations", False),
        (None, False),
    ],
)
def test_is_india_location(text: str | None, expected: bool) -> None:
    assert is_india_location(text) is expected


def test_fetch_follows_next_links_and_filters_india() -> None:
    pages = {
        "https://x.test/list": _page(
            [(1, "Mumbai"), (2, "New York")], "https://x.test/list?jobOffset=2"
        ),
        "https://x.test/list?jobOffset=2": _page(
            [(3, "India - Pune"), (1, "Mumbai")], "https://x.test/list?jobOffset=4"
        ),
        "https://x.test/list?jobOffset=4": _page([(4, "Hyderabad")], None),
    }
    fetch = FakeFetch(lambda url: (200, pages[url]))
    jobs = asyncio.run(AvatureAdapter().fetch_listings("https://x.test/list", fetch))
    assert [j.external_id for j in jobs] == ["1", "3", "4"]
    assert len(fetch.urls) == 3


def test_fetch_respects_max_pages_and_raises_on_block() -> None:
    page = _page([(1, "Pune")], "https://x.test/list?jobOffset=1")
    fetch = FakeFetch(lambda url: (200, page))
    asyncio.run(AvatureAdapter().fetch_listings("https://x.test/list", fetch, max_pages=1))
    assert len(fetch.urls) == 1
    blocked = FakeFetch(lambda url: (429, ""))
    with pytest.raises(RuntimeError, match="429"):
        asyncio.run(AvatureAdapter().fetch_listings("https://x.test/list", blocked))


def test_fetch_stops_on_repeated_page() -> None:
    page = _page([(1, "Pune")], "https://x.test/list")
    fetch = FakeFetch(lambda url: (200, page))
    jobs = asyncio.run(AvatureAdapter().fetch_listings("https://x.test/list", fetch))
    assert len(jobs) == 1 and len(fetch.urls) == 1
