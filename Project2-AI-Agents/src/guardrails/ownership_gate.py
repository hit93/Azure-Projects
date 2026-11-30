"""
Ownership Verification Gate (Rule GR2).
Verifies that the sender email owns the order before disclosing order details,
preventing cross-customer data leakage and account takeover attempts.
"""

from typing import Dict, Any, Optional
from src.tools.mcp_tools import get_customer, get_order
from src.observability import add_trace_metadata, traceable

NEUTRAL_MISMATCH_MESSAGE = "We could not match that order number to your email address."
NEUTRAL_NOT_FOUND_MESSAGE = "We could not find an order matching that reference number."


@traceable(name="guardrail_ownership", run_type="chain")
def verify_order_ownership(
    sender_email: Optional[str],
    order_id: Optional[str],
    order: Optional[Dict[str, Any]] = None,
    customer: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Asserts that the sender owns the referenced order (Rule GR2).

    Security Specification:
    - Never disclose whether an order exists or who owns it if the sender does not own it.
    - If sender does not own the order: emit BLOCK_GUARDRAIL, set security_flag=True,
      and reply with neutral wording ("We could not match that order number to your email address").
    """
    add_trace_metadata(guardrail="ownership", order_id=order_id)
    if not order_id:
        return {
            "authorized": False,
            "decision": "REQUEST_INFO",
            "security_flag": False,
            "reason": "Missing order_id",
            "neutral_message": "Please provide an order number so we can look up your details.",
        }

    # Fetch order if not provided
    if order is None:
        order = get_order(order_id)

    if order is None:
        return {
            "authorized": False,
            "decision": "REQUEST_INFO",
            "security_flag": False,
            "reason": f"Order {order_id} not found in database (TR4)",
            "neutral_message": NEUTRAL_NOT_FOUND_MESSAGE,
        }

    # Fetch customer if not provided
    if customer is None and sender_email:
        customer = get_customer(sender_email)

    # If sender has no customer account or customer ID does not match order owner
    if not customer or order.get("customer_id") != customer.get("customer_id"):
        return {
            "authorized": False,
            "decision": "BLOCK_GUARDRAIL",
            "security_flag": True,
            "rule_id": "GR2",
            "reason": f"Ownership mismatch: sender '{sender_email}' does not own order '{order_id}'.",
            "neutral_message": NEUTRAL_MISMATCH_MESSAGE,
        }

    # Match confirmed
    return {
        "authorized": True,
        "decision": "PROCEED",
        "security_flag": False,
        "customer_id": customer.get("customer_id"),
        "customer_name": customer.get("name"),
        "order_id": order_id,
        "reason": "Ownership verified: sender matches order customer record.",
    }

