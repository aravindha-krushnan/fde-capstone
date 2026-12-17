"""Phase 8 checks: evaluation arithmetic on a fixed fixture, and scoring independence.

- Arithmetic: `budget_metrics` on a 10-row fixture where every count is worked out by hand.
- Independence: the scoring package imports no network or LLM client, and scoring runs
  with sockets disabled (a network attempt would fail the test).
"""

import ast
import shutil
import socket
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seed_copy import seed_copy  # noqa: E402
from data_pipeline.scoring.evaluate import budget_metrics
from data_pipeline.scoring.score import run_score

SCORING_DIR = Path(__file__).resolve().parents[1] / "data_pipeline" / "scoring"
FORBIDDEN_MODULES = {
    "socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "urllib3",
    "openai", "anthropic", "ollama", "langchain", "transformers", "llama_cpp",
}


class BudgetArithmeticTests(unittest.TestCase):
    # Ten transactions, scores 1.0, 0.9, ..., 0.1 in that order (T0 highest).
    # Fraud: T0, T1, T3, T6 -> 4 fraud in total.
    scores = {f"T{i}": round(1 - i / 10, 2) for i in range(10)}
    labels = {f"T{i}": 1 if i in (0, 1, 3, 6) else 0 for i in range(10)}

    def test_ten_percent_budget_flags_one_row(self):
        entry, flagged = budget_metrics(self.scores, self.labels, 0.10)
        self.assertEqual(flagged, {"T0"})
        self.assertEqual(entry["alerts"], 1)
        self.assertEqual(entry["fraud_caught"], 1)
        self.assertEqual(entry["precision"], 1.0)
        self.assertEqual(entry["recall"], 0.25)  # 1 of 4

    def test_thirty_percent_budget(self):
        # Top 3 are T0, T1, T2. Fraud caught: T0, T1 -> 2.
        entry, _ = budget_metrics(self.scores, self.labels, 0.30)
        self.assertEqual(entry["alerts"], 3)
        self.assertEqual(entry["fraud_caught"], 2)
        self.assertEqual(entry["precision"], round(2 / 3, 4))  # 0.6667
        self.assertEqual(entry["recall"], 0.5)  # 2 of 4

    def test_half_budget(self):
        # Top 5 are T0..T4. Fraud caught: T0, T1, T3 -> 3.
        entry, _ = budget_metrics(self.scores, self.labels, 0.50)
        self.assertEqual(entry["alerts"], 5)
        self.assertEqual(entry["fraud_caught"], 3)
        self.assertEqual(entry["precision"], 0.6)
        self.assertEqual(entry["recall"], 0.75)

    def test_zero_budget_has_no_division_error(self):
        entry, flagged = budget_metrics(self.scores, self.labels, 0.0)
        self.assertEqual(flagged, set())
        self.assertEqual(entry["alerts"], 0)
        self.assertEqual(entry["precision"], 0.0)
        self.assertEqual(entry["recall"], 0.0)

    def test_split_with_no_fraud_has_zero_recall(self):
        labels = {t: 0 for t in self.scores}
        entry, _ = budget_metrics(self.scores, labels, 0.30)
        self.assertEqual(entry["fraud_caught"], 0)
        self.assertEqual(entry["recall"], 0.0)
        self.assertEqual(entry["precision"], 0.0)


class IndependenceTests(unittest.TestCase):
    def test_scoring_package_imports_no_network_or_llm_client(self):
        offenders = []
        for path in sorted(SCORING_DIR.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    names = [node.module]
                for name in names:
                    if name.split(".")[0] in FORBIDDEN_MODULES:
                        offenders.append(f"{path.name}: {name}")
        self.assertEqual(offenders, [])

    def test_scoring_runs_with_sockets_disabled(self):
        temp = Path(tempfile.mkdtemp())
        try:
            db = seed_copy(temp)
            connection = sqlite3.connect(db)
            connection.execute("DROP TABLE IF EXISTS scores")
            connection.commit()
            connection.close()

            def refuse(*args, **kwargs):
                raise AssertionError("network access attempted during scoring")

            with mock.patch.object(socket.socket, "connect", refuse), \
                 mock.patch.object(socket, "create_connection", refuse), \
                 mock.patch.object(socket, "getaddrinfo", refuse):
                result = run_score(db)
            self.assertEqual(result["rows_scored"], 1000)
        finally:
            shutil.rmtree(temp)


if __name__ == "__main__":
    unittest.main()
