"""Adapters for sites whose job list comes from a public JSON API.

Greenhouse, Lever and Ashby return everything in one GET. These sites need more:
paging (Amazon, Workday), a POST body (Workday) or just a mapping from their own
field names to ours (Jane Street, Atlassian, Optiver). Each site is described by a
``JsonApiProfile``; ``JsonApiAdapter`` picks the profile from the career URL host and
``WorkdayAdapter`` builds one from a ``*.myworkdayjobs.com`` URL.

Every request goes through the ``fetch`` callable the caller passes in (``polite_fetch``
in production), so robots.txt and the per-domain cooldown apply to each page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urljoin, urlsplit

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
from app.services.scraping.url_utils import canonicalize_job_url, extract_domain

# Output fields whose several source values are joined (everything else takes the first
# non-empty value) and the separator used.
_JOINED_FIELDS = {"location": " | ", "description": "\n\n"}
_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


def _dig(obj: Any, path: str) -> Any:
    """Follow a dotted path through dicts and list indexes; None if any step is missing."""
    current = obj
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def _texts(value: Any) -> list[str]:
    if value is None or isinstance(value, dict):
        return []
    if isinstance(value, list):
        return [text for entry in value for text in _texts(entry)]
    text = str(value).strip()
    return [text] if text else []


def _resolve(spec: str, item: dict[str, Any]) -> list[str]:
    """Value(s) for one spec: a dotted path, or a ``{path}`` template (all parts must exist)."""
    if "{" not in spec:
        return _texts(_dig(item, spec))
    missing = False

    def fill(match: re.Match[str]) -> str:
        nonlocal missing
        found = _texts(_dig(item, match.group(1)))
        if not found:
            missing = True
        return found[0] if found else ""

    rendered = _PLACEHOLDER.sub(fill, spec)
    return [] if missing else [rendered]


@dataclass(frozen=True)
class JsonApiProfile:
    """How to request and read one site's job API."""

    request_url: str  # may contain {limit} and {offset}
    fields: dict[str, tuple[str, ...]]
    items_path: str = ""  # dotted path to the job list ("" = the payload itself)
    total_path: str | None = None
    page_size: int | None = None  # None = a single request, no paging
    method: str = "GET"
    body: dict[str, Any] | None = None  # "$limit" / "$offset" values are filled per page
    max_pages: int = 30
    value_maps: dict[str, dict[str, str]] = field(default_factory=dict)
    prepare: Any = None  # optional callable(item) -> item, run before field mapping


def _map_item(
    profile: JsonApiProfile,
    item: dict[str, Any],
    *,
    request_url: str,
    company_name: str | None,
) -> DiscoveredJobSummary | None:
    if profile.prepare is not None:
        item = profile.prepare(item)

    def value(name: str) -> str | None:
        found: list[str] = []
        mapping = profile.value_maps.get(name, {})
        for spec in profile.fields.get(name, ()):
            found.extend(mapping.get(text, text) for text in _resolve(spec, item))
            if found and name not in _JOINED_FIELDS:
                break
        found = list(dict.fromkeys(found))
        if name == "description":
            found = [html_to_plain_text(text) for text in found]
        joined = _JOINED_FIELDS.get(name, " ").join(part for part in found if part)
        return joined.strip() or None

    title = value("title")
    raw_url = value("url")
    if not title or not raw_url:
        return None
    full_url = urljoin(request_url, raw_url)
    return DiscoveredJobSummary(
        external_id=value("id"),
        title=title,
        url=full_url,
        canonical_url=canonicalize_job_url(full_url),
        company=company_name,
        location=value("location"),
        department=value("department"),
        employment_type=value("employment_type"),
        workplace_type=(value("workplace_type") or "").upper() or None,
        description=value("description"),
        posted_at=value("posted_at"),
        raw_payload=item,
    )


def _items_of(profile: JsonApiProfile, payload: Any) -> list[dict[str, Any]]:
    items = _dig(payload, profile.items_path) if profile.items_path else payload
    if not isinstance(items, list):
        return []
    return [entry for entry in items if isinstance(entry, dict)]


def _fill_body(body: Any, limit: int, offset: int) -> Any:
    if isinstance(body, dict):
        return {key: _fill_body(entry, limit, offset) for key, entry in body.items()}
    if body == "$limit":
        return limit
    if body == "$offset":
        return offset
    return body


