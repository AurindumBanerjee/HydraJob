"""RSS/Atom feed adapters (Wells Fargo, Zoho Recruit, generic) on trimmed real feeds."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.services.scraping import SafeFetchResult
from app.services.scraping.adapters import ADAPTER_REGISTRY
from app.services.scraping.feed_adapters import (
    FeedAdapter,
    WellsFargoRssAdapter,
    ZohoRecruitRssAdapter,
)

FIXTURES = Path(__file__).parent / "fixtures"
WF_URL = "https://www.wellsfargojobs.com/en/jobs/xml/?rss=true"
ZOHO_URL = "https://careers.zohocorp.com/jobs/Careers/rss"
WIPRO_URL = "https://careers.wipro.com/feed.xml"

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Jobs</title>
  <entry>
    <title>Data Engineer</title>
    <link rel="self" href="https://x.example/self/1"/>
    <link rel="alternate" href="/jobs/1/data-engineer"/>
    <id>tag:x.example,2026:1</id>
    <updated>2026-12-01T10:00:00Z</updated>
    <summary>Build pipelines.</summary>
  </entry>
  <entry><title>No link</title></entry>
</feed>
"""


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _response(text: str, *, status: int = 200) -> SafeFetchResult:
    return SafeFetchResult(
        url="https://example.com",
        final_url="https://example.com",
        status_code=status,
        headers={},
        text=text,
    )


class FakeFetch:
    """Serves the given pages in order (the last one repeats) and records each request."""

    def __init__(self, *pages: SafeFetchResult) -> None:
        self.pages = list(pages)
        self.calls: list[dict] = []

    async def __call__(self, url: str, **kwargs) -> SafeFetchResult:
        self.calls.append({"url": url, **kwargs})
        return self.pages[min(len(self.calls), len(self.pages)) - 1]


def _rss(*ids: int) -> str:
    items = "".join(
        f"<item><title>Role {i}</title><link>https://c.example/job/{i}</link>"
        f"<guid>{i}</guid></item>"
        for i in ids
    )
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{items}</channel></rss>'


def test_adapters_are_registered_and_pinned() -> None:
    for name, cls in (
        ("rss_feed", FeedAdapter),
        ("wells_fargo_rss", WellsFargoRssAdapter),
        ("zoho_recruit_rss", ZohoRecruitRssAdapter),
    ):
        assert isinstance(ADAPTER_REGISTRY[name], cls)
        assert ADAPTER_REGISTRY[name].name == name
        assert ADAPTER_REGISTRY[name].pinned


def test_can_handle_by_host_or_feed_content() -> None:
    assert ADAPTER_REGISTRY["wells_fargo_rss"].can_handle(WF_URL)
    assert not ADAPTER_REGISTRY["wells_fargo_rss"].can_handle("https://example.com/rss")
    assert ADAPTER_REGISTRY["zoho_recruit_rss"].can_handle(ZOHO_URL)
    assert not ADAPTER_REGISTRY["zoho_recruit_rss"].can_handle("https://example.com/rss")
    generic = ADAPTER_REGISTRY["rss_feed"]
    assert generic.can_handle(WIPRO_URL, _rss(1))
    assert generic.can_handle(WIPRO_URL, ATOM)
    assert not generic.can_handle(WIPRO_URL, "<html></html>")
    assert not generic.can_handle(WIPRO_URL)


def test_wells_fargo_items_and_explicit_locations_only() -> None:
    jobs = WellsFargoRssAdapter().parse_listings(
        _read("feed_wells_fargo.xml"), WF_URL, company_name="Wells Fargo"
    )
    assert len(jobs) == 4
    first = jobs[0]
    assert first.title == "Lead Communications Consultant"
    assert first.url == (
        "https://www.wellsfargojobs.com/en/jobs/r-589643/lead-communications-consultant/"
    )
    assert first.external_id == "r-589643"
    assert first.company == "Wells Fargo"
    assert first.posted_at == "2026-12-03T00:00:00+00:00"
    assert first.description and first.description.startswith("About this role")
    assert "<" not in first.description
    assert first.location == "Bengaluru, India"
    assert jobs[1].location == "Bengaluru, Hyderabad, India"
    # No explicit location statement (boilerplate mentions of "India" do not count).
    assert jobs[2].location is None
    assert jobs[3].location is None


