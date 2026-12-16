import json
import shutil
import sys
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH
from data_pipeline.scoring.split import (
    HASH_PATH,
    SETS,
    SPLIT_PATH,
    assign_sets,
    build_split_document,
    load_seed_rows,
    summarise,
    verify_split,
    write_split,
)


def _synthetic_rows():
    """40 cards, mixed labels, sizes 1 to 6: small enough to check by hand."""
    rows = []
    for c in range(40):
        size = 1 + (c % 6)
        for i in range(size):
            rows.append((f"TXN-{c:03d}-{i}", f"CARD-{c:03d}", int((c + i) % 3 == 0)))
    return rows


class SplitAlgorithmTests(unittest.TestCase):
    def test_every_transaction_is_assigned_to_a_known_set(self):
        rows = _synthetic_rows()
        assignment = assign_sets(rows)
        self.assertEqual(set(assignment), {txn for txn, _, _ in rows})
        self.assertTrue(set(assignment.values()) <= set(SETS))

    def test_no_card_appears_in_two_sets(self):
        rows = _synthetic_rows()
        assignment = assign_sets(rows)
        card_sets = defaultdict(set)
        card_of = {txn: card for txn, card, _ in rows}
        for txn, s in assignment.items():
            card_sets[card_of[txn]].add(s)
        self.assertTrue(all(len(sets_) == 1 for sets_ in card_sets.values()))

    def test_same_input_gives_same_split(self):
        rows = _synthetic_rows()
        self.assertEqual(assign_sets(rows), assign_sets(rows))

    def test_write_refuses_to_overwrite(self):
        temp = Path(tempfile.mkdtemp())
        try:
            split_path = temp / "split_test.json"
            hash_path = temp / "split_test.sha256"
            split_path.write_text("{}", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                write_split(DATABASE_PATH, split_path, hash_path)
        finally:
            shutil.rmtree(temp)


class SeedSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load_seed_rows(DATABASE_PATH)
        cls.assignment = assign_sets(cls.rows)

    def test_all_seed_transactions_are_labelled_and_split(self):
        self.assertEqual(len(self.rows), 1000)
        self.assertEqual(set(self.assignment), {txn for txn, _, _ in self.rows})

    def test_no_card_appears_in_two_sets(self):
        card_of = {txn: card for txn, card, _ in self.rows}
        card_sets = defaultdict(set)
        for txn, s in self.assignment.items():
            card_sets[card_of[txn]].add(s)
        shared = [card for card, sets_ in card_sets.items() if len(sets_) > 1]
        self.assertEqual(shared, [])

    def test_set_sizes_match_the_60_20_20_targets(self):
        summary = summarise(self.rows, self.assignment)
        self.assertEqual(summary["train"]["rows"], 600)
        self.assertEqual(summary["validation"]["rows"], 200)
        self.assertEqual(summary["test"]["rows"], 200)

    def test_fraud_rate_is_about_30_percent_in_each_set(self):
        summary = summarise(self.rows, self.assignment)
        for s in SETS:
            self.assertAlmostEqual(summary[s]["fraud_rate"], 0.30, delta=0.02, msg=s)

    def test_build_document_records_seed_and_counts(self):
        document = build_split_document(DATABASE_PATH)
        self.assertEqual(document["split_version"], "split_v1")
        self.assertEqual(len(document["assignments"]), 1000)
        self.assertEqual(document["summary"]["test"]["rows"], 200)


class CommittedSplitTests(unittest.TestCase):
    """The frozen file in database/ml/ must still match the seed and its hash."""

    def test_split_files_exist(self):
        self.assertTrue(SPLIT_PATH.exists(), f"missing {SPLIT_PATH}")
        self.assertTrue(HASH_PATH.exists(), f"missing {HASH_PATH}")

    def test_committed_split_verifies(self):
        self.assertEqual(verify_split(DATABASE_PATH, SPLIT_PATH, HASH_PATH), [])

    def test_tampered_copy_is_detected(self):
        temp = Path(tempfile.mkdtemp())
        try:
            copy_path = temp / SPLIT_PATH.name
            copy_hash = temp / HASH_PATH.name
            shutil.copy(SPLIT_PATH, copy_path)
            shutil.copy(HASH_PATH, copy_hash)
            document = json.loads(copy_path.read_text(encoding="utf-8"))
            first = next(iter(document["assignments"]))
            document["assignments"][first] = "test" if document["assignments"][first] != "test" else "train"
            copy_path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            problems = verify_split(DATABASE_PATH, copy_path, copy_hash)
            self.assertTrue(any("hash does not match" in p for p in problems), problems)
        finally:
            shutil.rmtree(temp)


if __name__ == "__main__":
    unittest.main()
