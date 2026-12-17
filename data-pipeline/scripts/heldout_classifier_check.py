"""Held-out check of the reason-code classifier (W4).

The 40 texts below were written AFTER the cue lists in drafting/reason_classifier.py, and they were
phrased to avoid the cue phrases. They are NOT independent: the same author wrote the cues and these
texts. The result is a check of how the classifier handles different wording, not an unbiased accuracy.

Run from data-pipeline/:  python scripts/heldout_classifier_check.py
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.drafting.reason_classifier import classify

HELD_OUT = {
    "goods_not_received": [
        "The buyer says the parcel never showed up at the address and asks for their money back.",
        "Merchant has no proof that the package reached the customer; it was dispatched on the 3rd.",
        "Customer reports the item was lost in transit and has not been handed over.",
        "The order was marked dispatched but the recipient confirms they have no goods.",
        "Buyer states the purchase was never handed over and the seller has gone silent.",
        "Consignment reportedly left the warehouse but the consignee has no record of it.",
        "Recipient says the box is still missing after two weeks and no one has signed for it.",
        "Seller cannot show a signed handover; the buyer says the product never came to them.",
        "Cardholder claims the delivery was never made, and the merchant has no drop-off confirmation.",
        "Item was supposed to be left at the door, but the customer says nothing was there.",
    ],
    "service_not_provided": [
        "The client paid for a training course that the academy never started.",
        "Booked hotel stay was not honoured; the guest was turned away at reception.",
        "Customer paid for a repair visit and the technician never attended the appointment.",
        "The gym membership was charged but the facility was closed for the whole period.",
        "Tuition was paid for the term, yet the classes were never held for this student.",
        "Event tickets were bought but the venue cancelled and no refund has been issued.",
        "Customer booked a consultation that the clinic did not deliver on the agreed date.",
        "Paid for an annual software plan, but the account was never activated for the user.",
        "The contractor was paid in full and never began the agreed renovation work.",
        "The cleaning appointment was charged for, but no cleaner turned up at the property.",
    ],
    "fraudulent_transaction": [
        "Cardholder says they were abroad that day and the card was never used by them.",
        "Account holder disputes the charge; the card had been reported missing before the payment.",
        "Cardholder has no memory of this payment and believes the card details were compromised.",
        "The customer says this payment was made by someone else using their card number.",
        "Customer reports a transaction they did not initiate, from an unfamiliar device.",
        "Card holder confirms they still have the physical card and never gave the details away.",
        "Payment was made using the card while the owner was in hospital; they deny any involvement.",
        "The customer says this charge originated from an account they have never owned.",
        "Cardholder contacted the bank after an alert for a payment they had not requested.",
        "Account owner reports a payment that they neither approved nor expected from this merchant.",
    ],
    "duplicate_processing": [
        "The same amount was taken on two separate occasions within a minute for one order.",
        "Customer was debited a second time for a single invoice; both debits show the same reference.",
        "Statement shows an identical charge repeated for the same purchase on the same day.",
        "The merchant's system ran the payment a second time after the first had succeeded.",
        "One order has been billed on two separate debits with matching amounts and times.",
        "Customer sees the same subscription fee taken again within the billing cycle.",
        "A single checkout produced two identical settlements to the merchant account.",
        "The payment went through and then went through again for the same basket.",
        "Cardholder was charged for one hotel night on two separate entries with the same amount.",
        "Retry of a failed page caused a second capture of the order amount.",
    ],
}


def main() -> int:
    per_code = {}
    confusion = defaultdict(Counter)
    for code, texts in HELD_OUT.items():
        for text in texts:
            suggested = classify([text])["reason_code"]
            confusion[code][suggested] += 1
        total = len(texts)
        correct = confusion[code][code]
        abstained = confusion[code]["unclassified"]
        per_code[code] = {"texts": total, "correct": correct, "abstained": abstained,
                          "wrong": total - correct - abstained}
    total = sum(v["texts"] for v in per_code.values())
    correct = sum(v["correct"] for v in per_code.values())
    abstained = sum(v["abstained"] for v in per_code.values())
    report = {
        "caveat": "author-written after the cue lists; not independent",
        "texts": total,
        "correct": correct,
        "abstained": abstained,
        "wrong": total - correct - abstained,
        "accuracy": round(correct / total, 4),
        "accuracy_when_answering": round(correct / (total - abstained), 4) if total - abstained else None,
        "per_code": per_code,
        "confusion": {code: dict(row) for code, row in confusion.items()},
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
