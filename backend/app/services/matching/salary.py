"""Find stated pay in a job posting and compare it with the candidate's salary floor.

Only text that clearly names a currency or LPA/lakh/crore counts as pay; bare numbers never do.
Foreign currencies are converted with fixed approximate rates, enough to tell whether a range
is far above or far below an Indian CTC floor, not to quote exact figures.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

PayStatus = Literal["BELOW_FLOOR", "MEETS_FLOOR", "UNKNOWN", "NOT_APPLICABLE"]

# Approximate INR per unit; used only for floor comparison.
INR_PER_UNIT = {
    "INR": 1.0,
    "USD": 85.0,
    "EUR": 92.0,
    "GBP": 108.0,
    "SGD": 63.0,
    "AUD": 55.0,
    "CAD": 62.0,
    "HKD": 11.0,
}
_SYMBOLS = {
    "₹": "INR",
    "rs": "INR",
    "inr": "INR",
    "$": "USD",
    "usd": "USD",
    "us$": "USD",
    "£": "GBP",
    "gbp": "GBP",
    "€": "EUR",
    "eur": "EUR",
    "sgd": "SGD",
    "aud": "AUD",
    "cad": "CAD",
    "hkd": "HKD",
}

_NUM = r"\d[\d,]*(?:\.\d+)?"
_RANGE_SEP = r"\s*(?:-|–|—|to)\s*"
_LPA_RE = re.compile(
    rf"(?:(?:₹|(?<![a-z])rs\.?|(?<![a-z])inr)\s*)?({_NUM})(?:{_RANGE_SEP}({_NUM}))?\s*"
    r"(?:lpa\b|l\.p\.a|lakhs?\b|lacs?\b)",
    re.IGNORECASE,
)
_CRORE_RE = re.compile(
    rf"(?:(?:₹|(?<![a-z])rs\.?|(?<![a-z])inr)\s*)?({_NUM})(?:{_RANGE_SEP}({_NUM}))?\s*"
    r"(?:crores?\b|cr\b)",
    re.IGNORECASE,
)
# Currency words need a non-letter before them ("customers 1,000" must not read as "rs 1,000").
_CUR = (
    r"₹|(?<![a-z])rs\.?|(?<![a-z])inr|us\$|\$|(?<![a-z])usd|£|(?<![a-z])gbp|€|(?<![a-z])eur"
    r"|(?<![a-z])sgd|(?<![a-z])aud|(?<![a-z])cad|(?<![a-z])hkd"
)
_MONEY_RE = re.compile(
    rf"({_CUR})\s*({_NUM})\s*(k\b)?"
    rf"(?:{_RANGE_SEP}(?:{_CUR})?\s*({_NUM})\s*(k\b)?)?"
    r"(?P<tail>[^.\n]{0,40})",
    re.IGNORECASE,
)
# Amounts introduced like this are perks or marketing, not the job's pay.
_NOT_PAY_BEFORE_RE = re.compile(
    r"stipend|allowance|reimburs|loan|wellness|budget|bonus|relocation|referral|discount|gift"
    r"|voucher|insurance|coverage|matching|raised|valuation|revenue",
    re.IGNORECASE,
)
_BIG_AMOUNT_RE = re.compile(r"^\s*(?:million|billion|trillion|mn|bn)", re.IGNORECASE)
_MONTHLY_RE = re.compile(r"per\s+month|/\s*month|monthly|a\s+month", re.IGNORECASE)
_HOURLY_RE = re.compile(r"per\s+hour|/\s*h(?:ou)?r|hourly", re.IGNORECASE)
_INTERN_RE = re.compile(r"\b(?:intern(?:ship)?s?|apprentice|trainee|stipend)\b", re.IGNORECASE)


@dataclass(frozen=True)
class SalaryFigure:
    low_lpa: float
    high_lpa: float
    currency: str
    raw: str


@dataclass(frozen=True)
class PayAssessment:
    status: PayStatus
    floor_lpa: float | None
    low_lpa: float | None = None
    high_lpa: float | None = None
    currency: str | None = None
    raw: str | None = None
    detail: str = ""


def _to_float(text: str) -> float:
    return float(text.replace(",", ""))


def _lpa(amount_inr: float) -> float:
    return round(amount_inr / 100_000, 2)


def _is_pay(text: str, match: re.Match[str]) -> bool:
    """Is this figure plausibly the role's pay, going by the words just before it?"""
    before = text[max(0, match.start() - 60) : match.start()].rsplit(". ", 1)[-1]
    return not _NOT_PAY_BEFORE_RE.search(before)