@pytest.mark.parametrize("india_only", [True, False])
def test_wells_fargo_india_only_filter(india_only: bool) -> None:
    fetch = FakeFetch(_response(_read("feed_wells_fargo.xml")))
    jobs = asyncio.run(
        WellsFargoRssAdapter().fetch_listings(WF_URL, fetch, config={"india_only": india_only})
    )
    assert len(jobs) == (2 if india_only else 4)
    assert len(fetch.calls) == 1
    assert fetch.calls[0]["url"] == WF_URL
    assert fetch.calls[0]["max_bytes"] >= 15_000_000


def test_zoho_recruit_feed() -> None:
    jobs = ZohoRecruitRssAdapter().parse_listings(
        _read("feed_zoho_recruit.xml"), ZOHO_URL, company_name="Zoho"
    )
    assert len(jobs) == 3
    first = jobs[0]
    assert first.title == "Software Developers"
    assert first.external_id == "193779000024446019"
    assert first.url.endswith("/jobs/Careers/193779000024446019/Software-Developers?source=RSS")
    assert first.canonical_url == (
        "https://careers.zohocorp.com/jobs/Careers/193779000024446019/Software-Developers"
    )
    assert first.location == "Tamil Nadu India"
    assert first.posted_at and first.posted_at.startswith("2022-06-24")
    assert jobs[1].title == "Content/Technical Writers"


def test_generic_atom_entries() -> None:
    jobs = FeedAdapter().parse_listings(ATOM, "https://x.example/feed", company_name="X")
    assert len(jobs) == 1
    job = jobs[0]
    assert job.title == "Data Engineer"
    assert job.url == "https://x.example/jobs/1/data-engineer"
    assert job.external_id == "tag:x.example,2026:1" or job.external_id == "data-engineer"
    assert job.posted_at == "2026-12-01T10:00:00Z"
    assert job.description == "Build pipelines."


def test_non_xml_and_entity_declarations_yield_nothing() -> None:
    adapter = FeedAdapter()
    assert adapter.parse_listings("<html><body>nope</body></html>", WIPRO_URL) == []
    assert adapter.parse_listings("not xml", WIPRO_URL) == []
    bomb = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "x">]><rss><channel/></rss>'
    assert adapter.parse_listings(bomb, WIPRO_URL) == []


def test_page_urls() -> None:
    adapter = FeedAdapter()
    assert adapter.build_listing_url(WIPRO_URL, page=3) == WIPRO_URL
    offset = {"page_param": "startrow", "page_size": 20}
    assert adapter.build_listing_url(WIPRO_URL, page=1, config=offset) == WIPRO_URL
    assert adapter.build_listing_url(WIPRO_URL, page=3, config=offset) == (
        f"{WIPRO_URL}?startrow=40"
    )
    page_cfg = {"page_param": "p", "page_style": "page"}
    assert adapter.build_listing_url(f"{WIPRO_URL}?a=1", page=2, config=page_cfg) == (
        f"{WIPRO_URL}?a=1&p=2"
    )


def test_unpaged_feed_is_read_once() -> None:
    fetch = FakeFetch(_response(_rss(1, 2)))
    jobs = asyncio.run(FeedAdapter().fetch_listings(WIPRO_URL, fetch))
    assert [j.external_id for j in jobs] == ["1", "2"]
    assert len(fetch.calls) == 1


def test_paged_feed_stops_when_a_page_adds_nothing() -> None:
    fetch = FakeFetch(_response(_rss(1, 2)), _response(_rss(3, 4)), _response(_rss(3, 4)))
    jobs = asyncio.run(
        FeedAdapter().fetch_listings(
            WIPRO_URL, fetch, config={"page_param": "startrow", "page_size": 2}
        )
    )
    assert [j.external_id for j in jobs] == ["1", "2", "3", "4"]
    assert [c["url"] for c in fetch.calls] == [
        WIPRO_URL,
        f"{WIPRO_URL}?startrow=2",
        f"{WIPRO_URL}?startrow=4",
    ]


def test_max_pages_caps_paging() -> None:
    fetch = FakeFetch(_response(_rss(1)), _response(_rss(2)), _response(_rss(3)))
    jobs = asyncio.run(
        FeedAdapter().fetch_listings(
            WIPRO_URL, fetch, config={"page_param": "startrow"}, max_pages=2
        )
    )
    assert len(jobs) == 2
    assert len(fetch.calls) == 2


@pytest.mark.parametrize("status", [403, 429, 500])
def test_error_status_raises_without_retry(status: int) -> None:
    fetch = FakeFetch(_response("", status=status))
    with pytest.raises(RuntimeError, match=str(status)):
        asyncio.run(FeedAdapter().fetch_listings(WIPRO_URL, fetch))
    assert len(fetch.calls) == 1
