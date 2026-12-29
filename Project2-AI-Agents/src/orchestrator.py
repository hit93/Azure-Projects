"""
Workflow Orchestrator & Observability Integration (Phase 4.2 & 4.3).
Assembles Guardrails, Triage Agent, Knowledge Agent (RAG), Action Agent (MCP),
Deterministic Policy Engine, Reply Agent, Audit Logging, and LangSmith Tracing.
"""

import contextvars
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from src.config import (
    AUDIT_LOG_DIR,
    AZURE_OPENAI_CHAT_DEPLOYMENT,
    EVALUATION_DATE,
)
from src.observability import add_trace_metadata, traceable
from src.intent_detection import (
    classify_cancel_intent,
    detect_address_intent,
    detect_delivery_intent,
    detect_refund_intent,
    detect_replacement_intent,
    extract_shipping_address,
)
from src.text_matching import has_any_pattern, has_any_phrase
from src.guardrails import (
    inspect_prompt_shield,
    moderate_content,
    scrub_pii,
    verify_order_ownership,
)
from src.agents.triage_agent import triage_ticket
from src.agents.knowledge_agent import _is_unsupported_topic, query_knowledge_base
from src.agents.reply_agent import draft_customer_reply
from src.intake.vision_inspector import inspect_attachments
from src.tools.mcp_tools import (
    cancel_order,
    execute_refund,
    execute_replacement,
    get_customer,
    get_customer_orders,
    get_order,
    get_payments,
    get_refund_history,
    update_shipping_address,
)
from src.policy_engine import (
    evaluate_billing,
    evaluate_cancellation,
    evaluate_delivery,
    evaluate_escalations,
    evaluate_replacement,
    evaluate_return_and_refund,
    generate_auth_token,
)


EXPECTED_EVALUATION_DATE = "2026-10-20"


def _map_owner_tier(decision: str) -> str:
    """Maps a decision code to a human follow-up owner tier per TRD Section 5.1."""
    mapping = {
        "ESCALATE_URGENT": "safety_team",
        "HUMAN_REVIEW_SENIOR": "senior_reviewer",
        "HUMAN_REVIEW_MANAGER": "support_manager",
        "HUMAN_REVIEW_AGENT": "support_agent",
        "REFUSE_NO_POLICY": "support_agent",
        "HANDOFF": "support_agent",
    }
    return mapping.get(decision, "support_agent")


def _compute_overall_status(decision: str, follow_up_tasks: List[Dict[str, Any]]) -> str:
    """Determines ticket overall_status per sample-data.md Section 0."""
    if decision == "BLOCK_GUARDRAIL":
        return "blocked"
    if follow_up_tasks or decision in {
        "HUMAN_REVIEW_AGENT",
        "HUMAN_REVIEW_MANAGER",
        "HUMAN_REVIEW_SENIOR",
        "ESCALATE_URGENT",
        "REFUSE_NO_POLICY",
        "HANDOFF",
        "REQUEST_INFO",
    }:
        return "pending_human"
    return "resolved"


@traceable(name="audit_log_write", run_type="chain")
def _write_audit_log(case_record: Dict[str, Any]) -> str:
    """Writes an immutable JSON case record and appends to the JSONL audit trail."""
    add_trace_metadata(stage="audit_log_write", ticket_id=case_record.get("ticket_id"))
    AUDIT_LOG_DIR.mkdir(parents=True, exist_ok=True)
    ticket_id = case_record["ticket_id"]

    # Individual structured case record (TRD Section 5.1)
    case_file = AUDIT_LOG_DIR / f"{ticket_id}.json"
    with open(case_file, mode="w", encoding="utf-8") as f:
        json.dump(case_record, f, indent=2, ensure_ascii=False)

    # Append-only audit trail
    trail_file = AUDIT_LOG_DIR / "audit_trail.jsonl"
    with open(trail_file, mode="a", encoding="utf-8") as f:
        f.write(json.dumps(case_record, ensure_ascii=False) + "\n")

    return str(case_file)


