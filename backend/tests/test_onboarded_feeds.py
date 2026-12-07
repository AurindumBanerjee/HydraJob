"""Feed profiles from the 2026-12-07 onboarding research, on payloads shaped like live ones."""

from __future__ import annotations

import json

import pytest

from app.services.scraping import get_adapter
from app.services.scraping.api_adapters import _fill_body, _fill_url


def _parse(url: str, payload: dict):
    return get_adapter("json_api").parse_listings(json.dumps(payload), url, company_name="Acme")


def test_oracle_hcm_job_urls_and_paging() -> None:
    url = "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/requisitions"
    payload = {
        "items": [
            {
                "TotalJobsCount": 64,
                "requisitionList": [
                    {
                        "Id": "210654321",
                        "Title": "FX Operations Associate",
                        "PrimaryLocation": "Mumbai, India",
                        "ShortDescriptionStr": "Run the desk.",
                        "PostedDate": "2026-12-04",
                    }
                ],
            }
        ]
    }
    (job,) = _parse(url, payload)
    assert job.url == (
        "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210654321"
    )
    assert (job.external_id, job.location) == ("210654321", "Mumbai, India")

    adapter = get_adapter("json_api")
    second = adapter.build_listing_url(url, page=3)
    assert "limit=25,offset=50" in second and "siteNumber=CX_1001" in second


def test_eightfold_pcsx_positions_become_absolute_links() -> None:
    payload = {
        "data": {
            "count": 520,
            "positions": [
                {
                    "id": 7,
                    "name": "Software Engineer",
                    "positionUrl": "/careers/job/7",
                    "locations": ["Hyderabad, TS, IN"],
                    "department": "Engineering",
                }
            ],
        }
    }
    (job,) = _parse("https://careers.qualcomm.com/careers", payload)
    assert job.url == "https://careers.qualcomm.com/careers/job/7"
    assert job.location == "Hyderabad, TS, IN" and job.department == "Engineering"
    page2 = get_adapter("json_api").build_listing_url("https://careers.qualcomm.com/x", page=2)
    assert "location=India" in page2 and "start=10" in page2


def test_goldman_locations_are_flattened_and_pages_start_at_zero() -> None:
    payload = {
        "data": {
            "roleSearch": {
                "totalCount": 145,
                "items": [
                    {
                        "roleId": "R1",
                        "jobTitle": "Engineering Analyst",
                        "division": "Engineering",
                        "externalSource": {"sourceId": "S42"},
                        "locations": [
                            {"city": "Bengaluru", "state": "Karnataka", "country": "India"},
                            {"city": "London", "state": None, "country": "United Kingdom"},
                        ],
                    }
                ],
            }
        }
    }
    (job,) = _parse("https://higher.gs.com/results", payload)
    assert job.url == "https://higher.gs.com/roles/S42"
    assert job.location == "Bengaluru, Karnataka, India | London, United Kingdom"

    body = {"page": {"pageSize": "$limit", "pageNumber": "$page0"}, "n": "$page"}
    assert _fill_body(body, 100, 200) == {"page": {"pageSize": 100, "pageNumber": 2}, "n": 3}


@pytest.mark.parametrize(
    ("offset", "page"), [(0, 1), (50, 2), (100, 3)]
)
def test_page_placeholder_is_one_based(offset: int, page: int) -> None:
    assert _fill_url("https://x/api?page={page}&limit={limit}", 50, offset) == (
        f"https://x/api?page={page}&limit=50"
    )


def test_amd_and_freshworks_and_bank_of_america_shapes() -> None:
    (amd,) = _parse(
        "https://careers.amd.com/careers-home/jobs",
        {
            "totalCount": 223,
            "jobs": [
                {
                    "data": {
                        "slug": "1234",
                        "title": "ML Engineer",
                        "apply_url": "https://careers.amd.com/careers-home/jobs/1234/apply",
                        "full_location": "Bengaluru, Karnataka, India",
                        "description": "<p>Models.</p>",
                    }
                }
            ],
        },
    )
    assert amd.url.endswith("/1234/apply") and "Models." in amd.description

    (fresh,) = _parse(
        "https://careers.smartrecruiters.com/Freshworks",
        {
            "totalFound": 23,
            "content": [
                {
                    "id": "743",
                    "name": "Data Analyst",
                    "location": {"fullLocation": "Chennai, India"},
                }
            ],
        },
    )
    assert fresh.url == "https://jobs.smartrecruiters.com/Freshworks/743"

    (bofa,) = _parse(
        "https://careers.bankofamerica.com/en-us/job-search",
        {
            "totalMatches": 123,
            "jobsList": [
                {
                    "jobRequisitionId": "24045",
                    "postingTitle": "Quant Associate",
                    "jcrURL": "/en-us/job-detail/24045/quant-associate",
                    "location": "Mumbai, India",
                    "jobDescriptionExternal": "Risk models.",
                }
            ],
        },
    )
    assert bofa.url == "https://careers.bankofamerica.com/en-us/job-detail/24045/quant-associate"


def test_hsbc_uses_the_apply_api_with_a_page_size_of_ten() -> None:
    adapter = get_adapter("json_api")
    url = adapter.build_listing_url("https://portal.careers.hsbc.com/careers", page=2)
    assert "/api/apply/v2/jobs?domain=hsbc.com" in url and "start=10&num=10" in url
