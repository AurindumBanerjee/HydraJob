"""Adapters for career sites whose job list is plain server-rendered HTML.

Two platforms are covered, each with a fixed markup shape:

* ``radancy`` - Radancy/TalentBrew sites (UnitedHealth, Intuit, Synopsys, BlackRock,
  Schwab). A search page lists jobs as ``<li><a href="/job/<city>/<slug>/<org>/<id>">``
  with an ``<h2>`` title and ``<span class="job-location">``; the enclosing
  ``<section id="search-results">`` carries ``data-total-results`` / ``data-total-pages``.
  The same fragment is served as ``{"results": "<html>"}`` by
  ``/search-jobs/results?CurrentPage=N&RecordsPerPage=100&...&Keywords=<kw>``, which gives
  100 jobs per request, so that endpoint is tried first. If it is missing the adapter
  falls back to the HTML search page with ``?p=N`` paging.
* ``successfactors`` - SAP SuccessFactors career sites (ExxonMobil, EY). A search page
  (``/search/?q=..&locationsearch=..``) has one ``<tr class="data-row">`` per job with an
  ``a.jobTitle-link`` and a ``span.jobLocation``, 25 rows per page, and a
  "Results 1 - 25 of 126" label. Further pages use ``&startrow=25``, ``50``, ...

Every request goes through the ``fetch`` callable the caller passes in (``polite_fetch`` in
production). A 403 or 429 is never retried or worked around; it raises.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    DiscoveredJobSummary,
    FetchFn,
    JobSourceAdapter,
    _try_parse_json,
)
from app.services.scraping.extractors import ExtractedJobData, extract_job_from_html
from app.services.scraping.url_utils import canonicalize_job_url

MAX_PAGES = 40
_BLOCKED_STATUSES = frozenset({403, 429})
_WS = re.compile(r"\s+")


def _clean(text: str) -> str:
    return _WS.sub(" ", text).strip()


def _classes(attrs: dict[str, str]) -> list[str]:
    return attrs.get("class", "").split()


def _last_segment(url: str) -> str | None:
    segments = [seg for seg in urlsplit(url).path.split("/") if seg]
    return segments[-1] if segments else None


def _check_status(status_code: int) -> None:
    if status_code >= 400:
        raise RuntimeError(f"Source returned HTTP {status_code}")


def _set_query(url: str, **params: str | None) -> str:
    """Return ``url`` with the given query params replaced (None removes the param)."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in params]
    query.extend((k, v) for k, v in params.items() if v is not None)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _summary(
    *,
    title: str,
    href: str,
    base_url: str,
    company_name: str | None,
    location: str | None,
    department: str | None = None,
    posted_at: str | None = None,
) -> DiscoveredJobSummary:
    full_url = urljoin(base_url, href)
    return DiscoveredJobSummary(
        external_id=_last_segment(full_url),
        title=title,
        url=full_url,
        canonical_url=canonicalize_job_url(full_url),
        company=company_name,
        location=location,
        department=department,
        posted_at=posted_at,
    )


# --------------------------------------------------------------------------- Radancy

RADANCY_HOSTS = (
    "careers.unitedhealthgroup.com",
    "jobs.intuit.com",
    "careers.synopsys.com",
    "careers.blackrock.com",
    "www.schwabjobs.com",
)
_RADANCY_TOTAL_RE = re.compile(r'data-total-results="(\d+)"')
_RADANCY_PAGES_RE = re.compile(r'data-total-pages="(\d+)"')
_RADANCY_JSON_QUERY = {
    "CurrentPage": "1",
    "RecordsPerPage": "100",
    "SearchResultsModuleName": "Search Results",
    "SearchFiltersModuleName": "Search Filters",
    "SortCriteria": "0",
    "SortDirection": "0",
    "SearchType": "5",
}


