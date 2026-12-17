"""REST routes for the UI. Each route calls one gateway tool. The gateway does all access checks and audit.

A route lists where each argument comes from: path segments, query parameters, or a JSON body.
Writes are marked keyed: they need an Idempotency-Key header and replay the stored response (app.py).
Path values are passed as strings; ids the gateway expects as integers are converted here.
"""

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Route:
    method: str
    template: str                       # e.g. /v1/disputes/{dispute_id}
    tool: str                           # gateway tool name
    path_args: tuple[str, ...] = ()     # path segments that become arguments (same name)
    query_args: dict[str, str] = field(default_factory=dict)  # query parameter -> argument name
    int_args: tuple[str, ...] = ()      # arguments the gateway expects as integers
    body: bool = False                  # the JSON body is merged into the arguments
    keyed: bool = False                 # a write: needs Idempotency-Key

    @property
    def pattern(self) -> re.Pattern:
        regex = re.escape(self.template)
        for name in self.path_args:
            regex = regex.replace(re.escape("{" + name + "}"), f"(?P<{name}>[^/]+)")
        return re.compile("^" + regex + "$")


ROUTES: tuple[Route, ...] = (
    # Transactions and devices
    Route("GET", "/v1/transactions/{txn_id}", "lookup_transaction", path_args=("txn_id",)),
    Route("GET", "/v1/transactions/{txn_id}/score", "transaction_score", path_args=("txn_id",)),
    Route("GET", "/v1/devices/{device_id}/history", "device_history", path_args=("device_id",)),

    # Merchants (the literal "risk" route must come before the merchant id route)
    Route("GET", "/v1/merchants/risk", "merchant_risk"),
    Route("GET", "/v1/merchants/{merchant_id}", "merchant_profile", path_args=("merchant_id",)),
    Route("GET", "/v1/merchants/{merchant_id}/risk", "merchant_risk", path_args=("merchant_id",)),

    # Disputes and representment
    Route("GET", "/v1/disputes/{dispute_id}", "get_dispute", path_args=("dispute_id",)),
    Route("GET", "/v1/disputes/{dispute_id}/evidence", "dispute_evidence", path_args=("dispute_id",)),
    Route("POST", "/v1/disputes/{dispute_id}/draft", "draft_dispute", path_args=("dispute_id",), keyed=True),

    # Search over authorised documents
    Route("GET", "/v1/search", "search_documents",
          query_args={"q": "query", "merchant": "merchant", "reason_code": "reason", "k": "k"}),

    # Cases: agent review and analyst decision
    Route("POST", "/v1/cases/{case_id}/review", "review_case", path_args=("case_id",), keyed=True),
    Route("POST", "/v1/cases/{case_id}/decision", "decide_case", path_args=("case_id",), body=True, keyed=True),

    # Operations and model monitoring
    Route("GET", "/v1/ops/metrics", "ops_metrics"),
    Route("POST", "/v1/drift/check", "model_drift"),

    # Feedback loop: analyst labels, candidate alert budgets, approval
    Route("GET", "/v1/feedback/summary", "feedback_summary"),
    Route("GET", "/v1/feedback/proposals", "list_threshold_candidates"),
    Route("POST", "/v1/feedback/proposals", "propose_threshold", keyed=True),
    Route("POST", "/v1/feedback/proposals/{candidate_id}/decision", "decide_threshold",
          path_args=("candidate_id",), int_args=("candidate_id",), body=True, keyed=True),
)


def match(method: str, path: str) -> tuple[Route | None, dict[str, str], bool]:
    """Return (route, path values, path_matched). route is None when nothing matches the method and path.

    path_matched is True when some route has this path but not this method, so the caller can answer 405."""
    path_matched = False
    for route in ROUTES:
        found = route.pattern.match(path)
        if not found:
            continue
        if route.method == method:
            return route, found.groupdict(), True
        path_matched = True
    return None, {}, path_matched
