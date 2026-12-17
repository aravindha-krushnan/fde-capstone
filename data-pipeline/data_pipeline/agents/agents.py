"""The four review agents. Each reads shared facts from the case context, calls only its allowlisted
gateway tools, and returns one Finding.

Rules, not models: every decision is a counted rule with a named threshold. The thresholds are
configured prototype settings, not validated values; they are not fitted to the ground-truth labels,
so evaluating them against gt_ring_id is a separate step (see the release notes).

Pipeline order matters. Triage fills the transaction and merchant facts; the ring agent reads the
devices and sets ring_suspected; the dispute agent reads ring_suspected. That is the shared case context
in use: a later agent's answer depends on an earlier agent's finding.
"""

from decimal import Decimal
from typing import Any, Protocol

from .context import CaseContext, Finding
from .toolbox import AgentToolBox

MAX_TRIAGE_MEMBERS = 50      # Triage reads at most this many transactions per case.
MAX_DEVICES = 5              # Device histories fetched per case.
MAX_MERCHANTS = 10           # Merchant profiles fetched per case.
HIGH_PRIORITY_MEMBERS = 10   # Configured: a case with this many alerts is high priority.
HIGH_PRIORITY_MERCHANTS = 3  # Configured: or alerts spread over this many merchants.
RING_MIN_MEMBERS = 3         # Configured: a ring needs at least this many linked transactions...
RING_MIN_MERCHANTS = 2       # ...across at least this many merchants, with a shared device.
MERCHANT_FLAG_RATIO = 0.25   # Configured: flag a merchant when this share of its transactions scores high.
DUE_WINDOW_HOURS = 48        # Same window the dispute queue uses for its demo priority flag.
MAX_DISPUTE_DETAIL = 20      # Disputes checked one by one for fraud flags.


class ReviewAgent(Protocol):
    name: str
    tools: frozenset[str]

    def run(self, ctx: CaseContext, box: AgentToolBox) -> Finding | None: ...


class FraudTriageAgent:
    name = "fraud_triage"
    tools = frozenset({"lookup_transaction", "transaction_score"})

    def run(self, ctx: CaseContext, box: AgentToolBox) -> Finding:
        members = ctx.facts["members"]
        txns: list[dict[str, Any]] = []
        for txn_id in members[:MAX_TRIAGE_MEMBERS]:
            row = box.call("lookup_transaction", {"txn_id": txn_id})
            score = box.call("transaction_score", {"txn_id": txn_id})
            # Only the fields triage needs are kept. Customer, device and IP stay out of the context.
            txns.append({
                "txn_id": row["txn_id"], "merchant_id": row["merchant_id"], "amount": Decimal(str(row["amount"])),
                "currency": row["currency"], "score": score["score"], "alert": score["alert"],
                "reason_codes": score["reason_codes"],
            })
        ctx.facts["txns"] = txns
        merchants = sorted({t["merchant_id"] for t in txns})
        currencies = {t["currency"] for t in txns}
        total = sum((t["amount"] for t in txns), Decimal("0"))
        counts: dict[str, int] = {}
        for t in txns:
            for code in t["reason_codes"]:
                counts[code] = counts.get(code, 0) + 1
        top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        alerts = sum(1 for t in txns if t["alert"])
        highest = max((t["score"] for t in txns), default=0.0)
        priority = "high" if len(members) >= HIGH_PRIORITY_MEMBERS or len(merchants) >= HIGH_PRIORITY_MERCHANTS else "medium"
        ctx.facts["priority"] = priority
        amount_note = f"{float(total):.2f} {currencies.pop()}" if len(currencies) == 1 else "mixed currencies"
        top_note = ", ".join(f"{code} ({n})" for code, n in top) or "none recorded"
        partial = "" if len(members) <= MAX_TRIAGE_MEMBERS else f" (first {MAX_TRIAGE_MEMBERS} of {len(members)} read)"
        return Finding(
            agent=self.name, kind="triage",
            summary=(f"{len(members)} linked transactions{partial} across {len(merchants)} merchants; "
                     f"{alerts} alert(s), highest score {highest:.2f}; total {amount_note}; "
                     f"top reason codes: {top_note}; triage priority {priority}."),
            refs=(ctx.case_id, *[t["txn_id"] for t in txns]),
            values={"members": len(members), "merchants": len(merchants), "alerts": alerts,
                    "highest_score": round(highest, 4), "priority": priority, "total_amount": float(total)},
        )


