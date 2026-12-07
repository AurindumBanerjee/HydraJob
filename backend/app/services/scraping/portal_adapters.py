"""Adapter for RippleHire career sites (a JavaScript portal with a public JSON API).

RippleHire (``<tenant>.ripplehire.com/candidate/``) serves an empty shell and a RequireJS
single-page app. The app's own scripts (``candresource/candidate/entities/job.js`` and
``apps/candidates/controller/candidatejoblist_controller.js``) call, relative to ``/candidate/``:

* ``candidatejobsearch`` - first page. ``careerSiteUrlParams`` is a JSON string
  ``{"page":0,"search":"*:*","token":..,"source":..,"pagesize":N}`` plus ``lang``. It answers
  ``{"totalJobCount": N, "jobVoList": [...]}``.
* ``candidatejobsearchpage`` - the "view more" pages (``page`` 1, 2, ...); answers a bare list.
* ``candidatejobdetail`` - one job (``token``, ``jobSeq``, ``source``, ``lang``); answers
  ``{"jobVO": {"jobDesc": "<html>", ...}}``. The list rows carry no description, so it is
  fetched per job in ``fetch_description``.

The page's own script sends these as POST forms. The same endpoints also accept GET with
the same parameters (seen working), which the shared ``fetch`` callable supports (it only
sends JSON bodies for POST, which the server rejects). ``token`` is the public per-company
key in the career-page URL (``?token=...&source=CAREERSITE``); if the source URL has none
(HDFC's ``/candidate/careers``) the page redirects to a URL that does, and that is used.

Darwinbox (``<tenant>.darwinbox.in/ms/candidatev2/...``) is not covered: its page returns a
bare link-preview stub to non-browser clients, so the bundle and list endpoint could not be
seen. No endpoint is guessed.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    DiscoveredJobSummary,
    FetchFn,
    JobSourceAdapter,
    _try_parse_json,
    html_to_plain_text,
)
from app.services.scraping.extractors import ExtractedJobData

RIPPLEHIRE_PAGE_SIZE = 100
RIPPLEHIRE_MAX_PAGES = 100
_DEFAULT_SOURCE = "CAREERSITE"
_TOKEN_INPUT_RE = re.compile(r'id="token"\s+value="([^"]+)"')
_SOURCE_INPUT_RE = re.compile(r'id="source"\s+value="([^"]*)"')


def _str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class RippleHireAdapter(JobSourceAdapter):
    """RippleHire career sites: pages ``candidatejobsearch`` / ``candidatejobsearchpage``."""

    name = "ripplehire"
    pinned = True
    fetches_descriptions = True
    listing_timeout = 45.0
    listing_max_bytes = 10_000_000

    def can_handle(self, url: str, content: str | None = None) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        return host.endswith(".ripplehire.com") and parts.path.lower().startswith("/candidate")

    # ------------------------------------------------------------------ URLs and tokens

    @staticmethod
    def _origin(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme or 'https'}://{parts.netloc}"

    @staticmethod
    def token_from_url(url: str, config: dict[str, Any] | None = None) -> tuple[str | None, str]:
        """(token, source) from a career-page URL; ``config`` token/source are the fallback."""
        query = parse_qs(urlsplit(url).query)
        token = (query.get("token") or [None])[0] or _str((config or {}).get("token"))
        source = (query.get("source") or [None])[0] or _str((config or {}).get("source"))
        return token, source or _DEFAULT_SOURCE

    def api_url(self, source_url: str, endpoint: str, params: dict[str, str]) -> str:
        return f"{self._origin(source_url)}/candidate/{endpoint}?{urlencode(params)}"

    def search_params(self, token: str, source: str, page: int, page_size: int) -> dict[str, str]:
        params = {
            "page": page,
            "search": "*:*",
            "token": token,
            "source": source,
            "pagesize": page_size,
        }
        return {"careerSiteUrlParams": json.dumps(params, separators=(",", ":")), "lang": "en"}

    def build_listing_url(
        self,
        source_url: str,
        *,
        page: int = 1,
        config: dict[str, Any] | None = None,
    ) -> str:
        """The JSON list URL for ``page`` (1-based; page 1 is ``candidatejobsearch``)."""
        token, source = self.token_from_url(source_url, config)
        size = int((config or {}).get("page_size") or RIPPLEHIRE_PAGE_SIZE)
        endpoint = "candidatejobsearch" if page <= 1 else "candidatejobsearchpage"
        params = self.search_params(token or "", source, max(page - 1, 0), size)
        return self.api_url(source_url, endpoint, params)

    def job_url(self, source_url: str, token: str, source: str, job_seq: str) -> str:
        query = urlencode({"token": token, "source": source})
        return f"{self._origin(source_url)}/candidate/?{query}#detail/job/{job_seq}"

    # ------------------------------------------------------------------------ parsing

    @staticmethod
    def parse_total(content: str) -> int | None:
        payload = _try_parse_json(content)
        if isinstance(payload, dict):
            try:
                return int(payload["totalJobCount"])
            except (KeyError, TypeError, ValueError):
                return None
        return None

    def parse_listings(
        self,
        content: str,
        source_url: str,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> list[DiscoveredJobSummary]:
        payload = _try_parse_json(content)
        rows = payload.get("jobVoList") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            return []
        token, source = self.token_from_url(source_url, config)
        token = token or ""
        origin = self._origin(source_url)
        jobs: list[DiscoveredJobSummary] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            job_seq = _str(row.get("jobSeq") or row.get("jobId"))
            title = _str(row.get("jobTitle"))
            if not job_seq or not title:
                continue
            canonical = (
                f"{origin}/candidate/?"
                + urlencode(sorted({"jobSeq": job_seq, "source": source, "token": token}.items()))
            )
            jobs.append(
                DiscoveredJobSummary(
                    external_id=job_seq,
                    title=title,
                    url=self.job_url(source_url, token, source, job_seq),
                    # The fragment is the real route but is stripped by canonicalisation,
                    # which would collapse every job; a jobSeq query keeps ids distinct.
                    canonical_url=canonical,
                    company=company_name,
                    location=_str(row.get("locations")) or _str(row.get("jobLocation")),
                    employment_type=_str(row.get("jobTypeCustom3")),
                    description=self._description(row.get("jobDesc")),
                    posted_at=_str(row.get("jobPostingDate")),
                    raw_payload={
                        "ripplehire": {
                            "token": token,
                            "source": source,
                            "jobSeq": job_seq,
                            "jobCode": _str(row.get("jobCode")),
                            "experience": _str(row.get("jobReqExp")),
                        }
                    },
                )
            )
        return jobs

    @staticmethod
    def _description(html: Any) -> str | None:
        text = html_to_plain_text(str(html)).strip() if html else ""
        return text or None

    def parse_job_detail(
        self,
        content: str,
        job_url: str,
        *,
        company_name: str | None = None,
    ) -> ExtractedJobData:
        payload = _try_parse_json(content)
        job = payload.get("jobVO") if isinstance(payload, dict) else None
        if not isinstance(job, dict):
            return ExtractedJobData(company=company_name)
        company = (payload.get("companyVO") or {}).get("companyName") if payload else None
        skills = self._description(job.get("jobSkills"))
        return ExtractedJobData(
            company=company_name or _str(company),
            title=_str(job.get("jobTitle")),
            location=_str(job.get("locations")) or _str(job.get("jobLocation")),
            employment_type=_str(job.get("jobTypeCustom3")),
            experience_requirement=_str(job.get("jobReqExp")),
            description=self._description(job.get("jobDesc")),
            required_skills=[skills] if skills else [],
            external_job_id=_str(job.get("jobSeq")),
            application_url=job_url,
            extraction_method="ripplehire_json",
            extraction_methods_used=["ripplehire_json"],
            raw_metadata={"ripplehire": job},
        )

    # ------------------------------------------------------------------------- fetching

    async def _resolve(
        self, source_url: str, fetch: FetchFn, config: dict[str, Any] | None
    ) -> tuple[str, str, str]:
        """(token, source, url carrying them); follows the redirect for tokenless URLs."""
        token, source = self.token_from_url(source_url, config)
        if token:
            return token, source, source_url
        response = await fetch(source_url, timeout=self.listing_timeout, max_bytes=2_000_000)
        if response.status_code >= 400:
            raise RuntimeError(f"Source returned HTTP {response.status_code}")
        token, source = self.token_from_url(response.final_url or "", config)
        if not token:
            match = _TOKEN_INPUT_RE.search(response.text)
            token = match.group(1) if match else None
            found = _SOURCE_INPUT_RE.search(response.text)
            if found and found.group(1):
                source = found.group(1)
        if not token:
            raise RuntimeError("RippleHire token not found; set config.token")
        origin = self._origin(source_url)
        return token, source, f"{origin}/candidate/?{urlencode({'token': token, 'source': source})}"

    async def fetch_listings(
        self,
        source_url: str,
        fetch: FetchFn,
        *,
        company_name: str | None = None,
        config: dict[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> list[DiscoveredJobSummary]:
        page_cap = min(max_pages, RIPPLEHIRE_MAX_PAGES) if max_pages else RIPPLEHIRE_MAX_PAGES
        _, _, url = await self._resolve(source_url, fetch, config)
        results: dict[str, DiscoveredJobSummary] = {}
        total: int | None = None
        for page in range(1, page_cap + 1):
            response = await fetch(
                self.build_listing_url(url, page=page, config=config),
                timeout=self.listing_timeout,
                max_bytes=self.listing_max_bytes,
            )
            if response.status_code >= 400:
                raise RuntimeError(f"Source returned HTTP {response.status_code}")
            if page == 1:
                total = self.parse_total(response.text)
                if _try_parse_json(response.text) is None:
                    raise RuntimeError("RippleHire returned a non-JSON listing")
            added = 0
            for job in self.parse_listings(
                response.text, url, company_name=company_name, config=config
            ):
                if job.external_id not in results:
                    results[job.external_id or job.canonical_url] = job
                    added += 1
            if added == 0 or (total is not None and len(results) >= total):
                break
        return list(results.values())

    async def fetch_description(
        self,
        summary: DiscoveredJobSummary,
        fetch: FetchFn,
        *,
        source_url: str,
    ) -> str | None:
        meta = summary.raw_payload.get("ripplehire") or {}
        token = meta.get("token") or self.token_from_url(source_url)[0]
        job_seq = meta.get("jobSeq") or summary.external_id
        if not token or not job_seq:
            return None
        source = meta.get("source") or self.token_from_url(source_url)[1]
        url = self.api_url(
            summary.url or source_url,
            "candidatejobdetail",
            {"token": token, "jobSeq": job_seq, "source": source, "lang": "en"},
        )
        response = await fetch(url, timeout=30.0, max_bytes=2_000_000)
        if response.status_code >= 400:
            raise RuntimeError(f"Posting returned HTTP {response.status_code}")
        return self.parse_job_detail(response.text, summary.url).description


ADAPTER_REGISTRY["ripplehire"] = RippleHireAdapter()
