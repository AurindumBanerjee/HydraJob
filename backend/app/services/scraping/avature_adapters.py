"""Adapter for Avature career portals (Deloitte, Two Sigma).

Avature portals render a server-side job list. Each job is an ``<article class="...
article--result">`` with an ``<h3>`` link to ``/<portal>/JobDetail/<slug>/<id>``. The list is
paged with ``?jobRecordsPerPage=10&jobOffset=N`` links, and the page marks the following
page with ``<a class="paginationNextLink" href=...>``. The adapter follows that link, so it
never invents a URL. Two layouts exist:

* Deloitte (``/en_US/careers/SearchJobs/India``): the subtitle holds ``entity | firm |
  location`` spans, ``<span class='jobListTotalRecords'>`` carries the total.
* Two Sigma (``/careers/OpenRoles``): the first ``paragraph_inner-span`` in
  ``article__header__content__text`` is the location, e.g. ``United States - NY New York``.

Avature search lists carry no country filter that is readable from the page, so listings are
filtered to India after parsing (``india_only``, on by default). Rows whose location is
"Multiple Locations" or missing are dropped unless ``keep_unknown_location`` is set.

Every request goes through the ``fetch`` callable passed in (``polite_fetch`` in production).
A 403 or 429 is never retried or worked around; it raises.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    DiscoveredJobSummary,
    FetchFn,
    JobSourceAdapter,
)
from app.services.scraping.extractors import ExtractedJobData, extract_job_from_html
from app.services.scraping.url_utils import canonicalize_job_url

MAX_PAGES = 80
AVATURE_HOSTS = ("apply.deloitte.com", "careers.twosigma.com")
_WS = re.compile(r"\s+")
_TOTAL_RE = re.compile(r"jobListTotalRecords['\"]?>\s*([\d,]+)")
_JOB_PATH_RE = re.compile(r"/JobDetail/", re.IGNORECASE)
_INDIA_RE = re.compile(
    r"\b(india|bengaluru|bangalore|mumbai|navi mumbai|hyderabad|pune|gurgaon|gurugram|noida|"
    r"chennai|kolkata|delhi|new delhi|ahmedabad|kochi|coimbatore|jaipur|chandigarh|indore|"
    r"thiruvananthapuram|trivandrum|bhubaneswar|mysuru|mysore|nagpur|lucknow|vadodara)\b",
    re.IGNORECASE,
)
_UNKNOWN_LOCATIONS = frozenset({"multiple locations", "multiple", "various"})


def _clean(text: str) -> str:
    return _WS.sub(" ", text).strip()


def _classes(attrs: dict[str, str]) -> list[str]:
    return attrs.get("class", "").split()


def is_india_location(location: str | None) -> bool:
    return bool(location and _INDIA_RE.search(location))


def _set_query(url: str, **params: str | None) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in params]
    query.extend((k, v) for k, v in params.items() if v is not None)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


class _AvatureParser(HTMLParser):
    """Reads ``article--result`` blocks plus the next-page link."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, Any]] = []
        self.next_href: str | None = None
        self._row: dict[str, Any] | None = None
        self._depth = 0
        self._in_title_link = False
        self._span_target: str | None = None
        self._in_content_p = False
        self._in_subtitle = False
        self._in_header_text = False
        self._header_text_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        classes = _classes(attr)
        if tag == "a" and "paginationNextLink" in classes and attr.get("href"):
            self.next_href = attr["href"].strip()
        if tag == "article" and "article--result" in classes:
            self._row = {"href": None, "title": "", "spans": [], "teaser": ""}
            self._depth = 1
            return
        if self._row is None:
            return
        if tag == "article":
            self._depth += 1
        if tag == "a" and self._row["href"] is None and _JOB_PATH_RE.search(attr.get("href", "")):
            self._row["href"] = attr["href"].strip()
            self._in_title_link = True
        elif tag == "div" and "article__header__content__text" in classes:
            self._in_header_text = True
            self._header_text_depth = 0
        elif tag == "div" and self._in_header_text:
            self._header_text_depth += 1
        elif tag == "div" and "article__header__text__subtitle" in classes:
            self._in_subtitle = True
        elif tag == "span" and (self._in_subtitle or self._in_header_text):
            # Location spans sit directly in the header text (Two Sigma) or subtitle (Deloitte);
            # sub-text spans (function, level) live in a nested div and are skipped.
            if not (self._in_header_text and self._header_text_depth > 0):
                self._row["spans"].append("")
                self._span_target = "span"
        elif tag == "p" and "paragraph" in classes and not self._in_header_text:
            self._in_content_p = True

    def handle_endtag(self, tag: str) -> None:
        if self._row is None:
            return
        if tag == "a":
            self._in_title_link = False
        elif tag == "span":
            self._span_target = None
        elif tag == "p":
            self._in_content_p = False
        elif tag == "div":
            if self._in_header_text:
                if self._header_text_depth > 0:
                    self._header_text_depth -= 1
                else:
                    self._in_header_text = False
            elif self._in_subtitle:
                self._in_subtitle = False
        elif tag == "article":
            self._depth -= 1
            if self._depth <= 0:
                if self._row["href"]:
                    self.rows.append(self._row)
                self._row = None
                self._in_title_link = self._in_subtitle = self._in_header_text = False
                self._span_target = None

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        if self._in_title_link:
            self._row["title"] += data
        elif self._span_target and self._row["spans"]:
            self._row["spans"][-1] += data
        elif self._in_content_p:
            self._row["teaser"] += data