class RingInvestigationAgent:
    name = "ring_investigation"
    tools = frozenset({"device_history"})

    def run(self, ctx: CaseContext, box: AgentToolBox) -> Finding:
        devices = [e["id"] for e in ctx.facts["case_entities"] if e["entity_type"] == "device"][:MAX_DEVICES]
        histories = [box.call("device_history", {"device_id": d}) for d in devices]
        merchants = ctx.facts["merchants"]
        members = len(ctx.facts["members"])
        ring = bool(devices) and members >= RING_MIN_MEMBERS and len(merchants) >= RING_MIN_MERCHANTS
        ctx.facts["ring_suspected"] = ring
        ctx.facts["ring_devices"] = devices
        spread = sum(h["txn_count"] for h in histories)
        verdict = "suspected" if ring else "not indicated"
        return Finding(
            agent=self.name, kind="ring",
            summary=(f"{members} transactions across {len(merchants)} merchants share {len(devices)} device(s); "
                     f"device history covers {spread} transactions; fraud ring {verdict}."),
            refs=(ctx.case_id, *devices, *merchants),
            values={"ring_suspected": ring, "devices": len(devices), "device_txn_count": spread},
        )


class MerchantRiskAgent:
    name = "merchant_risk"
    tools = frozenset({"merchant_profile", "merchant_risk"})

    def run(self, ctx: CaseContext, box: AgentToolBox) -> Finding:
        merchants = ctx.facts["merchants"][:MAX_MERCHANTS]
        flagged: list[str] = []
        anomalies: dict[str, str] = {}
        for merchant_id in merchants:
            profile = box.call("merchant_profile", {"merchant_id": merchant_id})
            txn_count = profile["txn_count"]
            high = profile.get("high_score_count", 0)
            if txn_count and high / txn_count >= MERCHANT_FLAG_RATIO:
                flagged.append(merchant_id)
            # Refund and chargeback signal from the monitor (empty if the merchant had no recent activity).
            for entry in box.call("merchant_risk", {"merchant_id": merchant_id})["merchants"]:
                if entry["signal"] is not None:
                    anomalies[merchant_id] = entry["signal"]
        ctx.facts["flagged_merchants"] = flagged
        ctx.facts["merchant_signals"] = anomalies
        total = len(ctx.facts["merchants"])
        partial = "" if total <= MAX_MERCHANTS else f" (first {MAX_MERCHANTS} of {total} checked)"
        return Finding(
            agent=self.name, kind="merchant_risk",
            summary=(f"{len(merchants)} merchants checked{partial}; {len(flagged)} flagged for a high "
                     f"fraud-score share of at least {int(MERCHANT_FLAG_RATIO * 100)}%; "
                     f"{len(anomalies)} with a refund or chargeback anomaly."),
            refs=(ctx.case_id, *merchants),
            values={"checked": len(merchants), "flagged": len(flagged), "anomalies": len(anomalies)},
        )


class DisputeAgent:
    name = "dispute"
    tools = frozenset({"dispute_queue", "get_dispute"})

    def run(self, ctx: CaseContext, box: AgentToolBox) -> Finding:
        queue = box.call("dispute_queue", {"window_hours": DUE_WINDOW_HOURS})
        case_txns = set(ctx.facts["members"])
        items = [item for item in queue if item["txn_id"] in case_txns]
        ring = bool(ctx.facts.get("ring_suspected"))  # Set by the ring agent earlier in this run.
        overdue = sum(1 for i in items if i["overdue"])
        due = sum(1 for i in items if i["demo_priority"])
        no_evidence = sum(1 for i in items if i["evidence_count"] == 0)
        # Confirmed-fraud flags are written by the fraud agent's message to this agent (agent-to-agent).
        flagged = sum(1 for i in items[:MAX_DISPUTE_DETAIL]
                      if box.call("get_dispute", {"dispute_id": i["dispute_id"]}).get("fraud_flags"))
        ctx.facts["disputes"] = [i["dispute_id"] for i in items]
        linked = len(items) if ring else 0
        return Finding(
            agent=self.name, kind="dispute",
            summary=(f"{len(items)} open dispute(s) on case transactions; {due} due within {DUE_WINDOW_HOURS} hours "
                     f"({overdue} overdue); {no_evidence} with no evidence on file; "
                     f"{linked} linked to a suspected ring; {flagged} flagged for confirmed fraud."),
            refs=tuple(i["dispute_id"] for i in items),
            values={"open": len(items), "overdue": overdue, "due_in_window": due,
                    "no_evidence": no_evidence, "linked_to_ring": linked, "confirmed_fraud_flagged": flagged},
        )


PIPELINE: tuple[ReviewAgent, ...] = (FraudTriageAgent(), RingInvestigationAgent(), MerchantRiskAgent(), DisputeAgent())
