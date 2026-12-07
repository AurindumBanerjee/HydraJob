"""AppTest checks beyond "does not crash": the NEW filter on Jobs, the v2 notice, no error banners."""

from __future__ import annotations

import httpx
import pytest
from streamlit.testing.v1 import AppTest
from test_app_render import DASHBOARD_ROOT, _full_mock_transport

from services.api_client import HydraJobApiClient

PAGES = [
    "app.py",
    "pages/01_Jobs.py",
    "pages/02_Submit_Job_URL.py",
    "pages/03_Companies.py",
    "pages/04_Career_Sources.py",
    "pages/05_Profile_and_Resumes.py",
    "pages/06_Applications.py",
    "pages/07_Tasks.py",
    "pages/08_Search_Configuration.py",
    "pages/09_Recruitment_Emails.py",
    "pages/10_System_Health.py",
]


def _job(job_id: str, title: str, *, is_new: bool) -> dict:
    return {
        "id": job_id,
        "company_id": "comp-1",
        "title": title,
        "location": "Bengaluru, India",
        "status": "ACTIVE",
        "required_skills": [],
        "preferred_skills": [],
        "first_seen_at": "2026-12-06T09:00:00Z",
        "last_seen_at": "2026-12-06T09:00:00Z",
        "is_new": is_new,
    }


def _install(monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport) -> None:
    def factory(*args, **kwargs) -> HydraJobApiClient:
        return HydraJobApiClient(
            base_url="http://backend:8000", api_key="test-key", transport=transport
        )

    monkeypatch.setattr("services.api_client.build_api_client_from_env", factory)
    monkeypatch.setattr("components.system_view.build_api_client_from_env", factory)


def _jobs_transport(seen: list[httpx.Request]) -> httpx.MockTransport:
    """The shared mock, except /jobs answers like the real API does for new_only."""
    base = _full_mock_transport()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/jobs":
            seen.append(request)
            only_new = request.url.params.get("new_only") == "true"
            rows = [_job("job-new", "Fresh ML Engineer", is_new=True)]
            if not only_new:
                rows.append(_job("job-old", "Older Backend Engineer", is_new=False))
            return httpx.Response(
                200, json={"items": rows, "total": len(rows), "limit": 20, "offset": 0}
            )
        if request.url.path.startswith("/api/v1/jobs/"):
            return httpx.Response(404, json={"detail": "not mocked"})
        return base.handler(request)

    return httpx.MockTransport(handler)


def _job_labels(at: AppTest) -> list[str]:
    box = next(s for s in at.selectbox if s.label == "Select Job to Inspect")
    return list(box.options)


def test_jobs_page_marks_new_jobs_and_filters_on_them(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []
    _install(monkeypatch, _jobs_transport(seen))
    at = AppTest.from_file(str(DASHBOARD_ROOT / "pages/01_Jobs.py"), default_timeout=15).run()
    assert not at.exception

    labels = _job_labels(at)
    assert any(label.startswith("NEW · Fresh ML Engineer") for label in labels)
    assert any(label.startswith("Older Backend Engineer") for label in labels)
    assert not any(label.startswith("NEW · Older") for label in labels)
    assert all(request.url.params.get("new_only") is None for request in seen)

    at.checkbox(key="jobs_new_only").check().run()
    assert not at.exception
    assert seen[-1].url.params.get("new_only") == "true"
    labels = _job_labels(at)
    assert len(labels) == 1 and labels[0].startswith("NEW · Fresh ML Engineer")


def test_jobs_page_new_filter_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _jobs_transport([]))
    at = AppTest.from_file(str(DASHBOARD_ROOT / "pages/01_Jobs.py"), default_timeout=15).run()
    checkbox = at.checkbox(key="jobs_new_only")
    assert checkbox.label == "New since last refresh" and checkbox.value is False


def test_recruitment_emails_page_says_gmail_sync_is_v2(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _full_mock_transport())
    at = AppTest.from_file(
        str(DASHBOARD_ROOT / "pages/09_Recruitment_Emails.py"), default_timeout=15
    ).run()
    assert not at.exception
    text = " ".join(
        [m.value for m in at.markdown] + [i.value for i in at.info] + [c.value for c in at.caption]
    )
    assert "live Gmail sync is planned for v2" in text
    assert "synthetic test emails only" in text


@pytest.mark.parametrize("page", PAGES)
def test_pages_render_without_error_banners(monkeypatch: pytest.MonkeyPatch, page: str) -> None:
    _install(monkeypatch, _full_mock_transport())
    at = AppTest.from_file(str(DASHBOARD_ROOT / page), default_timeout=15).run()
    assert not at.exception, page
    assert not at.error, f"{page}: {[e.value for e in at.error]}"
