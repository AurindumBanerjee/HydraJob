"""City aliases, India detection and remote handling for real board location strings."""

from __future__ import annotations

import pytest

from app.services.matching.locations import canonical_city, classify_location

PREFERRED = ["Mumbai", "Bombay", "Bengaluru", "Bangalore", "Hyderabad", "Pune",
             "Gurugram", "Gurgaon", "Noida", "Delhi"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Bangalore", "bengaluru"),
        ("BENGALURU", "bengaluru"),
        ("Bombay", "mumbai"),
        ("Gurgaon", "gurugram"),
        ("New Delhi", "delhi"),
        ("Delhi NCR", "delhi"),
        ("Hyderabad, Telangana", "hyderabad"),
        ("Atlantis", None),
        (None, None),
    ],
)
def test_canonical_city(name: str | None, expected: str | None) -> None:
    assert canonical_city(name) == expected


@pytest.mark.parametrize(
    ("location", "workplace", "category", "city"),
    [
        # Real strings seen on the boards we scan.
        ("Bangalore, India", None, "PREFERRED_CITY", "bengaluru"),
        ("Bengaluru, Karnataka, IND", None, "PREFERRED_CITY", "bengaluru"),
        ("Bengaluru - India -   Bengaluru,  560071 India | Remote - Remote", None,
         "PREFERRED_CITY", "bengaluru"),
        ("Delhi, India | Mumbai, India | Bangalore - Remote", "REMOTE",
         "PREFERRED_CITY", "delhi"),
        ("India, Pune", None, "PREFERRED_CITY", "pune"),
        ("India, Hyderabad (+1 more)", None, "PREFERRED_CITY", "hyderabad"),
        ("Gurgaon", None, "PREFERRED_CITY", "gurugram"),
        ("mumbai", None, "PREFERRED_CITY", "mumbai"),
        ("Sydney or Mumbai", None, "PREFERRED_CITY", "mumbai"),
        # India, but not a preferred city.
        ("Chennai, India", None, "INDIA_OTHER", None),
        ("tamil nadu", None, "INDIA_OTHER", None),
        ("India, Remote", None, "INDIA_REMOTE", None),
        ("Remote - India", "REMOTE", "INDIA_REMOTE", None),
        # Remote.
        ("Remote", "REMOTE", "REMOTE_UNSPECIFIED", None),
        ("Remote - US", "REMOTE", "ABROAD_REMOTE", None),
        ("Remote, United Kingdom", None, "ABROAD_REMOTE", None),
        # Abroad.
        ("New York", None, "ABROAD", None),
        ("San Francisco, CA | New York City, NY", None, "ABROAD", None),
        ("Singapore", None, "ABROAD", None),
        ("London", None, "ABROAD", None),
        ("Hong Kong", None, "ABROAD", None),
        ("Manila - Philippines -   Manila,  1634 Philippines", None, "ABROAD", None),
        ("São Paulo", None, "ABROAD", None),
        ("Zürich, CH", None, "ABROAD", None),
        ("Nashville, TN", None, "ABROAD", None),
        ("Indiana, Indianapolis (+3 more)", None, "ABROAD", None),
        ("Ontario - Remote", "REMOTE", "ABROAD_REMOTE", None),
        ("Milan, Italy", None, "ABROAD", None),
        ("Remote - New Jersey", "REMOTE", "ABROAD_REMOTE", None),
        ("Canberra", None, "ABROAD", None),
        # GIFT City is in Gujarat.
        ("Gift City", None, "INDIA_OTHER", None),
        # Nothing recognisable.
        (None, None, "UNKNOWN", None),
        ("HQ", None, "UNKNOWN", None),
    ],
)
def test_classify_location(
    location: str | None, workplace: str | None, category: str, city: str | None
) -> None:
    match = classify_location(
        location, workplace_type=workplace, preferred_locations=PREFERRED
    )
    assert match.category == category
    assert match.matched_city == city


def test_foreign_word_does_not_hide_an_india_location() -> None:
    match = classify_location("Pune, India | London", preferred_locations=PREFERRED)
    assert match.category == "PREFERRED_CITY"
    other = classify_location("Chennai | London", preferred_locations=PREFERRED)
    assert other.category == "INDIA_OTHER"


def test_with_no_preferred_cities_india_is_other() -> None:
    assert classify_location("Pune").category == "INDIA_OTHER"
