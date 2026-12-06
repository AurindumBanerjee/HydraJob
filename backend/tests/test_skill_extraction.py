"""Skill detection in job text: no false hits on ordinary words, and the candidate's stack."""

from __future__ import annotations

import pytest

from app.services.scraping.extractors import extract_skills_from_text


@pytest.mark.parametrize(
    "text",
    [
        "We go beyond the usual and react to change quickly.",
        "They go to market with a spark of curiosity.",
        "Strong communication and a growth mindset.",
        "Posted 3 days ago in the careers section",
    ],
)
def test_ordinary_words_are_not_skills(text: str) -> None:
    assert extract_skills_from_text(text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Experience with Java, Go, Python", {"Java", "Go", "Python"}),
        ("Golang microservices", {"Go", "Microservices"}),
        ("Frontend in React.js with Next.js", {"React", "Next.js"}),
        ("Proficient in C/C++ and Rust", {"C", "C++", "Rust"}),
        ("Strong C programming skills", {"C"}),
        ("Apache Spark and PySpark pipelines", {"Apache Spark"}),
        ("Linux, nginx, Redis and Docker", {"Linux", "nginx", "Redis", "Docker"}),
        ("Serve models with vLLM; PyTorch and ONNX", {"vLLM", "PyTorch", "ONNX"}),
        ("CI/CD with GitHub Actions", {"CI/CD"}),
        ("Unit tests in GoogleTest", {"GoogleTest"}),
    ],
)
def test_technical_skills_are_found(text: str, expected: set[str]) -> None:
    assert expected <= set(extract_skills_from_text(text))