class _RadancyParser(HTMLParser):
    """Collects ``<a href=".../job/...">`` result links with their h2 title and location."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, Any]] = []
        self._row: dict[str, Any] | None = None
        self._field: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        if tag == "a":
            href = attr.get("href", "").strip()
            if "/job/" in urlsplit(href).path:
                self._row = {"href": href, "title": [], "text": [], "locations": [], "posted": []}
                self._field = None
        elif self._row is not None:
            if tag == "h2":
                self._field = "title"
            elif tag == "span" and "job-location" in _classes(attr):
                self._row["locations"].append([])
                self._field = "location"
            elif tag == "span" and "job-date-posted" in _classes(attr):
                self._field = "posted"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
            self._field = None
        elif tag in ("h2", "span"):
            self._field = None

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        self._row["text"].append(data)
        if self._field == "title":
            self._row["title"].append(data)
        elif self._field == "location" and self._row["locations"]:
            self._row["locations"][-1].append(data)
        elif self._field == "posted":
            self._row["posted"].append(data)


def _city_from_path(href: str) -> str | None:
    """City from ``/job/<city>/<slug>/<org>/<id>`` (``gurgaon`` -> ``Gurgaon``)."""
    segments = [seg for seg in urlsplit(href).path.split("/") if seg]
    if len(segments) >= 3 and segments[0] == "job":
        return unquote(segments[1]).replace("-", " ").title() or None
    return None


class RadancyAdapter(JobSourceAdapter):
    """Radancy / TalentBrew career sites (``/search-jobs`` pages and JSON fragments)."""

    name = "radancy"
    pinned = True
    listing_timeout = 45.0
    listing_max_bytes = 10_000_000

    def can_handle(self, url: str, content: str | None = None) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        return host in RADANCY_HOSTS and "/search-jobs" in parts.path.lower()

    @staticmethod
    def _html_of(content: str) -> str:
        """The HTML fragment: the ``results`` string of a JSON payload, else the content."""
        payload = _try_parse_json(content)
        if isinstance(payload, dict) and isinstance(payload.get("results"), str):
            return payload["results"]
        return content

    @staticmethod
    def parse_total(content: str) -> tuple[int | None, int | None]:
        """(``data-total-results``, ``data-total-pages``) of a page or JSON payload."""
        html = RadancyAdapter._html_of(content)
        total = _RADANCY_TOTAL_RE.search(html)
        pages = _RADANCY_PAGES_RE.search(html)
        return (int(total.group(1)) if total else None, int(pages.group(1)) if pages else None)

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        parser = _RadancyParser()
        parser.feed(self._html_of(content))
        parser.close()
        jobs: list[DiscoveredJobSummary] = []
        for row in parser.rows:
            title = _clean("".join(row["title"])) or _clean("".join(row["text"]))
            if not title:
                continue
            places = [_clean("".join(chunks)) for chunks in row["locations"]]
            location = " | ".join(dict.fromkeys(p for p in places if p))
            jobs.append(
                _summary(
                    title=title,
                    href=row["href"],
                    base_url=source_url,
                    company_name=company_name,
                    location=location or _city_from_path(row["href"]),
                    posted_at=_clean("".join(row["posted"])) or None,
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

    @staticmethod
    def _keywords(source_url: str, config: dict[str, Any] | None) -> str:
        configured = str((config or {}).get("keywords") or "").strip()
        if configured:
            return configured
        parts = urlsplit(source_url)
        segments = [seg for seg in parts.path.split("/") if seg]
        if "search-jobs" in segments:
            tail = segments[segments.index("search-jobs") + 1 :]
            if tail and tail[0] != "results":
                return unquote(tail[0])
        query = dict(parse_qsl(parts.query))
        return query.get("k") or query.get("Keywords") or "India"

    def build_json_url(
        self, source_url: str, *, page: int = 1, config: dict[str, Any] | None = None
    ) -> str:
        """The ``/search-jobs/results`` endpoint URL (100 jobs per page)."""
        parts = urlsplit(source_url)
        query = dict(_RADANCY_JSON_QUERY)
        query["CurrentPage"] = str(page)
        query["Keywords"] = self._keywords(source_url, config)
        path = "/search-jobs/results"
        return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), ""))

    def build_listing_url(
        self,
        source_url: str,
        *,
        page: int = 1,
        config: dict[str, Any] | None = None,
    ) -> str:
        """The HTML search page for ``page`` (``?p=N``); the JSON endpoint is separate."""
        return _set_query(source_url, p=str(page) if page > 1 else None)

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
        results: dict[str, DiscoveredJobSummary] = {}
        first = await fetch(
            self.build_json_url(source_url, config=config),
            timeout=self.listing_timeout,
            max_bytes=self.listing_max_bytes,
        )
        if first.status_code in _BLOCKED_STATUSES:
            raise RuntimeError(f"Source returned HTTP {first.status_code}")
        use_json = (
            first.status_code < 400
            and isinstance(_try_parse_json(first.text), dict)
            and bool(self.parse_listings(first.text, source_url))
        )

        def url_for(page: int) -> str:
            if use_json:
                return self.build_json_url(source_url, page=page, config=config)
            return self.build_listing_url(source_url, page=page, config=config)

        for page in range(1, page_cap + 1):
            if page == 1 and use_json:
                response = first
            else:
                response = await fetch(
                    url_for(page),
                    timeout=self.listing_timeout,
                    max_bytes=self.listing_max_bytes,
                )
            _check_status(response.status_code)
            added = 0
            for job in self.parse_listings(response.text, source_url, company_name=company_name):
                if (job.external_id or job.canonical_url) not in results:
                    added += 1
                    results[job.external_id or job.canonical_url] = job
            total, total_pages = self.parse_total(response.text)
            if added == 0:
                break
            if total is not None and len(results) >= total:
                break
            if total_pages is not None and page >= total_pages:
                break
        return list(results.values())


# ----------------------------------------------------------------------- SuccessFactors

SUCCESSFACTORS_PAGE_SIZE = 25
_SF_TOTAL_RE = re.compile(r"Results\s+\d[\d,]*\s*(?:-|–|—|to)\s*\d[\d,]*\s+of\s+([\d,]+)")
_TAG_RE = re.compile(r"<[^>]+>")


class _SuccessFactorsParser(HTMLParser):
    """Reads ``<tr class="data-row">`` rows: jobTitle-link, jobLocation, jobDepartment, jobDate."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, Any]] = []
        self._row: dict[str, Any] | None = None
        self._capture: str | None = None
        self._in_link = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        classes = _classes(attr)
        if tag == "tr" and "data-row" in classes:
            self._row = {"href": None, "title": "", "location": "", "department": "", "date": ""}
            return
        if self._row is None:
            return
        if tag == "a" and "jobTitle-link" in classes and self._row["href"] is None:
            self._row["href"] = attr.get("href", "").strip()
            self._in_link = True
        elif tag == "span" and self._capture is None:
            for css, key in (
                ("jobLocation", "location"),
                ("jobDepartment", "department"),
                ("jobDate", "date"),
            ):
                if css in classes and not self._row[key]:
                    self._capture = key
                    break

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._in_link = False
        elif tag == "span" and self._capture is not None:
            if self._row is not None and self._row[self._capture].strip():
                self._capture = None
        elif tag == "tr" and self._row is not None:
            if self._row["href"]:
                self.rows.append(self._row)
            self._row = None
            self._capture = None

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        if self._in_link:
            self._row["title"] += data
        elif self._capture is not None:
            self._row[self._capture] += data


