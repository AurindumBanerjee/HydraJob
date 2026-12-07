"""Adapters for career sites whose job list is an RSS 2.0 or Atom feed.

* ``rss_feed`` - a generic reader for any feed URL (used for Wipro, whose feed is a
  SuccessFactors/Jobs2Web feed that lists 20 jobs per call). Optional paging is switched on
  per source with ``config`` (``page_param`` plus ``page_size`` for an offset, or
  ``page_style: "page"`` for a page number); without it the feed is read once.
* ``wells_fargo_rss`` - ``https://www.wellsfargojobs.com/en/jobs/xml/?rss=true`` (the feed the
  jobs page advertises with ``<link rel="alternate" type="application/rss+xml">``). One request
  returns every job (about 1250 items, 12 MB) and the items carry no location field. A location
  is set only when the description says so explicitly ("based in Bengaluru", "Location:
  Bangalore/Hyderabad"); the rest stay without one. ``config["india_only"]`` keeps just the
  items with such an explicit Indian location, which misses jobs that do not state one.
* ``zoho_recruit_rss`` - ``https://careers.zohocorp.com/jobs/Careers/rss``. The careers page
  itself embeds only 2 standing records in hidden inputs; the Zoho Recruit RSS feed linked from
  the page lists every published opening, with a "Location:" line in the description.

Zerodha and Thoughtworks are deliberately not here: their JSON lists carry no job URL and none
could be established from the pages (see the module tests and the onboarding notes).

Every request goes through the ``fetch`` callable the caller passes in (``polite_fetch`` in
production); a 4xx/5xx raises and is never retried or worked around.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    DiscoveredJobSummary,
    FetchFn,
    JobSourceAdapter,
)
from app.services.scraping.extractors import ExtractedJobData, extract_job_from_html
from app.services.scraping.url_utils import canonicalize_job_url, extract_domain

MAX_PAGES = 40
MAX_DESCRIPTION_CHARS = 20_000
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_ENTITY_DECL_RE = re.compile(r"<!ENTITY", re.IGNORECASE)
_REPEATED_WORDS_RE = re.compile(r"\b(.+?)\s+\1\b")

_INDIA_CITIES = (
    "Bengaluru|Bangalore|Hyderabad|Chennai|Pune|Mumbai|Gurugram|Gurgaon|Noida|Delhi|"
    "New Delhi|Kolkata|Ahmedabad|Kochi|Coimbatore|Thiruvananthapuram|Jaipur|Chandigarh|"
    "Indore|Nagpur|Mysuru|Mysore|Bhubaneswar|Navi Mumbai|Vadodara|Visakhapatnam"
)
# Only explicit statements count: "Location: Bangalore/Hyderabad", "based in Bengaluru, India".
_INDIA_LOCATION_RE = re.compile(
    rf"(?:\bLocations?\s*:|\bbased\s+in)\s*(?P<place>(?:{_INDIA_CITIES})(?:\s*(?:/|,|and|or)\s*"
    rf"(?:{_INDIA_CITIES}))*)",
    re.IGNORECASE,
)


def _plain(fragment: str) -> str:
    """Plain text of an HTML fragment: tags dropped, entities decoded, spaces collapsed."""
    return _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", fragment))).replace(" ,", ",").strip()


def _local(tag: Any) -> str:
    """Tag name without its ``{namespace}`` prefix."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(item: ET.Element, *names: str) -> list[ET.Element]:
    return [child for child in item if _local(child.tag) in names]


def _child_text(item: ET.Element, *names: str) -> str:
    for child in _children(item, *names):
        text = _WS_RE.sub(" ", html.unescape("".join(child.itertext()))).strip()
        if text:
            return text
    return ""


def _item_link(item: ET.Element) -> str:
    """RSS ``<link>`` text, or the Atom ``<link href>`` (alternate preferred)."""
    best = ""
    for link in _children(item, "link"):
        href = (link.get("href") or "".join(link.itertext())).strip()
        if not href:
            continue
        if link.get("rel") in (None, "alternate"):
            return href
        best = best or href
    return best


def _posted_at(value: str) -> str | None:
    """ISO 8601 timestamp for an RFC 822 / ISO date; the raw text when it cannot be parsed."""
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.isoformat()


def _parse_feed_root(content: str) -> ET.Element | None:
    text = content.lstrip("﻿ \t\r\n")
    if not text.startswith("<") or _ENTITY_DECL_RE.search(text):
        return None  # not XML, or declares entities (expansion bombs): never parse those
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        return None


def _feed_items(content: str) -> list[ET.Element]:
    root = _parse_feed_root(content)
    if root is None:
        return []
    return [el for el in root.iter() if _local(el.tag) in ("item", "entry")]


def looks_like_feed(content: str | None) -> bool:
    head = (content or "")[:2000].lower()
    return "<rss" in head or "<feed" in head or "<rdf:rdf" in head


