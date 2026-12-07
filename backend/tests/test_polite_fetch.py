"""robots.txt handling, cooldown and identity for automated source scans."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import get_settings
from app.services.scraping import SafeFetchResult, polite
from app.services.scraping.polite import (
    AiAgentBlockedError,
    RobotsDisallowedError,
    find_ai_agent_ban,
    polite_fetch,
)


def _result(url: str, status: int = 200, text: str = "") -> SafeFetchResult:
    return SafeFetchResult(url=url, final_url=url, status_code=status, headers={}, text=text)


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
    monkeypatch.setenv("SCRAPE_ROBOTS_MODE", "strict")
    get_settings.cache_clear()


@pytest.fixture
def user_triggered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPE_ROBOTS_MODE", "user_triggered")
    get_settings.cache_clear()


async def test_allowed_path_uses_our_agent_caches_robots_and_sets_cooldown() -> None:
    fetch, calls = _fake_site(200, "User-agent: *\nDisallow: /embed/\nCrawl-delay: 7\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        result = await polite_fetch("https://api.example.com/v1/jobs")
        await polite_fetch("https://api.example.com/v1/other")

    assert result.status_code == 200
    assert calls[:2] == ["https://api.example.com/robots.txt", "https://api.example.com/v1/jobs"]
    assert calls.count("https://api.example.com/robots.txt") == 1
    assert "HydraJob" in fetch.call_args.kwargs["headers"]["User-Agent"]
    assert polite.get_rate_limiter().get_cooldown("https://api.example.com") == 7.0


async def test_disallowed_path_is_not_fetched() -> None:
    fetch, calls = _fake_site(200, "User-agent: *\nDisallow: /jobs\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        with pytest.raises(RobotsDisallowedError):
            await polite_fetch("https://careers.example.com/jobs/search")

    assert calls == ["https://careers.example.com/robots.txt"]


@pytest.mark.parametrize("status", [403, 404])
async def test_missing_or_protected_robots_file_means_allowed(status: int) -> None:
    fetch, calls = _fake_site(status)
    with patch.object(polite, "safe_fetch_url", new=fetch):
        result = await polite_fetch("https://api.example.com/postings/acme")

    assert result.status_code == 200
    assert len(calls) == 2


@pytest.mark.parametrize("status", [429, 503, -1])
async def test_unreadable_robots_file_blocks_the_scan(status: int) -> None:
    fetch, calls = _fake_site(status)
    with patch.object(polite, "safe_fetch_url", new=fetch):
        with pytest.raises(RobotsDisallowedError, match="could not be read"):
            await polite_fetch("https://api.example.com/postings/acme")

    assert calls == ["https://api.example.com/robots.txt"]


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


MICROSOFT_STYLE = "User-agent: *\nDisallow: /\nAllow: /$\nAllow: /careers\nAllow: /api/pcsx\n"


RFC_ROWS = [
    (MICROSOFT_STYLE, "/api/pcsx/search?domain=x", True),  # longer Allow beats Disallow /
    (MICROSOFT_STYLE, "/somewhere/else", False),
    (MICROSOFT_STYLE, "/", True),
    ("User-agent: *\nDisallow: /jobs/results\n", "/jobs/results?page=2", False),
    ("User-agent: *\nDisallow: /*.php\n", "/a/b/page.php", False),
    ("User-agent: *\nDisallow: /*.php\n", "/a/b/page.html", True),
    ("User-agent: *\nDisallow: /fish$\n", "/fish/salmon", True),
    ("User-agent: *\nDisallow: /a\nAllow: /a\n", "/a", True),  # tie: Allow wins
    ("User-agent: *\nDisallow:\n", "/anything", True),
    ("User-agent: *\nAllow: /\n\nUser-agent: HydraJob\nDisallow: /\n", "/jobs", False),
    ("User-agent: *\nDisallow: /x\n\nUser-agent: hydrajob\nAllow: /\n", "/x", True),
    ("# hi\nUser-agent: * # all\nDisallow: /x # no\n", "/x", False),
]


def test_robots_matching_follows_rfc_9309() -> None:
    for robots, path, expected in RFC_ROWS:
        assert polite.parse_robots(robots).allows(path) is expected, (robots, path)


async def test_user_triggered_mode_ignores_general_disallow(user_triggered: None) -> None:
    fetch, calls = _fake_site(200, "User-agent: *\nDisallow: /\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        result = await polite_fetch("https://careers.example.com/jobs/search")

    assert result.status_code == 200
    assert calls[-1].endswith("/jobs/search")


@pytest.mark.parametrize("status", [429, -1])
async def test_user_triggered_mode_does_not_need_a_readable_robots_file(
    user_triggered: None, status: int
) -> None:
    fetch, calls = _fake_site(status)
    with patch.object(polite, "safe_fetch_url", new=fetch):
        result = await polite_fetch("https://api.example.com/postings/acme")

    assert result.status_code == 200
    assert calls[-1].endswith("/postings/acme")


@pytest.mark.parametrize(
    "robots",
    [
        "User-agent: ClaudeBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n",
        "User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /careers\n",
    ],
)
async def test_an_explicit_ai_agent_ban_still_blocks(user_triggered: None, robots: str) -> None:
    fetch, calls = _fake_site(200, robots)
    with patch.object(polite, "safe_fetch_url", new=fetch):
        with pytest.raises(AiAgentBlockedError, match="AI-agent ban"):
            await polite_fetch("https://example.com/careers/jobs")

    assert calls == ["https://example.com/robots.txt"]


async def test_an_ai_ban_on_another_path_does_not_block(user_triggered: None) -> None:
    fetch, _ = _fake_site(200, "User-agent: GPTBot\nDisallow: /blog\n")
    with patch.object(polite, "safe_fetch_url", new=fetch):
        result = await polite_fetch("https://example.com/careers/jobs")

    assert result.status_code == 200


def test_find_ai_agent_ban_names_the_agent_and_ignores_the_wildcard() -> None:
    assert find_ai_agent_ban("User-agent: *\nDisallow: /\n", "/jobs") is None
    reason = find_ai_agent_ban("User-agent: anthropic-ai\nDisallow: /\n", "/jobs")
    assert reason is not None and "anthropic-ai" in reason


@pytest.mark.parametrize(
    ("retry_after", "statuses", "waits"),
    [(None, [429, 200], [60.0]), ("90", [429, 429], [90.0]), ("3600", [429], [])],
)
async def test_a_429_is_retried_once_and_honours_retry_after(
    retry_after: str | None, statuses: list[int], waits: list[float]
) -> None:
    headers = {"retry-after": retry_after} if retry_after else {}
    replies = [
        SafeFetchResult(url="u", final_url="u", status_code=s, headers=headers, text="")
        for s in statuses
    ]
    sleep = AsyncMock()
    with (
        patch.object(polite, "check_robots", new=AsyncMock(return_value=None)),
        patch.object(polite, "safe_fetch_url", new=AsyncMock(side_effect=replies)),
        patch.object(polite, "get_rate_limiter", return_value=_no_cooldown()),
        patch.object(polite.asyncio, "sleep", new=sleep),
    ):
        result = await polite_fetch("https://api.example.com/jobs")
    assert result.status_code == statuses[-1]
    assert [call.args[0] for call in sleep.await_args_list if call.args[0]] == waits


def _no_cooldown() -> polite.DomainRateLimiter:
    return polite.DomainRateLimiter(default_cooldown_seconds=0)
