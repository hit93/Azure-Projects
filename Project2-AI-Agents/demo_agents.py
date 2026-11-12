"""
Interactive Agent Playground for Phase 4 Guarded Multi-Agent Orchestrator.
Runs any custom customer ticket through the complete Resolve pipeline:
1. Guardrails (PII Scrubbing, Prompt Shield, Content Moderation, Ownership Gate)
2. Triage Agent & Missing Order Resolution (TR3)
3. Parallel Knowledge Agent (RAG) + Action Agent (MCP Read)
4. Deterministic Policy Engine & Conditional Tool Execution
5. Reply Agent (OP1-OP5) & Immutable Audit Logging (TRD Section 5.1)
"""

import argparse
import json
import sys

from src.orchestrator import process_ticket
from src.tools.mcp_tools import reset_mock_data


def run_pipeline(
    user_prompt: str,
    sender_email: str = "anna@example.com",
    ticket_id: str = "TK-DEMO",
    reset_db: bool = True,
) -> None:
    """Runs a custom customer prompt through the complete Phase 4 Orchestrator."""
    if reset_db:
        reset_mock_data()

    print("\n" + "=" * 70)
    print(f"INPUT TICKET [{ticket_id}] | From: {sender_email}")
    print(f"\"{user_prompt}\"")
    print("=" * 70)

    result = process_ticket(
        ticket_id=ticket_id,
        sender_email=sender_email,
        ticket_text=user_prompt,
    )

    record = result["case_record"]
    reply = result["reply"]
    intent = record["intents"][0]

    print("\n[STEP 1-2] Triage & Guardrail Summary")
    print(json.dumps({
        "overall_status": record["overall_status"],
        "security_flag": record["security_flag"],
        "customer_id": record["customer_id"],
        "triage": record["triage"],
    }, indent=2))

    print("\n[STEP 3-5] Policy Decision & Executed Actions")
    print(json.dumps({
        "decision": intent["decision"],
        "order_id": intent["order_id"],
        "action_taken": intent["action_taken"],
        "authorized_amount_eur": intent["authorized_amount"],
        "rule_ids_applied": intent["rule_ids_applied"],
        "kb_docs_cited": record["kb_docs_cited"],
        "tool_calls": [t.get("tool") for t in record["tool_calls"]],
        "follow_up_tasks": record["follow_up_tasks"],
    }, indent=2))

    print(f"\n[STEP 7] Audit Record Saved: {result['audit_log_path']}")

    print("\n" + "-" * 70)
    print(f"Subject: {reply['subject']}")
    print("-" * 70)
    print(reply["body"])
    print("=" * 70 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="NorthPeak Resolve Phase 4 Multi-Agent Demo")
    parser.add_argument("prompt", nargs="*", help="Customer ticket text")
    parser.add_argument("--email", default="anna@example.com", help="Sender email (default: anna@example.com)")
    parser.add_argument("--ticket-id", default="TK-DEMO", help="Ticket ID (default: TK-DEMO)")
    parser.add_argument("--no-reset", action="store_true", help="Do not reset mock CSV data before running")
    args = parser.parse_args()

    # Command-line mode: python demo_agents.py "My socks from O-1001 don't fit"
    if args.prompt:
        custom_input = " ".join(args.prompt)
        run_pipeline(
            user_prompt=custom_input,
            sender_email=args.email,
            ticket_id=args.ticket_id,
            reset_db=not args.no_reset,
        )
        return

    # Interactive mode
    print("=" * 70)
    print("NorthPeak Multi-Agent Phase 4 Playground (With Guardrails & Audit Logs)")
    print("Press Enter on sender email to use default: anna@example.com")
    print("Type 'exit' or 'quit' to stop.")
    print("=" * 70)

    counter = 1
    while True:
        try:
            email_input = input("\nSender email [anna@example.com] > ").strip()
            if email_input.lower() in ("exit", "quit", "q"):
                print("Goodbye!")
                break
            sender_email = email_input or "anna@example.com"

            user_input = input("Enter ticket prompt > ").strip()
            if user_input.lower() in ("exit", "quit", "q"):
                print("Goodbye!")
                break
            if not user_input:
                continue

            run_pipeline(
                user_prompt=user_input,
                sender_email=sender_email,
                ticket_id=f"TK-DEMO-{counter:02d}",
                reset_db=not args.no_reset,
            )
            counter += 1
        except (KeyboardInterrupt, EOFError):
            print("\nExiting. Goodbye!")
            break


if __name__ == "__main__":
    main()
