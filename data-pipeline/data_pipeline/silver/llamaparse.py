"""On-demand document parsing with LlamaParse.

Parsing is opt-in so rebuilding the local seed database does not upload every
source document or consume the user's Parse quota.
"""

import os
import sqlite3
import ssl
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .masking import mask_text


class LlamaParseError(ValueError):
    """A sanitized parse failure that never includes request or document data."""


def parse_document_to_markdown(
    document_path: Path,
    *,
    client: Any | None = None,
    tier: str = "cost_effective",
) -> str:
    """Upload a document, parse it, and return its Markdown pages as one string."""
    path = Path(document_path)
    if not path.is_file():
        raise FileNotFoundError("Document to parse was not found.")
    if path.suffix.lower() not in {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
        raise ValueError("LlamaParse accepts PDF and image documents in this workflow.")

    load_dotenv()
    if not os.getenv("LLAMA_CLOUD_API_KEY"):
        raise LlamaParseError("LLAMA_CLOUD_API_KEY is missing or empty.")

    try:
        if client is None:
            import httpx
            import truststore
            from llama_cloud import LlamaCloud

            http_client = httpx.Client(
                verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            )
            try:
                client = LlamaCloud(http_client=http_client)
            except Exception:
                http_client.close()
                raise
        else:
            http_client = None

        try:
            uploaded = client.files.create(file=str(path), purpose="parse")
            result = client.parsing.parse(
                file_id=uploaded.id,
                tier=tier,
                version="latest",
                expand=["markdown"],
            )
        finally:
            if http_client is not None:
                http_client.close()
    except Exception as error:
        # SDK exception text can include request details; keep it out of logs/CLI.
        raise LlamaParseError(
            f"LlamaParse request failed ({type(error).__name__})."
        ) from None

    markdown_result = getattr(result, "markdown", None)
    pages = getattr(markdown_result, "pages", None) or []
    if any(getattr(page, "success", True) is False for page in pages):
        raise LlamaParseError("LlamaParse returned one or more failed pages.")
    markdown_pages = [
        page_markdown
        for page in pages
        if (page_markdown := getattr(page, "markdown", None))
    ]
    markdown = "\n\n".join(markdown_pages).strip()
    if not markdown:
        raise LlamaParseError("LlamaParse completed without returning Markdown pages.")
    return markdown


def parse_stored_document(
    connection: sqlite3.Connection,
    document_id: str,
    *,
    seed_dir: Path,
    parser=parse_document_to_markdown,
) -> str:
    """Parse a stored source document and persist its masked Markdown."""
    row = connection.execute(
        "SELECT source_path, extracted_text_masked FROM documents WHERE document_id = ?",
        (document_id,),
    ).fetchone()
    if row is None:
        raise ValueError("Document ID was not found.")
    if "[MASKED_PAN]" in row[1] or "[MASKED_EMAIL]" in row[1]:
        raise ValueError(
            "Document metadata indicates sensitive content; the source was not uploaded."
        )

    root = Path(seed_dir).resolve(strict=True)
    document_path = (root / row[0]).resolve(strict=True)
    if not document_path.is_relative_to(root):
        raise ValueError("Document path is outside the configured seed directory.")

    markdown = parser(document_path)
    safe_markdown = mask_text(markdown)
    connection.execute(
        "UPDATE documents SET extracted_text_masked = ? WHERE document_id = ?",
        (safe_markdown, document_id),
    )
    return safe_markdown


def llamaparse_ocr(path: Path) -> str:
    """OCR engine for silver/extract.py: parse an image or scanned PDF with LlamaParse (cloud).

    Opt-in. The document is uploaded to LlamaCloud. Use it only on synthetic documents, or on
    documents whose stored text has no card or email content (extract_document checks this first).
    Errors are sanitised by parse_document_to_markdown.
    """
    return parse_document_to_markdown(path)
