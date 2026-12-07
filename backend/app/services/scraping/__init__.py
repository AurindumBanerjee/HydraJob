"""Safe scraping, URL canonicalization, extractors, adapters, deduplication, and rate limiting."""

from app.services.scraping import (
    api_adapters,  # noqa: F401  (registers workday, json_api)
    avature_adapters,  # noqa: F401  (avature)
    feed_adapters,  # noqa: F401  (rss_feed, wells_fargo_rss, zoho_recruit_rss)
    html_list_adapters,  # noqa: F401  (radancy, successfactors)
    js_app_adapters,  # noqa: F401  (phonepe, swiggy)
    phenom_adapters,  # noqa: F401  (phenom)
    portal_adapters,  # noqa: F401  (ripplehire)
    sf_adapters,  # noqa: F401  (sap_careers, standard_chartered)
    site_adapters,  # noqa: F401  (apple_jobs, deshaw, alphagrep, ...)
)
from app.services.scraping.adapters import (
    ADAPTER_REGISTRY,
    AdapterInspectionResult,
    AshbyAdapter,
    BrowserRenderedAdapter,
    DiscoveredJobSummary,
    GenericHtmlAdapter,
    GenericJsonAdapter,
    GreenhouseAdapter,
    JobSourceAdapter,
    JsonLdAdapter,
    LeverAdapter,
    get_adapter,
    inspect_and_recommend_adapter,
)
from app.services.scraping.deduplicator import (
    DedupDecision,
    DedupIndex,
    ExistingJobFingerprint,
    compute_dedup_decision,
    compute_description_similarity,
    normalize_company_name,
    normalize_job_title,
    normalize_location,
)
from app.services.scraping.extractors import (
    ExtractedJobData,
    OllamaJobExtractionSchema,
    PlaywrightFetchResult,
    extract_generic_html,
    extract_job_from_html,
    extract_job_with_ollama,
    extract_json_ld_job,
    extract_json_ld_jobs,
    extract_opengraph_metadata,
    extract_skills_from_text,
    fetch_with_playwright,
    html_to_plain_text,
)
from app.services.scraping.polite import RobotsDisallowedError, polite_fetch
from app.services.scraping.rate_limiter import DomainRateLimiter
from app.services.scraping.ssrf import (
    SafeFetchResult,
    SSRFValidationError,
    is_safe_ip,
    safe_fetch_url,
    validate_redirect_hop,
    validate_safe_url,
)
from app.services.scraping.url_utils import (
    canonicalize_job_url,
    extract_domain,
    is_tracking_query_param,
)

__all__ = [
    "ADAPTER_REGISTRY",
    "AdapterInspectionResult",
    "AshbyAdapter",
    "BrowserRenderedAdapter",
    "DedupDecision",
    "DiscoveredJobSummary",
    "DomainRateLimiter",
    "RobotsDisallowedError",
    "DedupIndex",
    "ExistingJobFingerprint",
    "ExtractedJobData",
    "GenericHtmlAdapter",
    "GenericJsonAdapter",
    "GreenhouseAdapter",
    "JobSourceAdapter",
    "JsonLdAdapter",
    "LeverAdapter",
    "OllamaJobExtractionSchema",
    "PlaywrightFetchResult",
    "SSRFValidationError",
    "SafeFetchResult",
    "canonicalize_job_url",
    "compute_dedup_decision",
    "compute_description_similarity",
    "extract_domain",
    "extract_generic_html",
    "extract_job_from_html",
    "extract_job_with_ollama",
    "extract_json_ld_job",
    "extract_json_ld_jobs",
    "extract_opengraph_metadata",
    "extract_skills_from_text",
    "fetch_with_playwright",
    "get_adapter",
    "html_to_plain_text",
    "inspect_and_recommend_adapter",
    "is_safe_ip",
    "is_tracking_query_param",
    "normalize_company_name",
    "normalize_job_title",
    "normalize_location",
    "polite_fetch",
    "safe_fetch_url",
    "validate_redirect_hop",
    "validate_safe_url",
]
