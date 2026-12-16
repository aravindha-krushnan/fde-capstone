"""The 5,000 transaction revision and its frozen 60/20/20 split."""

import contextlib
import csv
import hashlib
import io
import json
import shutil
import sqlite3
import sys
import unittest
import uuid
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "data-pipeline"
sys.path.insert(0, str(PIPELINE))
sys.path.insert(0, str(PIPELINE / "scripts"))

from create_seed_5000_v3 import create_seed_5000_v3
from data_pipeline.bronze.manifest import verify_manifest
from data_pipeline.bronze.readers import read_jsonl
from data_pipeline.build import prepare_database
from data_pipeline.cli import main
from data_pipeline.scoring.split import SETS, SPLIT_DIR, summarise, verify_split

SEED = ROOT / "seed_data" / "seed-small-evidence-v3-5000"
BASE_SEED = ROOT / "seed_data" / "seed-small-evidence-v2"
DATABASE = ROOT / "database" / f"_seed_5000_v3_test_{uuid.uuid4().hex}.sqlite3"
SPLIT_PATH = SPLIT_DIR / "split_v2.json"
HASH_PATH = SPLIT_DIR / "split_v2.sha256"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Seed5000V3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prepare_database(SEED, DATABASE)

    @classmethod
    def tearDownClass(cls):
        if DATABASE.exists():
            DATABASE.unlink()

    def test_seed_manifest_and_label_counts(self):
        self.assertEqual(verify_manifest(SEED), [])
        metadata = json.loads((SEED / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["revision"], "transactions-5000-v3")
        self.assertEqual(metadata["counts"]["transactions"], 5_000)
        self.assertEqual(metadata["counts"]["transactions_csv"], 2_500)
        self.assertEqual(metadata["counts"]["transactions_jsonl"], 2_500)
        self.assertEqual(metadata["counts"]["device_events"], 5_000)

        with (SEED / "source" / "transactions.csv").open(newline="", encoding="utf-8") as file:
            rows = list(csv.DictReader(file))
        rows.extend(read_jsonl(SEED / "source" / "transactions.jsonl"))
        self.assertEqual(len(rows), 5_000)
        self.assertEqual(len({row["txn_id"] for row in rows}), 5_000)
        self.assertEqual(sum(int(row["gt_fraud"]) for row in rows), 1_500)
        ring_counts = defaultdict(int)
        for row in rows:
            if row["gt_ring_id"]:
                ring_counts[row["gt_ring_id"]] += 1
        self.assertEqual(len(ring_counts), 15)
        self.assertEqual(set(ring_counts.values()), {100})
        self.assertEqual(len(read_jsonl(SEED / "source" / "device_events.jsonl")), 5_000)

    def test_split_v2_has_exact_sizes_and_keeps_cards_together(self):
        self.assertEqual(verify_split(DATABASE, SPLIT_PATH, HASH_PATH, seed_run=SEED), [])
        document = json.loads(SPLIT_PATH.read_text(encoding="utf-8"))
        connection = sqlite3.connect(DATABASE)
        try:
            rows = connection.execute(
                "SELECT txn_id, card_token, gt_fraud FROM transactions "
                "WHERE gt_fraud IS NOT NULL ORDER BY txn_id"
            ).fetchall()
        finally:
            connection.close()
        assignment = document["assignments"]
        summary = summarise(rows, assignment)
        self.assertEqual(document["split_version"], "split_v2")
        self.assertEqual(set(assignment), {row[0] for row in rows})
        self.assertEqual(
            {name: summary[name]["rows"] for name in SETS},
            {"train": 3_000, "validation": 1_000, "test": 1_000},
        )
        self.assertEqual(
            {name: summary[name]["fraud"] for name in SETS},
            {"train": 900, "validation": 299, "test": 301},
        )
        card_sets = defaultdict(set)
        for txn_id, card, _ in rows:
            card_sets[card].add(assignment[txn_id])
        self.assertTrue(all(len(card_sets_for_card) == 1 for card_sets_for_card in card_sets.values()))

    def test_split_cli_checks_the_requested_seed_revision(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = main(
                [
                    "split",
                    "--db",
                    str(DATABASE),
                    "--seed-dir",
                    str(SEED),
                    "--version",
                    "split_v2",
                    "--check",
                ]
            )
        self.assertEqual(result, 0)
        self.assertIn("Frozen split verified", output.getvalue())

    def test_generator_reproduces_revision_without_changing_base(self):
        base_manifest_hash = _sha256(BASE_SEED / "bronze_manifest.json")
        output = ROOT / "seed_data" / f"_seed_5000_v3_test_{uuid.uuid4().hex}"
        try:
            create_seed_5000_v3(BASE_SEED, output)
            self.assertEqual(verify_manifest(output), [])
            self.assertEqual(
                _sha256(output / "bronze_manifest.json"),
                _sha256(SEED / "bronze_manifest.json"),
            )
            self.assertEqual(_sha256(output / "manifest.json"), _sha256(SEED / "manifest.json"))
            self.assertEqual(_sha256(BASE_SEED / "bronze_manifest.json"), base_manifest_hash)
            with self.assertRaises(FileExistsError):
                create_seed_5000_v3(BASE_SEED, output)
        finally:
            if output.exists():
                shutil.rmtree(output)


if __name__ == "__main__":
    unittest.main()
