"""Job deduplication logic preventing false merges across unrelated roles."""

import difflib
import re
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.services.scraping.url_utils import canonicalize_job_url

_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:inc(?:orporated)?|llc|ltd|limited|corp(?:oration)?|pvt|plc|gmbh|co)\b\.?",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
_WHITESPACE_RE = re.compile(r"\s+")

_LOCATION_ALIASES = {
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "nyc": "new york",
    "new york city": "new york",
    "sf": "san francisco",
}


def normalize_company_name(name: str | None) -> str:
    """Normalize company names conservatively while preserving core identity."""
    if not name:
        return ""
    cleaned = _LEGAL_SUFFIX_RE.sub("", name.lower())
    cleaned = _NON_ALNUM_RE.sub(" ", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def normalize_job_title(title: str | None) -> str:
    """Normalize job title whitespace and punctuation without erasing seniority levels."""
    if not title:
        return ""
    cleaned = _NON_ALNUM_RE.sub(" ", title.lower())
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def normalize_location(location: str | None) -> str:
    """Normalize location string and city aliases while keeping distinct cities separate."""
    if not location:
        return ""
    cleaned = _NON_ALNUM_RE.sub(" ", location.lower())
    collapsed = _WHITESPACE_RE.sub(" ", cleaned.strip())
    for alias, canonical in _LOCATION_ALIASES.items():
        collapsed = re.sub(rf"\b{re.escape(alias)}\b", canonical, collapsed)
    return _WHITESPACE_RE.sub(" ", collapsed).strip()


def compute_description_similarity(desc_a: str | None, desc_b: str | None) -> float:
    """Compute bounded [0.0, 1.0] similarity between two job descriptions."""
    norm_a = _WHITESPACE_RE.sub(" ", (desc_a or "").lower()).strip()
    norm_b = _WHITESPACE_RE.sub(" ", (desc_b or "").lower()).strip()
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0

    seq_ratio = difflib.SequenceMatcher(None, norm_a[:4000], norm_b[:4000]).ratio()
    tokens_a = set(re.findall(r"[a-z0-9]{2,}", norm_a))
    tokens_b = set(re.findall(r"[a-z0-9]{2,}", norm_b))
    if not tokens_a or not tokens_b:
        return round(seq_ratio, 4)
    jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
    return round(0.5 * seq_ratio + 0.5 * jaccard, 4)


class ExistingJobFingerprint(BaseModel):
    """Lightweight representation of an existing job record for deduplication."""

    job_id: str | int
    canonical_url: str | None = None
    source_type: str | None = None
    external_id: str | None = None
    source_references: list[tuple[str, str]] = Field(default_factory=list)
    company: str | None = None
    normalized_company: str | None = None
    title: str | None = None
    normalized_title: str | None = None
    location: str | None = None
    normalized_location: str | None = None
    description: str | None = None


class DedupDecision(BaseModel):
    """Outcome of checking a candidate job against existing records."""

    is_duplicate: bool
    matched_job_id: str | int | None = None
    match_reason: Literal["canonical_url", "source_external_id", "composite_metadata", "no_match"]
    similarity_score: float = 0.0
    should_add_source_reference: bool = False
    should_update_existing: bool = False
    details: str = ""


def _coerce_fingerprint(item: ExistingJobFingerprint | dict[str, Any]) -> ExistingJobFingerprint:
    if isinstance(item, ExistingJobFingerprint):
        return item
    return ExistingJobFingerprint.model_validate(item)


def _safe_canonical(url: str | None) -> str | None:
    if not url or not url.strip():
        return None
    try:
        return canonicalize_job_url(url)
    except ValueError:
        return url.strip().lower().rstrip("/")


def _norm_source_ref(source: str | None, external_id: str | None) -> tuple[str, str] | None:
    if not source or not external_id:
        return None
    src, ext = source.strip().lower(), external_id.strip()
    return (src, ext) if src and ext else None


class _Entry:
    """A stored job with its normalized keys, computed once."""

    __slots__ = ("composite", "fingerprint", "refs")

    def __init__(self, fingerprint: ExistingJobFingerprint) -> None:
        self.fingerprint = fingerprint
        refs = {_norm_source_ref(src, ext) for src, ext in fingerprint.source_references}
        refs.add(_norm_source_ref(fingerprint.source_type, fingerprint.external_id))
        self.refs: set[tuple[str, str]] = {ref for ref in refs if ref is not None}
        company = fingerprint.normalized_company or normalize_company_name(fingerprint.company)
        title = fingerprint.normalized_title or normalize_job_title(fingerprint.title)
        location = fingerprint.normalized_location or normalize_location(fingerprint.location)
        self.composite = (company, title, location) if company and title and location else None


class DedupIndex:
    """Stored jobs indexed for fast duplicate checks (build once per scan, ``add`` as you go).

    Rules, in order: same canonical URL; same ``(source, external id)`` at the same company;
    same company, title and location with similar descriptions. The last one exists for the
    same posting reached by two routes (a pasted link and a scanned board), so it never merges
    two postings that one source lists under different ids: a board that lists seven
    identical-looking openings means seven openings.
    """

    def __init__(self, existing_jobs: Sequence[ExistingJobFingerprint | dict[str, Any]] = ()):
        self._by_url: dict[str, _Entry] = {}
        self._by_ref: dict[tuple[str, str], list[_Entry]] = {}
        self._by_composite: dict[tuple[str, str, str], list[_Entry]] = {}
        self._by_id: dict[str | int, _Entry] = {}
        for job in existing_jobs:
            self.add(job)

    def add(self, job: ExistingJobFingerprint | dict[str, Any]) -> None:
        entry = _Entry(_coerce_fingerprint(job))
        self._by_id[entry.fingerprint.job_id] = entry
        canon = _safe_canonical(entry.fingerprint.canonical_url)
        if canon:
            self._by_url.setdefault(canon, entry)
        for ref in entry.refs:
            self._by_ref.setdefault(ref, []).append(entry)
        if entry.composite:
            self._by_composite.setdefault(entry.composite, []).append(entry)

    def add_reference(self, job_id: str | int, source: str | None, external_id: str | None) -> None:
        """Remember that ``job_id`` is also listed under another source id."""
        ref = _norm_source_ref(source, external_id)
        entry = self._by_id.get(job_id)
        if ref is None or entry is None or ref in entry.refs:
            return
        entry.refs.add(ref)
        self._by_ref.setdefault(ref, []).append(entry)

    def decide(
        self,
        *,
        canonical_url: str | None = None,
        source_type: str | None = None,
        external_id: str | None = None,
        company: str | None = None,
        title: str | None = None,
        location: str | None = None,
        description: str | None = None,
        description_similarity_threshold: float = 0.65,
    ) -> DedupDecision:
        target_canon_url = _safe_canonical(canonical_url)
        target_ref = _norm_source_ref(source_type, external_id)
        norm_company = normalize_company_name(company)

        # 1. Exact canonical URL match
        if target_canon_url and target_canon_url in self._by_url:
            rec = self._by_url[target_canon_url].fingerprint
            return DedupDecision(
                is_duplicate=True,
                matched_job_id=rec.job_id,
                match_reason="canonical_url",
                similarity_score=1.0,
                should_add_source_reference=target_ref is not None,
                should_update_existing=True,
                details=f"Matched existing job {rec.job_id} by canonical URL.",
            )

        # 2. Exact (source_type, external_id) match at the same company
        if target_ref:
            for entry in self._by_ref.get(target_ref, []):
                rec_company = entry.fingerprint.normalized_company or normalize_company_name(
                    entry.fingerprint.company
                )
                if norm_company and rec_company and norm_company != rec_company:
                    continue  # ids are only unique within one company's board
                return DedupDecision(
                    is_duplicate=True,
                    matched_job_id=entry.fingerprint.job_id,
                    match_reason="source_external_id",
                    similarity_score=1.0,
                    should_add_source_reference=False,
                    should_update_existing=True,
                    details=(
                        f"Matched existing job {entry.fingerprint.job_id} by "
                        f"({target_ref[0]}, {target_ref[1]})."
                    ),
                )

        # 3. Composite (company, title, location) + description check
        norm_title = normalize_job_title(title)
        norm_location = normalize_location(location)
        if norm_company and norm_title and norm_location:
            for entry in self._by_composite.get((norm_company, norm_title, norm_location), []):
                rec = entry.fingerprint
                if target_ref and any(
                    src == target_ref[0] and ext != target_ref[1] for src, ext in entry.refs
                ):
                    continue  # the same source lists it under another id: a different posting
                if not ((description or "").strip() and (rec.description or "").strip()):
                    continue
                sim = compute_description_similarity(description, rec.description)
                if sim < description_similarity_threshold:
                    continue
                return DedupDecision(
                    is_duplicate=True,
                    matched_job_id=rec.job_id,
                    match_reason="composite_metadata",
                    similarity_score=sim,
                    should_add_source_reference=True,
                    should_update_existing=True,
                    details=(
                        f"Matched existing job {rec.job_id} by composite metadata "
                        f"with description similarity {sim:.2f}."
                    ),
                )

        return DedupDecision(
            is_duplicate=False,
            matched_job_id=None,
            match_reason="no_match",
            similarity_score=0.0,
            should_add_source_reference=False,
            should_update_existing=False,
            details="No matching existing job found.",
        )


def compute_dedup_decision(
    *,
    canonical_url: str | None = None,
    source_type: str | None = None,
    external_id: str | None = None,
    company: str | None = None,
    title: str | None = None,
    location: str | None = None,
    description: str | None = None,
    existing_jobs: Sequence[ExistingJobFingerprint | dict[str, Any]] = (),
    description_similarity_threshold: float = 0.65,
) -> DedupDecision:
    """Decide whether an incoming job matches an existing job without false title-only merges."""
    return DedupIndex(existing_jobs).decide(
        canonical_url=canonical_url,
        source_type=source_type,
        external_id=external_id,
        company=company,
        title=title,
        location=location,
        description=description,
        description_similarity_threshold=description_similarity_threshold,
    )
