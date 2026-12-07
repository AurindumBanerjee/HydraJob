"""Adapters for two SuccessFactors-hosted career sites the generic ``successfactors`` one misses.

* ``sap_careers`` - jobs.sap.com. SAP replaced the classic ``/search/`` table with a Next.js
  site (``/search/`` now 301-redirects to ``/en/jobs/``). The job list is server-rendered
  into ``self.__next_f.push([1,"..."])`` script chunks as ``"jobs":[{id,title,url,teams,
  locations,displayDate,workPattern,contractType}, ...]`` next to ``totalPages`` /
  ``totalJobs``; 12 jobs per page. The site's own filter is the ``country`` query param
  (``/en/jobs/?country=India&page=2``), which does restrict the list (61 India jobs of
  1312 at the time of writing). The old ``?q=`` search param is disallowed for all crawlers
  in robots.txt, so it is never sent: an old-style ``/search/?q=&locationsearch=India``
  source URL is rewritten to ``/en/jobs/?country=India``. Each job page carries a
  ``JobPosting`` JSON-LD block with the full description (one request per job via
  ``fetch_description``).
* ``standard_chartered`` - jobs.standardchartered.com. The search page is a client-side
  (Unify) app with no public list endpoint (the ``/services/`` paths are disallowed in
  robots.txt, and none is invented here). ``/sitemap.xml`` lists every open job as
  ``/job/<City>-<Title-words>/<id>/``, so the list is that one sitemap request, filtered to
  Indian cities by the slug prefix; titles are rebuilt from the slug (hyphens become
  spaces). The job page holds the exact title, location and a full HTML description in
  schema.org microdata (no JSON-LD); ``fetch_description`` reads it, one request per job.

Every request goes through the ``fetch`` callable the caller passes in. A 403 or 429 is never
retried or worked around; it raises.
"""

from __future__ import annotations

import html
import json
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    DiscoveredJobSummary,
    FetchFn,
    JobSourceAdapter,
)
from app.services.scraping.extractors import (
    ExtractedJobData,
    extract_job_from_html,
    html_to_plain_text,
)
from app.services.scraping.html_list_adapters import _check_status, _classes, _clean
from app.services.scraping.url_utils import canonicalize_job_url, extract_domain

MAX_PAGES = 40
SAP_HOST = "jobs.sap.com"
SAP_PAGE_SIZE = 12
SC_HOST = "jobs.standardchartered.com"

_NEXT_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_SAP_TOTAL_PAGES_RE = re.compile(r'"totalPages"\s*:\s*(\d+)')
_SAP_TOTAL_JOBS_RE = re.compile(r'"totalJobs"\s*:\s*(\d+)\s*,\s*"currentPage"')


def _host_is(url: str, host: str) -> bool:
    domain = extract_domain(url)
    return domain == host or domain.endswith(f".{host}")


def _plain(fragment: str) -> str | None:
    text = html_to_plain_text(fragment) if "<" in fragment or "&" in fragment else fragment
    return text.strip() or None


def _detail_from_html(content: str, job_url: str, company_name: str | None) -> ExtractedJobData:
    extracted = extract_job_from_html(content, url=job_url)
    if company_name and not extracted.company:
        extracted.company = company_name
    return extracted


# --------------------------------------------------------------------------------- SAP


def _sap_flight_text(content: str) -> str:
    """The concatenated Next.js flight payload (the decoded ``push`` string chunks)."""
    parts: list[str] = []
    for literal in _NEXT_PUSH_RE.findall(content):
        try:
            parts.append(json.loads(literal))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def _sap_jobs(content: str) -> list[dict[str, Any]]:
    flight = _sap_flight_text(content)
    start = flight.find('"jobs":[')
    if start < 0:
        return []
    try:
        jobs, _ = json.JSONDecoder().raw_decode(flight[start + len('"jobs":') :])
    except json.JSONDecodeError:
        return []
    return [job for job in jobs if isinstance(job, dict)] if isinstance(jobs, list) else []


