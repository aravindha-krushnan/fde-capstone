"""Tests for the FTS5 retrieval layer (retrieval plan, Phases 2-4).

Index tests run on temporary copies of the seed database, so the real database is not changed.
"""

import logging
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from data_pipeline.build import DATABASE_PATH
from data_pipeline.search import index as index_module
from data_pipeline.search.authz import AccessDenied, Principal
from data_pipeline.search.chunker import chunk_text
from data_pipeline.search.index import rebuild_index
from data_pipeline.search.models import SearchDocIn
from data_pipeline.search.query import Filters, sanitise_query, search

VERSION = "idx_0123456789ab"


def _fresh_copy() -> Path:
    temp = Path(tempfile.mkdtemp())
    path = temp / "copilot.sqlite3"
    shutil.copy(DATABASE_PATH, path)
    rebuild_index(path)
    return path


class ChunkerTests(unittest.TestCase):
    def test_chunks_are_exact_slices_with_offsets(self):
        text = "First paragraph here.\n\nSecond paragraph, a little longer than the first.\n\nThird."
        for chunk in chunk_text(text, max_chars=40):
            self.assertEqual(text[chunk.start:chunk.end], chunk.text)

    def test_short_text_is_one_chunk(self):
        chunks = chunk_text("Only one paragraph.")
        self.assertEqual(len(chunks), 1)
        self.assertEqual((chunks[0].start, chunks[0].end), (0, len("Only one paragraph.")))

    def test_long_paragraph_is_cut_to_max_chars(self):
        chunks = chunk_text("x" * 250, max_chars=100)
        self.assertEqual([len(c.text) for c in chunks], [100, 100, 50])

    def test_empty_text_gives_no_chunks(self):
        self.assertEqual(chunk_text(""), [])

    def test_invalid_max_chars_is_refused(self):
        with self.assertRaises(ValueError):
            chunk_text("abc", max_chars=0)