class _ProfileAdapter(JobSourceAdapter):
    """Shared paging loop for profile-driven JSON API adapters."""

    listing_timeout = 45.0
    listing_max_bytes = 30_000_000
    pinned = True

    def resolve_profile(
        self, source_url: str, config: dict[str, Any] | None = None
    ) -> JsonApiProfile | None:
        raise NotImplementedError

    def build_listing_url(
        self,
        source_url: str,
        *,
        page: int = 1,
        config: dict[str, Any] | None = None,
    ) -> str:
        profile = self.resolve_profile(source_url, config)
        if profile is None:
            return super().build_listing_url(source_url, page=page, config=config)
        limit = profile.page_size or 0
        return profile.request_url.replace("{limit}", str(limit)).replace(
            "{offset}", str(limit * (page - 1))
        )

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
    ) -> list[DiscoveredJobSummary]:
        profile = self.resolve_profile(source_url)
        payload = _try_parse_json(content)
        if profile is None or payload is None:
            return []
        return self._parse_payload(profile, payload, company_name)

    def _parse_payload(
        self, profile: JsonApiProfile, payload: Any, company_name: str | None
    ) -> list[DiscoveredJobSummary]:
        parsed = (
            _map_item(profile, item, request_url=profile.request_url, company_name=company_name)
            for item in _items_of(profile, payload)
        )
        return [job for job in parsed if job is not None]

    def parse_job_detail(
        self,
        content: str,
        job_url: str,
        *,
        company_name: str | None = None,
    ) -> ExtractedJobData:
        return extract_job_from_html(content, url=job_url)

    async def fetch_listings(
        self,
        source_url: str,
        fetch: FetchFn,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> list[DiscoveredJobSummary]:
        profile = self.resolve_profile(source_url, config)
        if profile is None:
            raise RuntimeError(f"No {self.name} API profile is known for {source_url}")

        limit = profile.page_size or 0
        page_cap = min(max_pages, profile.max_pages) if max_pages else profile.max_pages
        results: dict[str, DiscoveredJobSummary] = {}
        offset = 0
        total: int | None = None

        for _ in range(page_cap):
            response = await fetch(
                profile.request_url.replace("{limit}", str(limit)).replace(
                    "{offset}", str(offset)
                ),
                timeout=self.listing_timeout,
                max_bytes=self.listing_max_bytes,
                method=profile.method,
                json_body=_fill_body(profile.body, limit, offset) if profile.body else None,
            )
            if response.status_code >= 400:
                raise RuntimeError(f"Source returned HTTP {response.status_code}")
            payload = _try_parse_json(response.text)
            if payload is None:
                raise RuntimeError("Source did not return JSON")

            for job in self._parse_payload(profile, payload, company_name):
                results.setdefault(job.external_id or job.canonical_url, job)

            raw_count = len(_items_of(profile, payload))
            offset += raw_count
            if not profile.page_size or raw_count == 0 or raw_count < limit:
                break
            if total is None and profile.total_path:
                try:
                    total = int(_dig(payload, profile.total_path) or 0) or None
                except (TypeError, ValueError):
                    total = None
            if total is not None and offset >= total:
                break

        return list(results.values())


def _fields(**specs: str | tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    return {name: (spec,) if isinstance(spec, str) else spec for name, spec in specs.items()}


JANE_STREET_OFFICES = {
    "NYC": "New York",
    "LDN": "London",
    "HKG": "Hong Kong",
    "SGP": "Singapore",
    "CHI": "Chicago",
    "ATX": "Austin",
}

# Keyed by host without "www.". Each entry was checked against the live API (see
# config/company_sources.yaml notes) and the site's robots.txt.
JSON_API_PROFILES: dict[str, JsonApiProfile] = {
    # Public feed behind the open-roles page; the detail URL is built from the job id.
    "janestreet.com": JsonApiProfile(
        request_url="https://www.janestreet.com/jobs/main.json",
        fields=_fields(
            id="id",
            title="position",
            url="https://www.janestreet.com/join-jane-street/position/{id}/",
            location="city",
            department="category",
            employment_type="availability",
            description="overview",
        ),
        value_maps={"location": JANE_STREET_OFFICES},
    ),
    # India software, ML and data-science roles only (the full India list is ~2000 jobs,
    # mostly warehouse and operations). Pages of 100, offset paging.
    "amazon.jobs": JsonApiProfile(
        request_url=(
            "https://www.amazon.jobs/en/search.json?normalized_country_code%5B%5D=IND"
            "&category%5B%5D=software-development&category%5B%5D=machine-learning-science"
            "&category%5B%5D=data-science&sort=recent&result_limit={limit}&offset={offset}"
        ),
        fields=_fields(
            id="id_icims",
            title="title",
            url="https://www.amazon.jobs{job_path}",
            location="normalized_location",
            department="job_category",
            employment_type="job_schedule_type",
            description=("description", "basic_qualifications", "preferred_qualifications"),
            posted_at="posted_date",
        ),
        items_path="jobs",
        total_path="hits",
        page_size=100,
    ),
    # One feed with every role; links go to Atlassian's applicant portal.
    "atlassian.com": JsonApiProfile(
        request_url="https://www.atlassian.com/endpoint/careers/listings",
        fields=_fields(
            id="id",
            title="title",
            url=("portalJobPost.portalUrl", "applyUrl"),
            location="locations",
            department="category",
            description=("overview", "responsibilities", "qualifications"),
        ),
    ),
    # Optiver's own jobs API. Mumbai is its only India office, so the list is filtered there.
    "optiver.com": JsonApiProfile(
        request_url="https://www.optiver.com/en/api/v1/jobs?location=mumbai",
        fields=_fields(
            id="href",
            title="title",
            url="https://www.optiver.com{href}",
            location="location",
            department="domain",
            employment_type="experience",
        ),
        items_path="items",
    ),
}


def _profile_for_host(url: str) -> JsonApiProfile | None:
    host = extract_domain(url)
    return JSON_API_PROFILES.get(host.removeprefix("www."))


class JsonApiAdapter(_ProfileAdapter):
    """Sites with a known JSON API profile (see ``JSON_API_PROFILES``)."""

    name = "json_api"

    def can_handle(self, url: str, content: str | None = None) -> bool:
        return _profile_for_host(url) is not None

    def resolve_profile(
        self, source_url: str, config: dict[str, Any] | None = None
    ) -> JsonApiProfile | None:
        profile = _profile_for_host(source_url)
        override = (config or {}).get("request_url")
        if profile is not None and override:
            profile = replace(profile, request_url=str(override))
        return profile


_LOCALE_SEGMENT = re.compile(r"^[a-z]{2}(?:-[A-Za-z]{2})?$")
_N_LOCATIONS = re.compile(r"^\d+ locations?$", re.IGNORECASE)


def _workday_prepare(item: dict[str, Any]) -> dict[str, Any]:
    """Give multi-location postings ("3 Locations") a readable primary location."""
    shown = str(item.get("locationsText") or "").strip()
    location = shown
    if _N_LOCATIONS.match(shown):
        path_parts = str(item.get("externalPath") or "").split("/")
        primary = path_parts[2] if len(path_parts) > 2 and path_parts[1] == "job" else ""
        if primary:
            bits = primary.split("-")
            primary_text = ", ".join([bits[0], " ".join(bits[1:])]) if len(bits) > 1 else bits[0]
            extra = int(shown.split()[0]) - 1
            location = f"{primary_text} (+{extra} more)" if extra > 0 else primary_text
    return {**item, "_location": location}


class WorkdayAdapter(_ProfileAdapter):
    """Workday career sites (``<tenant>.wd<N>.myworkdayjobs.com/<site>``).

    Uses the same ``/wday/cxs/<tenant>/<site>/jobs`` JSON search the site's own page calls.
    The list has title, location and id only, so the description comes from the posting's own
    ``/wday/cxs/<tenant>/<site>/job/...`` JSON, one request per job (``fetch_description``).
    Searches for "India" by default (``search_text`` in the source config overrides it).
    """

    name = "workday"
    fetches_descriptions = True

    def detail_url(self, summary: DiscoveredJobSummary, source_url: str) -> str | None:
        profile = self.resolve_profile(source_url)
        path = str(summary.raw_payload.get("externalPath") or "")
        if profile is None or not path.startswith("/job/"):
            return None
        return profile.request_url.removesuffix("/jobs") + path

    async def fetch_description(
        self,
        summary: DiscoveredJobSummary,
        fetch: FetchFn,
        *,
        source_url: str,
    ) -> str | None:
        url = self.detail_url(summary, source_url)
        if url is None:
            return None
        response = await fetch(url, timeout=30.0, max_bytes=2_000_000)
        if response.status_code >= 400:
            raise RuntimeError(f"Posting returned HTTP {response.status_code}")
        payload = _try_parse_json(response.text)
        html = _dig(payload, "jobPostingInfo.jobDescription") if payload else None
        text = html_to_plain_text(str(html)) if html else ""
        return text.strip() or None

    def can_handle(self, url: str, content: str | None = None) -> bool:
        return extract_domain(url).endswith(".myworkdayjobs.com")

    def resolve_profile(
        self, source_url: str, config: dict[str, Any] | None = None
    ) -> JsonApiProfile | None:
        parts = urlsplit(source_url)
        host = (parts.hostname or "").lower()
        if not host.endswith(".myworkdayjobs.com"):
            return None
        segments = [seg for seg in parts.path.split("/") if seg]
        if segments and _LOCALE_SEGMENT.match(segments[0]):
            segments = segments[1:]
        if not segments:
            return None
        tenant, site = host.split(".")[0], segments[0]
        search_text = str((config or {}).get("search_text", "India"))
        return JsonApiProfile(
            request_url=f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
            method="POST",
            body={"appliedFacets": {}, "limit": "$limit", "offset": "$offset",
                  "searchText": search_text},
            fields=_fields(
                id="bulletFields.0",
                title="title",
                url=f"https://{host}/en-US/{site}{{externalPath}}",
                location="_location",
            ),
            items_path="jobPostings",
            total_path="total",
            page_size=20,
            max_pages=60,
            prepare=_workday_prepare,
        )


ADAPTER_REGISTRY["json_api"] = JsonApiAdapter()
ADAPTER_REGISTRY["workday"] = WorkdayAdapter()
