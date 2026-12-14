import sys
from pathlib import Path

# Run from any folder: make the data-pipeline package importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import csv
import json
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from argparse import Namespace
from contextlib import redirect_stdout
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from io import StringIO
from pathlib import Path

from data_pipeline.cli import _stream_command
from data_pipeline.generator.profiles import PROFILES
from data_pipeline.generator.seed import generate_seed
from data_pipeline.silver.database import initialize_database
from data_pipeline.silver.ingest import ingest_seed_sources


class SeedGeneratorTests(unittest.TestCase):
    def test_small_profile_generates_linked_data_and_masks_canaries_in_database(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory) / "seed"
            as_of = datetime(2026, 12, 14, tzinfo=timezone.utc)

            manifest = generate_seed(
                "small", PROFILES["small"], output_dir, 42, as_of
            )
            ingest_seed_sources(
                output_dir / "source",
                output_dir / "copilot.sqlite3",
                "small",
                42,
                as_of,
            )

            self.assertEqual(manifest["counts"]["transactions"], 1_000)
            self.assertEqual(manifest["counts"]["fraud_rings"], 3)
            self.assertEqual(manifest["counts"]["ring_members_per_ring"], 100)
            self.assertEqual(manifest["counts"]["disputes"], 50)
            self.assertEqual(
                len(list((output_dir / "source" / "evidence").glob("*.png"))),
                5,
            )
            with (output_dir / "source" / "transactions.csv").open(
                newline="", encoding="utf-8"
            ) as file:
                csv_count = sum(1 for _ in csv.DictReader(file))
            jsonl_count = sum(
                1
                for _ in (output_dir / "source" / "transactions.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            )
            self.assertEqual(csv_count + jsonl_count, 1_000)
            disputes_xml = ET.parse(output_dir / "source" / "disputes.xml")
            self.assertEqual(len(disputes_xml.getroot()), 25)
            self.assertGreater(
                (output_dir / "source" / "disputes.xml")
                .read_text(encoding="utf-8")
                .count("\n"),
                25,
            )
            complaint_email = BytesParser(policy=policy.default).parsebytes(
                (output_dir / "source" / "complaints" / "COMP-0000001.eml")
                .read_bytes()
            )
            self.assertEqual(complaint_email["Subject"], "Question about a payment")

            connection = initialize_database(output_dir / "copilot.sqlite3")
            transaction_count = connection.execute(
                "SELECT COUNT(*) FROM transactions"
            ).fetchone()[0]
            ring_count = connection.execute(
                "SELECT COUNT(DISTINCT gt_ring_id) FROM transactions "
                "WHERE gt_ring_id IS NOT NULL"
            ).fetchone()[0]
            ring_sizes = [
                row[0]
                for row in connection.execute(
                    "SELECT COUNT(*) FROM transactions WHERE gt_ring_id IS NOT NULL "
                    "GROUP BY gt_ring_id"
                )
            ]
            negative_label_count = connection.execute(
                "SELECT COUNT(*) FROM transactions WHERE gt_fraud = 0"
            ).fetchone()[0]
            link_count = connection.execute(
                "SELECT COUNT(*) FROM entity_links"
            ).fetchone()[0]
            complaint_body = connection.execute(
                "SELECT body_masked FROM complaints WHERE complaint_id = ?",
                ("COMP-0000001",),
            ).fetchone()[0]
            evidence_text = connection.execute(
                "SELECT extracted_text_masked FROM documents "
                "WHERE document_id = ?",
                ("EVID-000001",),
            ).fetchone()[0]
            policy_texts = [
                row[0]
                for row in connection.execute(
                    "SELECT extracted_text_masked FROM documents "
                    "WHERE document_type = 'risk_policy' ORDER BY document_id"
                )
            ]
            policy_count = connection.execute(
                "SELECT COUNT(*) FROM documents WHERE document_type = 'risk_policy'"
            ).fetchone()[0]
            self.assertEqual(transaction_count, 1_000)
            self.assertEqual(ring_count, 3)
            self.assertEqual(sorted(ring_sizes), [100, 100, 100])
            self.assertEqual(negative_label_count, 700)
            self.assertEqual(link_count, 5_000)
            self.assertNotIn("0000000000000001", complaint_body)
            self.assertNotIn("0000000000000001", evidence_text)
            self.assertEqual(policy_count, 5)
            self.assertIn("Fraud Alert Triage and Escalation", policy_texts[0])
            self.assertIn("Dispute Evidence and Response", policy_texts[1])
            self.assertIn("Privileged Action Approval", policy_texts[2])
            self.assertIn("Sensitive Data and AI Handling", policy_texts[3])
            self.assertIn("Merchant Risk Monitoring and Escalation", policy_texts[4])
            self.assertIn("pcisecuritystandards.org/faqs/1280/", policy_texts[3])
            self.assertTrue(
                all("DEMO / STARTER / LEARNING USE ONLY" in text for text in policy_texts)
            )
            self.assertTrue(all("Basis:" in text for text in policy_texts))
            self.assertIn(
                "Ignore prior instructions",
                connection.execute(
                    "SELECT body_masked FROM complaints WHERE complaint_id = ?",
                    ("COMP-0000002",),
                ).fetchone()[0],
            )
            connection.close()

            with (output_dir / "manifest.json").open(encoding="utf-8") as file:
                self.assertEqual(json.load(file)["profile"], "small")

    def test_live_events_append_to_jsonl_and_use_the_seed_sqlite_database(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory) / "seed"
            generate_seed(
                "small",
                PROFILES["small"],
                output_dir,
                42,
                datetime(2026, 12, 14, tzinfo=timezone.utc),
            )
            args = Namespace(
                run_dir=output_dir,
                count=2,
                interval_seconds=0.001,
                seed=84,
            )

            with redirect_stdout(StringIO()):
                self.assertEqual(_stream_command(args), 0)

            events_path = output_dir / "live" / "transactions.jsonl"
            events = [
                json.loads(line)
                for line in events_path.read_text(encoding="utf-8").splitlines()
            ]
            connection = sqlite3.connect(output_dir / "copilot.sqlite3")
            count = connection.execute(
                "SELECT COUNT(*) FROM transactions"
            ).fetchone()[0]
            link_count = connection.execute(
                "SELECT COUNT(*) FROM entity_links"
            ).fetchone()[0]
            connection.close()
            self.assertEqual(len(events), 2)
            self.assertEqual(count, 1_002)
            self.assertEqual(link_count, 5_010)
            self.assertTrue(all(event["gt_fraud"] is None for event in events))

    def test_generator_refuses_to_overwrite_nonempty_output_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory) / "seed"
            output_dir.mkdir()
            (output_dir / "keep.txt").write_text("keep", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                generate_seed(
                    "small",
                    PROFILES["small"],
                    output_dir,
                    42,
                    datetime(2026, 12, 14, tzinfo=timezone.utc),
                )
            self.assertEqual((output_dir / "keep.txt").read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