class ValidationTests(unittest.TestCase):
    def _row(self, **overrides):
        row = {
            "doc_id": "EVID-000001#000",
            "source_type": "merchant_evidence",
            "source_id": "EVID-000001",
            "chunk_no": 0,
            "char_start": 0,
            "char_end": 20,
            "text": "Delivery status: confirmed",
            "index_version": VERSION,
        }
        row.update(overrides)
        return row

    def test_valid_chunk_is_accepted(self):
        self.assertEqual(SearchDocIn(**self._row()).visibility, "general")

    def test_card_number_in_text_is_refused_without_echo(self):
        card = "4111 1111 1111 1111"
        with self.assertRaises(ValidationError) as caught:
            SearchDocIn(**self._row(text=f"Paid with {card}"))
        self.assertIn("card_number", str(caught.exception))
        self.assertNotIn(card, str(caught.exception))

    def test_email_in_text_is_refused(self):
        with self.assertRaises(ValidationError):
            SearchDocIn(**self._row(text="Reply to a.b@example.com"))

    def test_doc_id_must_match_source_and_chunk(self):
        with self.assertRaises(ValidationError):
            SearchDocIn(**self._row(doc_id="EVID-000001#001"))

    def test_unknown_visibility_and_bad_date_are_refused(self):
        with self.assertRaises(ValidationError):
            SearchDocIn(**self._row(visibility="secret"))
        with self.assertRaises(ValidationError):
            SearchDocIn(**self._row(event_date="2026-13-40"))


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.db = _fresh_copy()

    def _rows(self, db=None):
        connection = sqlite3.connect(db or self.db)
        try:
            return connection.execute(
                "SELECT doc_id, char_start, char_end, merchant_id, reason_code, event_date FROM search_docs ORDER BY doc_id"
            ).fetchall()
        finally:
            connection.close()

    def test_counts_match_the_seed_sources(self):
        connection = sqlite3.connect(self.db)
        try:
            by_type = dict(connection.execute("SELECT source_type, COUNT(*) FROM search_docs GROUP BY 1").fetchall())
        finally:
            connection.close()
        self.assertEqual(by_type["merchant_evidence"], 52)
        self.assertEqual(by_type["complaint"], 50)
        self.assertEqual(by_type["risk_policy"], 10)  # 5 policies, some split into two chunks

    def test_rebuild_is_idempotent(self):
        before = self._rows()
        first = rebuild_index(self.db)
        self.assertEqual(self._rows(), before)
        self.assertEqual(rebuild_index(self.db)["index_version"], first["index_version"])

    def test_merchant_and_reason_come_from_linked_records(self):
        connection = sqlite3.connect(self.db)
        try:
            bad = connection.execute(
                """
                SELECT COUNT(*) FROM search_docs s
                JOIN documents d ON d.document_id = s.source_id
                JOIN transactions t ON t.txn_id = d.txn_id
                WHERE s.source_type = 'merchant_evidence' AND s.merchant_id IS NOT t.merchant_id
                """
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(bad, 0)

    def test_sensitive_canary_in_source_never_reaches_the_index(self):
        connection = sqlite3.connect(self.db)
        connection.execute(
            "UPDATE complaints SET body_masked = ? WHERE complaint_id = 'COMP-0000001'",
            ("Please check card 4111 1111 1111 1111 and mail canary.person@example.com",),
        )
        connection.commit()
        connection.close()
        # The stored text is already masked by silver; this raw write simulates a leak into the source.
        rebuild_index(self.db)
        connection = sqlite3.connect(self.db)
        try:
            stored = " ".join(row[0] for row in connection.execute("SELECT text FROM search_fts"))
        finally:
            connection.close()
        self.assertNotIn("4111 1111 1111 1111", stored)
        self.assertNotIn("canary.person@example.com", stored)

    def test_gate_failure_leaves_the_previous_index_untouched(self):
        before = self._rows()
        raw = "Card 4111 1111 1111 1111 left unmasked"
        with mock.patch.object(index_module, "mask_text", lambda text: text):
            connection = sqlite3.connect(self.db)
            connection.execute("UPDATE complaints SET body_masked = ? WHERE complaint_id = 'COMP-0000002'", (raw,))
            connection.commit()
            connection.close()
            with self.assertRaises(ValidationError) as caught:
                rebuild_index(self.db)
        self.assertNotIn("4111", str(caught.exception))
        self.assertEqual(self._rows(), before)


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.db = _fresh_copy()
        self.analyst = Principal("analyst")

    def test_operators_in_user_input_are_plain_words(self):
        self.assertEqual(sanitise_query('NOT "delivery" * : OR x'), ["not", "delivery", "or"])
        result = search(self.db, 'NOT "delivery" * : OR', self.analyst)
        self.assertIn(result["status"], {"ok", "no_evidence"})

    def test_empty_or_symbol_only_query_returns_no_terms(self):
        self.assertEqual(search(self.db, "  !!  ", self.analyst)["status"], "no_terms")

    def test_unknown_term_returns_no_evidence(self):
        result = search(self.db, "zzqqxxyy", self.analyst)
        self.assertEqual((result["status"], result["results"]), ("no_evidence", []))

    def test_every_result_is_a_citation_with_offsets(self):
        result = search(self.db, "delivery confirmed", self.analyst, k=5)
        self.assertEqual(result["status"], "ok")
        for hit in result["results"]:
            self.assertRegex(hit["citation"], r"^[A-Z]+-\d+ chunk \d+ \[\d+:\d+\]$")
            self.assertIn("excerpt", hit)

    def test_merchant_filter_narrows_results(self):
        merchant = self._some_merchant()
        result = search(self.db, "order delivery payment", self.analyst, Filters(merchant_id=merchant), k=50)
        self.assertTrue(result["results"])
        self.assertTrue(all(hit["merchant_id"] == merchant for hit in result["results"]))

    def test_reason_and_source_filters_narrow_results(self):
        result = search(
            self.db, "delivery order", self.analyst, Filters(reason_code="goods_not_received", source_type="merchant_evidence"), k=50
        )
        self.assertTrue(all(hit["reason_code"] == "goods_not_received" for hit in result["results"]))
        self.assertTrue(all(hit["source_type"] == "merchant_evidence" for hit in result["results"]))

    def test_date_range_filter(self):
        result = search(self.db, "dispute order delivery", self.analyst, Filters(date_from="2030-01-01"), k=5)
        self.assertEqual(result["status"], "no_evidence")

    def test_invalid_k_and_dates_are_refused(self):
        with self.assertRaises(ValueError):
            search(self.db, "delivery", self.analyst, k=0)
        with self.assertRaises(ValueError):
            search(self.db, "delivery", self.analyst, Filters(date_from="not-a-date"))

    def _some_merchant(self) -> str:
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute("SELECT merchant_id FROM search_docs WHERE merchant_id IS NOT NULL ORDER BY doc_id LIMIT 1").fetchone()[0]
        finally:
            connection.close()


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.db = _fresh_copy()
        connection = sqlite3.connect(self.db)
        self.merchant = connection.execute(
            "SELECT merchant_id FROM search_docs WHERE merchant_id IS NOT NULL ORDER BY doc_id LIMIT 1"
        ).fetchone()[0]
        other = connection.execute(
            "SELECT merchant_id FROM search_docs WHERE merchant_id IS NOT NULL AND merchant_id <> ? ORDER BY doc_id LIMIT 1",
            (self.merchant,),
        ).fetchone()[0]
        self.other_merchant = other
        # Test fixture only: a restricted investigation note, not part of the seed.
        connection.execute(
            """
            INSERT INTO search_docs (rowid, doc_id, source_type, source_id, chunk_no, char_start, char_end,
                txn_id, dispute_id, merchant_id, reason_code, payment_method, event_date, visibility, index_version)
            VALUES (100000, 'NOTE-FIXTURE#000', 'complaint', 'NOTE-FIXTURE', 0, 0, 40, NULL, NULL, ?, NULL, NULL,
                NULL, 'restricted', ?)
            """,
            (self.merchant, VERSION),
        )
        connection.execute(
            "INSERT INTO search_fts (rowid, text) VALUES (100000, 'Restricted investigation note about velocity cluster')"
        )
        connection.commit()
        connection.close()

    def test_merchant_user_sees_only_own_merchant(self):
        result = search(self.db, "delivery order payment", Principal("merchant_user", self.merchant), k=50)
        self.assertTrue(result["results"])
        self.assertTrue(all(hit["merchant_id"] == self.merchant for hit in result["results"]))

    def test_merchant_user_asking_for_another_merchant_is_denied(self):
        with self.assertLogs("data_pipeline.search.audit", level=logging.WARNING) as logs:
            with self.assertRaises(AccessDenied):
                search(self.db, "delivery", Principal("merchant_user", self.merchant), Filters(merchant_id=self.other_merchant))
        self.assertIn("another merchant", logs.output[0])
        self.assertNotIn(self.other_merchant, logs.output[0])

    def test_merchant_user_without_scope_is_denied(self):
        with self.assertRaises(AccessDenied):
            search(self.db, "delivery", Principal("merchant_user"))

    def test_unknown_role_is_denied(self):
        with self.assertRaises(AccessDenied):
            search(self.db, "delivery", Principal("contractor"))

    def test_restricted_note_is_hidden_from_analyst_and_unentitled_investigator(self):
        for principal in (Principal("analyst"), Principal("investigator")):
            result = search(self.db, "velocity cluster", principal)
            self.assertEqual(result["status"], "no_evidence", principal)

    def test_restricted_note_is_visible_only_with_the_entitlement(self):
        entitled = Principal("investigator", entitlements=frozenset({"restricted_notes"}))
        result = search(self.db, "velocity cluster", entitled)
        self.assertEqual([hit["doc_id"] for hit in result["results"]], ["NOTE-FIXTURE#000"])

    def test_revoked_entitlement_takes_effect_on_the_next_search(self):
        entitled = Principal("investigator", entitlements=frozenset({"restricted_notes"}))
        self.assertEqual(search(self.db, "velocity cluster", entitled)["status"], "ok")
        revoked = Principal("investigator")
        self.assertEqual(search(self.db, "velocity cluster", revoked)["status"], "no_evidence")

    def test_restricted_note_is_not_visible_through_a_merchant_filter_either(self):
        result = search(self.db, "velocity", Principal("analyst"), Filters(merchant_id=self.merchant))
        self.assertEqual(result["status"], "no_evidence")


if __name__ == "__main__":
    unittest.main()
