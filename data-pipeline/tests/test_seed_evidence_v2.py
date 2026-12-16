"""Evidence revision checks; the original permanent seed remains the baseline."""

import contextlib
import hashlib
import io
import json
import re
import shutil
import sqlite3
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "data-pipeline"
sys.path.insert(0, str(PIPELINE))
sys.path.insert(0, str(PIPELINE / "scripts"))

from create_seed_evidence_v2 import create_seed_evidence_v2
from data_pipeline.bronze.manifest import verify_manifest
from data_pipeline.bronze.readers import read_complaints, read_disputes, read_jsonl
from data_pipeline.build import FINGERPRINT_KEY, prepare_database, seed_fingerprint
from data_pipeline.cli import main
from data_pipeline.search.authz import Principal
from data_pipeline.search.evaluate import evaluate_retrieval
from data_pipeline.search.evidence import REQUIRED_EVIDENCE, dispute_evidence
from data_pipeline.search.index import rebuild_index
from data_pipeline.drafting.service import draft_dispute

BASE_SEED = ROOT / "seed_data" / "seed-small"
EVIDENCE_V2 = ROOT / "seed_data" / "seed-small-evidence-v2"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _query(database: Path, statement: str, parameters=()):
    connection = sqlite3.connect(database)
    try:
        return connection.execute(statement, parameters).fetchall()
    finally:
        connection.close()