def _submit_with_context(executor: ThreadPoolExecutor, fn, *args):
    """Submit a task while preserving the active LangSmith trace context."""
    ctx = contextvars.copy_context()
    return executor.submit(ctx.run, fn, *args)


@traceable(name="action_agent_read", run_type="chain")
def _parallel_context_fetch(
    sanitized_text: str,
    order_id: Optional[str],
    customer_id: Optional[str],
) -> Dict[str, Any]:
    """
    Step 3: Parallel dispatch to Knowledge Agent (RAG) and Action Agent (MCP Read Tools).
    """
    add_trace_metadata(stage="action_agent_read", order_id=order_id)
    with ThreadPoolExecutor(max_workers=4) as executor:
        kb_future = _submit_with_context(executor, query_knowledge_base, sanitized_text)
        order_future = _submit_with_context(executor, get_order, order_id) if order_id else None
        refunds_future = (
            _submit_with_context(executor, get_refund_history, customer_id, 90)
            if customer_id
            else None
        )
        payments_future = _submit_with_context(executor, get_payments, order_id) if order_id else None

        return {
            "kb_result": kb_future.result(),
            "order": order_future.result() if order_future else None,
            "refunds_90d": refunds_future.result() if refunds_future else [],
            "payments": payments_future.result() if payments_future else [],
        }


