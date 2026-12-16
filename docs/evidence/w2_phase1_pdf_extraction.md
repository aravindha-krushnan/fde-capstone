Written for: the project owner and reviewers, as the W2 (OCR and PDF parsing) evidence for what is built and what is blocked (2026-12-16).

# W2: local PDF extraction, reconciliation and quarantine

## Phase 0: what is available here

| Need | Result |
|---|---|
| PDF text extraction | Not installed before this work. `pypdf` 7.4.0 installed into `.venv` from PyPI and pinned in `requirements.txt` as `pypdf>=7.4,<8.0`. Pure Python, no network. |
| OCR engine for images | **LlamaParse** (the project's existing cloud parser, `silver/llamaparse.py`), chosen by the owner. No local OCR engine is installed, and none is needed. |
| Cloud parser | LlamaParse uploads each document to LlamaCloud. It is opt-in, and used here only on the synthetic baseline. The key is set in `.env` (checked as a boolean only). |

## Which documents are affected

The baseline seed (`seed-small`) has the PDF and image evidence. The later revisions replaced merchant evidence with text, so only the baseline is affected by this work:

| Seed | Merchant evidence | Policies |
|---|---|---|
| `seed-small` (baseline, used by the live database) | 47 PDF, 5 PNG | 5 PDF |
| `seed-small-evidence-v2`, `-v4` | 50 text | 5 PDF |

## Results on the baseline

| File type | Files | Status | Reason |
|---|---:|---|---|
| PDF | 52 (47 evidence and 5 policies) | ok | extracted, reconciled |
| PNG | 5 | ok (LlamaParse OCR) | reconciled, similarity 1.0 |

- **PNG through LlamaParse:** all 5 images were uploaded, parsed and reconciled against their expected text. Similarity is 1.0 after Markdown symbols are removed for the comparison only. The stored text keeps the parser's Markdown, which is masked on storage like any other text. The raw Markdown is not identical to the expected text, so the comparison depends on that normalisation. Five images is a small sample.
- **PDF reconciliation:** every PDF's extracted text matches the seed's expected text in `document_records.jsonl`. Similarity is 1.0 for all 52 (threshold 0.95). This shows the extraction is lossless for these files. It does not show that real merchant PDFs would extract as well.
- **PNG:** the 5 images are 1100 by 800 pixels, RGB. They are not extracted. The live database still uses the expected text for them, so nothing changes for the existing pipeline.

## What was built

- `data-pipeline/data_pipeline/silver/extract.py`:
  - PDF text extraction with pypdf. A file without a `%PDF-` header is refused before pypdf is called.
  - Anything pypdf prints or logs during extraction is discarded. This came from a test: pypdf printed the first bytes of a bad file to the console.
  - OCR is a caller-supplied engine. With no engine, an image is quarantined as `ocr_unavailable`.
  - Reconciliation against an expected text, with a similarity score and a quarantine reason.
  - Quarantine reasons are short codes (`extract_error:<type>`, `ocr_unavailable`, `empty_text`, `reconciliation_mismatch`, `unsupported_format`). They never contain document text.
- `data-pipeline/tests/test_extract.py`: 10 tests. They cover a corrupt file, a file without a header, a damaged PDF with content after its header (nothing printed), a blank PDF, an image without OCR, an image with a supplied OCR engine, a failing OCR engine, an unsupported format, a reconciliation mismatch, and all 52 baseline PDFs.

## What is not done

- **Cloud upload guard coverage.** The guard refuses to send a document whose stored text has card or email content. It checks the stored text, not the image itself. A scanned image that holds a card number but has no stored text would be sent. Real documents need a check on the image or a masked pre-upload step before any upload.
- **Wiring into the silver build.** The build still reads the pre-extracted text from `document_records.jsonl`. The new module is not yet used by `silver/ingest.py`, so the quarantine rules do not yet stop a bad document from entering the database. That wiring is the next step after the OCR decision.
- **Build-time OCR of the brief's scale** (200 evidence documents, scanned examples). Not built.
- **Real merchant PDFs.** Only the synthetic baseline was tested.

## Status

Phase 1 of W2 is built and tested: PDF extraction, reconciliation, quarantine, and the LlamaParse image path with the upload guard. Five images were run live through LlamaParse with all five reconciling. Wiring into the silver build is the next step.