def find_salary(text: str | None, currency_hint: str | None = None) -> SalaryFigure | None:
    """First clearly-labelled pay figure in ``text``, preferring rupee amounts."""
    if not text:
        return None
    candidates: list[SalaryFigure] = []

    for match in _LPA_RE.finditer(text):
        low = _to_float(match.group(1))
        high = _to_float(match.group(2)) if match.group(2) else low
        if 0 < low <= 500 and _is_pay(text, match):  # 500 LPA is an obvious mis-parse
            candidates.append(
                SalaryFigure(min(low, high), max(low, high), "INR", match.group(0).strip())
            )

    for match in _CRORE_RE.finditer(text):
        if not _is_pay(text, match):
            continue
        low = _to_float(match.group(1))
        high = _to_float(match.group(2)) if match.group(2) else low
        candidates.append(
            SalaryFigure(min(low, high) * 100, max(low, high) * 100, "INR", match.group(0).strip())
        )

    for match in _MONEY_RE.finditer(text):
        symbol = match.group(1).lower().rstrip(".")
        currency = _SYMBOLS.get(symbol)
        if currency is None or not _is_pay(text, match):
            continue
        first = _to_float(match.group(2)) * (1000 if match.group(3) else 1)
        second_raw = match.group(4)
        second = _to_float(second_raw) * (1000 if match.group(5) else 1) if second_raw else first
        tail = match.group("tail") or ""
        if _HOURLY_RE.search(tail) or _BIG_AMOUNT_RE.match(tail):
            continue
        factor = 12 if _MONTHLY_RE.search(tail) else 1
        low, high = min(first, second) * factor, max(first, second) * factor
        if low < 1000:  # "$5 gift card" style noise
            continue
        rate = INR_PER_UNIT[currency]
        candidates.append(
            SalaryFigure(
                _lpa(low * rate),
                _lpa(high * rate),
                currency,
                text[match.start() : match.start("tail")].strip(),
            )
        )

    if not candidates and currency_hint:
        for match in re.finditer(rf"({_NUM})(?:{_RANGE_SEP}({_NUM}))?", text):
            first = _to_float(match.group(1))
            second = _to_float(match.group(2)) if match.group(2) else first
            code = currency_hint.upper()
            if code in INR_PER_UNIT and first >= 1000:
                rate = INR_PER_UNIT[code]
                candidates.append(
                    SalaryFigure(
                        _lpa(min(first, second) * rate),
                        _lpa(max(first, second) * rate),
                        code,
                        match.group(0).strip(),
                    )
                )
                break

    if not candidates:
        return None
    return next((c for c in candidates if c.currency == "INR"), candidates[0])


def assess_pay(
    *,
    title: str | None,
    employment_type: str | None,
    salary_text: str | None,
    currency: str | None,
    description: str | None,
    floor_lpa: float | None,
) -> PayAssessment:
    """Compare the posting's stated pay with the candidate's annual floor (in LPA)."""
    if floor_lpa is None:
        return PayAssessment("NOT_APPLICABLE", None, detail="No salary floor set on the profile.")
    if _INTERN_RE.search(f"{title or ''} {employment_type or ''}"):
        return PayAssessment(
            "NOT_APPLICABLE", floor_lpa, detail="Internship stipends are not compared to the floor."
        )

    figure = find_salary(salary_text, currency) or find_salary(description)
    if figure is None:
        return PayAssessment("UNKNOWN", floor_lpa, detail="The posting does not state pay.")

    base = {
        "floor_lpa": floor_lpa,
        "low_lpa": figure.low_lpa,
        "high_lpa": figure.high_lpa,
        "currency": figure.currency,
        "raw": figure.raw,
    }
    if figure.high_lpa < floor_lpa:
        return PayAssessment(
            "BELOW_FLOOR",
            detail=(
                f"Stated pay ({figure.raw}, about {figure.high_lpa:g} LPA at most) is below "
                f"your {floor_lpa:g} LPA floor."
            ),
            **base,
        )
    return PayAssessment(
        "MEETS_FLOOR",
        detail=f"Stated pay ({figure.raw}, about {figure.low_lpa:g}-{figure.high_lpa:g} LPA).",
        **base,
    )
