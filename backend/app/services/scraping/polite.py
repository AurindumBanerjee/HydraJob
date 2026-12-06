"""Polite fetching for automated source scans: robots.txt, per-domain cooldown, identity.

Only automated career-page scans go through here. A job URL the user pastes is a
user-initiated request, so it keeps using ``safe_fetch_url`` directly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from app.core.config import get_settings
from app.services.scraping.rate_limiter import DomainRateLimiter
from app.services.scraping.ssrf import SafeFetchResult, safe_fetch_url

USER_AGENT_TOKEN = "HydraJob"
USER_AGENT = "HydraJob-personal-job-tracker/0.1 (+personal, low-volume)"
ROBOTS_TTL_SECONDS = 3600.0
ROBOTS_MAX_BYTES = 500_000


class RobotsDisallowedError(RuntimeError):
    """The site's robots.txt does not allow this URL for our user agent."""


@dataclass
class _RobotsEntry:
    parser: RobotFileParser | None  # None means "no rules, everything allowed"
    fetched_at: float
    unavailable: bool = False  # 5xx / network failure: treat as fully disallowed


_robots_cache: dict[str, _RobotsEntry] = {}
_limiter: DomainRateLimiter | None = None
_limiter_cooldown: float | None = None


def reset_polite_state() -> None:
    """Forget cached robots.txt files and rate-limit history (used by tests)."""
    global _limiter, _limiter_cooldown
    _robots_cache.clear()
    _limiter = None
    _limiter_cooldown = None


def get_rate_limiter() -> DomainRateLimiter:
    """Process-wide limiter, rebuilt if the configured cooldown changes."""
    global _limiter, _limiter_cooldown
    cooldown = get_settings().SCRAPE_COOLDOWN_SECONDS
    if _limiter is None or _limiter_cooldown != cooldown:
        _limiter = DomainRateLimiter(default_cooldown_seconds=cooldown)
        _limiter_cooldown = cooldown
    return _limiter


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def _parse_robots(text: str) -> RobotFileParser:
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    return parser


async def _load_robots(origin: str) -> _RobotsEntry:
    cached = _robots_cache.get(origin)
    if cached is not None and time.monotonic() - cached.fetched_at < ROBOTS_TTL_SECONDS:
        return cached

    try:
        result = await safe_fetch_url(
            f"{origin}/robots.txt",
            timeout=10.0,
            max_bytes=ROBOTS_MAX_BYTES,
            headers={"User-Agent": USER_AGENT},
        )
    except Exception:  # noqa: BLE001 - network failure is "unavailable", RFC 9309 s2.3.1.4
        entry = _RobotsEntry(parser=None, fetched_at=time.monotonic(), unavailable=True)
    else:
        status = result.status_code
        if status >= 500:
            entry = _RobotsEntry(parser=None, fetched_at=time.monotonic(), unavailable=True)
        elif status >= 400:
            # 404/401/403: no usable robots.txt, crawling is allowed.
            entry = _RobotsEntry(parser=None, fetched_at=time.monotonic())
        else:
            entry = _RobotsEntry(
                parser=_parse_robots(result.text),
                fetched_at=time.monotonic(),
            )
    _robots_cache[origin] = entry
    return entry


async def check_robots(url: str) -> float | None:
    """Raise if robots.txt forbids ``url``; otherwise return its Crawl-delay, if any."""
    if not get_settings().SCRAPE_RESPECT_ROBOTS:
        return None

    entry = await _load_robots(_origin(url))
    if entry.unavailable:
        raise RobotsDisallowedError(
            f"robots.txt for {_origin(url)} could not be read; skipping to stay polite."
        )
    if entry.parser is None:
        return None
    if not entry.parser.can_fetch(USER_AGENT_TOKEN, url):
        raise RobotsDisallowedError(f"robots.txt disallows fetching {url}")
    delay = entry.parser.crawl_delay(USER_AGENT_TOKEN)
    return float(delay) if delay is not None else None


async def polite_fetch(
    url: str,
    *,
    timeout: float = 15.0,
    max_bytes: int = 5_000_000,
) -> SafeFetchResult:
    """Fetch ``url`` after a robots.txt check and a per-domain cooldown."""
    crawl_delay = await check_robots(url)
    limiter = get_rate_limiter()
    if crawl_delay is not None and crawl_delay > limiter.get_cooldown(url):
        limiter.set_domain_cooldown(url, crawl_delay)

    async with limiter.acquire(url):
        return await safe_fetch_url(
            url,
            timeout=timeout,
            max_bytes=max_bytes,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9"},
        )
