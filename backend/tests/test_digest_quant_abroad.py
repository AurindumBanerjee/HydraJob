"""Quant roles outside India get their own digest section; their scores stay as scored."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from app import cli

COMPANIES = {"q": "Tower Research", "t": "Acme"}
INDUSTRIES = {"q": "Quantitative Finance", "t": "Technology"}
ABROAD, INDIA = 15, 100


def _job(job_id: str, title: str, company: str, location: str) -> dict[str, Any]:
    return {
        "id": job_id,
        "title": title,
        "company_id": company,
        "location": location,
        "canonical_url": f"https://example.com/{job_id}",
    }


def _evaluation(
    score: int,
    location: int,
    status: str = "UNCERTAIN",
    recommendation: str = "REVIEW",
) -> dict[str, Any]:
    return {
        "overall_score": score,
        "eligibility_status": status,
        "recommendation": recommendation,
        "component_scores": {"location": location},
        "concerns": [],
    }


def _render(scored: list[tuple[dict[str, Any], dict[str, Any]]]) -> str:
    return cli.render_markdown_digest(
        scored=scored,
        companies=COMPANIES,
        runs=[],
        since=datetime(2026, 12, 1, tzinfo=UTC),
        top=10,
        today=date(2026, 12, 7),
        industries=INDUSTRIES,
    )


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = text.find("\n## ", start + 1)
    return text[start : nxt if nxt != -1 else len(text)]


def test_quant_roles_abroad_move_to_their_own_section_with_the_score_unchanged() -> None:
    scored = [
        (_job("1", "Quantitative Researcher", "q", "New York"), _evaluation(64, ABROAD)),
        (_job("2", "Software Engineer", "q", "London"), _evaluation(64, ABROAD)),
        (_job("3", "Quantitative Analyst", "q", "Gift City"), _evaluation(91, INDIA, "ELIGIBLE")),
        (_job("4", "ML Engineer", "t", "Bengaluru"), _evaluation(88, INDIA, "ELIGIBLE")),
        (_job("5", "ML Engineer", "t", "Singapore"), _evaluation(64, ABROAD)),
    ]
    text = _render(scored)

    abroad = _section(text, "## Quant (abroad)")
    assert "(2 of 2)" in abroad
    assert "Quantitative Researcher" in abroad and "Software Engineer" in abroad
    assert "| 64 |" in abroad  # the capped score is shown as it is
    assert "Quantitative Analyst" not in abroad  # India quant stays in the main list

    worth = _section(text, "## Worth a look")
    assert "Quantitative Analyst" in worth and "ML Engineer" in worth

    needs = _section(text, "## Needs checking")
    assert "Quantitative Researcher" not in needs
    assert "Singapore" in needs  # an ML role abroad is not quant: it stays where it was
    assert "2 quant abroad" in text


def test_only_eligible_relevant_quant_titles_count() -> None:
    scored = [
        (_job("1", "Payments Analyst", "q", "London"), _evaluation(64, ABROAD)),
        (
            _job("2", "Quantitative Researcher", "q", "London"),
            _evaluation(20, ABROAD, "INELIGIBLE"),
        ),
        (
            _job("3", "Operations Trader", "t", "London"),
            _evaluation(40, ABROAD, "UNCERTAIN", "LOW_RELEVANCE"),
        ),
    ]
    text = _render(scored)
    assert "## Quant (abroad)" not in text
    assert "quant abroad" not in text


def test_a_quant_title_counts_without_company_industries() -> None:
    scored = [(_job("1", "Quantitative Researcher", "q", "New York"), _evaluation(64, ABROAD))]
    text = cli.render_markdown_digest(
        scored=scored, companies=COMPANIES, runs=[], since=None, top=5, today=date(2026, 12, 7)
    )
    # A quant title is quant anywhere, with or without the firm's industry.
    assert "## Quant (abroad)" in text


def test_text_digest_lists_quant_abroad_separately(capsys) -> None:
    scored = [
        (_job("1", "Quant Trader", "q", "Chicago"), _evaluation(64, ABROAD)),
        (_job("2", "ML Engineer", "t", "Bengaluru"), _evaluation(88, INDIA, "ELIGIBLE")),
    ]
    cli._print_text_digest(scored, COMPANIES, 5, INDUSTRIES)
    out = capsys.readouterr().out
    assert out.index("Top 1 of 1 eligible jobs") < out.index("Quant (abroad), 1 of 1")
    assert out.index("ML Engineer") < out.index("Quant Trader")
