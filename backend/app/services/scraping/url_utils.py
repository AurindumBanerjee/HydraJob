"""URL canonicalization and domain extraction utilities."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Not listed on purpose: gh_jid and ashby_jid. They carry the job id when a company serves its
# Greenhouse or Ashby board on its own site (".../careers/job?gh_jid=123"); dropping them there
# would make every posting on that site look like one URL. They are dropped only when the id is
# already in the path ("/acme/jobs/123?gh_jid=123"), where they add nothing.
JOB_ID_QUERY_PARAMS = frozenset({"gh_jid", "ashby_jid"})
TRACKING_QUERY_PARAMS = frozenset(
    {
        "gh_src",
        "ref",
        "source",
        "fbclid",
        "gclid",
    }
)
TRACKING_QUERY_PREFIXES = ("utm_",)


def is_tracking_query_param(name: str) -> bool:
    """Return True if a query parameter name is a known tracking parameter."""
    lowered = name.strip().lower()
    if lowered in TRACKING_QUERY_PARAMS:
        return True
    return any(lowered.startswith(prefix) for prefix in TRACKING_QUERY_PREFIXES)


def _format_netloc(hostname: str, port: int | None, scheme: str) -> str:
    host = hostname.lower().rstrip(".")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if port is None:
        return host
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return host
    return f"{host}:{port}"


def canonicalize_job_url(url: str) -> str:
    """Normalize a job URL by lowercasing scheme/host and stripping fragments & tracking params."""
    raw = url.strip()
    if not raw:
        raise ValueError("URL cannot be empty.")

    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if not scheme or not parts.hostname:
        raise ValueError(f"Invalid URL without scheme or hostname: {url!r}")

    port = parts.port
    netloc = _format_netloc(parts.hostname, port, scheme)
    path = parts.path.rstrip("/")

    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    path_segments = {segment for segment in path.split("/") if segment}
    filtered_pairs = [
        (k, v)
        for k, v in query_pairs
        if not is_tracking_query_param(k)
        and not (k.lower() in JOB_ID_QUERY_PARAMS and v in path_segments)
    ]
    filtered_pairs.sort(key=lambda item: (item[0], item[1]))
    query = urlencode(filtered_pairs, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


def extract_domain(url: str) -> str:
    """Extract normalized lowercase hostname from a URL or bare host string."""
    raw = url.strip()
    if not raw:
        return ""
    candidate = raw if "://" in raw else f"https://{raw}"
    parts = urlsplit(candidate)
    return (parts.hostname or "").lower().rstrip(".")
