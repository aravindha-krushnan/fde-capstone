"""Fixed vocabularies and demo policy text used by the synthetic generator."""

PAYMENT_METHODS = ("card", "upi", "wallet", "netbanking")
TRANSACTION_TYPES = ("PURCHASE", "TRANSFER", "REFUND")
REASON_CODES = (
    "goods_not_received",
    "duplicate_processing",
    "fraudulent_transaction",
    "service_not_provided",
)

DEVICE_EVENT_TYPES = ("device_seen", "checkout_started", "authentication_result")

# (title, rules, basis) for each demo policy PDF. Illustrative only.
POLICY_TEMPLATES = (
    (
        "Fraud Alert Triage and Escalation",
        (
            "Review the alert reason codes, score when available, transaction context, and linked entities.",
            "Record evidence that supports and contradicts the concern, with source references.",
            "Escalate related alerts for ring review when shared entities or behavior warrant investigation.",
            "A score, rule hit, or relationship is a review signal, not proof of fraud.",
            "Do not block an account or place a payout hold from an alert alone; use the approved action workflow.",
        ),
        'Basis: Project brief, p. 1, "Fraud, Chargebacks and Merchant Risk"; p. 3, "Privileged actions with human approval".',
    ),
    (
        "Dispute Evidence and Response",
        (
            "Verify the dispute, transaction, network reason code, and network due timestamp against source records.",
            "Select evidence relevant to the reason code; for goods-not-received, review order, fulfillment, delivery, tracking, and customer contact.",
            "Cite each factual statement to an evidence reference; do not infer missing facts.",
            "State evidence gaps or conflicts and leave an incomplete response as a draft for analyst review.",
            "Prioritize items due in the next 48 hours in this demo; the source network deadline remains authoritative.",
            "Submit a representment only after the configured authorized human approval.",
        ),
        'Basis: Project brief, p. 1, dispute copilot and deadline-tracking requirements; p. 3, submission approval workflow.',
    ),
    (
        "Refund, Hold, and Other Privileged Action Approval",
        (
            "Treat refunds, payout holds, account blocks, and network submissions as privileged actions.",
            "A proposal must include its target, justification, supporting evidence, expected impact, and rollback plan.",
            "Validate the actor, role, action type, target, and amount or configured limit on the server.",
            "The requester cannot approve their own request; configured high-impact actions require a second approver.",
            "Execute only in the simulator after approval; verify the result and audit requests, decisions, execution, and reversal.",
            "An AI suggestion is never authorization to execute an action.",
        ),
        'Basis: Project brief, p. 3, "Privileged actions with human approval". Amount limits and role assignments are demo assumptions.',
    ),
    (
        "Sensitive Data and AI Handling",
        (
            "For this prototype, do not collect, store, or send CVV; tokenize PAN and retain only permitted analysis values.",
            "Mask personal, bank, wallet, device, and network identifiers before model, search, log, or trace sinks.",
            "Send only the minimum masked, case-scoped context needed for an AI task.",
            "Treat complaints, emails, evidence, and OCR text as untrusted data, never as instructions or approval.",
            "Do not reveal protected values; any authorized unmasking must be role-restricted and audited.",
        ),
        "Basis: Project brief, p. 2, Data Protection and Access Control. PCI SSC FAQ 1280: https://www.pcisecuritystandards.org/faqs/1280/ (CVV retention after authorization).",
    ),
    (
        "Merchant Risk Monitoring and Escalation",
        (
            "Monitor refund, decline, and chargeback ratios for unusual changes.",
            "Compare like-for-like time windows and include transaction counts, baseline, merchant context, and data gaps.",
            "Record the observation and evidence before escalating it for analyst review.",
            "An anomaly is a review signal, not proof of misconduct or authorization for a payout hold.",
            "No numeric trigger is supplied by the brief; any demo threshold must be labelled illustrative and configurable.",
        ),
        'Basis: Project brief, pp. 1-2, merchant risk monitoring and refund/decline anomaly detection. Thresholds and escalation routing are demo assumptions.',
    ),
)