class SuccessFactorsAdapter(JobSourceAdapter):
    """SAP SuccessFactors career sites with server-rendered ``/search/`` results."""

    name = "successfactors"
    pinned = True
    listing_timeout = 45.0
    listing_max_bytes = 10_000_000

    def can_handle(self, url: str, content: str | None = None) -> bool:
        parts = urlsplit(url)
        if not re.search(r"/search/?$", parts.path.lower()):
            return False
        if content is None:
            return False
        return "jobTitle-link" in content and "data-row" in content

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        parser = _SuccessFactorsParser()
        parser.feed(content)
        parser.close()
        jobs: list[DiscoveredJobSummary] = []
        for row in parser.rows:
            title = _clean(row["title"])
            if not title:
                continue
            jobs.append(
                _summary(
                    title=title,
                    href=row["href"],
                    base_url=source_url,
                    company_name=company_name,
                    location=_clean(row["location"]) or None,
                    department=_clean(row["department"]) or None,
                    posted_at=_clean(row["date"]) or None,
                )
            )
        return jobs

    @staticmethod
    def parse_total(content: str) -> int | None:
        """Total from "Results 1 - 25 of 126" (label text, else the table aria-label)."""
        text = _clean(_TAG_RE.sub(" ", content))
        match = _SF_TOTAL_RE.search(text) or _SF_TOTAL_RE.search(content)
        return int(match.group(1).replace(",", "")) if match else None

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

    def build_listing_url(
        self,
        source_url: str,
        *,
        page: int = 1,
        config: dict[str, Any] | None = None,
    ) -> str:
        size = int((config or {}).get("page_size") or SUCCESSFACTORS_PAGE_SIZE)
        return self.url_at_offset(source_url, size * (page - 1))

    @staticmethod
    def url_at_offset(source_url: str, offset: int) -> str:
        return _set_query(source_url, startrow=str(offset) if offset > 0 else None)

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
        results: dict[str, DiscoveredJobSummary] = {}
        offset = 0
        for _ in range(page_cap):
            response = await fetch(
                self.url_at_offset(source_url, offset),
                timeout=self.listing_timeout,
                max_bytes=self.listing_max_bytes,
            )
            _check_status(response.status_code)
            rows = self.parse_listings(response.text, source_url, company_name=company_name)
            added = 0
            for job in rows:
                if (job.external_id or job.canonical_url) not in results:
                    added += 1
                    results[job.external_id or job.canonical_url] = job
            offset += len(rows)
            total = self.parse_total(response.text)
            if added == 0 or (total is not None and offset >= total):
                break
        return list(results.values())


ADAPTER_REGISTRY["radancy"] = RadancyAdapter()
ADAPTER_REGISTRY["successfactors"] = SuccessFactorsAdapter()
