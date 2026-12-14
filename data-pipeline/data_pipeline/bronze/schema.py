"""Column order of the bronze source files.

The permanent seed's source files follow this order, and the bronze readers parse
them with it, so both sides always agree on the layout.
"""

TRANSACTION_FIELDS = [
    "txn_id",
    "timestamp",
    "amount",
    "currency",
    "payment_method",
    "card_token",
    "bin",
    "last4",
    "customer_id",
    "merchant_id",
    "device_id",
    "ip",
    "fraud_score",
    "reason_codes",
    "gt_fraud",
    "gt_ring_id",
    "source_transaction_type",
    "source_system",
    "idempotency_key",
]

DISPUTE_FIELDS = [
    "dispute_id",
    "txn_id",
    "reason_code",
    "received_at",
    "due_at",
    "evidence_refs",
    "status",
    "outcome",
    "source_system",
]
