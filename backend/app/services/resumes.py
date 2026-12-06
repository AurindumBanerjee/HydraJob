"""Turn an uploaded resume file into text and the skills it shows."""

from __future__ import annotations

import io

from fastapi import status
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.core.exceptions import HydraJobError
from app.services.scraping.extractors import extract_skills_from_text

MAX_RESUME_BYTES = 10_000_000
MAX_RESUME_PAGES = 10


def _bad_request(message: str, code: str) -> HydraJobError:
    return HydraJobError(message, code=code, status_code=status.HTTP_400_BAD_REQUEST)


def extract_resume_text(data: bytes, filename: str | None = None) -> tuple[str, str]:
    """Return ``(text, file_type)`` for a PDF or plain-text resume."""
    if not data:
        raise _bad_request("The uploaded file is empty.", "empty_resume")
    if len(data) > MAX_RESUME_BYTES:
        raise _bad_request("The resume is larger than 10 MB.", "resume_too_large")

    if data.startswith(b"%PDF"):
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise _bad_request("The PDF is password protected.", "resume_encrypted")
            pages = reader.pages[:MAX_RESUME_PAGES]
            text = "\n".join((page.extract_text() or "") for page in pages)
        except HydraJobError:
            raise
        except (PyPdfError, ValueError, OSError) as exc:
            raise _bad_request(f"The PDF could not be read: {exc}", "resume_unreadable") from exc
        file_type = "pdf"
    elif (filename or "").lower().endswith((".txt", ".md")):
        text = data.decode("utf-8", errors="replace")
        file_type = "text"
    else:
        raise _bad_request("Upload a PDF, TXT or MD resume.", "unsupported_resume_type")

    text = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    if not text:
        raise _bad_request(
            "No text could be read from the resume (a scanned image PDF?).",
            "resume_no_text",
        )
    return text, file_type


def detect_resume_skills(text: str) -> list[str]:
    """Skills named in the resume text, using the same vocabulary the scorer uses."""
    return extract_skills_from_text(text)
