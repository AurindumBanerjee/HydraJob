"""Adapters for JavaScript-rendered career sites that load their jobs from a JSON file.

The job lists of these sites are not in the page HTML. The page's own JS bundle fetches a
plain JSON file, and that is the endpoint used here (found in the bundle, not guessed):

* ``phonepe`` - www.phonepe.com/careers/job-openings/ (Gatsby). The bundle fetches
  ``/apollo/job-postings/latest.json`` and keeps rows with ``status == "PUBLIC"`` and an
  ``applyUrl``; the feed also holds unpublished, private and internal rows, which are dropped
  here the same way. Apply links point to PhonePe's SmartRecruiters board.
* ``swiggy`` - careers.swiggy.in (Vite/React, empty ``#root``). The bundle fetches
  ``/api/jobs.json`` (``{"total": N, "jobs": [{"t","c","l","b","e","r","h","d","u"}]}``);
  ``u`` is a SmartRecruiters posting URL, ``d`` a posting time in epoch milliseconds.

Every request goes through the ``fetch`` callable the caller passes in (``polite_fetch`` in
production), so robots.txt and the per-domain cooldown apply. Both are single-request feeds.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    DiscoveredJobSummary,
    FetchFn,
    _try_parse_json,
)
from app.services.scraping.site_adapters import _SiteAdapter, _summary

_MS_DATE_RE = re.compile(r"/Date\((-?\d+)(?:[+-]\d{4})?\)/")
_SR_ID_RE = re.compile(r"/(\d{6,})(?:-|$)")


def _iso_date(epoch_ms: Any) -> str | None:
    if not isinstance(epoch_ms, (int, float)) or isinstance(epoch_ms, bool) or epoch_ms <= 0:
        return None
    try:
        return datetime.fromtimestamp(epoch_ms / 1000, tz=UTC).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _str(value: Any) -> str | None:
    text = " ".join(str(value).split()) if isinstance(value, (str, int)) else ""
    return text or None


def _smartrecruiters_id(url: str) -> str | None:
    match = _SR_ID_RE.search(urlsplit(url).path)
    return match.group(1) if match else None


def _drop_query(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


class _FeedAdapter(_SiteAdapter):
    """A site whose whole job list is one JSON file at ``feed_url``."""

    feed_url: str
    listing_timeout = 30.0
    listing_max_bytes = 10_000_000

    def build_listing_url(
        self, source_url: str, *, page: int = 1, config: dict[str, Any] | None = None
    ) -> str:
        return self.feed_url

    async def fetch_listings(
        self,
        source_url: str,
        fetch: FetchFn,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> list[DiscoveredJobSummary]:
        response = await fetch(
            self.feed_url, timeout=self.listing_timeout, max_bytes=self.listing_max_bytes
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Source returned HTTP {response.status_code}")
        return self.parse_listings(response.text, source_url, company_name=company_name)


# --------------------------------------------------------------------------- PhonePe

PHONEPE_FEED_URL = "https://www.phonepe.com/apollo/job-postings/latest.json"


class PhonePeAdapter(_FeedAdapter):
    """PhonePe careers: the ``latest.json`` feed behind the Gatsby job-openings page."""

    name = "phonepe"
    hosts = ("phonepe.com",)
    feed_url = PHONEPE_FEED_URL

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        payload = _try_parse_json(content)
        rows = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return []
        jobs: list[DiscoveredJobSummary] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict) or row.get("status") != "PUBLIC":
                continue
            url = _str(row.get("applyUrl"))
            title = _str(row.get("title"))
            if not url or not title or url in seen:
                continue
            seen.add(url)
            posted = _MS_DATE_RE.fullmatch(str(row.get("updatedAt") or ""))
            jobs.append(
                _summary(
                    title=title,
                    url=url,
                    company_name=company_name,
                    external_id=_smartrecruiters_id(url),
                    location=_str(row.get("location")),
                    department=_str(row.get("department")),
                    employment_type=_str(row.get("type")),
                    posted_at=_iso_date(int(posted.group(1))) if posted else None,
                    raw_payload=row,
                )
            )
        return jobs


# --------------------------------------------------------------------------- Swiggy

SWIGGY_FEED_URL = "https://careers.swiggy.in/api/jobs.json"


class SwiggyAdapter(_FeedAdapter):
    """Swiggy careers: the ``/api/jobs.json`` file behind the React explore-jobs page."""

    name = "swiggy"
    hosts = ("careers.swiggy.in",)
    feed_url = SWIGGY_FEED_URL

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        payload = _try_parse_json(content)
        rows = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return []
        jobs: list[DiscoveredJobSummary] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_url = _str(row.get("u"))
            title = _str(row.get("t"))
            if not raw_url or not title:
                continue
            url = _drop_query(raw_url)  # the trid query is a per-request tracking id
            if url in seen:
                continue
            seen.add(url)
            jobs.append(
                _summary(
                    title=title,
                    url=url,
                    company_name=company_name,
                    external_id=_smartrecruiters_id(url),
                    location=_str(row.get("l")) or _str(row.get("c")),
                    department=_str(row.get("b")),
                    employment_type=_str(row.get("e")),
                    posted_at=_iso_date(row.get("d")),
                    raw_payload=row,
                )
            )
        return jobs


ADAPTER_REGISTRY["phonepe"] = PhonePeAdapter()
ADAPTER_REGISTRY["swiggy"] = SwiggyAdapter()