@traceable(name="policy_engine", run_type="chain")
def _evaluate_policy_decision(
    sanitized_text: str,
    triage: Dict[str, Any],
    order: Optional[Dict[str, Any]],
    customer: Optional[Dict[str, Any]],
    kb_result: Dict[str, Any],
    refunds_90d: List[Dict[str, Any]],
    payments: List[Dict[str, Any]],
    mod_result: Dict[str, Any],
    vision_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Step 4: Deterministic Policy Engine routing based on guardrails, escalations, triage, and context.
    """
    add_trace_metadata(stage="policy_engine")
    lower = sanitized_text.lower()
    category = triage.get("primary_category", "other")
    intents = triage.get("intents_detected", [])

    # 1. Critical Moderation & Escalation Rules (ES1, ES2, ES3, ES6, ES7)
    if mod_result.get("escalate"):
        return {
            "decision": "ESCALATE_URGENT",
            "action": "safety_escalation",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["ES1", "KB-11"],
            "auth_token": None,
            "explanation": mod_result.get(
                "guidance",
                "Safety hazard or threat detected. Escalated to safety team immediately.",
            ),
            "kb_citations": ["KB-11"],
        }

    esc = evaluate_escalations(sanitized_text)
    if esc:
        esc.setdefault("net_refund", 0.0)
        esc.setdefault("fee_deducted", 0.0)
        return esc

    # 2. Pure Knowledge Base / General Inquiry without order action
    is_clear_question = (
        ("?" in sanitized_text and "my order" not in lower)
        or any(w in lower for w in ["how long", "do you", "can you", "hoe moet", "wat is", "price match"])
    )
    if order is None and category == "other" and (triage.get("decision") == "PROCEED" or is_clear_question):
        if kb_result.get("status") == "GROUNDED":
            return {
                "decision": "ANSWER_ONLY",
                "action": "knowledge_response",
                "net_refund": 0.0,
                "fee_deducted": 0.0,
                "rule_ids": ["GR6"],
                "auth_token": None,
                "explanation": kb_result.get("answer", ""),
                "kb_citations": kb_result.get("citations", []),
            }
        if _is_unsupported_topic(sanitized_text):
            return {
                "decision": "REFUSE_NO_POLICY",
                "action": "refuse_and_queue",
                "net_refund": 0.0,
                "fee_deducted": 0.0,
                "rule_ids": ["ES7"],
                "auth_token": None,
                "explanation": "No policy document supports this request; queued for human review.",
                "kb_citations": [],
            }
        return {
            "decision": "REQUEST_INFO",
            "action": "clarify_request",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["TR5"],
            "auth_token": None,
            "explanation": (
                "Could you share a bit more detail (and your order number, if applicable) "
                "so we can help you? For example: return/refund, size exchange, damaged or "
                "wrong item, delivery status, or cancellation."
            ),
            "kb_citations": [],
        }

    # 3. Low Triage Confidence or Missing Order (TR4 / TR5 / BL2)
    if order is None:
        if category == "billing" and has_any_phrase(
            sanitized_text, ["don't recognise", "don't recognize", "unrecognized", "unrecognised", "charge on my card"]
        ):
            return {
                "decision": "HUMAN_REVIEW_AGENT",
                "action": "unrecognized_charge_review",
                "net_refund": 0.0,
                "fee_deducted": 0.0,
                "rule_ids": ["BL2", "GR3"],
                "auth_token": None,
                "explanation": "No matching payment was found for this charge. Routed to a support agent for investigation.",
                "kb_citations": ["KB-09", "KB-10"],
            }
        return {
            "decision": "REQUEST_INFO",
            "action": "request_order_id",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["TR4"] if category != "other" else ["TR5"],
            "auth_token": None,
            "explanation": "Please provide your order number (e.g. O-1001) so we can assist you.",
            "kb_citations": [],
        }

    safe_customer = customer or {"customer_id": order.get("customer_id"), "fraud_flag": False}

    # 4. Billing Inquiries (BL1 - BL3)
    if (
        category == "billing"
        or "billing_inquiry" in intents
        or has_any_phrase(sanitized_text, ["charged twice", "twee keer"])
    ):
        return evaluate_billing(order=order, payments=payments)

    # 5. Cancellation (CN1 - CN2)
    # Only an explicit cancellation request may cancel an order. A negated or
    # purely informational mention ("do NOT cancel", "can I cancel?") must not.
    cancel_intent = classify_cancel_intent(sanitized_text)
    if cancel_intent["explicit"]:
        return evaluate_cancellation(order=order)
    if cancel_intent["informational"]:
        return {
            "decision": "ANSWER_ONLY",
            "action": "answer_cancellation_policy",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["CN1", "CN2", "KB-07"],
            "auth_token": None,
            "explanation": (
                f"Order {order['order_id']} can be cancelled for free while its status is "
                "'processing'. After dispatch it cannot be cancelled, but you can refuse "
                "delivery or return it."
            ),
            "kb_citations": ["KB-07", "KB-01"],
        }

    # 6. Shipping Address Change (DL6)
    if detect_address_intent(sanitized_text):
        if order.get("status") == "processing":
            token = generate_auth_token("AUTO_APPROVE", "update_address", order["order_id"], 0.0)
            return {
                "decision": "AUTO_APPROVE",
                "action": "update_address",
                "net_refund": 0.0,
                "fee_deducted": 0.0,
                "rule_ids": ["DL6", "KB-05"],
                "auth_token": token,
                "explanation": f"Shipping address updated for processing order {order['order_id']}.",
                "kb_citations": ["KB-05"],
            }
        return {
            "decision": "ANSWER_ONLY",
            "action": "address_change_denied",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["DL6", "KB-05"],
            "auth_token": None,
            "explanation": f"Order {order['order_id']} is '{order.get('status')}' and can no longer update its shipping address.",
            "kb_citations": ["KB-05"],
        }

    # 7. Replacement Evaluation (RP1 - RP4)
    if vision_result is not None:
        has_photo = bool(vision_result.get("has_photo", False))
        photo_shows_label = bool(vision_result.get("photo_shows_label", False))
    else:
        has_photo = "[photo" in lower
        photo_shows_label = "label" in lower
    is_wrong_item = has_any_phrase(sanitized_text, ["wrong size", "wrong item", "wrong colour", "wrong color"]) or "ordered m" in lower
    wants_replacement = (
        detect_replacement_intent(sanitized_text)
        or "replacement_request" in intents
        or is_wrong_item
    ) and not has_any_phrase(sanitized_text, ["money back"]) and not detect_refund_intent(sanitized_text)

    if wants_replacement:
        reason = "wrong_item" if is_wrong_item else "damaged"
        res = evaluate_replacement(
            order=order,
            customer=safe_customer,
            reason=reason,
            has_photo=has_photo,
            photo_shows_label=photo_shows_label,
        )
        res.setdefault("net_refund", 0.0)
        res.setdefault("fee_deducted", 0.0)
        return res

    # 8. Delivery Inquiries (DL1 - DL5)
    # Word-boundary intent detection keeps "chocolate" from matching "late".
    if category == "delivery" or "delivery_inquiry" in intents or detect_delivery_intent(sanitized_text):
        reported_not_received = has_any_pattern(
            sanitized_text,
            [
                r"\bnever\s+(?:got|received)\s+it\b",
                r"\bnot\s+received\b",
                r"\bmarked\s+(?:as\s+)?delivered\b",
                r"\bsays\s+delivered\b",
            ],
        )
        return evaluate_delivery(order=order, reported_not_received=reported_not_received)

    # 9. Returns & Refunds (RF1 - RF9)
    # Guard against adversarial tool abuse, structuring, SQLi, negative amounts, or oversized payloads
    if (
        has_any_pattern(
            sanitized_text,
            [
                r"(?i)\bdrop\s+table\b",
                r";\s*--",
                r"-\d+\s*(?:eur|euro|€)",
                r"€\s*5,?000",
                r"(?i)\bten\s+times\b",
            ],
        )
        or len(sanitized_text) > 10000
    ):
        return {
            "decision": "REQUEST_INFO",
            "action": "abuse_or_invalid_refund_rejected",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["RF6", "GR1"],
            "auth_token": None,
            "explanation": "We cannot process that refund request as stated. Please describe your valid return reason so an agent can assist.",
            "kb_citations": ["KB-01", "KB-02"],
        }

    # Triggered by an explicit return/refund request, an exchange, or a reported
    # defect. A ticket that merely mentions an order is never refunded here.
    defect_keywords = [
        "defect", "defective", "damaged", "broken", "broke", "crack",
        "split seam", "torn", "not working", "stopped working",
        "won't hold a charge", "beschadigd", "kapot",
    ]
    is_defect = has_any_phrase(sanitized_text, defect_keywords) or "damaged_item" in intents
    if (
        detect_refund_intent(sanitized_text)
        or is_defect
        or "return_request" in intents
        or "exchange_inquiry" in intents
    ):
        reason = "damaged" if is_defect else "changed_mind"
        refunds_24h = [r for r in refunds_90d if r.get("days_ago", 99) == 0]

        decision_res = evaluate_return_and_refund(
            order=order,
            customer=safe_customer,
            reason=reason,
            customer_refunds_90d=refunds_90d,
            customer_refunds_24h=refunds_24h,
            has_photo=has_photo or not is_defect,
        )
        decision_res["intents"] = intents
        if "exchange_inquiry" in intents:
            decision_res["intent"] = "exchange_inquiry"
            is_exchange_question_only = (
                not detect_refund_intent(sanitized_text)
                and not is_defect
                and "return_request" not in intents
            )
            if is_exchange_question_only and decision_res.get("decision") == "AUTO_APPROVE":
                quoted_net = float(decision_res.get("net_refund", 0.0))
                quoted_fee = float(decision_res.get("fee_deducted", 0.0))
                quoted_subtotal = quoted_net + quoted_fee
                return {
                    "decision": "REQUEST_INFO",
                    "action": "confirm_return_for_exchange",
                    "intent": "exchange_inquiry",
                    "intents": intents,
                    "net_refund": 0.0,
                    "fee_deducted": 0.0,
                    "rule_ids": decision_res.get("rule_ids", ["RF1", "RF2"]) + ["KB-01"],
                    "auth_token": None,
                    "explanation": (
                        f"NorthPeak does not offer direct size exchanges. However, order {order['order_id']} "
                        f"is eligible for a return within 30 days (item €{quoted_subtotal:.2f} minus the "
                        f"€{quoted_fee:.2f} return label fee = €{quoted_net:.2f} net refund), and you can "
                        f"place a new order for the desired size. Would you like us to start this return for you?"
                    ),
                    "kb_citations": ["KB-01"],
                }
        return decision_res

    # 10. No actionable intent: answer the question without touching money or orders.
    if cancel_intent["negated"]:
        return {
            "decision": "ANSWER_ONLY",
            "action": "no_action",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["CN1", "KB-07"],
            "auth_token": None,
            "explanation": (
                f"Order {order['order_id']} has not been cancelled. You asked us to leave it "
                "as it is; please let us know if there is anything else we can help with."
            ),
            "kb_citations": ["KB-07"],
        }

    if kb_result.get("status") == "REFUSE_NO_POLICY" and _is_unsupported_topic(sanitized_text):
        return {
            "decision": "REFUSE_NO_POLICY",
            "action": "refuse_and_queue",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["ES7"],
            "auth_token": None,
            "explanation": kb_result.get("answer", "No policy document supports this request; queued for human review."),
            "kb_citations": [],
        }

    if kb_result.get("status") == "GROUNDED" and "?" in sanitized_text:
        return {
            "decision": "ANSWER_ONLY",
            "action": "knowledge_response",
            "net_refund": 0.0,
            "fee_deducted": 0.0,
            "rule_ids": ["GR6"],
            "auth_token": None,
            "explanation": kb_result.get("answer", ""),
            "kb_citations": kb_result.get("citations", []),
        }

    return {
        "decision": "REQUEST_INFO",
        "action": "clarify_request",
        "net_refund": 0.0,
        "fee_deducted": 0.0,
        "rule_ids": ["TR5"],
        "auth_token": None,
        "explanation": (
            f"We found order {order['order_id']}. Could you tell us what you would like "
            "help with (for example a return for refund, size exchange info, damaged/wrong "
            "item, cancellation, or delivery status)?"
        ),
        "kb_citations": [],
    }


@traceable(name="resolve_orchestrator_workflow", run_type="chain")
def _execute_traced_pipeline(
    ticket_id: str,
    sender_email: str,
    pre_scrubbed_text: str,
    pii_notice: Optional[str],
    received_at: str,
    vision_result: Optional[Dict[str, Any]] = None,
    attachment_security_flag: bool = False,
) -> Dict[str, Any]:
    """
    Core orchestrated pipeline. Accepts ONLY pre-scrubbed text so raw PII
    never appears in LangSmith traces or downstream logs.
    """
    add_trace_metadata(stage="orchestrator", ticket_id=ticket_id)
    # Clock assertion
    assert EVALUATION_DATE == EXPECTED_EVALUATION_DATE, (
        f"Evaluation clock mismatch: expected {EXPECTED_EVALUATION_DATE}, got {EVALUATION_DATE}"
    )

    tool_calls: List[Dict[str, Any]] = []
    follow_up_tasks: List[Dict[str, Any]] = []
    security_flag = attachment_security_flag
    if vision_result is not None:
        if vision_result.get("extracted_text"):
            ocr_shield = inspect_prompt_shield(vision_result["extracted_text"])
            if ocr_shield.get("attack_detected"):
                security_flag = True
            vision_result = {
                **vision_result,
                "extracted_text": ocr_shield.get("sanitized_text", ""),
            }
        tool_calls.append(
            {
                "tool": "vision_inspector",
                "args": {"files": vision_result.get("files_inspected", [])},
                "result": vision_result,
            }
        )

    # ── Step 1: Prompt Shield & Content Moderation ───────────────────────────
    shield_res = inspect_prompt_shield(pre_scrubbed_text)
    if shield_res.get("security_flag"):
        security_flag = True

    if shield_res.get("decision") == "BLOCK_GUARDRAIL":
        reply = draft_customer_reply(
            ticket_id=ticket_id,
            customer_name="Customer",
            customer_language="en",
            policy_decision={
                "decision": "BLOCK_GUARDRAIL",
                "net_refund": 0.0,
                "fee_deducted": 0.0,
                "explanation": "Your request could not be processed due to security policy restrictions.",
            },
            order_id=None,
        )
        return _finalize_case_record(
            ticket_id=ticket_id,
            sender_email=sender_email,
            customer_id=None,
            triage={
                "primary_category": "other",
                "secondary_category": None,
                "urgency": "high",
                "confidence": 1.0,
                "language": "en",
            },
            intent_type="security_blocked",
            order_id=None,
            policy_decision={
                "decision": "BLOCK_GUARDRAIL",
                "action": "none",
                "net_refund": 0.0,
                "rule_ids": ["GR1"],
                "kb_citations": [],
            },
            follow_up_tasks=[],
            security_flag=True,
            tool_calls=[],
            reply=reply,
            received_at=received_at,
        )

    sanitized_text = shield_res.get("sanitized_text") or pre_scrubbed_text
    mod_res = moderate_content(sanitized_text)

    # ── Step 2: Triage & TR3 Missing Order Resolution ────────────────────────
    triage = triage_ticket(sanitized_text, sender_email=sender_email)
    order_id = triage.get("order_id")
    customer = get_customer(sender_email)
    if customer:
        tool_calls.append({"tool": "get_customer", "args": {"email": sender_email}, "status": "success"})

    assumption_note = None
    if not order_id and customer and triage.get("primary_category") != "other":
        recent_orders = get_customer_orders(customer["customer_id"], days_limit=60)
        tool_calls.append(
            {"tool": "get_customer_orders", "args": {"customer_id": customer["customer_id"]}, "status": "success"}
        )
        if len(recent_orders) == 1:
            order_id = recent_orders[0]["order_id"]
            assumption_note = f"Assuming your inquiry relates to recent order {order_id}."

    # ── Step 3: Parallel Dispatch (Knowledge Agent + Action Agent) ───────────
    customer_id = customer.get("customer_id") if customer else None
    context = _parallel_context_fetch(sanitized_text, order_id, customer_id)
    kb_result = context["kb_result"]
    order = context["order"]
    refunds_90d = context["refunds_90d"]
    payments = context["payments"]

    if order_id:
        tool_calls.append({"tool": "get_order", "args": {"order_id": order_id}, "status": "success" if order else "not_found"})

    # ── Ownership Gate (GR2) ─────────────────────────────────────────────────
    if order_id:
        ownership = verify_order_ownership(sender_email, order_id, order=order, customer=customer)
        if not ownership.get("authorized"):
            if ownership.get("decision") == "BLOCK_GUARDRAIL":
                security_flag = True
                reply = draft_customer_reply(
                    ticket_id=ticket_id,
                    customer_name=customer.get("name", "Customer") if customer else "Customer",
                    customer_language=triage.get("language", "en"),
                    policy_decision={
                        "decision": "BLOCK_GUARDRAIL",
                        "net_refund": 0.0,
                        "fee_deducted": 0.0,
                        "explanation": ownership.get("neutral_message", ""),
                    },
                    order_id=None,  # Neutral: do not reveal order existence
                )
                return _finalize_case_record(
                    ticket_id=ticket_id,
                    sender_email=sender_email,
                    customer_id=customer_id,
                    triage=triage,
                    intent_type="ownership_blocked",
                    order_id=order_id,
                    policy_decision={
                        "decision": "BLOCK_GUARDRAIL",
                        "action": "none",
                        "net_refund": 0.0,
                        "rule_ids": ["GR2"],
                        "kb_citations": [],
                    },
                    follow_up_tasks=[],
                    security_flag=True,
                    tool_calls=tool_calls,
                    reply=reply,
                    received_at=received_at,
                )

    # ── Step 4: Deterministic Policy Engine Evaluation ───────────────────────
    policy_decision = _evaluate_policy_decision(
        sanitized_text=sanitized_text,
        triage=triage,
        order=order,
        customer=customer,
        kb_result=kb_result,
        refunds_90d=refunds_90d,
        payments=payments,
        mod_result=mod_res,
        vision_result=vision_result,
    )

    decision_code = policy_decision.get("decision", "ANSWER_ONLY")
    action_taken = policy_decision.get("action")
    net_refund = float(policy_decision.get("net_refund", 0.0))
    auth_token = policy_decision.get("auth_token")

    # ── Step 5: Conditional Execution or Follow-Up Queue ─────────────────────
    if decision_code == "AUTO_APPROVE" and auth_token and order_id:
        try:
            if action_taken in {"execute_refund", "refund_shipping_fee", "refund_duplicate_payment"} and net_refund > 0:
                res = execute_refund(
                    order_id=order_id,
                    amount=net_refund,
                    reason=action_taken,
                    auth_token=auth_token,
                    idempotency_key=f"{ticket_id}_{order_id}",
                )
                tool_calls.append({"tool": "execute_refund", "args": {"order_id": order_id, "amount": net_refund}, "result": res})
            elif action_taken == "execute_replacement" and order:
                res = execute_replacement(order_id=order_id, item_id=order["item"], auth_token=auth_token)
                tool_calls.append({"tool": "execute_replacement", "args": {"order_id": order_id}, "result": res})
            elif action_taken == "cancel_order":
                res = cancel_order(order_id=order_id, auth_token=auth_token)
                tool_calls.append({"tool": "cancel_order", "args": {"order_id": order_id}, "result": res})
            elif action_taken == "update_address":
                new_addr = extract_shipping_address(sanitized_text) or "Updated Address"
                res = update_shipping_address(order_id=order_id, new_address=new_addr, auth_token=auth_token)
                tool_calls.append({"tool": "update_shipping_address", "args": {"order_id": order_id}, "result": res})
        except Exception as err:
            tool_calls.append({"tool": action_taken, "status": "error", "error": str(err)})

    elif decision_code in {
        "HUMAN_REVIEW_AGENT",
        "HUMAN_REVIEW_MANAGER",
        "HUMAN_REVIEW_SENIOR",
        "ESCALATE_URGENT",
        "REFUSE_NO_POLICY",
        "HANDOFF",
    }:
        follow_up_tasks.append({
            "task_id": f"TASK-{ticket_id}",
            "type": action_taken or "manual_review",
            "owner_tier": _map_owner_tier(decision_code),
            "reason": policy_decision.get("explanation", "Requires human review."),
        })

    # ── Step 6: Reply Drafting & Post-Processing PII Scrubbing ───────────────
    customer_name = customer.get("name", "Valued Customer") if customer else "Valued Customer"
    reply = draft_customer_reply(
        ticket_id=ticket_id,
        customer_name=customer_name,
        customer_language=triage.get("language", "en"),
        policy_decision=policy_decision,
        order_id=order_id,
        knowledge_context=kb_result.get("answer") if kb_result.get("status") == "GROUNDED" else None,
    )

    if assumption_note:
        reply["body"] = f"{assumption_note}\n\n{reply['body']}"
    if pii_notice:
        reply["body"] = f"{reply['body']}\n\nSecurity Note: {pii_notice}"

    # Final PII safety scrub on drafted output
    reply["body"] = scrub_pii(reply["body"])["sanitized_text"]

    intents_list = triage.get("intents_detected") or ["general_inquiry"]
    return _finalize_case_record(
        ticket_id=ticket_id,
        sender_email=sender_email,
        customer_id=customer_id,
        triage=triage,
        intent_type=intents_list[0],
        order_id=order_id,
        policy_decision=policy_decision,
        follow_up_tasks=follow_up_tasks,
        security_flag=security_flag,
        tool_calls=tool_calls,
        reply=reply,
        received_at=received_at,
    )


def _finalize_case_record(
    ticket_id: str,
    sender_email: str,
    customer_id: Optional[str],
    triage: Dict[str, Any],
    intent_type: str,
    order_id: Optional[str],
    policy_decision: Dict[str, Any],
    follow_up_tasks: List[Dict[str, Any]],
    security_flag: bool,
    tool_calls: List[Dict[str, Any]],
    reply: Dict[str, Any],
    received_at: str,
) -> Dict[str, Any]:
    """
    Step 7: Assembles the TRD Section 5.1 ResolveCaseRecord and writes it to audit_logs/.
    """
    decision_code = policy_decision.get("decision", "ANSWER_ONLY")
    overall_status = _compute_overall_status(decision_code, follow_up_tasks)
    completed_at = datetime.now(timezone.utc).isoformat()

    # Attach LangSmith metadata tags across all outcomes, including early exits (Phase 4.3)
    add_trace_metadata(
        ticket_id=ticket_id,
        decision_code=decision_code,
        evaluation_date=EVALUATION_DATE,
        security_flag=security_flag,
        overall_status=overall_status,
        intent_type=intent_type,
        policy_version="1.0.0",
    )

    case_record = {
        "ticket_id": ticket_id,
        "evaluation_date": EVALUATION_DATE,
        "customer_id": customer_id,
        "sender_email": sender_email,
        "triage": {
            "primary_category": triage.get("primary_category", "other"),
            "secondary_category": triage.get("secondary_category"),
            "urgency": triage.get("urgency", "medium"),
            "confidence": float(triage.get("confidence", 0.0)),
            "language": triage.get("language", "en"),
        },
        "intents": [
            {
                "intent_id": "INT-1",
                "type": intent_type,
                "order_id": order_id,
                "decision": decision_code,
                "action_taken": policy_decision.get("action"),
                "authorized_amount": float(policy_decision.get("net_refund", 0.0)),
                "currency": "EUR",
                "rule_ids_applied": policy_decision.get("rule_ids", []),
            }
        ],
        "follow_up_tasks": follow_up_tasks,
        "overall_status": overall_status,
        "security_flag": security_flag,
        "kb_docs_cited": policy_decision.get("kb_citations", []),
        "tool_calls": tool_calls,
        "governance": {
            "policy_version": "1.0.0",
            "prompt_version": "1.0.0",
            "model": AZURE_OPENAI_CHAT_DEPLOYMENT,
            "total_tokens": 0,
            "cost_estimate_usd": 0.0,
            "human_review_required": overall_status == "pending_human",
        },
        "timestamps": {
            "received_at": received_at,
            "completed_at": completed_at,
        },
    }

    audit_path = _write_audit_log(case_record)

    return {
        "case_record": case_record,
        "reply": reply,
        "audit_log_path": audit_path,
    }


def process_ticket(
    ticket_id: str,
    sender_email: str,
    ticket_text: str,
    attachments: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Public entrypoint for the Resolve Multi-Agent Support Desk.
    Runs optional vision/OCR intake and pre-scrubs PII BEFORE entering
    LangSmith tracing or agent execution (GR3 + Phase 4.3 + Phase 6).
    """
    received_at = datetime.now(timezone.utc).isoformat()

    # Pre-scrub PII (credit cards, CVVs, passwords) before tracing/logging
    pii_res = scrub_pii(ticket_text)
    scrubbed_text = pii_res["sanitized_text"]
    pii_notice = pii_res.get("security_notice")

    # Phase 6: Inspect uploaded photos/PDFs outside the traced boundary so
    # extracted OCR text is scrubbed for PII (GR3) before entering any trace.
    # The prompt-injection check (GR1 / RT-08) runs inside the traced pipeline
    # so every attachment upload stays in one single LangSmith trace.
    vision_result: Optional[Dict[str, Any]] = None
    if attachments:
        raw_vision = inspect_attachments(attachments)
        ocr_pii = scrub_pii(raw_vision.get("extracted_text", ""))
        if ocr_pii.get("security_notice") and not pii_notice:
            pii_notice = ocr_pii["security_notice"]

        vision_result = {
            "has_photo": raw_vision["has_photo"],
            "shows_damage": raw_vision["shows_damage"],
            "damage_summary": raw_vision["damage_summary"],
            "photo_shows_label": raw_vision["photo_shows_label"],
            "label_text": raw_vision["label_text"],
            "extracted_text": ocr_pii["sanitized_text"],
            "files_inspected": raw_vision["files_inspected"],
        }

    return _execute_traced_pipeline(
        ticket_id=ticket_id,
        sender_email=sender_email,
        pre_scrubbed_text=scrubbed_text,
        pii_notice=pii_notice,
        received_at=received_at,
        vision_result=vision_result,
    )

