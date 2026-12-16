"""Who may see which chunks (retrieval plan, Phase 4).

Rules, enforced in the SQL WHERE clause that every search uses, never in the caller:
- analyst and support_agent: general chunks, any merchant.
- merchant_user: general chunks, and only the principal's own merchant. A request for another
  merchant's ID is refused, not narrowed (IDOR).
- investigator: general chunks, plus restricted chunks only when the entitlement 'restricted_notes'
  is held.
- Any other role is refused.

Denials are logged with the role and the reason only, never with identifiers or text.
"""

import logging
from dataclasses import dataclass, field

audit_log = logging.getLogger("data_pipeline.search.audit")

ROLES = ("analyst", "support_agent", "merchant_user", "investigator")
RESTRICTED_ENTITLEMENT = "restricted_notes"


class AccessDenied(PermissionError):
    """Raised when a principal may not run the requested search. Carries no data values."""


@dataclass(frozen=True)
class Principal:
    role: str
    merchant_id: str | None = None
    entitlements: frozenset[str] = field(default_factory=frozenset)


def _deny(principal: Principal, reason: str) -> AccessDenied:
    audit_log.warning("search access denied: role=%s reason=%s", principal.role, reason)
    return AccessDenied(reason)


def scope_clause(principal: Principal, requested_merchant: str | None = None) -> tuple[str, list[object]]:
    """SQL condition and parameters that limit results for this principal.

    Raises AccessDenied for an unknown role, a merchant user without a merchant, or a merchant
    user who asks for another merchant.
    """
    if principal.role not in ROLES:
        raise _deny(principal, "unknown role")

    visibility = ["general"]
    if principal.role == "investigator" and RESTRICTED_ENTITLEMENT in principal.entitlements:
        visibility.append("restricted")
    placeholders = ", ".join("?" for _ in visibility)
    clauses = [f"d.visibility IN ({placeholders})"]
    params: list[object] = list(visibility)

    if principal.role == "merchant_user":
        if not principal.merchant_id:
            raise _deny(principal, "merchant user has no merchant scope")
        if requested_merchant is not None and requested_merchant != principal.merchant_id:
            raise _deny(principal, "merchant user requested another merchant")
        clauses.append("d.merchant_id = ?")
        params.append(principal.merchant_id)

    return " AND ".join(clauses), params
