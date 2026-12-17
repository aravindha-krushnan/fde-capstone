"""Feedback loop: analyst case decisions -> a candidate alert budget (the ranking cutoff).

What it learns: one number, the alert budget (the share of top-scored transactions that are flagged).
What it does not change: the rules, the model, the frozen drift reference, or the stored scores.

Labels: only analyst case decisions are fraud labels (confirmed_fraud = 1, false_positive = 0), applied to
every member of the case. A transaction in cases with conflicting decisions is excluded. Dispute outcomes
(won / lost) are reported, but they are not used as fraud labels: a won representment does not show the
transaction was legitimate.

Process: cases are split deterministically (every third case, sorted by case_id, is held out). The budget
with the best F1 on the training cases is the candidate. It is proposed only if it beats the current budget
on the held-out cases and the data meets the minimums below. A proposal changes nothing until a senior
approver other than the proposer approves it.

Limits: labels come only from cases an analyst has decided, which the current alerts selected, so the
labels are biased toward flagged transactions. The minimums and the budget grid are configured prototype
values, not validated targets.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..scoring.score import ALERT_BUDGET, alert_set

MIN_LABELLED_CASES = 30       # Configured.
MIN_HOLDOUT_POSITIVES = 5     # Configured.
HOLDOUT_EVERY = 3             # Configured: every third case (by case_id) is held out.
BUDGET_GRID = tuple(round(0.05 + 0.01 * i, 2) for i in range(36))  # 5% to 40%
SCORE_VERSIONS = ("rules_v2", "model_v2")
DECISION_TO_LABEL = {"confirmed_fraud": 1, "false_positive": 0}
TERMINAL = ("approved", "rejected")

SCHEMA = """
CREATE TABLE IF NOT EXISTS feedback_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback_candidates (
    candidate_id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposed_at TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    current_budget REAL NOT NULL,
    candidate_budget REAL NOT NULL,
    labelled_cases INTEGER NOT NULL,
    holdout_f1_current REAL NOT NULL,
    holdout_f1_candidate REAL NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'rejected')),
    decided_by TEXT,
    decided_at TEXT,
    decision_reason TEXT
);
"""


class FeedbackError(ValueError):
    """A refusal with a fixed reason. Never carries a stored value."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _connect(database_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def current_budget(connection: sqlite3.Connection) -> float:
    """The approved alert budget, or the scoring default when none has been approved."""
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'feedback_settings'").fetchone() is None:
        return ALERT_BUDGET
    row = connection.execute("SELECT value FROM feedback_settings WHERE key = 'alert_budget'").fetchone()
    return float(row[0]) if row else ALERT_BUDGET


def labels(connection: sqlite3.Connection) -> dict[str, Any]:
    """Case labels and transaction labels from analyst decisions. Conflicting transactions are excluded."""
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'case_decisions'").fetchone() is None:
        return {"cases": {}, "transactions": {}, "conflicts": 0, "membership": {}}
    cases = {r["case_id"]: DECISION_TO_LABEL[r["decision"]] for r in connection.execute(
        "SELECT case_id, decision FROM case_decisions")}
    membership: dict[str, list[str]] = {}
    for row in connection.execute("SELECT case_id, txn_id FROM case_members"):
        if row["case_id"] in cases:
            membership.setdefault(row["txn_id"], []).append(row["case_id"])
    transactions: dict[str, int] = {}
    conflicts = 0
    for txn_id, case_ids in membership.items():
        values = {cases[c] for c in case_ids}
        if len(values) == 1:
            transactions[txn_id] = values.pop()
        else:
            conflicts += 1
    return {"cases": cases, "transactions": transactions, "conflicts": conflicts, "membership": membership}


def _scores(connection: sqlite3.Connection) -> dict[str, float]:
    rows = connection.execute(
        "SELECT txn_id, score FROM scores WHERE rules_version = ? AND model_version = ?", SCORE_VERSIONS
    ).fetchall()
    return {r["txn_id"]: r["score"] for r in rows}


def _f1(flagged: set[str], labelled: dict[str, int]) -> tuple[float, int]:
    tp = sum(1 for t, y in labelled.items() if t in flagged and y == 1)
    fp = sum(1 for t, y in labelled.items() if t in flagged and y == 0)
    fn = sum(1 for t, y in labelled.items() if t not in flagged and y == 1)
    positives = tp + fn
    if tp == 0:
        return 0.0, positives
    precision = tp / (tp + fp)
    recall = tp / (tp + fn)
    return round(2 * precision * recall / (precision + recall), 4), positives


