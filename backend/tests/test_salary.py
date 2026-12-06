"""Pay parsing and the 20 LPA floor check."""

from __future__ import annotations

import pytest

from app.services.matching.salary import assess_pay, find_salary


@pytest.mark.parametrize(
    ("text", "low", "high", "currency"),
    [
        ("CTC: ₹18-25 LPA", 18, 25, "INR"),
        ("Salary 12 LPA", 12, 12, "INR"),
        ("compensation of 15 to 20 lakhs per annum", 15, 20, "INR"),
        ("INR 25,00,000 - 35,00,000 per year", 25, 35, "INR"),
        ("Rs. 12,00,000 a year", 12, 12, "INR"),
        ("₹1.2 Cr", 120, 120, "INR"),
        ("₹80,000 per month", 9.6, 9.6, "INR"),
        ("The range is $120,000 - $150,000 plus equity", 102, 127.5, "USD"),
        ("£60k - £80k", 64.8, 86.4, "GBP"),
    ],
)
def test_find_salary(text: str, low: float, high: float, currency: str) -> None:
    figure = find_salary(text)
    assert figure is not None
    assert figure.currency == currency
    assert figure.low_lpa == pytest.approx(low, rel=0.01)
    assert figure.high_lpa == pytest.approx(high, rel=0.01)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "5+ years of experience with 2 teams",
        "We have 12 open roles and 300 employees",
        "Win a $5 gift card",
        "$45 per hour",
        "Posted 17 days ago",
    ],
)
def test_bare_numbers_and_noise_are_not_pay(text: str | None) -> None:
    assert find_salary(text) is None


def test_rupees_win_over_other_currencies() -> None:
    text = "US: $150,000 - $200,000. India: ₹30-40 LPA."
    figure = find_salary(text)
    assert figure is not None and figure.currency == "INR"
    assert figure.low_lpa == 30


def test_currency_hint_reads_a_structured_salary_field() -> None:
    figure = find_salary("100,000 - 120,000", "USD")
    assert figure is not None
    assert figure.low_lpa == pytest.approx(85, rel=0.01)


def _assess(floor: float | None = 20, **kwargs):
    base = dict(title="Software Engineer", employment_type=None, salary_text=None,
                currency=None, description=None)
    base.update(kwargs)
    return assess_pay(floor_lpa=floor, **base)


def test_below_floor_is_flagged() -> None:
    result = _assess(description="Offered CTC: ₹10-14 LPA.")
    assert result.status == "BELOW_FLOOR"
    assert "20 LPA" in result.detail


def test_range_reaching_the_floor_passes() -> None:
    assert _assess(salary_text="₹15-25 LPA").status == "MEETS_FLOOR"
    assert _assess(salary_text="₹20 LPA").status == "MEETS_FLOOR"


def test_unstated_pay_is_unknown_not_a_pass() -> None:
    assert _assess(description="Great team, competitive pay.").status == "UNKNOWN"


def test_internship_stipends_are_not_compared() -> None:
    result = _assess(title="Machine Learning Intern", description="Stipend ₹50,000 per month")
    assert result.status == "NOT_APPLICABLE"


def test_no_floor_means_no_check() -> None:
    assert _assess(floor=None, salary_text="₹5 LPA").status == "NOT_APPLICABLE"


def test_us_dollar_range_clears_an_indian_floor() -> None:
    assert _assess(description="Pay range $100,000 - $130,000").status == "MEETS_FLOOR"


@pytest.mark.parametrize(
    "text",
    [
        "Annual learning & development stipend ($1,500 USD equivalent per year) and more.",
        "Loan offerings ranging from ₹50,000 to ₹5 Lakh enable instant personal loans.",
        "Targeting customers 1,000 to 5,000 employees in size, you will assist.",
        "Sign-on bonus of $20,000 for the right candidate.",
        "We raised $150 million to build the product.",
        "Join 5,000 teams on a $2 billion platform.",
    ],
)
def test_perks_and_marketing_amounts_are_not_pay(text: str) -> None:
    assert find_salary(text) is None


@pytest.mark.parametrize(
    ("text", "low", "high"),
    [
        ("India Annual Pay Range ₹1,090,000—₹1,340,000 INR", 10.9, 13.4),
        ("The base salary range for this role is $150,000 - $200,000 USD.", 127.5, 170.0),
        ("Compensation: 18-24 LPA depending on experience", 18.0, 24.0),
    ],
)
def test_real_pay_statements_still_count(text: str, low: float, high: float) -> None:
    figure = find_salary(text)
    assert figure is not None
    assert (figure.low_lpa, figure.high_lpa) == (low, high)


def test_a_perk_in_the_previous_sentence_does_not_hide_the_pay_range() -> None:
    text = "Benefits, and Employee Travel Credits. India Annual Pay Range ₹1,090,000—₹1,340,000 INR"
    figure = find_salary(text)
    assert figure is not None and figure.high_lpa == 13.4
    result = _assess(description=text)
    assert result.status == "BELOW_FLOOR"
