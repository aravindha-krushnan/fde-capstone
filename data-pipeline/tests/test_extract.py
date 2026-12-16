"""Local PDF and image extraction with reconciliation and quarantine (W2)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "data-pipeline"
sys.path.insert(0, str(PIPELINE))

from data_pipeline.silver.extract import extract_document

BASE = ROOT / "seed_data" / "seed-small" / "source"
HAVE_SEED = BASE.is_dir()


def _blank_pdf(path: Path) -> Path:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with path.open("wb") as file:
        writer.write(file)
    return path


class ExtractionRoutesTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="w2_extract_"))

    def test_corrupt_pdf_is_quarantined_and_reason_has_no_content(self):
        bad = self.temp / "EVID-CORRUPT.pdf"
        bad.write_bytes(b"not a pdf: card 4111 1111 1111 1111 secret text")
        result = extract_document(bad)
        self.assertEqual(result.status, "quarantined")
        self.assertTrue(result.reason.startswith("extract_error:"))
        self.assertNotIn("4111", result.reason)
        self.assertEqual(result.text, "")

    def test_nothing_is_printed_when_a_damaged_pdf_has_content_after_its_header(self):
        import contextlib
        import io

        damaged = self.temp / "EVID-DAMAGED.pdf"
        damaged.write_bytes(b"%PDF-1.4\n1 0 obj << /Secret (card 4111 1111 1111 1111) >>\n")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = extract_document(damaged)
        self.assertNotIn("4111", out.getvalue() + err.getvalue())
        self.assertNotIn("4111", result.reason)
        self.assertEqual(result.status, "quarantined")

    def test_nothing_is_printed_for_a_file_without_a_pdf_header(self):
        import contextlib
        import io

        bad = self.temp / "EVID-BADHDR.pdf"
        bad.write_bytes(b"not a pdf: card 4111 1111 1111 1111")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = extract_document(bad)
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        self.assertEqual(result.reason, "extract_error:NotAPdf")

    def test_blank_pdf_is_quarantined_as_empty(self):
        result = extract_document(_blank_pdf(self.temp / "EVID-BLANK.pdf"))
        self.assertEqual((result.status, result.reason), ("quarantined", "empty_text"))

    def test_image_without_ocr_engine_is_quarantined_not_skipped(self):
        image = self.temp / "EVID-SCAN.png"
        image.write_bytes(b"\x89PNG fake")
        result = extract_document(image)
        self.assertEqual((result.status, result.method, result.reason), ("quarantined", "none", "ocr_unavailable"))

    def test_image_with_supplied_ocr_engine_is_extracted(self):
        image = self.temp / "EVID-SCAN.png"
        image.write_bytes(b"\x89PNG fake")
        result = extract_document(image, ocr=lambda path: "Merchant record: delivery confirmed.")
        self.assertEqual((result.status, result.method), ("ok", "ocr"))
        self.assertIn("delivery confirmed", result.text)

    def test_failing_ocr_engine_is_quarantined_with_type_only(self):
        image = self.temp / "EVID-SCAN.jpg"
        image.write_bytes(b"x")

        def broken(path):
            raise RuntimeError("engine said: card 4111 1111 1111 1111")

        result = extract_document(image, ocr=broken)
        self.assertEqual(result.reason, "ocr_error:RuntimeError")
        self.assertNotIn("4111", result.reason)

    def test_unsupported_format_is_quarantined(self):
        doc = self.temp / "EVID-X.docx"
        doc.write_bytes(b"PK")
        self.assertEqual(extract_document(doc).reason, "unsupported_format")

    def test_reconciliation_mismatch_is_quarantined_with_similarity_only(self):
        image = self.temp / "EVID-OCR.png"
        image.write_bytes(b"x")
        result = extract_document(image, expected_text="Delivery confirmed by carrier.",
                                  ocr=lambda p: "Refund issued to a different merchant entirely.")
        self.assertEqual(result.reason, "reconciliation_mismatch")
        self.assertIsNotNone(result.similarity)
        self.assertLess(result.similarity, 0.95)
        self.assertNotIn("Refund", result.reason)


class CloudEngineGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="w2_guard_"))
        self.image = self.temp / "EVID-SCAN.png"
        self.image.write_bytes(b"\x89PNG fake")

    def test_cloud_engine_is_not_called_when_stored_text_has_a_card_number(self):
        calls = []

        def spy(path):
            calls.append(path)
            return "should not be returned"

        result = extract_document(self.image, expected_text="Card 4111 1111 1111 1111 was used.", ocr=spy)
        self.assertEqual(result.reason, "sensitive_content_not_uploaded")
        self.assertEqual(calls, [])

    def test_cloud_engine_is_called_for_clean_text(self):
        calls = []
        result = extract_document(
            self.image,
            expected_text="SYNTHETIC MERCHANT EVIDENCE\nEvidence reference: EVID-000010",
            ocr=lambda path: calls.append(path) or "# SYNTHETIC MERCHANT EVIDENCE\n\n- Evidence reference: EVID-000010",
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(calls), 1)

    def test_markdown_symbols_do_not_count_as_a_mismatch(self):
        result = extract_document(
            self.image,
            expected_text="Dispute: DISP-0000001\nMerchant record: goods delivered to reception.",
            ocr=lambda path: "## Dispute: DISP-0000001\n\n- Merchant record: goods *delivered* to reception.",
        )
        self.assertEqual(result.status, "ok")
        self.assertGreaterEqual(result.similarity, 0.95)


class LlamaParseAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="w2_llama_"))
        self.image = self.temp / "EVID-SCAN.png"
        self.image.write_bytes(b"\x89PNG fake")

    def _fake_client(self, markdown_pages=None, raise_with=None):
        from types import SimpleNamespace

        class Files:
            def create(self, file, purpose):
                if raise_with:
                    raise raise_with
                return SimpleNamespace(id="file-1")

        class Parsing:
            def parse(self, file_id, tier, version, expand):
                pages = [SimpleNamespace(markdown=m, success=True) for m in (markdown_pages or [])]
                return SimpleNamespace(markdown=SimpleNamespace(pages=pages))

        return SimpleNamespace(files=Files(), parsing=Parsing())

    def test_adapter_returns_markdown_from_the_parser(self):
        from unittest import mock

        from data_pipeline.silver.llamaparse import parse_document_to_markdown

        with mock.patch.dict(os.environ, {"LLAMA_CLOUD_API_KEY": "test-key-not-real"}):
            markdown = parse_document_to_markdown(
                self.image, client=self._fake_client(["# Evidence\n\nDelivery confirmed."])
            )
        self.assertIn("Delivery confirmed", markdown)

    def test_parser_failure_is_reported_as_type_only(self):
        from unittest import mock

        from data_pipeline.silver.llamaparse import LlamaParseError, parse_document_to_markdown

        with mock.patch.dict(os.environ, {"LLAMA_CLOUD_API_KEY": "test-key-not-real"}):
            with self.assertRaises(LlamaParseError) as context:
                parse_document_to_markdown(
                    self.image, client=self._fake_client(raise_with=RuntimeError("card 4111 1111 1111 1111"))
                )
        self.assertNotIn("4111", str(context.exception))

    def test_extract_records_a_cloud_failure_by_type_only(self):
        from unittest import mock

        from data_pipeline.silver.llamaparse import LlamaParseError, parse_document_to_markdown

        def engine(path):
            with mock.patch.dict(os.environ, {"LLAMA_CLOUD_API_KEY": "test-key-not-real"}):
                return parse_document_to_markdown(
                    path, client=self._fake_client(raise_with=RuntimeError("card 4111 1111 1111 1111"))
                )

        result = extract_document(self.image, ocr=engine)
        self.assertEqual(result.reason, "ocr_error:LlamaParseError")
        self.assertNotIn("4111", result.reason)


@unittest.skipUnless(HAVE_SEED, "seed files are local-only and not provisioned")
class BaselinePdfTests(unittest.TestCase):
    def test_every_baseline_pdf_reconciles_with_its_expected_text(self):
        import json

        expected = {}
        for line in (BASE / "document_records.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                expected[row["document_id"]] = row["text"]
        pdfs = sorted((BASE / "evidence").glob("*.pdf")) + sorted((BASE / "policies").glob("*.pdf"))
        # 47 merchant evidence PDFs and 5 risk policies, as in the baseline manifest.
        self.assertEqual(len(pdfs), 52)
        for pdf in pdfs:
            with self.subTest(document=pdf.stem):
                result = extract_document(pdf, expected_text=expected[pdf.stem])
                self.assertEqual(result.status, "ok", result.reason)
                self.assertGreaterEqual(result.similarity, 0.95)


if __name__ == "__main__":
    unittest.main()
