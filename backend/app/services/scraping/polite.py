"""Polite fetching for automated source scans: robots.txt, per-domain cooldown, identity.

Only automated career-page scans go through here. A job URL the user pastes is a
user-initiated request, so it keeps using ``safe_fetch_url`` directly.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

from app.core.config import get_settings
from app.services.scraping.rate_limiter import DomainRateLimiter
from app.services.scraping.ssrf import SafeFetchResult, safe_fetch_url

USER_AGENT_TOKEN = "HydraJob"
USER_AGENT = "HydraJob-personal-job-tracker/0.1"
ROBOTS_TTL_SECONDS = 3600.0
ROBOTS_MAX_BYTES = 500_000


class RobotsDisallowedError(RuntimeError):
    """The site's robots.txt does not allow this URL for our user agent."""


AI_BAN_PREFIX = "AI-agent ban"


class AiAgentBlockedError(RobotsDisallowedError):
    """The site's robots.txt explicitly bans AI agents from this URL; the scan is skipped."""


# User-agent tokens that name AI agents. A robots.txt group for one of these (or for HydraJob
# itself) that disallows the path is an explicit ban, even in user-triggered mode.
AI_AGENT_TOKENS = (
    "hydrajob",
    "gptbot",
    "chatgpt-user",
    "oai-searchbot",
    "claudebot",
    "claude-web",
    "claude-user",
    "claude-searchbot",
    "anthropic-ai",
    "google-extended",
    "google-agent",
    "ccbot",
    "perplexitybot",
    "perplexity-user",
    "bytespider",
    "applebot-extended",
    "cohere-ai",
    "meta-externalagent",
    "meta-externalfetcher",
    "amazonbot",
    "diffbot",
    "omgili",
    "youbot",
    "mistralai-user",
)


@dataclass
class RobotsRules:
    """Allow/Disallow rules for one user agent, matched the way RFC 9309 describes.

    The longest matching pattern wins, ``*`` matches any run of characters, a trailing
    ``$`` anchors the end, and Allow beats Disallow on a tie. (``urllib.robotparser``
    takes the first matching rule instead, which misreads files like
    ``Disallow: /`` followed by ``Allow: /api/jobs``.)
    """

    rules: list[tuple[bool, re.Pattern[str], int]] = field(default_factory=list)
    crawl_delay: float | None = None

    def allows(self, path: str) -> bool:
        best_len = -1
        allowed = True
        for allow, pattern, length in self.rules:
            if pattern.match(path) and (
                length > best_len or (length == best_len and allow and not allowed)
            ):
                best_len, allowed = length, allow
        return allowed


def _compile_pattern(pattern: str) -> re.Pattern[str]:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(regex + ("$" if anchored else ""))


_Group = tuple[set[str], list[tuple[bool, str]], float | None]


def _parse_groups(text: str) -> list[_Group]:
    groups: list[_Group] = []
    agents: set[str] = set()
    rules: list[tuple[bool, str]] = []
    delay: float | None = None
    in_rules = False

    def close_group() -> None:
        if agents:
            groups.append((set(agents), list(rules), delay))

    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if in_rules:
                close_group()
                agents, rules, delay, in_rules = set(), [], None, False
            agents.add(value.lower())
        elif key in {"allow", "disallow"}:
            in_rules = True
            if value:  # an empty Disallow means "allow everything"
                rules.append((key == "allow", value))
        elif key == "crawl-delay":
            in_rules = True
            try:
                delay = float(value)
            except ValueError:
                pass
    close_group()
    return groups


def _rules_from(groups: list[_Group]) -> RobotsRules:
    result = RobotsRules()
    for _, group_rules, group_delay in groups:
        for allow, pattern in group_rules:
            result.rules.append((allow, _compile_pattern(pattern), len(pattern)))
        if group_delay is not None:
            result.crawl_delay = group_delay
    return result


def parse_robots(text: str, agent: str = USER_AGENT_TOKEN) -> RobotsRules:
    """Collect the rules that apply to ``agent``: its own groups, else the ``*`` groups."""
    token = agent.lower()
    groups = _parse_groups(text)
    matching = [g for g in groups if token in g[0]] or [g for g in groups if "*" in g[0]]
    return _rules_from(matching)


