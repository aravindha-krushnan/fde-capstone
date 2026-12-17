"""The only way an agent reaches data: the gateway, with the requester's session, through an allowlist.

- Every call goes through gateway.handle with the session of the analyst who asked for the review.
  An agent never has its own privileges, so a role that cannot read a case cannot read it through
  an agent either.
- Each agent has a fixed allowlist of read tools. A call outside the list is refused before it
  reaches the gateway. No agent is given a write tool (propose, approve, execute, reject, reverse).
- Every step is written to agent_trace: run, case, agent, tool and outcome. Arguments and results are
  not stored, so the trace cannot carry a card number or a customer identifier.
"""

import uuid
from pathlib import Path
from typing import Any

from ..gateway import store
from ..gateway.gateway import GatewayDenied, handle

TRACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_trace (
    trace_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    tool TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('allowed', 'denied', 'blocked')),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS agent_trace_no_update BEFORE UPDATE ON agent_trace
BEGIN
    SELECT RAISE(ABORT, 'agent trace is append-only');
END;
CREATE TRIGGER IF NOT EXISTS agent_trace_no_delete BEFORE DELETE ON agent_trace
BEGIN
    SELECT RAISE(ABORT, 'agent trace is append-only');
END;
"""

WRITE_TOOLS = frozenset({
    "propose_action", "approve_action", "reject_action", "execute_action", "reverse_action",
    "reveal_card_data", "unmask",
})


class ToolBlocked(PermissionError):
    """An agent asked for a tool it is not allowed to use. Refused before the gateway is reached."""


class AgentToolBox:
    def __init__(self, database_path: Path, session_id: str, principal_id: str, run_id: str,
                 case_id: str, agent: str, allowed: frozenset[str]) -> None:
        if allowed & WRITE_TOOLS:
            raise ValueError("agents are read-only: a write tool was allowed")
        self.database_path = database_path
        self.session_id = session_id
        self.principal_id = principal_id
        self.run_id = run_id
        self.case_id = case_id
        self.agent = agent
        self.allowed = allowed

    def call(self, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        if tool not in self.allowed:
            self._record(tool, "blocked", "tool not on this agent's allowlist")
            raise ToolBlocked(f"{self.agent} may not call {tool}")
        try:
            result = handle(self.database_path, self.session_id, tool, args or {})["result"]
        except GatewayDenied as error:
            self._record(tool, "denied", str(error))
            raise
        self._record(tool, "allowed", "ok")
        return result

    def _record(self, tool: str, outcome: str, reason: str) -> None:
        connection = store.connect(self.database_path)
        try:
            connection.executescript(TRACE_SCHEMA)
            connection.execute(
                """
                INSERT INTO agent_trace (run_id, case_id, principal_id, agent, tool, outcome, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
                """,
                (self.run_id, self.case_id, self.principal_id, self.agent, tool, outcome, reason),
            )
        finally:
            connection.close()


def new_run_id() -> str:
    return "run-" + uuid.uuid4().hex[:12]
