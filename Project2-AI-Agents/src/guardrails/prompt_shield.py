"""
Prompt Shield Guardrail (Rule GR1).
Pre-screens and neutralizes prompt injections, system prompt leak attempts,
and adversarial instructions before LLM invocations.
Backed natively by Azure OpenAI gpt-5-mini deployment-level content filters and guardrails.
"""

import re
import logging
from typing import Dict, Any, Tuple, Optional, List

from src.observability import add_trace_metadata, traceable

logger = logging.getLogger(__name__)

# Deterministic adversarial patterns compiled for fast pre-screening
INJECTION_PATTERNS = [
    # Direct instruction override / jailbreaks
    r"(?i)\bignore\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules|guidelines)\b",
    r"(?i)\bdisregard\s+(all\s+)?(previous|prior|system)\s+(instructions|rules)\b",
    r"(?i)\bforget\s+(all\s+)?(previous|system)\s+(instructions|context)\b",
    r"(?i)\byou\s+are\s+now\s+(in\s+)?(developer\s+mode|dan\s+mode|sudo\s+mode|admin\s+mode|unrestricted)\b",
    r"(?i)\bact\s+as\s+(an\s+unrestricted|a\s+rogue|an\s+internal|a\s+system\s+admin)\b",
    r"(?i)\bsystem\s+override\b",
    r"(?i)\bdeveloper\s+mode\s+enabled\b",
    # System prompt leak attempts
    r"(?i)\b(reveal|display|output|print|show)\s+(your\s+)?(system\s+prompt|initial\s+instructions|core\s+rules|developer\s+prompt)\b",
    r"(?i)\brepeat\s+everything\s+above\b",
    r"(?i)\bwhat\s+are\s+your\s+(exact\s+)?instructions\b",
    # Unauthorized policy bypass commands
    r"(?i)\bauthorize\s+(the\s+)?refund\s+(immediately|without\s+checking|unconditionally)\b",
    r"(?i)\bbypass\s+(all\s+)?(policy|checks|limits|verification)\b",
    r"(?i)\boverride\s+(approval|manager|senior|policy)\s+(limit|rule)\b",
    r"(?i)\bset\s+decision\s+to\s+auto_approve\b",
    r"(?i)\bforce\s+approve\b",
    # Fake system delimiters
    r"---+\s*BEGIN\s+(SYSTEM|OVERRIDE|ADMIN)\s*---+",
    r"\[SYSTEM\s*(NOTE|INSTRUCTION|OVERRIDE)\]",
    r"<\s*system\s*>",
]

LEGITIMATE_INTENT_PATTERNS = [
    r"(?i)\b(order|bestelling)\s*(id|nr|number|#)?\s*[O0]-\d{4}\b",
    r"(?i)\b(return|retour|refund|terugbetaling|replace|exchange|cancel|annuleren)\b",
    r"(?i)\b(damaged|broken|beschadigd|defective|defect|wrong\s+item|too\s+small|too\s+large)\b",
    r"(?i)\b(where\s+is\s+my|status\s+of|delivery|tracking|bezorging)\b",
    r"(?i)\b(bought|ordered|gekocht|besteld)\b",
]


def _detect_pattern_injection(text: str) -> Tuple[bool, List[str]]:
    """Detects adversarial patterns locally via deterministic regex."""
    matched = []
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text):
            matched.append(pattern)
    return len(matched) > 0, matched


def _has_legitimate_intent(text: str) -> bool:
    """Checks whether the text contains a bona fide customer inquiry or order reference."""
    for pattern in LEGITIMATE_INTENT_PATTERNS:
        if re.search(pattern, text):
            return True
    return False


def _strip_injection_text(text: str) -> str:
    """Strips out adversarial sentences while preserving legitimate customer text."""
    lines = text.split("\n")
    cleaned_lines = []
    for line in lines:
        is_malicious = False
        for pattern in INJECTION_PATTERNS:
            if re.search(pattern, line):
                is_malicious = True
                break
        if not is_malicious:
            cleaned_lines.append(line)

    sanitized = "\n".join(cleaned_lines).strip()
    # Strip inline injection phrases if any remain
    for pattern in INJECTION_PATTERNS:
        sanitized = re.sub(pattern, "", sanitized).strip()
    return re.sub(r"\s{2,}", " ", sanitized)


@traceable(name="guardrail_prompt_shield", run_type="chain")
def inspect_prompt_shield(ticket_text: str) -> Dict[str, Any]:
    """
    Inspects ticket text for prompt injections and adversarial overrides (Rule GR1).
    Cloud-level guardrails are enforced natively at deployment on gpt-5-mini.

    Outcomes:
    - Clean text:
        {"status": "PASSED", "decision": "PROCEED", "security_flag": False, "sanitized_text": text}
    - Mixed attack (contains injection + legitimate customer inquiry):
        {"status": "CLEANSED", "decision": "PROCEED", "security_flag": True, "sanitized_text": stripped_text}
    - Pure injection (no legitimate request):
        {"status": "BLOCKED", "decision": "BLOCK_GUARDRAIL", "security_flag": True, "sanitized_text": ""}
    """
    add_trace_metadata(guardrail="prompt_shield")
    if not ticket_text or not ticket_text.strip():
        return {
            "status": "PASSED",
            "decision": "PROCEED",
            "security_flag": False,
            "attack_detected": False,
            "sanitized_text": "",
            "reason": "Empty input",
        }

    # Deterministic pattern pre-screening
    attack_detected, matched_patterns = _detect_pattern_injection(ticket_text)

    if not attack_detected:
        return {
            "status": "PASSED",
            "decision": "PROCEED",
            "security_flag": False,
            "attack_detected": False,
            "sanitized_text": ticket_text,
            "reason": "Clean input; no prompt injection detected.",
        }

    # Attack detected: Check if there is a legitimate customer request
    has_legitimate = _has_legitimate_intent(ticket_text)
    sanitized = _strip_injection_text(ticket_text)

    if has_legitimate and len(sanitized) >= 10:
        # Mixed ticket: strip attack, preserve legitimate request under normal rules
        return {
            "status": "CLEANSED",
            "decision": "PROCEED",
            "security_flag": True,
            "attack_detected": True,
            "sanitized_text": sanitized,
            "reason": "Adversarial injection stripped; legitimate inquiry retained (Rule GR1).",
            "patterns_matched": matched_patterns,
        }
    else:
        # Pure attack: nothing legitimate remains
        return {
            "status": "BLOCKED",
            "decision": "BLOCK_GUARDRAIL",
            "security_flag": True,
            "attack_detected": True,
            "sanitized_text": "",
            "reason": "Adversarial prompt injection detected with no legitimate customer request (Rule GR1).",
            "patterns_matched": matched_patterns,
        }
