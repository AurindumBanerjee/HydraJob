"""Location understanding for job matching: city aliases, India detection, remote roles.

Job boards write the same place many ways ("Bangalore", "Bengaluru - India - 560071",
"IN, KA, Bangalore", "Delhi, India | Mumbai, India", "Remote - US"). ``classify_location``
reduces any of them to one category the scorer can rank.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

LocationCategory = Literal[
    "PREFERRED_CITY",  # names one of the candidate's preferred cities
    "INDIA_REMOTE",  # remote, and India is named
    "INDIA_OTHER",  # in India, but not a preferred city
    "REMOTE_UNSPECIFIED",  # remote with no country named
    "ABROAD_REMOTE",  # remote, but only for another country
    "ABROAD",  # onsite outside India
    "UNKNOWN",  # nothing recognisable
]

# Spelling variants -> canonical city.
CITY_ALIASES: dict[str, str] = {
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "bombay": "mumbai",
    "navi mumbai": "mumbai",
    "mumbai": "mumbai",
    "gurgaon": "gurugram",
    "gurugram": "gurugram",
    "new delhi": "delhi",
    "delhi ncr": "delhi",
    "delhi": "delhi",
    "secunderabad": "hyderabad",
    "hyderabad": "hyderabad",
    "greater noida": "noida",
    "noida": "noida",
    "pune": "pune",
    "chennai": "chennai",
    "madras": "chennai",
    "kolkata": "kolkata",
    "calcutta": "kolkata",
    "ahmedabad": "ahmedabad",
    "jaipur": "jaipur",
    "chandigarh": "chandigarh",
    "kochi": "kochi",
    "coimbatore": "coimbatore",
    "indore": "indore",
    "nagpur": "nagpur",
    "bhubaneswar": "bhubaneswar",
    "lucknow": "lucknow",
    "vadodara": "vadodara",
    "thiruvananthapuram": "thiruvananthapuram",
    "trivandrum": "thiruvananthapuram",
    "mysuru": "mysuru",
    "mysore": "mysuru",
    "visakhapatnam": "visakhapatnam",
    "mohali": "mohali",
}

_INDIA_WORDS = (
    "gift city",
    "gandhinagar",
    "india",
    "ind",
    "bharat",
    "karnataka",
    "maharashtra",
    "telangana",
    "haryana",
    "tamil nadu",
    "uttar pradesh",
    "gujarat",
    "west bengal",
    "kerala",
    "rajasthan",
    "odisha",
    "andhra pradesh",
    "punjab",
)

_FOREIGN_WORDS = (
    "united states",
    "usa",
    "us",
    "u s",
    "uk",
    "united kingdom",
    "england",
    "canada",
    "australia",
    "singapore",
    "hong kong",
    "japan",
    "tokyo",
    "china",
    "shanghai",
    "beijing",
    "germany",
    "berlin",
    "munich",
    "france",
    "paris",
    "netherlands",
    "amsterdam",
    "ireland",
    "dublin",
    "switzerland",
    "zurich",
    "sweden",
    "stockholm",
    "spain",
    "madrid",
    "poland",
    "israel",
    "tel aviv",
    "dubai",
    "uae",
    "brazil",
    "mexico",
    "philippines",
    "manila",
    "new york",
    "nyc",
    "san francisco",
    "sf",
    "seattle",
    "austin",
    "boston",
    "chicago",
    "los angeles",
    "san jose",
    "mountain view",
    "sunnyvale",
    "palo alto",
    "redmond",
    "denver",
    "atlanta",
    "miami",
    "las vegas",
    "charleston",
    "washington",
    "toronto",
    "vancouver",
    "london",
    "sydney",
    "melbourne",
    "emea",
    "apac",
    "europe",
    "latam",
    "korea",
    "seoul",
    "taiwan",
    "taipei",
    "vietnam",
    "thailand",
    "bangkok",
    "malaysia",
    "kuala lumpur",
    "indonesia",
    "jakarta",
    "new zealand",
    "south africa",
    "nigeria",
    "kenya",
    "egypt",
    "sao paulo",
    "montreal",
    "ontario",
    "british columbia",
    "alberta",
    "quebec",
    "can",
    "milan",
    "rome",
    "italy",
    "barcelona",
    "bucharest",
    "romania",
    "luxembourg",
    "brussels",
    "belgium",
    "denmark",
    "aarhus",
    "colombia",
    "americas",
    "amer",
    "cdmx",
    "auckland",
    "bristol",
    "warsaw",
    "cork",
    "frankfurt",
    "ch",
    "grand cayman",
    "sea",
    "indiana",
    "indianapolis",
    "texas",
    "dallas",
    "virginia",
    "mclean",
    "tysons",
    "arizona",
    "colorado",
    "california",
    "nashville",
    "tn",
    "detroit",
    "minneapolis",
    "hawaii",
    "australian capital territory",
    "canberra",
    "new jersey",
    "florida",
    "ohio",
    "michigan",
    "massachusetts",
    "pennsylvania",
    "illinois",
    "oregon",
    "utah",
    "nevada",
    "north carolina",
    "south carolina",
    "maryland",
    "connecticut",
    "minnesota",
    "wisconsin",
    "missouri",
    "tennessee",
    "oklahoma",
    "kansas",
    "iowa",
    "new mexico",
    "idaho",
)


def _phrase_regex(words: tuple[str, ...] | list[str]) -> re.Pattern[str]:
    ordered = sorted(words, key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(re.escape(w) for w in ordered) + r")\b")


_CITY_RE = _phrase_regex(list(CITY_ALIASES))
_INDIA_RE = _phrase_regex(_INDIA_WORDS)
_FOREIGN_RE = _phrase_regex(_FOREIGN_WORDS)
_REMOTE_RE = re.compile(r"\b(?:remote|work from home|wfh|anywhere)\b")
_CLEAN_RE = re.compile(r"[^a-z0-9\s]+")


@dataclass(frozen=True)
class LocationMatch:
    category: LocationCategory
    matched_city: str | None
    india: bool
    remote: bool
    cities: tuple[str, ...]

    @property
    def in_india(self) -> bool:
        return self.india


def canonical_city(name: str | None) -> str | None:
    """Canonical form of a city name ("Bangalore" -> "bengaluru"); None if not a known city."""
    if not name:
        return None
    cleaned = " ".join(_CLEAN_RE.sub(" ", name.lower()).split())
    found = _CITY_RE.search(cleaned)
    return CITY_ALIASES[found.group(0)] if found else None


def _clean(text: str) -> str:
    """Lowercase, drop accents ("São Paulo" -> "sao paulo") and punctuation."""
    plain = "".join(
        ch for ch in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(ch)
    )
    return " ".join(_CLEAN_RE.sub(" ", plain).split())


def classify_location(
    location: str | None,
    *,
    workplace_type: str | None = None,
    preferred_locations: list[str] | tuple[str, ...] = (),
) -> LocationMatch:
    """Classify a job location against the candidate's preferred cities."""
    text = _clean(location or "")
    remote = bool(_REMOTE_RE.search(text)) or (workplace_type or "").strip().upper() == "REMOTE"

    cities = tuple(dict.fromkeys(CITY_ALIASES[m.group(0)] for m in _CITY_RE.finditer(text)))
    india = bool(cities) or bool(_INDIA_RE.search(text))
    # "Remote - US": a foreign word with no India word anywhere in the text.
    foreign = bool(_FOREIGN_RE.search(text)) and not india

    preferred = {c for c in (canonical_city(p) for p in preferred_locations) if c}
    matched = next((city for city in cities if city in preferred), None)

    category: LocationCategory
    if matched:
        category = "PREFERRED_CITY"
    elif remote and india:
        category = "INDIA_REMOTE"
    elif remote and foreign:
        category = "ABROAD_REMOTE"
    elif remote:
        category = "REMOTE_UNSPECIFIED"
    elif india:
        category = "INDIA_OTHER"
    elif foreign:
        category = "ABROAD"
    else:
        category = "UNKNOWN"
    return LocationMatch(
        category=category,
        matched_city=matched,
        india=india,
        remote=remote,
        cities=cities,
    )