class SeedEvidenceV2Tests(unittest.TestCase):
    def setUp(self):
        self.work = ROOT / "database" / f"_seed_evidence_v2_test_{uuid.uuid4().hex}"
        self.work.mkdir()
        self.database = self.work / "copilot.sqlite3"
        prepare_database(EVIDENCE_V2, self.database)
        rebuild_index(self.database)

    def tearDown(self):
        shutil.rmtree(self.work)

    def test_revision_manifest_and_source_counts(self):
        self.assertEqual(verify_manifest(EVIDENCE_V2), [])
        disputes = read_disputes(EVIDENCE_V2 / "source")
        complaints = read_complaints(EVIDENCE_V2 / "source" / "complaints")
        documents = read_jsonl(EVIDENCE_V2 / "source" / "document_records.jsonl")
        self.assertEqual(len(disputes), 50)
        self.assertEqual(len(complaints), 100)
        self.assertEqual(sum(row["document_type"] == "merchant_evidence" for row in documents), 50)
        self.assertEqual(sum(row["document_type"] == "risk_policy" for row in documents), 5)
        metadata = json.loads((EVIDENCE_V2 / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["revision"], "evidence-v2")

    def test_transactions_and_baseline_seed_are_unchanged(self):
        for filename in ("transactions.csv", "transactions.jsonl"):
            self.assertEqual(
                _sha256(BASE_SEED / "source" / filename),
                _sha256(EVIDENCE_V2 / "source" / filename),
            )
        self.assertTrue(verify_manifest(BASE_SEED) == [])
        self.assertEqual(
            _query(self.database, "SELECT COUNT(*) FROM transactions")[0][0],
            1000,
        )

    def test_every_dispute_has_linked_required_evidence(self):
        disputes = read_disputes(EVIDENCE_V2 / "source")
        for dispute in disputes:
            result = dispute_evidence(self.database, dispute["dispute_id"], Principal("analyst"))
            self.assertEqual(result["status"], "complete", dispute["dispute_id"])
            self.assertFalse(result["missing"], dispute["dispute_id"])
            self.assertTrue(set(result["required"]).issubset(result["present"]))

    def test_dispute_source_references_match_curated_evidence_and_complaint(self):
        disputes = read_disputes(EVIDENCE_V2 / "source")
        documents = read_jsonl(EVIDENCE_V2 / "source" / "document_records.jsonl")
        complaints = read_complaints(EVIDENCE_V2 / "source" / "complaints")
        evidence_by_dispute = {
            row["dispute_id"]: row["document_id"]
            for row in documents
            if row["document_type"] == "merchant_evidence"
        }
        complaints_by_txn = {
            row["txn_id"]: row["complaint_id"]
            for row in complaints
            if int(row["complaint_id"].rsplit("-", 1)[1]) > 50
        }
        for dispute in disputes:
            refs = set(dispute["evidence_refs"])
            self.assertIn(evidence_by_dispute[dispute["dispute_id"]], refs)
            self.assertIn(complaints_by_txn[dispute["txn_id"]], refs)

    def test_dispute_source_references_match_curated_evidence_and_complaint(self):
        disputes = read_disputes(EVIDENCE_V2 / "source")
        documents = read_jsonl(EVIDENCE_V2 / "source" / "document_records.jsonl")
        complaints = read_complaints(EVIDENCE_V2 / "source" / "complaints")
        evidence_by_dispute = {
            row["dispute_id"]: row["document_id"]
            for row in documents
            if row["document_type"] == "merchant_evidence"
        }
        complaints_by_txn = {
            row["txn_id"]: row["complaint_id"]
            for row in complaints
            if int(row["complaint_id"].rsplit("-", 1)[1]) > 50
        }
        for dispute in disputes:
            refs = set(dispute["evidence_refs"])
            self.assertIn(evidence_by_dispute[dispute["dispute_id"]], refs)
            self.assertIn(complaints_by_txn[dispute["txn_id"]], refs)

    def test_dispute_source_references_match_curated_evidence_and_complaint(self):
        disputes = read_disputes(EVIDENCE_V2 / "source")
        documents = read_jsonl(EVIDENCE_V2 / "source" / "document_records.jsonl")
        complaints = read_complaints(EVIDENCE_V2 / "source" / "complaints")
        evidence_by_dispute = {
            row["dispute_id"]: row["document_id"]
            for row in documents
            if row["document_type"] == "merchant_evidence"
        }
        complaints_by_txn = {
            row["txn_id"]: row["complaint_id"]
            for row in complaints
            if int(row["complaint_id"].rsplit("-", 1)[1]) > 50
        }
        for dispute in disputes:
            refs = set(dispute["evidence_refs"])
            self.assertIn(evidence_by_dispute[dispute["dispute_id"]], refs)
            self.assertIn(complaints_by_txn[dispute["txn_id"]], refs)

    def test_linked_complaints_are_filterable_by_dispute_reason(self):
        rows = _query(
            self.database,
            """SELECT COUNT(*) FROM search_docs
               WHERE source_type = 'complaint' AND dispute_id IS NOT NULL AND reason_code IS NOT NULL""",
        )
        self.assertGreaterEqual(rows[0][0], 50)
        for dispute_id, reason_code in _query(
            self.database,
            "SELECT dispute_id, reason_code FROM disputes ORDER BY dispute_id",
        ):
            linked = _query(
                self.database,
                """SELECT COUNT(*) FROM search_docs WHERE source_type = 'complaint'
                   AND dispute_id = ? AND reason_code = ?""",
                (dispute_id, reason_code),
            )
            self.assertGreaterEqual(linked[0][0], 1, dispute_id)

    def test_sensitive_test_canary_is_masked_before_indexing(self):
        stored_text = _query(
            self.database,
            "SELECT extracted_text_masked FROM documents WHERE document_id = 'EVID-000001'",
        )[0][0]
        self.assertNotIn("0000000000000001", stored_text)
        indexed_leaks = _query(
            self.database,
            "SELECT COUNT(*) FROM search_fts WHERE text LIKE '%0000000000000001%'",
        )[0][0]
        self.assertEqual(indexed_leaks, 0)

    def test_revision_preserves_canary_metadata(self):
        metadata = json.loads((EVIDENCE_V2 / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("COMP-0000001", metadata["sensitive_test_canaries"])
        self.assertIn("EVID-000001", metadata["sensitive_test_canaries"])

    def test_filtered_retrieval_meets_current_proposal_on_v2(self):
        result = evaluate_retrieval(self.database)
        self.assertEqual(result["linked_complete"], 50)
        self.assertEqual(result["linked_insufficient"], 0)
        self.assertEqual(result["disputes_with_full_recall"], 50)
        self.assertEqual(result["mean_recall_at_k"], 1.0)
        self.assertEqual(result["mean_search_completeness"], 1.0)
        self.assertEqual(result["control_mean_recall_at_k_no_filters"], 0.0)

    def test_draft_flow_can_produce_cited_letters_without_live_llm(self):
        disputes = _query(
            self.database,
            "SELECT dispute_id, reason_code FROM disputes ORDER BY dispute_id",
        )
        one_per_reason = {}
        for dispute_id, reason_code in disputes:
            one_per_reason.setdefault(reason_code, dispute_id)

        for reason_code, dispute_id in one_per_reason.items():
            required_types = REQUIRED_EVIDENCE[reason_code]

            def fake_model(_instructions, prompt, *, model):
                blocks = re.findall(
                    r'<excerpt label="(E\d+)" source="([^"]+)">\n(.*?)\n</excerpt>',
                    prompt,
                    re.DOTALL,
                )
                claims = []
                for source_type in required_types:
                    label, _, excerpt = next(block for block in blocks if block[1] == source_type)
                    if source_type == "complaint":
                        quote = next(line.strip() for line in excerpt.splitlines() if line.startswith("I am "))
                    else:
                        quote = next(
                            line.strip()
                            for line in excerpt.splitlines()
                            if line.startswith("Merchant record:")
                        )
                    claims.append({"evidence_id": label, "quote": quote})
                return json.dumps(
                    {"evidence_addresses_reason": True, "gap_note": "", "claims": claims}
                )

            result = draft_dispute(
                self.database,
                dispute_id,
                Principal("analyst"),
                model="synthetic-test-double",
                model_call=fake_model,
            )
            self.assertEqual(result["status"], "drafted", reason_code)
            self.assertTrue(result["letter"], reason_code)
            self.assertTrue(all(claim["citation"] for claim in result["claims"]))

    def test_generator_creates_a_new_revision_without_touching_the_baseline(self):
        output = self.work / "generated-seed"
        baseline_hash = _sha256(BASE_SEED / "bronze_manifest.json")
        created = create_seed_evidence_v2(BASE_SEED, output)
        self.assertEqual(created, output.resolve())
        self.assertEqual(_sha256(BASE_SEED / "bronze_manifest.json"), baseline_hash)
        self.assertEqual(verify_manifest(output), [])
        with self.assertRaises(FileExistsError):
            create_seed_evidence_v2(BASE_SEED, output)

    def test_build_cli_accepts_an_alternate_seed_and_database(self):
        alternate_db = self.work / "alternate.sqlite3"
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = main(
                [
                    "build",
                    "--seed-dir",
                    str(EVIDENCE_V2),
                    "--db",
                    str(alternate_db),
                    "--no-sync",
                ]
            )
        self.assertEqual(exit_code, 0)
        self.assertTrue(alternate_db.exists())
        self.assertIn("Database built", output.getvalue())
        stored = _query(alternate_db, "SELECT value FROM metadata WHERE key = ?", (FINGERPRINT_KEY,))
        self.assertEqual(stored[0][0], seed_fingerprint(EVIDENCE_V2))


if __name__ == "__main__":
    unittest.main()
