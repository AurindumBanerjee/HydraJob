"""Duplicate detection: pasted link vs scanned board, same-source siblings, and scan speed."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Company, Job
from app.db.repositories import workflows
from app.services.scraping import ExtractedJobData
from app.services.scraping.deduplicator import DedupIndex, ExistingJobFingerprint

DESCRIPTION = "Build low latency trading systems in OCaml and Python with a small team."


def _stored(job_id: str, **kwargs) -> ExistingJobFingerprint:
    base = dict(
        company="Jane Street",
        title="Quantitative Researcher",
        location="New York",
        description=DESCRIPTION,
        source_references=[("json_api", "100")],
        canonical_url="https://example.com/jobs/100",
    )
    base.update(kwargs)
    return ExistingJobFingerprint(job_id=job_id, **base)


def _decide(index: DedupIndex, **kwargs):
    base = dict(
        company="Jane Street",
        title="Quantitative Researcher",
        location="New York",
        description=DESCRIPTION,
    )
    base.update(kwargs)
    return index.decide(**base)


def test_same_source_and_id_is_the_same_job() -> None:
    index = DedupIndex([_stored("a")])
    decision = _decide(
        index, source_type="json_api", external_id="100", canonical_url="https://x.com/new-url"
    )
    assert decision.is_duplicate and decision.match_reason == "source_external_id"


def test_the_same_id_at_another_company_is_not_the_same_job() -> None:
    index = DedupIndex([_stored("a")])
    decision = _decide(
        index, company="Optiver", title="Other", source_type="json_api", external_id="100"
    )
    assert not decision.is_duplicate


def test_one_source_listing_identical_openings_keeps_them_apart() -> None:
    index = DedupIndex([_stored("a")])
    decision = _decide(
        index,
        source_type="json_api",
        external_id="101",
        canonical_url="https://example.com/jobs/101",
    )
    assert not decision.is_duplicate


def test_a_pasted_link_matches_the_scanned_posting() -> None:
    index = DedupIndex([_stored("a")])
    decision = _decide(index, canonical_url="https://pasted.example.com/apply?id=7")
    assert decision.is_duplicate and decision.match_reason == "composite_metadata"


def test_a_different_description_is_a_different_posting() -> None:
    index = DedupIndex([_stored("a")])
    decision = _decide(index, description="Run payroll and vendor onboarding for the finance team.")
    assert not decision.is_duplicate


def test_added_jobs_and_references_are_found() -> None:
    index = DedupIndex()
    assert not _decide(index, source_type="json_api", external_id="100").is_duplicate
    index.add(_stored("a"))
    assert _decide(index, source_type="json_api", external_id="100").matched_job_id == "a"
    index.add_reference("a", "greenhouse", "G-9")
    decision = _decide(index, source_type="greenhouse", external_id="G-9", title="Renamed")
    assert decision.matched_job_id == "a"


def _extracted(title: str = "Quantitative Researcher") -> ExtractedJobData:
    return ExtractedJobData(
        company="Jane Street", title=title, location="New York", description=DESCRIPTION
    )


def _upsert(db: Session, company: Company, url: str, external_id: str | None, **kwargs):
    return workflows.upsert_extracted_job(
        db,
        extracted=_extracted(),
        source_url=url,
        canonical_url=url,
        company_id=company.id,
        external_id=external_id,
        **kwargs,
    )


def test_scan_keeps_sibling_openings_and_merges_a_pasted_copy(db_session: Session) -> None:
    company = Company(name="Jane Street", normalized_name="jane street")
    db_session.add(company)
    db_session.flush()
    index = workflows.build_dedup_index(db_session)

    kwargs = {"source_type": "json_api", "dedup_index": index}
    first, first_new, _ = _upsert(db_session, company, "https://js.example/p/1", "1", **kwargs)
    second, second_new, _ = _upsert(db_session, company, "https://js.example/p/2", "2", **kwargs)
    again, again_new, again_updated = _upsert(
        db_session, company, "https://js.example/p/1", "1", **kwargs
    )
    assert first_new and second_new and first.id != second.id
    assert not again_new and again_updated and again.id == first.id

    pasted, pasted_new, _ = _upsert(db_session, company, "https://other.example/apply?x=1", None)
    assert not pasted_new and pasted.id in {first.id, second.id}
    assert len(db_session.scalars(select(Job)).all()) == 2


def test_a_board_id_match_refreshes_the_stored_link(db_session: Session) -> None:
    company = Company(name="Jane Street", normalized_name="jane street")
    db_session.add(company)
    db_session.flush()
    kwargs = {"source_type": "json_api", "dedup_index": workflows.build_dedup_index(db_session)}
    job, _, _ = _upsert(db_session, company, "https://js.example/careers/job", "1", **kwargs)

    same, is_new, _ = _upsert(
        db_session, company, "https://js.example/careers/job?gh_jid=1", "1", **kwargs
    )
    assert not is_new and same.id == job.id
    assert same.canonical_url == "https://js.example/careers/job?gh_jid=1"
    assert same.application_url == "https://js.example/careers/job?gh_jid=1"