class SapCareersAdapter(JobSourceAdapter):
    """jobs.sap.com: job list embedded in the Next.js page, filtered by ``?country=``."""

    name = "sap_careers"
    pinned = True
    fetches_descriptions = True
    listing_timeout = 45.0
    listing_max_bytes = 10_000_000

    def can_handle(self, url: str, content: str | None = None) -> bool:
        return _host_is(url, SAP_HOST)

    @staticmethod
    def parse_totals(content: str) -> tuple[int | None, int | None]:
        """(``totalJobs``, ``totalPages``) from the page's flight data."""
        flight = _sap_flight_text(content)
        jobs = _SAP_TOTAL_JOBS_RE.search(flight)
        pages = _SAP_TOTAL_PAGES_RE.search(flight)
        return (int(jobs.group(1)) if jobs else None, int(pages.group(1)) if pages else None)

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        summaries: list[DiscoveredJobSummary] = []
        for item in _sap_jobs(content):
            title = _clean(str(item.get("title") or ""))
            href = str(item.get("url") or "").strip()
            if not title or not href:
                continue
            url = urljoin(f"https://{SAP_HOST}/", href)
            summaries.append(
                DiscoveredJobSummary(
                    external_id=str(item.get("id") or "").strip() or None,
                    title=title,
                    url=url,
                    canonical_url=canonicalize_job_url(url),
                    company=company_name,
                    location=_clean(str(item.get("locations") or "")) or None,
                    department=_clean(str(item.get("teams") or "")) or None,
                    employment_type=_clean(str(item.get("contractType") or "")) or None,
                    workplace_type=_clean(str(item.get("workPattern") or "")) or None,
                    posted_at=str(item.get("displayDate") or "").strip() or None,
                )
            )
        return summaries

    def parse_job_detail(
        self,
        content: str,
        job_url: str,
        *,
        company_name: str | None = None,
    ) -> ExtractedJobData:
        return _detail_from_html(content, job_url, company_name)

    @staticmethod
    def normalize_source_url(source_url: str, config: dict[str, Any] | None = None) -> str:
        """The list URL to page through.

        Old ``/search/?q=..&locationsearch=India`` URLs become ``/en/jobs/?country=India``;
        ``q`` is dropped (robots.txt disallows it). ``config['country']`` fills in a missing
        country filter.
        """
        parts = urlsplit(source_url)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
        path = parts.path
        if re.match(r"^/search/?$", path, re.IGNORECASE):
            path = "/en/jobs/"
            query = [
                ("country" if k == "locationsearch" else k, v)
                for k, v in query
                if k != "q" and v != ""
            ]
        query = [(k, v) for k, v in query if k not in ("page", "q")]
        configured = str((config or {}).get("country") or "").strip()
        if configured and not any(k == "country" for k, _ in query):
            query.append(("country", configured))
        return urlunsplit(
            (parts.scheme or "https", parts.netloc or SAP_HOST, path, urlencode(query), "")
        )

    def build_listing_url(
        self,
        source_url: str,
        *,
        page: int = 1,
        config: dict[str, Any] | None = None,
    ) -> str:
        base = urlsplit(self.normalize_source_url(source_url, config))
        query = parse_qsl(base.query, keep_blank_values=True)
        if page > 1:
            query.append(("page", str(page)))
        return urlunsplit((base.scheme, base.netloc, base.path, urlencode(query), ""))

    async def fetch_listings(
        self,
        source_url: str,
        fetch: FetchFn,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> list[DiscoveredJobSummary]:
        page_cap = min(max_pages, MAX_PAGES) if max_pages else MAX_PAGES
        needle = str((config or {}).get("location_contains") or "").strip().lower()
        results: dict[str, DiscoveredJobSummary] = {}
        for page in range(1, page_cap + 1):
            response = await fetch(
                self.build_listing_url(source_url, page=page, config=config),
                timeout=self.listing_timeout,
                max_bytes=self.listing_max_bytes,
            )
            _check_status(response.status_code)
            rows = self.parse_listings(response.text, source_url, company_name=company_name)
            added = 0
            for job in rows:
                key = job.external_id or job.canonical_url
                if key in results:
                    continue
                added += 1
                if needle and needle not in (job.location or "").lower():
                    continue
                results[key] = job
            _, total_pages = self.parse_totals(response.text)
            if added == 0 or (total_pages is not None and page >= total_pages):
                break
        return list(results.values())

    async def fetch_description(
        self,
        summary: DiscoveredJobSummary,
        fetch: FetchFn,
        *,
        source_url: str,
    ) -> str | None:
        response = await fetch(summary.url, timeout=30.0, max_bytes=2_000_000)
        _check_status(response.status_code)
        description = self.parse_job_detail(response.text, summary.url).description
        return _plain(description) if description else None


# ---------------------------------------------------------------- Standard Chartered

# Slug prefixes (lower-case, hyphen-joined) of Indian cities seen in the sitemap, plus
# a few more Standard Chartered India offices. ``config['cities']`` replaces this list.
SC_INDIA_CITIES = (
    "ahmedabad",
    "bangalore",
    "bengaluru",
    "chandigarh",
    "chennai",
    "coimbatore",
    "delhi",
    "gandhinagar",
    "gurgaon",
    "gurugram",
    "hyderabad",
    "jaipur",
    "jodhpur",
    "kanpur",
    "kochi",
    "kolkata",
    "lucknow",
    "mumbai",
    "nagpur",
    "navi-mumbai",
    "new-delhi",
    "noida",
    "patna",
    "pune",
    "thane",
)
_SC_JOB_PATH_RE = re.compile(r"^/job/([^/]+)/(\d+)/?$")
_LOC_RE = re.compile(
    r"<url>.*?<loc>\s*([^<]+?)\s*</loc>(?:.*?<lastmod>\s*([^<]+?)\s*</lastmod>)?.*?</url>",
    re.DOTALL,
)


def _sc_split_slug(slug: str, cities: tuple[str, ...]) -> tuple[str, str] | None:
    """(city, title words) when the slug starts with a known city, else None."""
    words = unquote(slug).split("-")
    for city in sorted(cities, key=lambda c: -c.count("-")):
        n = city.count("-") + 1
        if len(words) > n and "-".join(words[:n]).lower() == city:
            return " ".join(words[:n]), " ".join(words[n:])
    return None


_VOID_TAGS = frozenset({"br", "hr", "img", "input", "meta", "link", "wbr"})


class _ScDetailParser(HTMLParser):
    """Reads the schema.org microdata and layout tokens of a Standard Chartered job page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self.description: list[str] = []
        self.tokens: dict[str, str] = {}
        self._desc_depth = 0
        self._title_span = False
        self._label: str | None = None
        self._token_label: list[str] = []
        self._in_label = False
        self._token_value: list[str] | None = None
        self._value_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        if self._desc_depth:
            if tag not in _VOID_TAGS:
                self._desc_depth += 1
            self.description.append(self.get_starttag_text() or "")
            return
        if tag == "span" and attr.get("itemprop") == "description":
            self._desc_depth = 1
            return
        if tag == "span" and attr.get("itemprop") == "title":
            self._title_span = True
            return
        if tag == "span" and "joblayouttoken-label" in _classes(attr):
            self._in_label = True
            self._token_label = []
            return
        if tag == "span" and self._label and self._token_value is None:
            self._token_value = []
            self._value_depth = 1

    def handle_endtag(self, tag: str) -> None:
        if self._desc_depth:
            if tag in _VOID_TAGS:
                return
            self._desc_depth -= 1
            if self._desc_depth:
                self.description.append(f"</{tag}>")
            return
        if tag != "span":
            return
        if self._title_span:
            self._title_span = False
        elif self._in_label:
            self._in_label = False
            self._label = _clean("".join(self._token_label)).rstrip(":").strip().lower() or None
        elif self._token_value is not None:
            self._value_depth -= 1
            if self._value_depth <= 0:
                if self._label:
                    self.tokens.setdefault(self._label, _clean("".join(self._token_value)))
                self._label = None
                self._token_value = None

    def handle_data(self, data: str) -> None:
        if self._desc_depth:
            self.description.append(html.escape(data, quote=False))
        elif self._title_span:
            self.title.append(data)
        elif self._in_label:
            self._token_label.append(data)
        elif self._token_value is not None:
            self._token_value.append(data)


class StandardCharteredAdapter(JobSourceAdapter):
    """jobs.standardchartered.com: India jobs from ``/sitemap.xml``, details per job page."""

    name = "standard_chartered"
    pinned = True
    fetches_descriptions = True
    listing_timeout = 45.0
    listing_max_bytes = 10_000_000

    def can_handle(self, url: str, content: str | None = None) -> bool:
        return _host_is(url, SC_HOST)

    @staticmethod
    def sitemap_url(source_url: str) -> str:
        parts = urlsplit(source_url)
        return urlunsplit(
            (parts.scheme or "https", parts.netloc or SC_HOST, "/sitemap.xml", "", "")
        )

    @staticmethod
    def _cities(config: dict[str, Any] | None) -> tuple[str, ...]:
        configured = (config or {}).get("cities")
        if isinstance(configured, list) and configured:
            return tuple(
                str(c).strip().lower().replace(" ", "-") for c in configured if str(c).strip()
            )
        return SC_INDIA_CITIES

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> list[DiscoveredJobSummary]:
        cities = self._cities(config)
        jobs: dict[str, DiscoveredJobSummary] = {}
        for loc, lastmod in _LOC_RE.findall(content):
            url = html.unescape(loc)
            match = _SC_JOB_PATH_RE.match(urlsplit(url).path)
            if not match:
                continue
            split = _sc_split_slug(match.group(1), cities)
            if split is None:
                continue
            city, title = split
            job_id = match.group(2)
            jobs.setdefault(
                job_id,
                DiscoveredJobSummary(
                    external_id=job_id,
                    title=_clean(title),
                    url=url,
                    canonical_url=canonicalize_job_url(url),
                    company=company_name,
                    location=f"{city}, India",
                    posted_at=lastmod or None,
                ),
            )
        return list(jobs.values())

    def parse_job_detail(
        self,
        content: str,
        job_url: str,
        *,
        company_name: str | None = None,
    ) -> ExtractedJobData:
        parser = _ScDetailParser()
        parser.feed(content)
        parser.close()
        description_html = "".join(parser.description).strip()
        extracted = extract_job_from_html(content, url=job_url)
        title = _clean("".join(parser.title))
        if title:
            extracted.title = title
        location = parser.tokens.get("job location")
        if location:
            extracted.location = location
        if parser.tokens.get("requisition number"):
            extracted.external_job_id = parser.tokens["requisition number"]
        if parser.tokens.get("work type"):
            extracted.workplace_type = extracted.workplace_type or parser.tokens["work type"]
        if description_html:
            extracted.description = html_to_plain_text(description_html).strip() or None
        extracted.company = company_name or extracted.company or "Standard Chartered"
        return extracted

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
            self.sitemap_url(source_url),
            timeout=self.listing_timeout,
            max_bytes=self.listing_max_bytes,
        )
        _check_status(response.status_code)
        jobs = self.parse_listings(
            response.text, source_url, company_name=company_name, config=config
        )
        cap = int((config or {}).get("max_jobs") or 0)
        return jobs[:cap] if cap > 0 else jobs

    async def fetch_description(
        self,
        summary: DiscoveredJobSummary,
        fetch: FetchFn,
        *,
        source_url: str,
    ) -> str | None:
        response = await fetch(summary.url, timeout=30.0, max_bytes=2_000_000)
        _check_status(response.status_code)
        return self.parse_job_detail(response.text, summary.url).description


ADAPTER_REGISTRY["sap_careers"] = SapCareersAdapter()
ADAPTER_REGISTRY["standard_chartered"] = StandardCharteredAdapter()
