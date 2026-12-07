"""Single-site adapters (Apple, D. E. Shaw, AlphaGrep, Tiger Analytics) on trimmed real pages."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.services.scraping import SafeFetchResult
from app.services.scraping.adapters import ADAPTER_REGISTRY
from app.services.scraping.site_adapters import (
    AlphaGrepAdapter,
    AppleJobsAdapter,
    DeShawAdapter,
    TigerAnalyticsAdapter,
)

FIXTURES = Path(__file__).parent / "fixtures"
APPLE_URL = "https://jobs.apple.com/en-in/search?location=india-INDC"
DESHAW_URL = "https://www.deshaw.com/careers/open-roles"
ALPHA_URL = "https://alpha-grep.com/career/"
TIGER_URL = "https://www.tigeranalytics.com/about-us/current-openings/"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _response(text: str, *, final_url: str = "https://example.com", status: int = 200):
    return SafeFetchResult(
        url="https://example.com",
        final_url=final_url,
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


def test_adapters_are_registered_and_pinned() -> None:
    for name, cls in (
        ("apple_jobs", AppleJobsAdapter),
        ("deshaw", DeShawAdapter),
        ("alphagrep", AlphaGrepAdapter),
        ("tiger_analytics", TigerAnalyticsAdapter),
    ):
        assert isinstance(ADAPTER_REGISTRY[name], cls)
        assert ADAPTER_REGISTRY[name].name == name
        assert ADAPTER_REGISTRY[name].pinned


@pytest.mark.parametrize(
    ("name", "good", "bad"),
    [
        ("apple_jobs", APPLE_URL, "https://www.apple.com/careers/"),
        ("deshaw", DESHAW_URL, "https://www.example.com/careers/open-roles"),
        ("alphagrep", ALPHA_URL, "https://alpha-grep.example/career/"),
        ("tiger_analytics", TIGER_URL, "https://www.tigeranalytics.org/"),
    ],
)
def test_can_handle_by_host(name: str, good: str, bad: str) -> None:
    adapter = ADAPTER_REGISTRY[name]
    assert adapter.can_handle(good)
    assert not adapter.can_handle(bad)


# ---------------------------------------------------------------------------- Apple


def test_apple_parses_double_encoded_hydration_data() -> None:
    adapter = AppleJobsAdapter()
    content = _read("site_apple_jobs.html")
    jobs = adapter.parse_listings(content, APPLE_URL, company_name="Apple")

    assert len(jobs) == 3
    assert adapter.total_records(content) == 191
    first = jobs[0]
    assert first.external_id == "200313970"
    assert first.title == "IN-Business Expert"
    assert first.url == "https://jobs.apple.com/en-in/details/200313970/in-business-expert"
    assert first.location == "India"
    assert first.department == "Apple Retail"
    assert first.posted_at and first.posted_at.startswith("2026-12-07")
    assert first.description and first.description.startswith("Apple Retail")
    assert first.company == "Apple"
    assert len({job.external_id for job in jobs}) == 3


def test_apple_without_hydration_data_is_empty() -> None:
    adapter = AppleJobsAdapter()
    assert adapter.parse_listings("<html></html>", APPLE_URL) == []
    assert adapter.total_records("<html></html>") is None


def test_apple_page_urls() -> None:
    adapter = AppleJobsAdapter()
    assert adapter.build_listing_url(APPLE_URL) == APPLE_URL
    assert adapter.build_listing_url(APPLE_URL, page=3) == f"{APPLE_URL}&page=3"
    paged = adapter.build_listing_url(f"{APPLE_URL}&page=2", page=4)
    assert paged.endswith("&page=4") and paged.count("page=") == 1


def _apple_page(first_id: int, count: int, total: int) -> SafeFetchResult:
    results = [
        {
            "positionId": str(first_id + i),
            "postingTitle": f"Role {first_id + i}",
            "transformedPostingTitle": f"role-{first_id + i}",
            "locations": [{"name": "India"}],
        }
        for i in range(count)
    ]
    data = {"loaderData": {"search": {"searchResults": results, "totalRecords": total}}}
    literal = json.dumps(json.dumps(data))
    script = f"window.__staticRouterHydrationData = JSON.parse({literal});"
    return _response(f"<script>{script}</script>")


def test_apple_fetch_listings_pages_until_total() -> None:
    fetch = FakeFetch(_apple_page(100, 20, 45), _apple_page(200, 20, 45), _apple_page(300, 5, 45))
    jobs = asyncio.run(AppleJobsAdapter().fetch_listings(APPLE_URL, fetch, company_name="Apple"))

    assert len(jobs) == 45
    assert [call["url"] for call in fetch.calls] == [
        APPLE_URL,
        f"{APPLE_URL}&page=2",
        f"{APPLE_URL}&page=3",
    ]


def test_apple_fetch_listings_respects_max_pages_and_errors() -> None:
    fetch = FakeFetch(_apple_page(100, 20, 191))
    jobs = asyncio.run(AppleJobsAdapter().fetch_listings(APPLE_URL, fetch, max_pages=2))
    assert len(fetch.calls) == 2
    assert len(jobs) == 20  # the fake serves the same page twice

    blocked = FakeFetch(_response("", status=403))
    with pytest.raises(RuntimeError, match="403"):
        asyncio.run(AppleJobsAdapter().fetch_listings(APPLE_URL, blocked))


def test_apple_fetch_listings_caps_at_fifteen_pages() -> None:
    pages = [_apple_page(1000 * n, 20, 5000) for n in range(1, 40)]
    fetch = FakeFetch(*pages)
    jobs = asyncio.run(AppleJobsAdapter().fetch_listings(APPLE_URL, fetch))
    assert len(fetch.calls) == 15
    assert len(jobs) == 300


# ---------------------------------------------------------------------------- D. E. Shaw


def test_deshaw_parses_rows_with_locations_and_clean_urls() -> None:
    jobs = DeShawAdapter().parse_listings(
        _read("site_deshaw.html"), DESHAW_URL, company_name="D. E. Shaw"
    )

    assert len(jobs) == 4
    first = jobs[0]
    assert first.external_id == "6012"
    assert first.title == "Receptionist (Singapore)"
    assert first.location == "Singapore"
    assert first.department == "Administration"
    assert first.url == "https://www.deshaw.com/careers/receptionist-singapore-6012"
    assert first.description and first.description.startswith(": The D. E. Shaw group")
    assert all(job.url.startswith("https://www.deshaw.com/careers/") for job in jobs)
    assert all(job.location for job in jobs)
    assert len({job.external_id for job in jobs}) == 4


def test_deshaw_fetch_listings_is_one_request() -> None:
    fetch = FakeFetch(_response(_read("site_deshaw.html")))
    jobs = asyncio.run(DeShawAdapter().fetch_listings(DESHAW_URL, fetch))
    assert len(jobs) == 4
    assert [call["url"] for call in fetch.calls] == [DESHAW_URL]


# ---------------------------------------------------------------------------- AlphaGrep


def test_alphagrep_parses_titles_and_locations() -> None:
    jobs = AlphaGrepAdapter().parse_listings(
        _read("site_alphagrep.html"), "http://alpha-grep.com/", company_name="AlphaGrep"
    )

    assert len(jobs) == 4
    by_id = {job.external_id: job for job in jobs}
    assert by_id["8736869002"].title == "Compliance"
    assert by_id["8736869002"].location == "Gandhinagar"
    assert by_id["8736869002"].url == "http://alpha-grep.com/career-opportunity/?jid=8736869002"
    assert "Multiple Location" in {job.location for job in jobs}


def test_alphagrep_builds_urls_from_the_host_that_served_the_page() -> None:
    fetch = FakeFetch(_response(_read("site_alphagrep.html"), final_url="http://alpha-grep.com/"))
    jobs = asyncio.run(AlphaGrepAdapter().fetch_listings(ALPHA_URL, fetch))

    assert len(jobs) == 4
    assert all(job.url.startswith("http://alpha-grep.com/career-opportunity/") for job in jobs)
    assert len(fetch.calls) == 1


# ---------------------------------------------------------------------------- Tiger Analytics


def test_tiger_keeps_all_regions_and_names_the_country() -> None:
    jobs = TigerAnalyticsAdapter().parse_listings(
        _read("site_tiger_analytics.html"), TIGER_URL, company_name="Tiger Analytics"
    )

    assert len(jobs) == 6
    assert [job.location for job in jobs] == [
        "India", "India", "India", "United States", "United States", "Canada",
    ]
    assert jobs[0].title == "Service Delivery Lead / Service Delivery Manager"
    assert jobs[0].raw_payload["experience"] == "12-20 yrs"
    assert jobs[-1].url.startswith("https://apply.workable.com/j/")
    assert jobs[-1].external_id == jobs[-1].url.rsplit("/", 1)[-1]


def test_tiger_hash_routed_urls_stay_distinct() -> None:
    jobs = TigerAnalyticsAdapter().parse_listings(_read("site_tiger_analytics.html"), TIGER_URL)
    own_board = [job for job in jobs if "careers.tigeranalytics.com" in job.url]

    assert len(own_board) == 3
    assert len({job.canonical_url for job in own_board}) == 3
    assert all("#!/job-view/" in job.canonical_url for job in own_board)
    assert len({job.canonical_url for job in jobs}) == len(jobs)


def test_tiger_fetch_listings_is_one_request() -> None:
    fetch = FakeFetch(_response(_read("site_tiger_analytics.html")))
    jobs = asyncio.run(TigerAnalyticsAdapter().fetch_listings(TIGER_URL, fetch))
    assert len(jobs) == 6
    assert len(fetch.calls) == 1
