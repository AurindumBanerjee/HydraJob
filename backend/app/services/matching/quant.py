"""Quant roles: which titles count as quant, and which companies are quant firms.

Only quant-specific titles match. A bare "Analyst", "Trader", "Risk Analyst" or "Operations"
title must not inherit the quant score (the same mistake the plain "Analyst" match made for Data
Analyst), so there is no word-overlap rule for this family, only the patterns below.

At a quant firm (company industry mentions "quant", e.g. "Quantitative Finance") a software
engineering title counts as quant too: those firms' intern and new-grad SWE roles are trading-
systems work. Seniority is not judged here; the eligibility checks already fail senior roles.
"""

from __future__ import annotations

import re

QUANT_ROLE = "quant"

# Added to the overall score for a quant role at a quant firm, before the score caps (which can
# only lower it). Pay below the floor, abroad, ineligible and role-mismatch caps still apply.
QUANT_FIRM_BONUS = 5

_QUANT_TITLE_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        # Quantitative/Quant Researcher, Developer, Analyst, Engineer, Trader (and Research,
        # Development, Trading, Engineering), including intern and graduate variants.
        r"\bquant(?:itative)?\s+(?:researchers?|research|developers?|development|analysts?"
        r"|engineers?|engineering|traders?|trading)\b",
        # Algorithmic Trading Engineer / Developer.
        r"\balgo(?:rithmic)?\s+trading\s+(?:engineers?|developers?)\b",
        # Trading Systems Engineer.
        r"\btrading\s+systems?\s+(?:engineers?|developers?)\b",
        # Low Latency / HFT Software Engineer.
        r"\b(?:low\s+latency|hft)\s+(?:software\s+)?(?:engineers?|developers?)\b",
    )
)

_SOFTWARE_TITLE = re.compile(
    r"\b(?:software\s+(?:engineers?|developers?|development\s+engineers?)|sde|swe"
    r"|core\s+developers?|developers?)\b"
)


def _plain(text: str | None) -> str:
    """Lower case with punctuation turned into spaces ("Software Engineer (Trading)")."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split())


def is_quant_title(title: str | None) -> bool:
    """A quant-specific title (Quantitative Researcher, Quant Trader, Trading Systems Engineer)."""
    text = _plain(title)
    return any(pattern.search(text) for pattern in _QUANT_TITLE_PATTERNS)


def is_quant_firm(industry: str | None) -> bool:
    """Jane Street, Optiver, IMC, HRT, Jump, Tower ... (industry "Quantitative Finance")."""
    return "quant" in (industry or "").lower()


def is_software_title(title: str | None) -> bool:
    return bool(_SOFTWARE_TITLE.search(_plain(title)))


def is_quant_role(title: str | None, industry: str | None) -> bool:
    """Quant title anywhere, or a software engineering title at a quant firm."""
    return is_quant_title(title) or (is_quant_firm(industry) and is_software_title(title))


def firm_bonus(title: str | None, industry: str | None) -> int:
    """The company-category bonus: a quant role at a quant firm."""
    return QUANT_FIRM_BONUS if is_quant_firm(industry) and is_quant_role(title, industry) else 0
