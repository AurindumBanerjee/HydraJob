"""Adapter for Phenom People career sites (Mastercard, Brevan Howard, BCG X).

A Phenom site posts a JSON search body to its own ``/widgets`` endpoint (named as
``widgetApiEndpoint`` in the page's embedded ``phApp.ddo``) and gets ``refineSearch.data.jobs``
back, 100 per request with ``from`` paging and a ``totalHits`` count.

Per-job links. The widget ``applyUrl`` is an ATS apply link (Workday, or a BCG talent-hub
link), not the posting. The site's own posting page is
``https://<host>/<country>/<lang>/job/<id>/<Title-Slug>`` (listed in each site's sitemap and
as the page's ``rel=canonical``). ``<id>`` is the job's ``jobId`` (Mastercard ``R-292041``,
BCG ``59993``) or, on Brevan Howard, its ``jobSeqNo`` (``BHABHAGBJR101587EXTERNALENGB``).
``<Title-Slug>`` is the title with every run of non-alphanumeric characters turned into one
``-``. Checked 2026-12-07 against the sitemaps: 94 of 99 Mastercard, 28 of 28 Brevan Howard
and 58 of 58 BCG jobs that were in the fetched sitemap matched exactly (the five Mastercard
misses were jobs newer than the sitemap; one was opened live and its canonical URL matched).
The id makes every URL unique even when titles repeat.

Every request goes through the ``fetch`` callable (``polite_fetch`` in production). A 403 or
429 is never retried or worked around; it raises.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    DiscoveredJobSummary,
    FetchFn,
    JobSourceAdapter,
    _try_parse_json,
)
from app.services.scraping.extractors import (
    ExtractedJobData,
    extract_job_from_html,
    html_to_plain_text,
)
from app.services.scraping.url_utils import canonicalize_job_url

PHENOM_PAGE_SIZE = 100
MAX_PAGES = 40
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")
_JOB_DETAIL = re.compile(r'"jobDetail"\s*:\s*')
_LOCALE_PATH = re.compile(r"^/([a-z]{2,6})/([a-z]{2,3})(?:/|$)")


@dataclass(frozen=True)
class PhenomSite:
    """What differs between Phenom sites: the URL id field and the default location filter."""

    id_field: str
    country: str | None  # widget country filter; None lists every job


PHENOM_SITES: dict[str, PhenomSite] = {
    "careers.mastercard.com": PhenomSite(id_field="jobId", country="India"),
    "careers.brevanhoward.com": PhenomSite(id_field="jobSeqNo", country=None),
    "careers.bcg.com": PhenomSite(id_field="jobId", country="India"),
}
PHENOM_HOSTS = tuple(PHENOM_SITES)


def slugify_title(title: str) -> str:
    """The posting-URL slug: runs of non-alphanumerics become one ``-`` (ends trimmed)."""
    return _NON_ALNUM.sub("-", title).strip("-")


def _locale_of(source_url: str) -> tuple[str, str]:
    """(country, lang) path segments of ``/<country>/<lang>/...``; ``("us", "en")`` if absent."""
    match = _LOCALE_PATH.match(urlsplit(source_url).path.lower())
    return (match.group(1), match.group(2)) if match else ("us", "en")


def _text(value: object) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned or None


def _location_of(item: dict[str, Any]) -> str | None:
    primary = _text(item.get("cityStateCountry")) or _text(item.get("location"))
    extra = item.get("multi_location")
    if primary and isinstance(extra, list) and len(extra) > 1:
        return f"{primary} (+{len(extra) - 1} more)"
    return primary


def _ddo_job(html: str) -> dict[str, Any] | None:
    """The ``jobDetail`` job object embedded in a posting page's ``phApp.ddo``."""
    marker = _JOB_DETAIL.search(html)
    if marker is None:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html[marker.end() :])
    except ValueError:
        return None
    job = obj.get("data", {}).get("job") if isinstance(obj, dict) else None
    return job if isinstance(job, dict) else None


