"""robots.txt handling, cooldown and identity for automated source scans."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import get_settings
from app.services.scraping import SafeFetchResult, polite
from app.services.scraping.polite import RobotsDisallowedError, polite_fetch


def _result(url: str, status: int = 200, text: str = "") -> SafeFetchResult:
    return SafeFetchResult(
        url=url, final_url=url, status_code=status, headers={}, text=text
    )


def _fake_site(robots_status: int, robots_text: str = "", body: str = '{"jobs": []}'):
    calls: list[str] = []

    async def fetch(url: str, **kwargs) -> SafeFetchResult:
        calls.append(url)
        if url.endswith("/robots.txt"):
            if robots_status == -1:
                raise OSError("connection refused")
            return _result(url, robots_status, robots_text)
        return _result(url, 200, body)

    return AsyncMock(side_effect=fetch), calls


@pytest.fixture(autouse=True)
def _robots_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPE_RESPECT_ROBOTS", "true")
    get_settings.cache_clear()


async def test_allowed_path_is_fetched_with_our_user_agent() -> None:
    fetch, calls = _fake_site(200, "User-agent: *\nDisallow: /embed/\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        result = await polite_fetch("https://boards-api.example.com/v1/boards/acme/jobs")

    assert result.status_code == 200
    assert calls[0] == "https://boards-api.example.com/robots.txt"
    assert calls[1].endswith("/v1/boards/acme/jobs")
    assert "HydraJob" in fetch.call_args.kwargs["headers"]["User-Agent"]


async def test_disallowed_path_is_not_fetched() -> None:
    fetch, calls = _fake_site(200, "User-agent: *\nDisallow: /jobs\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        with pytest.raises(RobotsDisallowedError):
            await polite_fetch("https://careers.example.com/jobs/search")

    assert calls == ["https://careers.example.com/robots.txt"]


async def test_rules_for_our_own_agent_win_over_wildcard() -> None:
    robots = "User-agent: *\nAllow: /\n\nUser-agent: HydraJob\nDisallow: /\n"
    fetch, _ = _fake_site(200, robots)
    with patch.object(polite, "safe_fetch_url", new=fetch):
        with pytest.raises(RobotsDisallowedError):
            await polite_fetch("https://careers.example.com/jobs")


@pytest.mark.parametrize("status", [401, 403, 404, 410])
async def test_missing_or_protected_robots_file_means_allowed(status: int) -> None:
    fetch, calls = _fake_site(status)
    with patch.object(polite, "safe_fetch_url", new=fetch):
        result = await polite_fetch("https://api.example.com/postings/acme")

    assert result.status_code == 200
    assert len(calls) == 2


@pytest.mark.parametrize("status", [500, 503, -1])
async def test_unreadable_robots_file_blocks_the_scan(status: int) -> None:
    fetch, calls = _fake_site(status)
    with patch.object(polite, "safe_fetch_url", new=fetch):
        with pytest.raises(RobotsDisallowedError, match="could not be read"):
            await polite_fetch("https://api.example.com/postings/acme")

    assert calls == ["https://api.example.com/robots.txt"]


async def test_robots_file_is_cached_per_origin() -> None:
    fetch, calls = _fake_site(200, "User-agent: *\nAllow: /\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        await polite_fetch("https://api.example.com/a")
        await polite_fetch("https://api.example.com/b")

    assert calls.count("https://api.example.com/robots.txt") == 1


async def test_crawl_delay_raises_the_domain_cooldown() -> None:
    fetch, _ = _fake_site(200, "User-agent: *\nCrawl-delay: 7\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        await polite_fetch("https://api.example.com/postings/acme")

    assert polite.get_rate_limiter().get_cooldown("https://api.example.com") == 7.0


async def test_robots_check_can_be_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPE_RESPECT_ROBOTS", "false")
    get_settings.cache_clear()
    fetch, calls = _fake_site(200, "User-agent: *\nDisallow: /\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        await polite_fetch("https://careers.example.com/jobs")

    assert calls == ["https://careers.example.com/jobs"]


def test_default_cooldown_is_ten_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SCRAPE_COOLDOWN_SECONDS")
    get_settings.cache_clear()
    assert polite.get_rate_limiter().get_cooldown("https://anything.example.com") == 10.0


MICROSOFT_STYLE = """
User-agent: *
Disallow: /
Allow: /$
Allow: /careers
Allow: /api/pcsx
"""


@pytest.mark.parametrize(
    ("robots", "path", "expected"),
    [
        (MICROSOFT_STYLE, "/api/pcsx/search?domain=x", True),  # longer Allow beats Disallow /
        (MICROSOFT_STYLE, "/careers?location=India", True),
        (MICROSOFT_STYLE, "/somewhere/else", False),
        (MICROSOFT_STYLE, "/", True),
        ("User-agent: *\nDisallow: /jobs/results\n", "/jobs/results?page=2", False),
        ("User-agent: *\nDisallow: /jobs/results\n", "/jobs", True),
        ("User-agent: *\nDisallow: /*.php\n", "/a/b/page.php", False),
        ("User-agent: *\nDisallow: /*.php\n", "/a/b/page.html", True),
        ("User-agent: *\nDisallow: /fish$\n", "/fish", False),
        ("User-agent: *\nDisallow: /fish$\n", "/fish/salmon", True),
        ("User-agent: *\nDisallow: /a\nAllow: /a\n", "/a", True),  # tie: Allow wins
        ("User-agent: *\nDisallow:\n", "/anything", True),  # empty Disallow
        ("User-agent: *\nDisallow: /x\n\nUser-agent: hydrajob\nAllow: /\n", "/x", True),
        ("User-agent: other\nUser-agent: HydraJob\nDisallow: /x\n", "/x", False),
    ],
)
def test_robots_matching_follows_rfc_9309(robots: str, path: str, expected: bool) -> None:
    assert polite.parse_robots(robots).allows(path) is expected


def test_comments_and_crawl_delay_are_parsed() -> None:
    rules = polite.parse_robots(
        "# hi\nUser-agent: * # everyone\nCrawl-delay: 3\nDisallow: /x # no\n"
    )
    assert rules.crawl_delay == 3.0
    assert rules.allows("/x") is False


async def test_rate_limited_robots_file_blocks_the_scan() -> None:
    fetch, calls = _fake_site(429)
    with patch.object(polite, "safe_fetch_url", new=fetch):
        with pytest.raises(RobotsDisallowedError, match="could not be read"):
            await polite_fetch("https://api.example.com/postings/acme")
    assert calls == ["https://api.example.com/robots.txt"]
