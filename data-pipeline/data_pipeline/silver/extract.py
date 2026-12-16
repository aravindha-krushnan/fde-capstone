"""Local text extraction for PDF and image evidence and policies (W2).

Routes:
- PDF: local text extraction with pypdf. Pure Python, no network.
- PNG, JPG and other images: OCR through an engine the caller supplies. No engine is configured
  by default, so an image is quarantined with reason "ocr_unavailable" rather than skipped silently.
- Anything else is quarantined as "unsupported_format".

Each result is checked against the expected text when one is given (the seed's document_records.jsonl).
A file whose extraction does not reconcile is quarantined as "reconciliation_mismatch", with the
similarity score and no text.

Quarantine records never contain document text, file bytes, or the content of an exception message.
Only the exception type name is recorded, following the project's rule for errors.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .masking import leak_findings

RECONCILE_THRESHOLD = 0.95
PDF_SUFFIXES = frozenset({".pdf"})
TEXT_SUFFIXES = frozenset({".txt"})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"})

OcrEngine = Callable[[Path], str]


@dataclass(frozen=True)
class Extraction:
    document_id: str
    status: str  # "ok" or "quarantined"
    method: str  # "pdf_text", "ocr", or "none"
    text: str  # empty when quarantined
    reason: str  # empty when ok; never contains document text
    similarity: float | None  # set when an expected text was given


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _comparable(text: str) -> str:
    """Text for reconciliation only: Markdown symbols and bullets removed. Stored text is not changed."""
    text = re.sub(r"[#*_|`>]", " ", text)
    text = re.sub(r"(?m)^\s*[-+]\s+", "", text)
    return _normalise(text)


PDF_HEADER = b"%PDF-"


class NotAPdf(ValueError):
    """The file does not start with a PDF header. Raised before pypdf is called."""


def extract_pdf_text(path: Path) -> str:
    import contextlib
    import io

    with path.open("rb") as file:
        if not file.read(len(PDF_HEADER)) == PDF_HEADER:
            raise NotAPdf("missing PDF header")

    import logging

    from pypdf import PdfReader

    # pypdf can print file bytes in its warnings (for example, the first bytes of a bad header).
    # Anything it prints or logs is discarded, so no document content reaches the console or a log.
    pypdf_logger = logging.getLogger("pypdf")
    was_disabled, was_propagating = pypdf_logger.disabled, pypdf_logger.propagate
    pypdf_logger.disabled = True
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            reader = PdfReader(str(path))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
    finally:
        pypdf_logger.disabled, pypdf_logger.propagate = was_disabled, was_propagating
    return text


def _quarantine(document_id: str, method: str, reason: str, similarity: float | None = None) -> Extraction:
    return Extraction(document_id, "quarantined", method, "", reason, similarity)


def extract_document(
    path: Path,
    *,
    expected_text: str | None = None,
    ocr: OcrEngine | None = None,
    threshold: float = RECONCILE_THRESHOLD,
) -> Extraction:
    document_id = path.stem
    suffix = path.suffix.lower()

    if suffix in TEXT_SUFFIXES:
        method = "text_file"
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            return _quarantine(document_id, method, f"extract_error:{type(error).__name__}")
    elif suffix in PDF_SUFFIXES:
        method = "pdf_text"
        try:
            text = extract_pdf_text(path)
        except Exception as error:  # the type name only; the message can echo file content
            return _quarantine(document_id, method, f"extract_error:{type(error).__name__}")
    elif suffix in IMAGE_SUFFIXES:
        if ocr is None:
            return _quarantine(document_id, "none", "ocr_unavailable")
        method = "ocr"
        # A cloud engine must not receive a document whose stored text already shows card or email
        # content. The check runs before any upload.
        if expected_text is not None and leak_findings(expected_text):
            return _quarantine(document_id, method, "sensitive_content_not_uploaded")
        try:
            text = ocr(path)
        except Exception as error:
            return _quarantine(document_id, method, f"ocr_error:{type(error).__name__}")
    else:
        return _quarantine(document_id, "none", "unsupported_format")

    if not _normalise(text):
        return _quarantine(document_id, method, "empty_text")

    similarity = None
    if expected_text is not None:
        similarity = round(
            difflib.SequenceMatcher(None, _comparable(text), _comparable(expected_text)).ratio(), 4
        )
        if similarity < threshold:
            return _quarantine(document_id, method, "reconciliation_mismatch", similarity)

    return Extraction(document_id, "ok", method, text, "", similarity)
