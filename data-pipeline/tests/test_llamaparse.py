import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.silver.database import initialize_database
from data_pipeline.silver.llamaparse import (
    LlamaParseError,
    parse_document_to_markdown,
    parse_stored_document,
)
from data_pipeline.silver.writer import insert_document

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "seed_data" / "seed-small"
SAMPLE_PDF = SEED / "source" / "evidence" / "EVID-000002.pdf"


class LlamaParseClientTests(unittest.TestCase):
    def setUp(self):
        self.document = SAMPLE_PDF

    @patch.dict(os.environ, {"LLAMA_CLOUD_API_KEY": "test-key"})
    def test_uploads_then_parses_and_joins_page_markdown(self):
        client = Mock()
        client.files.create.return_value = SimpleNamespace(id="file-123")
        client.parsing.parse.return_value = SimpleNamespace(
            markdown=SimpleNamespace(
                pages=[
                    SimpleNamespace(markdown="# Page one"),
                    SimpleNamespace(markdown="Page two"),
                ]
            )
        )

        markdown = parse_document_to_markdown(self.document, client=client)

        self.assertEqual(markdown, "# Page one\n\nPage two")
        client.files.create.assert_called_once_with(
            file=str(self.document), purpose="parse"
        )
        client.parsing.parse.assert_called_once_with(
            file_id="file-123",
            tier="cost_effective",
            version="latest",
            expand=["markdown"],
        )

    def test_requires_the_named_environment_variable_without_echoing_values(self):
        with patch.dict(os.environ, {}, clear=True), patch(
            "data_pipeline.silver.llamaparse.load_dotenv"
        ):
            with self.assertRaisesRegex(LlamaParseError, "LLAMA_CLOUD_API_KEY"):
                parse_document_to_markdown(self.document, client=Mock())

    @patch.dict(os.environ, {"LLAMA_CLOUD_API_KEY": "test-key"})
    def test_sdk_error_text_is_not_returned(self):
        client = Mock()
        client.files.create.side_effect = RuntimeError("private request detail")
        with self.assertRaises(LlamaParseError) as caught:
            parse_document_to_markdown(self.document, client=client)
        self.assertNotIn("private request detail", str(caught.exception))


class StoredDocumentParseTests(unittest.TestCase):
    def setUp(self):
        self.root = SEED
        self.connection = initialize_database(Path(":memory:"))
        insert_document(
            self.connection,
            {
                "document_id": "EVID-000002",
                "document_type": "merchant_evidence",
                "received_at": "2026-12-14T12:00:00Z",
                "content_hash": "synthetic-hash",
                "text": "Synthetic test document",
            },
            "source/evidence/EVID-000002.pdf",
        )

    def tearDown(self):
        self.connection.close()

    def test_stores_masked_markdown_for_the_document(self):
        parser = Mock(return_value="# Order\nCard 4111 1111 1111 1111")
        markdown = parse_stored_document(
            self.connection, "EVID-000002", seed_dir=self.root, parser=parser
        )

        self.assertIn("# Order", markdown)
        self.assertIn("[MASKED_PAN]", markdown)
        self.assertNotIn("4111", markdown)
        stored = self.connection.execute(
            "SELECT extracted_text_masked FROM documents WHERE document_id = ?",
            ("EVID-000002",),
        ).fetchone()[0]
        self.assertEqual(stored, markdown)

    def test_does_not_upload_a_document_marked_sensitive(self):
        self.connection.execute(
            "UPDATE documents SET extracted_text_masked = ? WHERE document_id = ?",
            ("Canary [MASKED_PAN]", "EVID-000002"),
        )
        parser = Mock()
        with self.assertRaisesRegex(ValueError, "was not uploaded"):
            parse_stored_document(
                self.connection, "EVID-000002", seed_dir=self.root, parser=parser
            )
        parser.assert_not_called()

    def test_rejects_source_path_outside_seed_directory(self):
        self.connection.execute(
            "UPDATE documents SET source_path = ? WHERE document_id = ?",
            ("../../README.md", "EVID-000002"),
        )
        with self.assertRaisesRegex(ValueError, "outside"):
            parse_stored_document(
                self.connection, "EVID-000002", seed_dir=self.root, parser=Mock()
            )


if __name__ == "__main__":
    unittest.main()
