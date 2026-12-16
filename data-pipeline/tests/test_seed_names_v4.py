"""The customer-names revision (seed-small-evidence-v4): names added, nothing else changed."""

import filecmp
import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "data-pipeline"
sys.path.insert(0, str(PIPELINE))
sys.path.insert(0, str(PIPELINE / "scripts"))

from create_seed_evidence_v4 import CANARY_NAME, create_seed_evidence_v4, name_for
from data_pipeline.bronze.manifest import verify_manifest
from data_pipeline.bronze.readers import read_complaints

BASE = ROOT / "seed_data" / "seed-small-evidence-v3-5000"
SEED = ROOT / "seed_data" / "seed-small-evidence-v4"
UNCHANGED = (
    "transactions.csv",
    "transactions.jsonl",
    "disputes.csv",
    "disputes.xml",
    "device_events.jsonl",
    "document_records.jsonl",
)
HAVE_SEEDS = BASE.is_dir() and SEED.is_dir()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(HAVE_SEEDS, "seed files are local-only and not provisioned")
class CustomerNameRevisionTests(unittest.TestCase):
    def test_every_complaint_has_a_greeting_and_signoff_with_a_name(self) -> None:
        for path in sorted((SEED / "source" / "complaints").iterdir()):
            text = path.read_text(encoding="utf-8")
            first, full = name_for(path.stem)
            self.assertIn(f"Dear {first},", text, path.name)
            self.assertIn(f"Regards,\n{full}", text, path.name)

    def test_eml_from_header_carries_the_name(self) -> None:
        for path in sorted((SEED / "source" / "complaints").glob("*.eml")):
            _, full = name_for(path.stem)
            first_line = path.read_text(encoding="utf-8").split("\n", 1)[0]
            self.assertEqual(first_line, f'From: "{full}" <customer-{path.stem.lower()}@example.invalid>')

    def test_canary_name_appears_only_in_its_complaint(self) -> None:
        hits = []
        for path in sorted((SEED / "source" / "complaints").iterdir()):
            if CANARY_NAME in path.read_text(encoding="utf-8"):
                hits.append(path.stem)
        self.assertEqual(hits, ["COMP-0000001"])

    def test_canary_is_recorded_in_manifest(self) -> None:
        import json

        manifest = json.loads((SEED / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn(CANARY_NAME, manifest["sensitive_test_canaries"])
        self.assertEqual(manifest["revision"], "customer-names-v4")

    def test_non_complaint_files_are_byte_identical_to_base(self) -> None:
        for name in UNCHANGED:
            self.assertEqual(_sha(BASE / "source" / name), _sha(SEED / "source" / name), name)
        self.assertTrue(
            filecmp.dircmp(BASE / "source" / "evidence", SEED / "source" / "evidence").diff_files == []
        )

    def test_manifest_verifies(self) -> None:
        self.assertEqual(verify_manifest(SEED), [])

    def test_complaint_reader_parses_every_complaint_with_its_name(self) -> None:
        records = read_complaints(SEED / "source" / "complaints")
        self.assertEqual(len(records), 100)
        for record in records:
            _, full = name_for(record["complaint_id"])
            self.assertIn(full, record["body"])
            self.assertTrue(record["txn_id"].startswith("TXN-"))

    def test_generator_refuses_to_overwrite_an_existing_revision(self) -> None:
        with self.assertRaises(FileExistsError):
            create_seed_evidence_v4(BASE, SEED)

    def test_generator_is_deterministic(self) -> None:
        temp = Path(tempfile.mkdtemp(prefix="seed_v4_"))
        try:
            output = create_seed_evidence_v4(BASE, temp / "seed-v4-check")
            for path in sorted((SEED / "source" / "complaints").iterdir()):
                self.assertEqual(
                    _sha(path),
                    _sha(output / "source" / "complaints" / path.name),
                    path.name,
                )
        finally:
            shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
