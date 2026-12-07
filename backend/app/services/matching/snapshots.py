"""Build the pure matching snapshots from stored profile, resume and job records.

Kept apart from the database layer so the same conversion is used by the evaluation workflow
and by offline tooling that scores API payloads (any object with the same attributes works).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.services.matching.eligibility import (
    JobRequirementsSnapshot,
    ProfileSnapshot,
    ResumeSnapshot,
)


def profile_snapshot(profile: Any) -> ProfileSnapshot:
    work_authorizations = [profile.work_authorization] if profile.work_authorization else []
    return ProfileSnapshot(
        name=profile.name,
        degree=profile.degree,
        branch=profile.branch,
        university=profile.university,
        graduation_year=profile.graduation_year,
        cgpa=profile.cgpa,
        experience_years=profile.experience_years or 0.0,
        experience_summary=profile.experience_summary,
        skills=list(profile.skills),
        projects=list(profile.projects),
        preferred_roles=list(profile.preferred_roles),
        preferred_locations=list(profile.preferred_locations),
        excluded_locations=list(profile.excluded_locations),
        work_authorizations=work_authorizations,
        min_salary_lpa=profile.min_salary_lpa,
        remote_in_india_ok=profile.remote_in_india_ok,
    )


def resume_snapshots(resumes: Iterable[Any]) -> list[ResumeSnapshot]:
    return [
        ResumeSnapshot(
            id=str(resume.id),
            name=resume.name,
            skills=list(resume.skills),
            extracted_text=resume.extracted_text,
            is_preferred=resume.is_preferred,
            is_active=resume.is_active,
        )
        for resume in resumes
        if resume.is_active and not resume.is_archived
    ]


def job_snapshot(
    job: Any, company_name: str | None, company_industry: str | None = None
) -> JobRequirementsSnapshot:
    return JobRequirementsSnapshot(
        job_id=str(job.id),
        title=job.title,
        company=company_name,
        company_industry=company_industry,
        description=job.description,
        location=job.location,
        country=job.country,
        employment_type=job.employment_type,
        workplace_type=job.workplace_type,
        experience_requirement=job.experience_requirement,
        graduation_year_requirement=job.graduation_year_requirement,
        degree_requirement=job.degree_requirement,
        salary_text=job.salary,
        salary_currency=job.currency,
        required_skills=list(job.required_skills),
        preferred_skills=list(job.preferred_skills),
        responsibilities=list(job.responsibilities),
        qualifications=list(job.qualifications),
    )
