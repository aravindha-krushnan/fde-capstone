"""Measure the customer-name masking rules on a labelled set (W1, Phase 3).

Groups:
- pool names in greetings, sign-offs and prose: should be masked (recall).
- names outside the pool in greetings and sign-offs: should be masked by the structural rules.
- names outside the pool in running prose: the rules are not expected to catch these; reported as a known limit.
- non-name phrases (customer support, teams, products, greetings that are not names): must be unchanged (precision).

Held-out names are not in silver/names.py, so they cannot be matched by the known-name pass.
Run from data-pipeline/: python scripts/measure_name_masking.py
"""

import itertools
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "data-pipeline"))

from data_pipeline.silver.masking import mask_text
from data_pipeline.silver.names import FIRST_NAMES, LAST_NAMES

# Measurement-only key. It is used for the run and is not written anywhere.
os.environ.setdefault("COPILOT_TOKEN_KEY", "w1-measurement-only-key-0001")

HELD_OUT = (
    "Qorvelle Testcanary", "Brandt Okonkwo", "Mireille Dubois", "Tomasz Wrona", "Ingrid Halvorsen",
    "Kwabena Mensah", "Saoirse Keane", "Lucia Ferrante", "Hiroshi Tanabe", "Ngozi Adeyemi",
    "Pavel Novak", "Ayesha Siddiqui", "Rafael Quintero", "Sunniva Berg", "Declan Murphy",
    "Yusuf Demir", "Mei Lin Zhou", "Olu Bankole", "Fatima Haddad", "Anselm Weber",
)

NEGATIVES = (
    "Dear Customer,\n\nBody.", "Dear Sir or Madam,\n\nBody.", "Dear Team,\n\nBody.", "Dear Support,\n\nBody.",
    "Hello World,\n\nBody.", "Hi There,\n\nBody.", "Hello Merchant,\n\nBody.",
    "Regards,\nCustomer Support\n", "Thanks,\nRefund Team\n", "Thank you,\nSupport\n",
    "Regards,\nMerchant Services\n", "Sincerely,\nRisk Desk\n", "Best regards,\nFraud Department\n",
    "Thanks,\nAll Good\n", "Regards,\nEveryone\n", "Thank you,\nThere\n",
    "Please contact Visa Support about the chargeback.",
    "The Mastercard Network reviewed the dispute.",
    "Refund issued by Payments Gateway on 2026-11-14.",
    "Merchant Services confirmed the delivery scan.",
    "Use the Customer Care line for account questions.",
    "Order ID ORD-000123 shipped via Blue Dart Express.",
    "Delivery partner Ekart Logistics left the parcel at reception.",
    "Dispute reason: Goods Not Received for order A-17.",
    "The Risk Team will review the alert within 48 hours.",
    "Contact Support Desk for a refund.",
    "New York Stock Exchange closed early on Friday.",
    "Please review the Settlement Report and the Ledger Entry.",
    "Greetings From The Operations Team.",
)


def _greeting(name_first: str) -> str:
    return f"Dear {name_first},\n\nI am asking about my payment.\n"


def _signoff(full: str) -> str:
    return f"I am asking about my payment.\n\nRegards,\n{full}\n"


def _prose(full: str) -> str:
    return f"Please call {full} about the payment."


def build_cases():
    cases = {"pool_greeting": [], "pool_signoff": [], "pool_prose": [],
             "held_out_greeting": [], "held_out_signoff": [], "held_out_prose": []}
    for first in FIRST_NAMES:
        cases["pool_greeting"].append((_greeting(first), first))
    pairs = list(itertools.product(FIRST_NAMES, LAST_NAMES))
    for index in range(0, len(pairs), 15):
        first, last = pairs[index]
        cases["pool_signoff"].append((_signoff(f"{first} {last}"), f"{first} {last}"))
        cases["pool_prose"].append((_prose(f"{first} {last}"), f"{first} {last}"))
    for name in HELD_OUT:
        first = name.split()[0]
        cases["held_out_greeting"].append((_greeting(first), first))
        cases["held_out_signoff"].append((_signoff(name), name))
        cases["held_out_prose"].append((_prose(name), name))
    return cases


def _masked_name(output: str, name: str) -> bool:
    return name not in output


def main() -> int:
    cases = build_cases()
    results = {}
    for group, items in cases.items():
        passed = 0
        misses = []
        for text, name in items:
            masked = mask_text(text)
            if group.endswith("greeting"):
                ok = _masked_name(masked, name) and "Dear Customer," in masked
            else:
                ok = _masked_name(masked, name)
            if ok:
                passed += 1
            else:
                misses.append(name.split()[0] if group.endswith("greeting") else name)
        results[group] = {"cases": len(items), "masked": passed, "missed": len(misses), "missed_examples": misses[:5]}

    negative_changed = []
    for text in NEGATIVES:
        if mask_text(text) != text:
            negative_changed.append(text.splitlines()[0][:60])
    results["negatives"] = {
        "cases": len(NEGATIVES),
        "unchanged": len(NEGATIVES) - len(negative_changed),
        "changed": len(negative_changed),
        "changed_examples": negative_changed,
    }

    positive_total = sum(results[g]["cases"] for g in ("pool_greeting", "pool_signoff", "pool_prose",
                                                      "held_out_greeting", "held_out_signoff"))
    positive_masked = sum(results[g]["masked"] for g in ("pool_greeting", "pool_signoff", "pool_prose",
                                                        "held_out_greeting", "held_out_signoff"))
    results["summary"] = {
        "in_scope_recall": round(positive_masked / positive_total, 4),
        "in_scope_cases": positive_total,
        "in_scope_masked": positive_masked,
        "precision_on_negatives": round(results["negatives"]["unchanged"] / results["negatives"]["cases"], 4),
    }
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
