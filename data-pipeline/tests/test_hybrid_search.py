"""Hybrid retrieval tests (retrieval plan, hybrid phase).

Each test uses a fresh copy of the seed database, rebuilt with rebuild_index so the vector index exists.
The vector-only case inserts a synthetic chunk, because no seed query reaches the vector cutoff alone.
Scope tests run the vector path too, so a vector hit cannot bypass authorisation.
"""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json

from data_pipeline.build import DATABASE_PATH
from data_pipeline.gateway import store
from data_pipeline.gateway.gateway import handle
from data_pipeline.search.authz import Principal
from data_pipeline.search.hybrid import hybrid_search
from data_pipeline.search.index import rebuild_index
from data_pipeline.search.query import Filters, search
from data_pipeline.search.vectors import VectorUnavailable, embed, scored_candidates


def _copy_database() -> Path:
    path = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
    shutil.copy(DATABASE_PATH, path)
    rebuild_index(path)
    return path


def _insert_chunk(path: Path, doc_id: str, text: str, visibility: str = "general", merchant: str | None = None) -> None:
    """Add one chunk to the index in all three tables, as rebuild_index would."""
    c = sqlite3.connect(path)
    try:
        rowid = c.execute("SELECT COALESCE(MAX(rowid), 0) + 1 FROM search_docs").fetchone()[0]
        c.execute(
            """INSERT INTO search_docs (rowid, doc_id, source_type, source_id, chunk_no, char_start, char_end,
               txn_id, dispute_id, merchant_id, reason_code, payment_method, event_date, visibility, index_version)
               VALUES (?, ?, 'risk_policy', ?, 0, 0, ?, NULL, NULL, ?, NULL, NULL, NULL, ?, 'test')""",
            (rowid, doc_id, doc_id.split("#")[0], len(text), merchant, visibility),
        )
        c.execute("INSERT INTO search_fts (rowid, text) VALUES (?, ?)", (rowid, text))
        c.execute("INSERT INTO search_vectors (doc_id, vec) VALUES (?, ?)",
                  (doc_id, json.dumps(embed(text), separators=(",", ":"))))
        c.commit()
    finally:
        c.close()


class HybridSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = _copy_database()
        c = sqlite3.connect(cls.db)
        cls.own_merchant = c.execute(
            "SELECT merchant_id FROM search_docs WHERE merchant_id IS NOT NULL LIMIT 1").fetchone()[0]
        c.close()

    def test_embedding_is_deterministic_and_unit_length(self):
        first, second = embed("Chargeback evidence for delivery"), embed("Chargeback evidence for delivery")
        self.assertEqual(first, second)
        self.assertAlmostEqual(sum(w * w for w in first.values()) ** 0.5, 1.0, places=3)
        self.assertEqual(embed("   "), {})

    def test_vector_only_match_is_found_when_keyword_finds_nothing(self):
        db = _copy_database()
        _insert_chunk(db, "POLICY-TEST#000", "Shipments must carry signed delivery proof before a dispute is closed.")
        principal = Principal(role="analyst")
        self.assertEqual(search(db, "shipment", principal, k=5)["status"], "no_evidence")
        result = hybrid_search(db, "shipment", principal, k=5)
        matches = {r["doc_id"]: r["match"] for r in result["results"]}
        self.assertEqual(matches.get("POLICY-TEST#000"), "vector")
        self.assertEqual(result["mode"], "hybrid")

    def test_restricted_chunk_is_hidden_from_the_vector_path(self):
        db = _copy_database()
        _insert_chunk(db, "NOTE-TEST#000", "zephyrquartz escalation note: suspected ring on a device cluster",
                      visibility="restricted")
        analyst = hybrid_search(db, "zephyrquartzes", Principal(role="analyst"), k=5)
        self.assertEqual(analyst["results"], [])
        entitled = Principal(role="investigator", entitlements=frozenset({"restricted_notes"}))
        found = hybrid_search(db, "zephyrquartzes", entitled, k=5)
        self.assertIn("NOTE-TEST#000", {r["doc_id"] for r in found["results"]})
        plain = hybrid_search(db, "zephyrquartzes", Principal(role="investigator"), k=5)
        self.assertEqual(plain["results"], [])

    def test_merchant_scope_applies_to_the_vector_path(self):
        result = hybrid_search(
            self.db, "goods not received delivery proof",
            Principal(role="merchant_user", merchant_id=self.own_merchant), k=5,
        )
        self.assertTrue(result["results"])
        self.assertTrue(all(r["merchant_id"] == self.own_merchant for r in result["results"]))

    def test_other_merchants_chunk_is_not_returned_by_vector_match(self):
        db = _copy_database()
        _insert_chunk(db, "CHUNK-OTHER#000", "Shipments of parcels other merchant", merchant="M-99999")
        result = hybrid_search(db, "shipments of parcels", Principal(role="merchant_user", merchant_id=self.own_merchant), k=5)
        self.assertNotIn("CHUNK-OTHER#000", {r["doc_id"] for r in result["results"]})

    def test_query_without_terms_returns_no_terms(self):
        result = hybrid_search(self.db, "?? !!", Principal(role="analyst"), k=5)
        self.assertEqual(result["status"], "no_terms")
        self.assertEqual(result["results"], [])

    def test_fusion_is_repeatable(self):
        principal = Principal(role="analyst")
        first = hybrid_search(self.db, "refund policies", principal, k=5)
        second = hybrid_search(self.db, "refund policies", principal, k=5)
        self.assertEqual([r["doc_id"] for r in first["results"]], [r["doc_id"] for r in second["results"]])

    def _drop_vectors(self) -> Path:
        db = _copy_database()
        c = sqlite3.connect(db)
        c.execute("DROP TABLE search_vectors")
        c.commit()
        c.close()
        return db

    def test_missing_vector_index_falls_back_to_keyword_only(self):
        db = self._drop_vectors()
        principal = Principal(role="analyst")
        c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            with self.assertRaises(VectorUnavailable):
                scored_candidates(c, "1=1", [], "refund policies", 5)
        finally:
            c.close()
        result = hybrid_search(db, "refund policies", principal, k=5)
        keyword_only = search(db, "refund policies", principal, Filters(), k=5)["results"]
        self.assertTrue(result["degraded"])
        self.assertIn("keyword results only", result["degraded_reason"])
        self.assertEqual([r["doc_id"] for r in result["results"]], [r["doc_id"] for r in keyword_only])
        self.assertTrue(all(r["match"] == "keyword" for r in result["results"]))

    def test_fallback_keeps_merchant_scope(self):
        db = self._drop_vectors()
        principal = Principal(role="merchant_user", merchant_id=self.own_merchant)
        result = hybrid_search(db, "shipments of parcels", principal, k=5)
        keyword_only = search(db, "shipments of parcels", principal, Filters(), k=5)["results"]
        self.assertTrue(result["degraded"])
        self.assertEqual([r["doc_id"] for r in result["results"]], [r["doc_id"] for r in keyword_only])
        self.assertTrue(all(r["merchant_id"] in (None, self.own_merchant) for r in result["results"]))

    def test_rebuilding_the_index_restores_hybrid_mode(self):
        db = self._drop_vectors()
        rebuild_index(db)
        result = hybrid_search(db, "refund policies", Principal(role="analyst"), k=5)
        self.assertEqual(result["mode"], "hybrid")
        self.assertFalse(result["degraded"])
        self.assertTrue(result["results"])

    def test_gateway_search_reports_hybrid_mode_and_match_kind(self):
        db = _copy_database()
        store.grant_principal(db, "analyst.ravi", "analyst")
        session = store.open_session(db, "analyst.ravi")
        result = handle(db, session, "search_documents", {"query": "refund policies", "k": 3})["result"]
        self.assertEqual(result["mode"], "hybrid")
        self.assertFalse(result.get("degraded", False))
        self.assertTrue(all(r["match"] in ("keyword", "vector", "both") for r in result["results"]))


if __name__ == "__main__":
    unittest.main()