def summary(database_path: Path) -> dict[str, Any]:
    """Aggregate label counts and dispute outcomes. No identifiers."""
    connection = _connect(database_path)
    try:
        lab = labels(connection)
        values = list(lab["cases"].values())
        outcomes = dict(connection.execute(
            "SELECT outcome, COUNT(*) FROM disputes WHERE outcome IS NOT NULL GROUP BY outcome").fetchall())
        pending = connection.execute("SELECT COUNT(*) FROM feedback_candidates WHERE status = 'proposed'").fetchone()[0]
        return {
            "decided_cases": len(values),
            "confirmed_fraud_cases": sum(values),
            "false_positive_cases": len(values) - sum(values),
            "labelled_transactions": len(lab["transactions"]),
            "conflicting_transactions_excluded": lab["conflicts"],
            "dispute_outcomes_reported_not_labels": {"won": outcomes.get("won", 0), "lost": outcomes.get("lost", 0)},
            "active_alert_budget": current_budget(connection),
            "proposals_awaiting_decision": pending,
            "minimum_labelled_cases": MIN_LABELLED_CASES,
        }
    finally:
        connection.close()


def propose(database_path: Path, proposed_by: str) -> dict[str, Any]:
    """Compute a candidate budget and store it as proposed, if it meets the minimums and beats the current one."""
    connection = _connect(database_path)
    try:
        lab = labels(connection)
        case_ids = sorted(lab["cases"])
        if len(case_ids) < MIN_LABELLED_CASES:
            return {"status": "insufficient_labels", "decided_cases": len(case_ids),
                    "minimum_labelled_cases": MIN_LABELLED_CASES}
        held = {c for i, c in enumerate(case_ids) if i % HOLDOUT_EVERY == 0}
        holdout_txns = {t for t, cs in lab["membership"].items() if any(c in held for c in cs)}
        scores = _scores(connection)
        labelled = {t: y for t, y in lab["transactions"].items() if t in scores}
        train = {t: y for t, y in labelled.items() if t not in holdout_txns}
        test = {t: y for t, y in labelled.items() if t in holdout_txns}
        if sum(test.values()) < MIN_HOLDOUT_POSITIVES:
            return {"status": "insufficient_holdout_positives", "holdout_positives": sum(test.values()),
                    "minimum_holdout_positives": MIN_HOLDOUT_POSITIVES}

        candidate = max(BUDGET_GRID, key=lambda b: (_f1(alert_set(scores, b), train)[0], -b))
        current = current_budget(connection)
        f1_current, _ = _f1(alert_set(scores, current), test)
        f1_candidate, _ = _f1(alert_set(scores, candidate), test)
        if candidate == current or f1_candidate <= f1_current:
            return {"status": "no_improvement", "current_budget": current, "candidate_budget": candidate,
                    "holdout_f1_current": f1_current, "holdout_f1_candidate": f1_candidate}

        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            """INSERT INTO feedback_candidates (proposed_at, proposed_by, current_budget, candidate_budget,
               labelled_cases, holdout_f1_current, holdout_f1_candidate, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'proposed')""",
            (_now(), proposed_by, current, candidate, len(case_ids), f1_current, f1_candidate),
        )
        connection.execute("COMMIT")
        return {"status": "proposed", "candidate_id": cursor.lastrowid, "current_budget": current,
                "candidate_budget": candidate, "holdout_f1_current": f1_current,
                "holdout_f1_candidate": f1_candidate, "labelled_cases": len(case_ids)}
    finally:
        connection.close()


def list_candidates(database_path: Path) -> list[dict[str, Any]]:
    connection = _connect(database_path)
    try:
        rows = connection.execute(
            """SELECT candidate_id, proposed_at, proposed_by, current_budget, candidate_budget, labelled_cases,
                      holdout_f1_current, holdout_f1_candidate, status, decided_by, decided_at, decision_reason
               FROM feedback_candidates ORDER BY candidate_id""").fetchall()
        return [dict(r) for r in rows]
    finally:
        connection.close()


def decide(database_path: Path, candidate_id: int, decision: str, decided_by: str, reason: str) -> dict[str, Any]:
    """Approve or reject a proposal. The approver must not be the proposer. Approval sets the alert budget."""
    if decision not in ("approve", "reject"):
        raise FeedbackError("decision must be approve or reject")
    connection = _connect(database_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT * FROM feedback_candidates WHERE candidate_id = ?", (candidate_id,)).fetchone()
            if row is None:
                raise FeedbackError("unknown candidate")
            if row["status"] in TERMINAL:
                raise FeedbackError("candidate already decided")
            if decided_by == row["proposed_by"]:
                raise FeedbackError("the proposer cannot decide their own candidate")
            status = "approved" if decision == "approve" else "rejected"
            connection.execute(
                """UPDATE feedback_candidates SET status = ?, decided_by = ?, decided_at = ?, decision_reason = ?
                   WHERE candidate_id = ?""",
                (status, decided_by, _now(), reason, candidate_id),
            )
            if status == "approved":
                connection.execute(
                    """INSERT INTO feedback_settings (key, value, updated_by, updated_at)
                       VALUES ('alert_budget', ?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                       updated_by = excluded.updated_by, updated_at = excluded.updated_at""",
                    (str(row["candidate_budget"]), decided_by, _now()),
                )
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        return {"candidate_id": candidate_id, "status": status, "active_alert_budget": current_budget(connection)}
    finally:
        connection.close()
