import sys
import unittest
from datetime import datetime
from pathlib import Path

# Make data_pipeline importable when running from any folder.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from data_pipeline.gold.models import QueueItem, QueueRequest, QueueSourceRow


class QueueModelTests(unittest.TestCase):
    def test_request_rejects_negative_window_zero_limit_and_naive_as_of(self):
        with self.assertRaises(ValidationError):
            QueueRequest(window_hours=-1)
        with self.assertRaises(ValidationError):
            QueueRequest(limit=0)
        with self.assertRaises(ValidationError):
            QueueRequest(as_of=datetime(2026, 12, 14, 12))

    def test_source_row_rejects_non_open_status(self):
        with self.assertRaises(ValidationError):
            QueueSourceRow.model_validate(
                {
                    "dispute_id": "DISP-1",
                    "txn_id": "TXN-1",
                    "reason_code": "x",
                    "status": "responded",
                    "received_at": "2026-12-08T08:00:00Z",
                    "due_at": "2026-12-14T08:00:00Z",
                    "evidence_refs": "[]",
                }
            )

    def test_output_rejects_extra_fields_and_overdue_without_priority(self):
        base = {
            "dispute_id": "DISP-1",
            "txn_id": "TXN-1",
            "reason_code": "x",
            "status": "open",
            "received_at": "2026-12-08T08:00:00Z",
            "due_at": "2026-12-14T08:00:00Z",
            "hours_until_due": 5.0,
            "evidence_count": 0,
            "overdue": False,
            "demo_priority": False,
            "priority_tier": 3,
            "priority_reason": "due after the window",
        }
        QueueItem(**base)  # valid baseline
        with self.assertRaises(ValidationError):
            QueueItem(**base, card_token="CARD-TOKEN-0000251")
        with self.assertRaises(ValidationError):
            QueueItem(**{**base, "overdue": True, "demo_priority": False})


if __name__ == "__main__":
    unittest.main()