class FeedAdapter(JobSourceAdapter):
    """RSS 2.0 / Atom job feed reader; subclasses add a host and location handling."""

    name = "rss_feed"
    pinned = True
    listing_timeout = 60.0
    listing_max_bytes = 20_000_000
    hosts: tuple[str, ...] = ()

    def can_handle(self, url: str, content: str | None = None) -> bool:
        if self.hosts:
            host = extract_domain(url)
            return any(host == h or host.endswith(f".{h}") for h in self.hosts)
        return looks_like_feed(content)

    # ----------------------------------------------------------------- field hooks

    def item_location(self, title: str, description: str, raw: str) -> str | None:
        """Location of one item: a dedicated feed field when the feed has one."""
        return None

    def keep_job(self, job: DiscoveredJobSummary, config: dict[str, Any] | None) -> bool:
        return True

    # --------------------------------------------------------------------- parsing

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        jobs: list[DiscoveredJobSummary] = []
        for item in _feed_items(content):
            title = _child_text(item, "title")
            href = _item_link(item)
            if not title or not href:
                continue
            url = urljoin(source_url, href)
            if urlsplit(url).scheme not in ("http", "https"):
                continue
            raw_description = "".join(
                "".join(child.itertext()) for child in _children(item, "description", "summary")
            ) or "".join("".join(c.itertext()) for c in _children(item, "content", "encoded"))
            description = _plain(raw_description)
            location = _child_text(item, "location", "job_location") or self.item_location(
                title, description, raw_description
            )
            guid = _child_text(item, "guid", "id")
            external_id = guid if guid and not guid.startswith("http") else None
            jobs.append(
                DiscoveredJobSummary(
                    external_id=external_id or url.rstrip("/").rsplit("/", 1)[-1] or None,
                    title=title,
                    url=url,
                    canonical_url=canonicalize_job_url(url),
                    company=company_name,
                    location=location,
                    department=_child_text(item, "category") or None,
                    description=description[:MAX_DESCRIPTION_CHARS] or None,
                    posted_at=_posted_at(_child_text(item, "pubDate", "published", "updated")),
                )
            )
        return jobs

    def parse_job_detail(
        self,
        content: str,
        job_url: str,
        *,
        company_name: str | None = None,
    ) -> ExtractedJobData:
        extracted = extract_job_from_html(content, url=job_url)
        if company_name and not extracted.company:
            extracted.company = company_name
        return extracted

    # --------------------------------------------------------------------- fetching

    def build_listing_url(
        self,
        source_url: str,
        *,
        page: int = 1,
        config: dict[str, Any] | None = None,
    ) -> str:
        """The feed URL; with ``config["page_param"]`` the page/offset query is added."""
        cfg = config or {}
        param = str(cfg.get("page_param") or "").strip()
        if not param or page <= 1:
            return source_url
        if str(cfg.get("page_style") or "offset") == "page":
            value = page
        else:
            value = (page - 1) * int(cfg.get("page_size") or 20)
        sep = "&" if urlsplit(source_url).query else "?"
        return f"{source_url}{sep}{param}={value}"

    async def fetch_listings(
        self,
        source_url: str,
        fetch: FetchFn,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> list[DiscoveredJobSummary]:
        paged = bool((config or {}).get("page_param"))
        page_cap = min(max_pages, MAX_PAGES) if max_pages else MAX_PAGES
        if not paged:
            page_cap = 1
        results: dict[str, DiscoveredJobSummary] = {}
        seen: set[str] = set()
        for page in range(1, page_cap + 1):
            response = await fetch(
                self.build_listing_url(source_url, page=page, config=config),
                timeout=self.listing_timeout,
                max_bytes=self.listing_max_bytes,
            )
            if response.status_code >= 400:
                raise RuntimeError(f"Source returned HTTP {response.status_code}")
            added = 0
            for job in self.parse_listings(response.text, source_url, company_name=company_name):
                key = job.external_id or job.canonical_url
                if key in seen:
                    continue
                seen.add(key)
                added += 1
                if self.keep_job(job, config):
                    results[key] = job
            if added == 0:
                break
        return list(results.values())


class WellsFargoRssAdapter(FeedAdapter):
    """wellsfargojobs.com RSS: every job in one request, no location field."""

    name = "wells_fargo_rss"
    hosts = ("wellsfargojobs.com",)

    def item_location(self, title: str, description: str, raw: str) -> str | None:
        match = _INDIA_LOCATION_RE.search(description)
        if not match:
            return None
        places = re.split(r"\s*(?:/|,|\band\b|\bor\b)\s*", match.group("place"), flags=re.I)
        names = dict.fromkeys(
            "Bengaluru" if p.lower() in ("bangalore", "bengaluru") else p.title()
            for p in places
            if p.strip()
        )
        return ", ".join(names) + ", India"

    def keep_job(self, job: DiscoveredJobSummary, config: dict[str, Any] | None) -> bool:
        if (config or {}).get("india_only"):
            return bool(job.location and job.location.endswith("India"))
        return True


class ZohoRecruitRssAdapter(FeedAdapter):
    """careers.zohocorp.com Zoho Recruit RSS (``/jobs/Careers/rss``)."""

    name = "zoho_recruit_rss"
    hosts = ("careers.zohocorp.com",)

    def item_location(self, title: str, description: str, raw: str) -> str | None:
        match = re.search(r"Location:\s*([^<]+)", raw)
        if not match:
            return None
        # Zoho repeats the state ("Tamil Nadu Tamil Nadu India"): collapse the repeat.
        place = _REPEATED_WORDS_RE.sub(r"\1", match.group(1)).strip()
        return place or None


ADAPTER_REGISTRY["rss_feed"] = FeedAdapter()
ADAPTER_REGISTRY["wells_fargo_rss"] = WellsFargoRssAdapter()
ADAPTER_REGISTRY["zoho_recruit_rss"] = ZohoRecruitRssAdapter()
