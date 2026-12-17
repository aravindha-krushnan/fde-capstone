Written for: the project owner and reviewers, as evidence for Requirement 1 item R1 (OCR for image evidence), 2026-12-16.

# W2: local OCR for image evidence

## What changed

- Tesseract OCR 5.4.0 was installed with `winget` (package `UB-Mannheim.TesseractOCR`). It is at `%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe`. English data is included.
- `data_pipeline/silver/tesseract.py` runs that binary locally. It uses an argument list (no shell), a 60-second timeout, and fixed error messages. It makes no network call.
- `build --ocr tesseract` selects the local engine. `--ocr llamaparse` is unchanged and still opt-in. The default remains `--ocr none`.

LlamaParse is not needed for this release, because the local engine ran.

## Results

| Check | Result |
|---|---|
| Five seed PNG evidence files (`seed-small/source/evidence`), OCR and reconcile against the expected text | 5 of 5 `ok`, similarity 1.0 each (`scripts/tesseract_png_check.py`) |
| Full build from `seed-small` with `--ocr tesseract` (`database/copilot-ocr-tesseract.sqlite3`, no live sync) | 57 documents loaded, 0 quarantined |
| Tests (`tests/test_tesseract_ocr.py`) | 4 pass: missing binary gives a fixed error and quarantine; failed run gives a fixed message with no output; real seed image reconciles |

## Limits, stated plainly

- The five images are clean, machine-rendered PNGs. A similarity of 1.0 shows that the engine reads clean text exactly. It does not show accuracy on scanned, skewed, low-resolution or handwritten documents. Those are not tested.
- The similarity is measured after whitespace and Markdown symbols are removed, as in the existing reconciliation step.
- Only the `seed-small` revision contains images. The later seed revisions have none.
- The five images were not checked against the masking gate by OCR text alone; the build's existing masking gate runs on the stored text.
