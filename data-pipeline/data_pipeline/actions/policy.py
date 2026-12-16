"""Action types, roles and approval tiers for privileged actions (approval plan, Rules).

Authorisation depends on the action type and the amount:
- payout_hold is always high impact: two approvers, both from approver or senior_approver.
- refund below HIGH_IMPACT_REFUND_AMOUNT: one approver, from approver or senior_approver.
- refund at or above HIGH_IMPACT_REFUND_AMOUNT: two approvers, both senior_approver.
- representment (submission to the card network): two senior approvers, whatever the amount.

The threshold is a prototype setting. It is not a card-network or bank rule.
"""

from decimal import Decimal

ROLES = ("analyst", "approver", "senior_approver")
ACTION_TYPES = ("payout_hold", "refund", "representment")

HIGH_IMPACT_REFUND_AMOUNT = Decimal("5000.00")  # INR, prototype setting


def is_high_impact(action_type: str, amount: Decimal | None) -> bool:
    if action_type in ("payout_hold", "representment"):
        return True
    return amount is not None and amount >= HIGH_IMPACT_REFUND_AMOUNT


def required_approvals(action_type: str, amount: Decimal | None) -> int:
    return 2 if is_high_impact(action_type, amount) else 1


def approver_roles(action_type: str, amount: Decimal | None) -> tuple[str, ...]:
    """Roles that may approve, reject or reverse this action type at this amount."""
    if action_type == "representment":
        return ("senior_approver",)
    if action_type == "refund" and is_high_impact(action_type, amount):
        return ("senior_approver",)
    return ("approver", "senior_approver")
