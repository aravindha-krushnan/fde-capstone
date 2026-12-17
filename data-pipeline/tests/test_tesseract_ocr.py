"""Local Tesseract OCR (W2): missing-binary behaviour, a real image, and quarantine on failure.

The real-image test runs only when the Tesseract program is installed; otherwise it is skipped.
"""

import json
import unittest
from pathlib import Path
from unittest import mock

from data_pipeline.build import REPO_ROOT
from data_pipeline.silver import tesseract
from data_pipeline.silver.extract import extract_document
from data_pipeline.silver.tesseract import TesseractError, find_tesseract, tesseract_ocr

BASE = REPO_ROOT / "seed_data" / "seed-small" / "source"
HAS_TESSERACT = find_tesseract() is not None


class MissingBinary(unittest.TestCase):
    def test_missing_binary_raises_fixed_message(self):
        with mock.patch.object(tesseract, "find_tesseract", return_value=None):
            with self.assertRaises(TesseractError) as caught:
                tesseract_ocr(Path("anything.png"))
        self.assertEqual(str(caught.exception), "tesseract binary not found")

    def test_missing_binary_is_quarantined_not_skipped(self):
        with mock.patch.object(tesseract, "find_tesseract", return_value=None):
            result = extract_document(Path("EVID-X.png"), ocr=tesseract_ocr)
        # The image file need not exist: the OCR error happens before any read.
        self.assertEqual(result.status, "quarantined")
        self.assertEqual(result.reason, "ocr_error:TesseractError")
        self.assertEqual(result.text, "")


class Failure(unittest.TestCase):
    def test_nonzero_exit_gives_fixed_message_without_output(self):
        fake = mock.Mock(returncode=1, stdout=b"secret text", stderr=b"x")
        with mock.patch.object(tesseract, "find_tesseract", return_value=Path("tesseract.exe")), \
                mock.patch.object(tesseract.subprocess, "run", return_value=fake):
            with self.assertRaises(TesseractError) as caught:
                tesseract_ocr(Path("a.png"))
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(str(caught.exception), "tesseract exited with code 1")


@unittest.skipUnless(HAS_TESSERACT, "the Tesseract program is not installed")
class RealImages(unittest.TestCase):
    def test_seed_png_reconciles_with_expected_text(self):
        expected = {}
        for line in (BASE / "document_records.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                expected[row["document_id"]] = row["text"]
        png = BASE / "evidence" / "EVID-000010.png"
        result = extract_document(png, expected_text=expected["EVID-000010"], ocr=tesseract_ocr)
        self.assertEqual(result.status, "ok", result.reason)
        self.assertEqual(result.method, "ocr")
        self.assertGreaterEqual(result.similarity, 0.95)


if __name__ == "__main__":
    unittest.main()