class AvatureAdapter(JobSourceAdapter):
    """Avature career portals with server-rendered ``SearchJobs`` / ``OpenRoles`` lists."""

    name = "avature"
    pinned = True
    listing_timeout = 45.0
    listing_max_bytes = 10_000_000

    def can_handle(self, url: str, content: str | None = None) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if host in AVATURE_HOSTS:
            return True
        if content is None:
            return False
        return "article--result" in content and "jobOffset=" in content

    @staticmethod
    def parse_total(content: str) -> int | None:
        match = _TOTAL_RE.search(content)
        return int(match.group(1).replace(",", "")) if match else None

    @staticmethod
    def parse_next_url(content: str, source_url: str) -> str | None:
        parser = _AvatureParser()
        parser.feed(content)
        parser.close()
        return urljoin(source_url, parser.next_href) if parser.next_href else None

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
        india_only: bool = True,
        keep_unknown_location: bool = False,
    ) -> list[DiscoveredJobSummary]:
        parser = _AvatureParser()
        parser.feed(content)
        parser.close()
        jobs: list[DiscoveredJobSummary] = []
        for row in parser.rows:
            title = _clean(row["title"])
            if not title:
                continue
            spans = [_clean(s) for s in row["spans"]]
            spans = [s for s in spans if s]
            location = self._location(spans)
            if india_only and not is_india_location(location):
                unknown = location is None or location.lower() in _UNKNOWN_LOCATIONS
                if not (keep_unknown_location and unknown):
                    continue
            full_url = urljoin(source_url, row["href"])
            segments = [seg for seg in urlsplit(full_url).path.split("/") if seg]
            jobs.append(
                DiscoveredJobSummary(
                    external_id=segments[-1] if segments else None,
                    title=title,
                    url=full_url,
                    canonical_url=canonicalize_job_url(full_url),
                    company=company_name,
                    location=location,
                    description=_clean(row["teaser"]) or None,
                )
            )
        return jobs

    @staticmethod
    def _location(spans: list[str]) -> str | None:
        """Deloitte lists ``entity | firm | location``: the last span is the place.
        Two Sigma lists only the location first, so its first span is the place."""
        if not spans:
            return None
        for span in spans:
            if is_india_location(span):
                return span
        return spans[-1]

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
        """First page is ``source_url``; later pages use ``jobRecordsPerPage``/``jobOffset``."""
        size = int((config or {}).get("page_size") or 10)
        if page <= 1 and not (config or {}).get("page_size"):
            return source_url
        return _set_query(
            source_url,
            jobRecordsPerPage=str(size),
            jobOffset=str(size * (page - 1)) if page > 1 else None,
        )

    async def fetch_listings(
        self,
        source_url: str,
        fetch: FetchFn,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> list[DiscoveredJobSummary]:
        cfg = config or {}
        india_only = bool(cfg.get("india_only", True))
        keep_unknown = bool(cfg.get("keep_unknown_location", False))
        page_cap = min(max_pages, MAX_PAGES) if max_pages else MAX_PAGES
        results: dict[str, DiscoveredJobSummary] = {}
        seen_pages: set[str] = set()
        url: str | None = self.build_listing_url(source_url, config=config)
        for _ in range(page_cap):
            if url is None or url in seen_pages:
                break
            seen_pages.add(url)
            response = await fetch(
                url, timeout=self.listing_timeout, max_bytes=self.listing_max_bytes
            )
            if response.status_code >= 400:
                raise RuntimeError(f"Source returned HTTP {response.status_code}")
            for job in self.parse_listings(
                response.text,
                source_url,
                company_name=company_name,
                india_only=india_only,
                keep_unknown_location=keep_unknown,
            ):
                results.setdefault(job.external_id or job.canonical_url, job)
            url = self.parse_next_url(response.text, url)
        return list(results.values())


ADAPTER_REGISTRY["avature"] = AvatureAdapter()
