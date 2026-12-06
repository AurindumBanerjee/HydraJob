"""POST /resumes/upload: PDF and text resumes become resume versions with detected skills."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.services.resumes import extract_resume_text


def _pdf(lines: list[str]) -> bytes:
    """A minimal one-page PDF whose page text is ``lines`` (pypdf rebuilds the xref table)."""
    stream = "BT /F1 11 Tf 72 740 Td 14 TL " + " T* ".join(f"({line}) Tj" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF"
    ).encode()
    return out


RESUME_LINES = [
    "Skills: Python, C++, PyTorch, FastAPI, PostgreSQL, Redis, Docker, Linux",
    "Built a RAG question answering system with vLLM and Hugging Face Transformers",
]


def test_pdf_text_is_extracted() -> None:
    text, file_type = extract_resume_text(_pdf(RESUME_LINES), "cv.pdf")
    assert file_type == "pdf"
    assert "PyTorch" in text and "RAG question answering" in text


def test_upload_pdf_creates_resume_with_detected_skills(client: TestClient) -> None:
    response = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("OffCampus.pdf", _pdf(RESUME_LINES), "application/pdf")},
        data={"name": "OffCampus", "is_preferred": "true"},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "OffCampus"
    assert body["file_type"] == "pdf"
    assert body["is_preferred"] is True
    assert {"Python", "C++", "PyTorch", "FastAPI", "Redis", "vLLM"} <= set(body["skills"])
    assert "RAG" in body["extracted_text"]


def test_uploading_the_same_name_replaces_the_text(client: TestClient) -> None:
    first = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("cv.pdf", _pdf(["Skills: Python"]), "application/pdf")},
    ).json()
    second = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("cv.pdf", _pdf(["Skills: Python, Redis"]), "application/pdf")},
    )

    assert second.status_code == 201
    assert second.json()["id"] == first["id"]
    assert "Redis" in second.json()["skills"]
    listing = client.get("/api/v1/resumes").json()
    assert listing["total"] == 1


def test_text_resume_is_accepted(client: TestClient) -> None:
    response = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("notes.txt", b"Python and Docker experience", "text/plain")},
    )
    assert response.status_code == 201
    assert response.json()["file_type"] == "text"
    assert "Docker" in response.json()["skills"]


def test_bad_uploads_are_rejected_with_a_clear_error(client: TestClient) -> None:
    empty = client.post("/api/v1/resumes/upload", files={"file": ("a.pdf", b"", "application/pdf")})
    assert empty.status_code == 400

    wrong_type = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("photo.png", b"\x89PNG....", "image/png")},
    )
    assert wrong_type.status_code == 400
    assert "PDF" in wrong_type.text

    blank_pdf = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("blank.pdf", _pdf([""]), "application/pdf")},
    )
    assert blank_pdf.status_code == 400