class PhenomAdapter(JobSourceAdapter):
    """Phenom People career sites (``/widgets`` refineSearch JSON)."""

    name = "phenom"
    pinned = True
    fetches_descriptions = True
    listing_timeout = 45.0
    listing_max_bytes = 10_000_000

    def can_handle(self, url: str, content: str | None = None) -> bool:
        return (urlsplit(url).hostname or "").lower() in PHENOM_SITES

    # ------------------------------------------------------------------ URLs and body

    @staticmethod
    def _site(source_url: str) -> PhenomSite | None:
        return PHENOM_SITES.get((urlsplit(source_url).hostname or "").lower())

    @staticmethod
    def _origin(source_url: str) -> str:
        parts = urlsplit(source_url)
        return f"{parts.scheme or 'https'}://{parts.netloc}"

    def build_listing_url(
        self, source_url: str, *, page: int = 1, config: dict[str, Any] | None = None
    ) -> str:
        return f"{self._origin(source_url)}/widgets"

    def build_body(
        self,
        source_url: str,
        *,
        offset: int = 0,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The search body the site's own page posts (``refineSearch``, ``from`` paging)."""
        cfg = config or {}
        site = self._site(source_url)
        country_code, lang = _locale_of(source_url)
        body: dict[str, Any] = {
            "lang": f"{lang}_{country_code}",
            "deviceType": "desktop",
            "country": country_code,
            "pageName": "search-results",
            "ddoKey": "refineSearch",
            "sortBy": "",
            "subsearch": "",
            "from": offset,
            "jobs": True,
            "counts": True,
            "all_fields": ["category", "country", "state", "city", "postalCode", "jobType"],
            "size": int(cfg.get("page_size") or PHENOM_PAGE_SIZE),
            "clearAll": False,
            "jdsource": "facets",
            "isSliderEnable": False,
            "pageId": "page11",
            "siteType": "external",
            "keywords": str(cfg.get("keywords") or ""),
            "global": True,
            "locationData": {},
        }
        country = cfg["country"] if "country" in cfg else (site.country if site else None)
        if country:
            body["location"] = str(country)
            body["selected_fields"] = {"country": [str(country)]}
        return body

    def job_url(
        self, item: dict[str, Any], source_url: str, config: dict[str, Any] | None = None
    ) -> str | None:
        """``<origin>/<country>/<lang>/job/<id>/<Title-Slug>``; None if id or title is missing."""
        site = self._site(source_url)
        id_field = str((config or {}).get("id_field") or (site.id_field if site else "jobId"))
        job_id = _text(item.get(id_field))
        slug = slugify_title(str(item.get("title") or ""))
        if not job_id or not slug:
            return None
        country_code, lang = _locale_of(source_url)
        return f"{self._origin(source_url)}/{country_code}/{lang}/job/{job_id}/{slug}"

    # ------------------------------------------------------------------ parsing

    @staticmethod
    def _items(payload: Any) -> list[dict[str, Any]]:
        data = payload.get("refineSearch", {}).get("data", {}) if isinstance(payload, dict) else {}
        jobs = data.get("jobs") if isinstance(data, dict) else None
        return [j for j in jobs if isinstance(j, dict)] if isinstance(jobs, list) else []

    @staticmethod
    def parse_total(content: str) -> int | None:
        payload = _try_parse_json(content)
        refine = payload.get("refineSearch") if isinstance(payload, dict) else None
        total = refine.get("totalHits") if isinstance(refine, dict) else None
        return int(total) if isinstance(total, int) else None

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> list[DiscoveredJobSummary]:
        payload = _try_parse_json(content)
        site = self._site(source_url)
        id_field = str((config or {}).get("id_field") or (site.id_field if site else "jobId"))
        jobs: list[DiscoveredJobSummary] = []
        for item in self._items(payload):
            title = _text(item.get("title"))
            url = self.job_url(item, source_url, config)
            if not title or not url:
                continue
            jobs.append(
                DiscoveredJobSummary(
                    external_id=_text(item.get(id_field)),
                    title=title,
                    url=url,
                    canonical_url=canonicalize_job_url(url),
                    company=company_name or _text(item.get("companyName")),
                    location=_location_of(item),
                    department=_text(item.get("category")),
                    employment_type=_text(item.get("type")),
                    description=_text(item.get("descriptionTeaser")),
                    posted_at=_text(item.get("postedDate")),
                    raw_payload={
                        key: item[key]
                        for key in ("jobId", "jobSeqNo", "reqId", "applyUrl")
                        if item.get(key)
                    },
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
        job = _ddo_job(content)
        if job is None:
            extracted = extract_job_from_html(content, url=job_url)
        else:
            extracted = ExtractedJobData(
                company=company_name or _text(job.get("companyName")),
                title=_text(job.get("title")),
                location=_location_of(job),
                country=_text(job.get("country")),
                employment_type=_text(job.get("type")),
                description=html_to_plain_text(str(job.get("description") or "")) or None,
                application_url=job_url,
                external_job_id=_text(job.get("jobId")),
                extraction_method="phenom_ddo",
                extraction_methods_used=["phenom_ddo"],
            )
        if company_name and not extracted.company:
            extracted.company = company_name
        return extracted

    async def fetch_description(
        self,
        summary: DiscoveredJobSummary,
        fetch: FetchFn,
        *,
        source_url: str,
    ) -> str | None:
        response = await fetch(summary.url, timeout=30.0, max_bytes=3_000_000)
        if response.status_code >= 400:
            raise RuntimeError(f"Posting returned HTTP {response.status_code}")
        job = _ddo_job(response.text)
        text = html_to_plain_text(str(job.get("description") or "")) if job else ""
        return text.strip() or None

    # ------------------------------------------------------------------ fetching

    async def fetch_listings(
        self,
        source_url: str,
        fetch: FetchFn,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> list[DiscoveredJobSummary]:
        if self._site(source_url) is None:
            raise RuntimeError(f"No phenom site profile is known for {source_url}")
        page_cap = min(max_pages, MAX_PAGES) if max_pages else MAX_PAGES
        url = self.build_listing_url(source_url)
        results: dict[str, DiscoveredJobSummary] = {}
        offset = 0
        for _ in range(page_cap):
            response = await fetch(
                url,
                timeout=self.listing_timeout,
                max_bytes=self.listing_max_bytes,
                method="POST",
                json_body=self.build_body(source_url, offset=offset, config=config),
            )
            if response.status_code >= 400:
                raise RuntimeError(f"Source returned HTTP {response.status_code}")
            payload = _try_parse_json(response.text)
            if payload is None:
                raise RuntimeError("Source did not return JSON")
            raw_count = len(self._items(payload))
            before = len(results)
            for job in self.parse_listings(
                response.text, source_url, company_name=company_name, config=config
            ):
                results.setdefault(job.external_id or job.canonical_url, job)
            offset += raw_count
            total = self.parse_total(response.text)
            if raw_count == 0 or len(results) == before:
                break
            if total is not None and offset >= total:
                break
        return list(results.values())


ADAPTER_REGISTRY["phenom"] = PhenomAdapter()