def find_ai_agent_ban(text: str, path: str) -> str | None:
    """Reason text if a group naming an AI agent (or HydraJob) disallows ``path``, else None.

    Only groups that name the agent count: ``User-agent: *`` is the general crawler rule, not
    an AI ban.
    """
    for token in AI_AGENT_TOKENS:
        named = [g for g in _parse_groups(text) if token in g[0]]
        if named and not _rules_from(named).allows(path):
            return f"robots.txt disallows {path} for the AI agent '{token}'"
    return None


@dataclass
class _RobotsEntry:
    parser: RobotsRules | None  # None means "no rules, everything allowed"
    fetched_at: float
    unavailable: bool = False  # 5xx / 429 / network failure: strict mode treats it as disallowed
    text: str = ""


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
        if status >= 500 or status == 429:
            entry = _RobotsEntry(parser=None, fetched_at=time.monotonic(), unavailable=True)
        elif status >= 400:
            # 404/401/403 and similar: no usable robots.txt, crawling is allowed.
            entry = _RobotsEntry(parser=None, fetched_at=time.monotonic())
        else:
            entry = _RobotsEntry(
                parser=parse_robots(result.text),
                fetched_at=time.monotonic(),
                text=result.text,
            )
    _robots_cache[origin] = entry
    return entry


RETRY_429_SECONDS = 60.0
MAX_RETRY_AFTER_SECONDS = 300.0


def retry_after_seconds(headers: dict[str, str]) -> float | None:
    """The ``Retry-After`` header in seconds (it may be a number or an HTTP date)."""
    value = next((v for k, v in headers.items() if k.lower() == "retry-after"), "").strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
        return max(0.0, (when - datetime.now(when.tzinfo or UTC)).total_seconds())
    except (TypeError, ValueError):
        return None


async def check_robots(url: str) -> float | None:
    """Apply the robots policy to ``url``; return the site's Crawl-delay, if it states one.

    ``SCRAPE_ROBOTS_MODE=user_triggered`` (default): every scan is started by the owner, so the
    general ``User-agent: *`` rules and an unreadable robots.txt do not stop it. A group that
    names an AI agent (or HydraJob) and disallows the path still does: that raises
    ``AiAgentBlockedError``. ``strict`` applies robots.txt in full, as a crawler would.
    """
    settings = get_settings()
    if not settings.SCRAPE_RESPECT_ROBOTS:
        return None
    strict = settings.SCRAPE_ROBOTS_MODE == "strict"

    entry = await _load_robots(_origin(url))
    if entry.unavailable:
        if strict:
            raise RobotsDisallowedError(
                f"robots.txt for {_origin(url)} could not be read; skipping to stay polite."
            )
        return None
    if entry.parser is None:
        return None
    parts = urlsplit(url)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    if strict:
        if not entry.parser.allows(path):
            raise RobotsDisallowedError(f"robots.txt disallows fetching {url}")
    else:
        reason = find_ai_agent_ban(entry.text, path)
        if reason:
            raise AiAgentBlockedError(f"{AI_BAN_PREFIX}: {reason} ({_origin(url)})")
    return entry.parser.crawl_delay


async def polite_fetch(
    url: str,
    *,
    timeout: float = 15.0,
    max_bytes: int = 5_000_000,
    method: str = "GET",
    json_body: Any = None,
) -> SafeFetchResult:
    """Fetch ``url`` after a robots.txt check and a per-domain cooldown.

    A 429 is retried once, after ``RETRY_429_SECONDS`` or the site's ``Retry-After`` if that
    is longer. A wait past ``MAX_RETRY_AFTER_SECONDS`` is not sat out: the 429 is returned.
    """
    crawl_delay = await check_robots(url)
    limiter = get_rate_limiter()
    if crawl_delay is not None and crawl_delay > limiter.get_cooldown(url):
        limiter.set_domain_cooldown(url, crawl_delay)

    async def fetch() -> SafeFetchResult:
        async with limiter.acquire(url):
            return await safe_fetch_url(
                url,
                timeout=timeout,
                max_bytes=max_bytes,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9"},
                method=method,
                json_body=json_body,
            )

    result = await fetch()
    if result.status_code != 429:
        return result
    wait = max(RETRY_429_SECONDS, retry_after_seconds(result.headers) or 0.0)
    if wait > MAX_RETRY_AFTER_SECONDS:
        return result
    await asyncio.sleep(wait)
    return await fetch()
