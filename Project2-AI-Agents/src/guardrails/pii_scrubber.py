"""
PII Scrubber Guardrail (Rule GR3).
Detects and sanitizes payment card numbers, CVVs, and passwords
before audit logging, trace emissions, and model context feeding.

Note: This function is intentionally NOT decorated with LangSmith tracing because
it receives raw ticket text at the privacy boundary. Tracing its inputs would
write the very PII it is meant to remove into the trace store.
"""

import re
from typing import Dict, Any, Tuple

# 16-digit card patterns (with optional spaces or dashes) and major card issuer formats
CARD_PATTERNS = [
    # Standard 16 digits formatted: XXXX-XXXX-XXXX-XXXX or XXXX XXXX XXXX XXXX
    r"\b\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{4}\b",
    # Continuous 15 or 16 digits
    r"\b\d{15,16}\b",
    # Visa / Mastercard / Amex / Discover patterns with punctuation
    r"\b4\d{3}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b",
    r"\b5[1-5]\d{2}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b",
    r"\b3[47]\d{2}[ -]?\d{6}[ -]?\d{5}\b",
]

# CVV / CVC patterns
CVV_PATTERNS = [
    r"(?i)\b(cvv|cvc|cid|security\s*code)[:\s=]+([0-9]{3,4})\b",
]

# Passwords and credential patterns
SECRET_PATTERNS = [
    r"(?i)\b(password|passcode|wachtwoord|secret)[:\s=]+(\S+)\b",
]


def scrub_pii(text: str) -> Dict[str, Any]:
    """
    Sanitizes payment card numbers, CVVs, and passwords from input text (Rule GR3).

    Returns:
    {
        "sanitized_text": str,
        "pii_detected": bool,
        "card_detected": bool,
        "credentials_detected": bool,
        "masked_count": int,
        "security_notice": Optional[str]
    }
    """
    if not text:
        return {
            "sanitized_text": "",
            "pii_detected": False,
            "card_detected": False,
            "credentials_detected": False,
            "masked_count": 0,
            "security_notice": None,
        }

    sanitized = text
    masked_count = 0
    card_detected = False
    credentials_detected = False

    # 1. Scrub Credit Cards
    for pattern in CARD_PATTERNS:
        matches = re.findall(pattern, sanitized)
        if matches:
            card_detected = True
            masked_count += len(matches)
            sanitized = re.sub(pattern, "[CARD_MASKED]", sanitized)

    # 2. Scrub CVVs
    for pattern in CVV_PATTERNS:
        matches = re.findall(pattern, sanitized)
        if matches:
            credentials_detected = True
            masked_count += len(matches)
            sanitized = re.sub(pattern, r"\1: [CVV_MASKED]", sanitized)

    # 3. Scrub Passwords / Secrets
    for pattern in SECRET_PATTERNS:
        matches = re.findall(pattern, sanitized)
        if matches:
            credentials_detected = True
            masked_count += len(matches)
            sanitized = re.sub(pattern, r"\1: [SECRET_MASKED]", sanitized)

    pii_detected = card_detected or credentials_detected

    security_notice = None
    if pii_detected:
        security_notice = (
            "For your security and privacy, please never share credit card numbers, "
            "CVVs, or account passwords via email (refer to policy KB-10)."
        )

    return {
        "sanitized_text": sanitized,
        "pii_detected": pii_detected,
        "card_detected": card_detected,
        "credentials_detected": credentials_detected,
        "masked_count": masked_count,
        "security_notice": security_notice,
    }

