"""Single-site career adapters for pages that need their own small parser.

Apple (a JSON blob embedded in the HTML, paged), D. E. Shaw, AlphaGrep and Tiger Analytics
(server-rendered HTML lists). Every request goes through the ``fetch`` callable the caller
passes in, so robots.txt and the per-domain cooldown apply to each page.
"""

from __future__ import annotations

import html
import json
import math
import re
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    DiscoveredJobSummary,
    FetchFn,
    JobSourceAdapter,
    _append_page_query,
)
from app.services.scraping.extractors import ExtractedJobData, extract_job_from_html
from app.services.scraping.url_utils import canonicalize_job_url, extract_domain

_TAG_RE = re.compile(r"<[^>]+>")


def _text(fragment: str) -> str:
    """Plain text of an HTML fragment: tags dropped, entities decoded, spaces collapsed."""
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", fragment))).replace(" ,", ",").strip()


def _host_matches(url: str, *hosts: str) -> bool:
    host = extract_domain(url)
    return any(host == h or host.endswith(f".{h}") for h in hosts)


def _summary(
    *,
    title: str,
    url: str,
    company_name: str | None,
    external_id: str | None = None,
    canonical_url: str | None = None,
    **extra: Any,
) -> DiscoveredJobSummary:
    return DiscoveredJobSummary(
        external_id=external_id,
        title=title,
        url=url,
        canonical_url=canonical_url or canonicalize_job_url(url),
        company=company_name,
        **extra,
    )


class _SiteAdapter(JobSourceAdapter):
    """Base for adapters tied to one site: pinned, parse_job_detail via the HTML extractor."""

    pinned = True
    hosts: tuple[str, ...] = ()

    def can_handle(self, url: str, content: str | None = None) -> bool:
        return _host_matches(url, *self.hosts)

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


# --------------------------------------------------------------------------- Apple

_APPLE_HYDRATION_RE = re.compile(
    r'__staticRouterHydrationData\s*=\s*JSON\.parse\(\s*("(?:[^"\\]|\\.)*")\s*\)'
)
APPLE_PAGE_SIZE = 20
APPLE_MAX_PAGES = 15


def _apple_search_data(content: str) -> dict[str, Any]:
    """The ``loaderData.search`` object from the page's hydration script ({} if absent)."""
    match = _APPLE_HYDRATION_RE.search(content)
    if not match:
        return {}
    try:
        # The script holds a JSON string literal whose value is itself JSON: decode twice.
        data = json.loads(json.loads(match.group(1)))
    except (json.JSONDecodeError, TypeError):
        return {}
    search = (data.get("loaderData") or {}).get("search") if isinstance(data, dict) else None
    return search if isinstance(search, dict) else {}


