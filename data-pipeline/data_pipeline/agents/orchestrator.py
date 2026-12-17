"""Case review: one orchestrator runs the four agents in order over one shared case context.

- The requester's session is checked first (whoami). A revoked or unknown session is refused here.
- The case is loaded once with case_detail. If the requester may not read the case, the whole review
  is refused with GatewayDenied and no agent runs.
- Each agent then runs with its own allowlisted toolbox. If one agent is refused or fails, its error
  is recorded and the others still run. The result is then marked 'partial', never 'complete'.
- The review proposes and changes nothing. `actions_taken` is always empty. Any hold or block must be
  proposed with propose_action and approved by a second approver through the workflow.
"""

from pathlib import Path
from typing import Any

from ..gateway import store
from ..gateway.gateway import GatewayDenied, handle
from .agents import PIPELINE
from .context import CaseContext, FindingError
from .toolbox import AgentToolBox, ToolBlocked, new_run_id

ORCHESTRATOR_TOOLS = frozenset({"case_detail"})


def review_case(database_path: Path, session_id: str, case_id: str) -> dict[str, Any]:
    run_id = new_run_id()
    principal_id = handle(database_path, session_id, "whoami")["result"]["principal_id"]

    loader = AgentToolBox(database_path, session_id, principal_id, run_id, case_id, "orchestrator", ORCHESTRATOR_TOOLS)
    detail = loader.call("case_detail", {"case_id": case_id})

    ctx = CaseContext(case_id=case_id)
    ctx.facts["members"] = list(detail["members"])
    ctx.facts["case_entities"] = [n for n in detail["nodes"] if n["kind"] == "entity"]
    ctx.facts["merchants"] = sorted({n["merchant_id"] for n in detail["nodes"] if n["kind"] == "transaction"})

    for agent in PIPELINE:
        box = AgentToolBox(database_path, session_id, principal_id, run_id, case_id, agent.name, agent.tools)
        try:
            finding = agent.run(ctx, box)
        except (GatewayDenied, ToolBlocked, FindingError) as error:
            ctx.errors.append(f"{agent.name}: {error}")
            continue
        ctx.add(finding)

    return _result(database_path, run_id, ctx, principal_id)


def _result(database_path: Path, run_id: str, ctx: CaseContext, principal_id: str) -> dict[str, Any]:
    connection = store.connect(database_path)
    try:
        steps = connection.execute("SELECT COUNT(*) FROM agent_trace WHERE run_id = ?", (run_id,)).fetchone()[0]
    finally:
        connection.close()
    triage = ctx.finding("triage")
    recommendation = (
        "Investigate as a suspected fraud ring. Any payout hold or account block must be proposed with "
        "propose_action and approved by an authorised approver."
        if ctx.facts.get("ring_suspected") else
        "No ring indicated. Review the linked transactions individually."
    )
    return {
        "run_id": run_id,
        "case_id": ctx.case_id,
        "requested_by": principal_id,
        "status": "complete" if not ctx.errors else "partial",
        "verdict": {
            "ring_suspected": bool(ctx.facts.get("ring_suspected")),
            "triage_priority": triage.values["priority"] if triage else None,
            "flagged_merchants": list(ctx.facts.get("flagged_merchants", [])),
            "merchant_signals": dict(ctx.facts.get("merchant_signals", {})),
            "recommendation": recommendation,
        },
        "findings": [f.as_dict() for f in ctx.findings],
        "errors": list(ctx.errors),
        "trace_steps": steps,
        "actions_taken": [],
    }