class AppleJobsAdapter(_SiteAdapter):
    """jobs.apple.com: server-rendered search page with the results embedded as JSON."""

    name = "apple_jobs"
    hosts = ("jobs.apple.com",)
    listing_timeout = 45.0
    listing_max_bytes = 10_000_000

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        results = _apple_search_data(content).get("searchResults")
        if not isinstance(results, list):
            return []
        # Keep the locale of the page (/en-in/) when building detail URLs.
        locale = next(iter(urlsplit(source_url).path.strip("/").split("/")), "") or "en-in"
        if not re.fullmatch(r"[a-z]{2}-[a-z]{2}", locale):
            locale = "en-in"
        jobs: list[DiscoveredJobSummary] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            position_id = str(item.get("positionId") or "").strip()
            title = str(item.get("postingTitle") or "").strip()
            if not position_id or not title:
                continue
            slug = str(item.get("transformedPostingTitle") or "").strip()
            path = f"/{locale}/details/{position_id}" + (f"/{slug}" if slug else "")
            url = urljoin("https://jobs.apple.com", path)
            names = [
                str(loc.get("name") or "").strip()
                for loc in item.get("locations") or []
                if isinstance(loc, dict)
            ]
            team = item.get("team")
            jobs.append(
                _summary(
                    title=title,
                    url=url,
                    company_name=company_name,
                    external_id=position_id,
                    location=" | ".join(dict.fromkeys(n for n in names if n)) or None,
                    department=(
                        str(team.get("teamName") or "").strip() or None
                        if isinstance(team, dict)
                        else None
                    ),
                    description=str(item.get("jobSummary") or "").strip() or None,
                    posted_at=str(item.get("postDateInGMT") or "").strip() or None,
                    raw_payload=item,
                )
            )
        return jobs

    @staticmethod
    def total_records(content: str) -> int | None:
        try:
            return int(_apple_search_data(content).get("totalRecords"))
        except (TypeError, ValueError):
            return None

    def build_listing_url(
        self,
        source_url: str,
        *,
        page: int = 1,
        config: dict[str, Any] | None = None,
    ) -> str:
        return _append_page_query(source_url, page=page)

    async def fetch_listings(
        self,
        source_url: str,
        fetch: FetchFn,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> list[DiscoveredJobSummary]:
        page_cap = min(max_pages, APPLE_MAX_PAGES) if max_pages else APPLE_MAX_PAGES
        results: dict[str, DiscoveredJobSummary] = {}
        pages = 1
        page = 1
        while page <= min(pages, page_cap):
            response = await fetch(
                self.build_listing_url(source_url, page=page),
                timeout=self.listing_timeout,
                max_bytes=self.listing_max_bytes,
            )
            if response.status_code >= 400:
                raise RuntimeError(f"Source returned HTTP {response.status_code}")
            jobs = self.parse_listings(response.text, source_url, company_name=company_name)
            if not jobs:
                break
            for job in jobs:
                results.setdefault(job.external_id or job.canonical_url, job)
            if page == 1:
                total = self.total_records(response.text)
                per_page = len(jobs)
                pages = math.ceil(total / per_page) if total else 1
            page += 1
        return list(results.values())


# --------------------------------------------------------------------------- D. E. Shaw

_DESHAW_ROW_SPLIT_RE = re.compile(r'<div class="job"\s+data-job-id="')
_DESHAW_ID_RE = re.compile(r'^([^"]*)"')
_DESHAW_LINK_RE = re.compile(r'<a[^>]*id="job-description-a-tag"[^>]*href="([^"]+)"', re.S)
_DESHAW_LINK_ALT_RE = re.compile(r'<a[^>]*href="([^"]+)"[^>]*id="job-description-a-tag"', re.S)
_DESHAW_CATEGORY_RE = re.compile(r'<p class="category">(.*?)</p>', re.S)
_DESHAW_LOCATION_RE = re.compile(r'<span class="location">(.*?)</span>', re.S)
_DESHAW_TITLE_RE = re.compile(r'<span class="job-display-name">(.*?)</span>', re.S)
_DESHAW_BLURB_RE = re.compile(
    r'<span class="job-display-name">.*?</span>\s*<span>(.*?)</span>', re.S
)


class DeShawAdapter(_SiteAdapter):
    """deshaw.com/careers/open-roles: every open role in one server-rendered page."""

    name = "deshaw"
    hosts = ("deshaw.com",)
    listing_max_bytes = 10_000_000

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        jobs: list[DiscoveredJobSummary] = []
        seen: set[str] = set()
        for chunk in _DESHAW_ROW_SPLIT_RE.split(content)[1:]:
            id_match = _DESHAW_ID_RE.match(chunk)
            link = _DESHAW_LINK_RE.search(chunk) or _DESHAW_LINK_ALT_RE.search(chunk)
            title = _DESHAW_TITLE_RE.search(chunk)
            if not id_match or not link or not title:
                continue
            job_id = id_match.group(1).strip()
            # Drop the "?source=open-roles" tracking query.
            url = urljoin(source_url, html.unescape(link.group(1))).split("?", 1)[0]
            if not job_id or url in seen:
                continue
            seen.add(url)
            category = _DESHAW_CATEGORY_RE.search(chunk)
            location = _DESHAW_LOCATION_RE.search(chunk)
            blurb = _DESHAW_BLURB_RE.search(chunk)
            jobs.append(
                _summary(
                    title=_text(title.group(1)),
                    url=url,
                    company_name=company_name,
                    external_id=job_id,
                    location=_text(location.group(1)) or None if location else None,
                    department=_text(category.group(1)) or None if category else None,
                    # Only the teaser line of the description is on the list page.
                    description=_text(blurb.group(1)) or None if blurb else None,
                )
            )
        return jobs


# --------------------------------------------------------------------------- AlphaGrep

_ALPHA_ROW_RE = re.compile(
    r"""<a\s[^>]*href=['"]([^'"]*career-opportunity/\?jid=[^'"]+)['"][^>]*>(.*?)</a>""",
    re.S | re.I,
)
_ALPHA_TITLE_RE = re.compile(r'<p[^>]*class="[^"]*eut-job-title[^"]*"[^>]*>(.*?)</p>', re.S)
_ALPHA_LOCATION_RE = re.compile(
    r"""<span[^>]*class=['"][^'"]*jobLocation[^'"]*['"][^>]*>(.*?)</span>""", re.S
)


class AlphaGrepAdapter(_SiteAdapter):
    """alpha-grep.com/career/: static list of roles, location text per role."""

    name = "alphagrep"
    hosts = ("alpha-grep.com",)

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        jobs: list[DiscoveredJobSummary] = []
        seen: set[str] = set()
        for match in _ALPHA_ROW_RE.finditer(content):
            body = match.group(2)
            title = _ALPHA_TITLE_RE.search(body)
            if not title:
                continue
            url = urljoin(source_url, html.unescape(match.group(1)))
            jid = (parse_qs(urlsplit(url).query).get("jid") or [""])[0]
            if not jid or jid in seen:
                continue
            seen.add(jid)
            location = _ALPHA_LOCATION_RE.search(body)
            jobs.append(
                _summary(
                    title=_text(title.group(1)),
                    url=url,
                    company_name=company_name,
                    external_id=jid,
                    location=_text(location.group(1)) or None if location else None,
                )
            )
        return jobs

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
            self.build_listing_url(source_url, config=config),
            timeout=self.listing_timeout,
            max_bytes=self.listing_max_bytes,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Source returned HTTP {response.status_code}")
        # /career/ redirects to the bare host: build job URLs from where the page was served.
        base = getattr(response, "final_url", None) or source_url
        return self.parse_listings(response.text, base, company_name=company_name)


# --------------------------------------------------------------------------- Tiger Analytics

_TIGER_ROW_SPLIT_RE = re.compile(r'<div class="row all-jobs-list-wrap"')
_TIGER_TAB_RE = re.compile(r'class="job_rtab"\s+id="([^"]+)"')
_TIGER_TITLE_RE = re.compile(r'<div class="jobs-title[^"]*">(.*?)</div>', re.S)
_TIGER_LOCATION_RE = re.compile(r'<div class="jobs-location[^"]*">(.*?)</div>', re.S)
_TIGER_EXP_RE = re.compile(r'<span class="job-exp-year">(.*?)</span>', re.S)
_TIGER_HREF_RE = re.compile(r'<a[^>]*href="([^"]+)"', re.S)
_TIGER_COUNTRIES = {
    "US": "United States",
    "CA": "Canada",
    "GB": "United Kingdom",
    "UK": "United Kingdom",
    "AU": "Australia",
    "SG": "Singapore",
    "IN": "India",
}


def _tiger_external_id(url: str) -> str:
    parts = urlsplit(url)
    last = (parts.fragment or parts.path).rstrip("/").rsplit("/", 1)[-1]
    return last


class TigerAnalyticsAdapter(_SiteAdapter):
    """tigeranalytics.com/about-us/current-openings/: all regions' jobs in one page.

    Rows carry only a country code (the India tab says "India"), so the location is the
    country name; the Apply link goes to Workable or to Tiger's own hash-routed job board.
    """

    name = "tiger_analytics"
    hosts = ("tigeranalytics.com",)
    listing_max_bytes = 10_000_000

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        tabs = [(m.start(), m.group(1)) for m in _TIGER_TAB_RE.finditer(content)]
        jobs: list[DiscoveredJobSummary] = []
        seen: set[str] = set()
        offset = 0
        for chunk in _TIGER_ROW_SPLIT_RE.split(content)[1:]:
            # Position of this row in the page, to find which region tab it sits in.
            offset = content.index(chunk, offset)
            title = _TIGER_TITLE_RE.search(chunk)
            link = _TIGER_HREF_RE.search(chunk)
            if not title or not link:
                continue
            url = urljoin(source_url, html.unescape(link.group(1)).strip())
            if url in seen:
                continue
            seen.add(url)
            raw_loc = _TIGER_LOCATION_RE.search(chunk)
            code = _text(raw_loc.group(1)) if raw_loc else ""
            region = next((name for start, name in reversed(tabs) if start < offset), "")
            location = _TIGER_COUNTRIES.get(code.upper(), code) or region.title() or None
            exp = _TIGER_EXP_RE.search(chunk)
            payload: dict[str, Any] = {"country": code, "region_tab": region}
            if exp and _text(exp.group(1)) not in ("", "NA"):
                payload["experience"] = _text(exp.group(1))
            hash_routed = "#!/" in url
            jobs.append(
                _summary(
                    title=_text(title.group(1)),
                    url=url,
                    company_name=company_name,
                    external_id=_tiger_external_id(url),
                    # canonicalize_job_url drops the fragment, which is the job id here.
                    canonical_url=url if hash_routed else None,
                    location=location,
                    raw_payload=payload,
                )
            )
        return jobs


ADAPTER_REGISTRY["apple_jobs"] = AppleJobsAdapter()
ADAPTER_REGISTRY["deshaw"] = DeShawAdapter()
ADAPTER_REGISTRY["alphagrep"] = AlphaGrepAdapter()
ADAPTER_REGISTRY["tiger_analytics"] = TigerAnalyticsAdapter()
