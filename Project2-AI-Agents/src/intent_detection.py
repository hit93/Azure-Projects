"""
Deterministic intent detection and entity extraction for support tickets.

All matching is word-boundary or phrase based, so innocent words do not trigger
policy actions: "skills" is not a threat ("kill"), "courteous" is not a legal
escalation ("court") and "chocolate" is not a late delivery ("late").
"""

import re
from typing import Dict, Optional

from src.text_matching import has_any_pattern

# ── Cancellation (CN1 / CN2) ────────────────────────────────────────────────
# A cancellation is an explicit action request, never a bare keyword match.

CANCEL_COMMAND_PATTERNS = [
    r"\b(?:please\s+)?cancel\s+(?:my\s+|the\s+|this\s+)?(?:order|purchase|bestelling)\b",
    r"\b(?:please\s+)?cancel\s+o-\d{3,5}\b",
    r"\b(?:please\s+)?cancel\s+(?:it|that|this)\b",
    r"\bi\s*(?:'d|would)?\s*(?:like|want|need)\s+to\s+cancel\b",
    r"\bannuleer\s+(?:mijn\s+|de\s+|deze\s+)?(?:bestelling|order|het)\b",
    r"\bik\s+wil\s+(?:mijn\s+|de\s+)?(?:bestelling|order)\s+(?:graag\s+)?annuleren\b",
]

CANCEL_DESIRE_PATTERNS = [
    r"\bi\s*(?:'d|would)?\s*(?:like|want|need)\s+to\s+cancel\b",
    r"\bplease\s+cancel\b",
    r"\bik\s+wil\b[^.?!]{0,40}\bannuleren\b",
    r"\bgraag\s+annuleren\b",
]

CANCEL_INFORMATIONAL_PATTERNS = [
    r"\bcan\s+i\s+cancel\b",
    r"\bcould\s+i\s+cancel\b",
    r"\bis\s+(?:it|this|cancellation)\s+(?:still\s+)?(?:possible|allowed)\b",
    r"\bwhat\s+happens\s+if\s+i\s+cancel\b",
    r"\bhow\s+(?:do|can)\s+i\s+cancel\b",
    r"\bkan\s+ik\s+(?:mijn\s+)?(?:bestelling|order)\s+annuleren\b",
    r"\bmag\s+ik\s+(?:mijn\s+)?(?:bestelling|order)\s+annuleren\b",
]

CANCEL_NEGATION_PATTERNS = [
    r"\b(?:do\s+not|don't|dont|never)\s+(?:want\s+to\s+|like\s+to\s+)?cancel\b",
    r"\bnot\s+(?:want\s+to\s+|like\s+to\s+)?cancel\b",
    r"\bno\s+need\s+to\s+cancel\b",
    r"\bwithout\s+cancell?ing\b",
    r"\b(?:niet|geen)\s+(?:annuleren|annuleer)\b",
    r"\bniet\s+wil\s+annuleren\b",
]


def classify_cancel_intent(text: str) -> Dict[str, bool]:
    """
    Classifies cancellation intent into three mutually useful flags.

    - ``negated``: the customer explicitly does not want to cancel.
    - ``explicit``: the customer asks for the order to be cancelled.
    - ``informational``: the customer asks about cancellation without requesting it.
    """
    negated = has_any_pattern(text, CANCEL_NEGATION_PATTERNS)
    question = has_any_pattern(text, CANCEL_INFORMATIONAL_PATTERNS)
    desire = has_any_pattern(text, CANCEL_DESIRE_PATTERNS)
    command = has_any_pattern(text, CANCEL_COMMAND_PATTERNS)

    explicit = bool(command and not negated and (desire or not question))
    informational = bool(question and not negated and not explicit)
    return {
        "negated": negated,
        "explicit": explicit,
        "informational": informational,
    }


# ── Shipping address change (DL6) ───────────────────────────────────────────
ADDRESS_INTENT_PATTERNS = [
    r"\b(?:update|change|correct|edit|modify|adjust)\s+(?:my\s+|the\s+|your\s+)?(?:shipping\s+|delivery\s+)?address\b",
    r"\b(?:shipping|delivery)\s+address\b",
    r"\baddress\s+(?:on|for)\s+o-\d{3,5}\b",
    r"\b(?:new|different|correct)\s+(?:shipping\s+|delivery\s+)?address\b",
    r"\badres\s+(?:wijzigen|aanpassen|veranderen|doorgeven)\b",
    r"\b(?:nieuw|ander|correct)\s+adres\b",
]

ADDRESS_CLAUSE_RE = re.compile(
    r"\b(?:address|adres)\b[^.!?]*?\b(?:to|naar)\s+(?P<addr>.+)",
    re.IGNORECASE,
)
ADDRESS_ASSIGN_RE = re.compile(
    r"\b(?:new|updated|correct)\s+(?:shipping\s+|delivery\s+)?address\s*(?:is|:)\s*(?P<addr>.+)",
    re.IGNORECASE,
)


def detect_address_intent(text: str) -> bool:
    """True when the ticket asks to change a shipping or delivery address."""
    return has_any_pattern(text, ADDRESS_INTENT_PATTERNS)


def extract_shipping_address(text: str) -> Optional[str]:
    """
    Extracts the new address from an address-change request.

    Anchors on the address clause (``... address ... to <address>``) so that an
    earlier ``to`` in the sentence, such as "I want to update ...", is ignored.
    """
    if not text:
        return None

    match = ADDRESS_CLAUSE_RE.search(text) or ADDRESS_ASSIGN_RE.search(text)
    if not match:
        return None

    candidate = match.group("addr").strip()

    # Stop at the end of the address clause, not the end of the ticket.
    candidate = re.split(r"(?<=[A-Za-z0-9])\s*[.?!](?:\s|$)", candidate, maxsplit=1)[0]

    # Drop trailing conversational clauses ("... and please confirm").
    candidate = re.split(
        r"\s+(?:and|but)\s+(?:please|can|could|would|i|we|my)\b",
        candidate,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]

    candidate = candidate.strip(" \t,;:-")
    return candidate if len(candidate) >= 3 else None


# ── Delivery / logistics inquiry (DL1 - DL5) ────────────────────────────────
DELIVERY_INTENT_PATTERNS = [
    r"\bwhere\s+(?:is|are)\s+my\s+(?:order|package|parcel|delivery|stuff)\b",
    r"\bwhere\s+is\s+o-\d{3,5}\b",
    r"\bwhen\s+(?:will|does|is|should)\b[^.?!]{0,60}\b(?:ship|shipped|arrive|arriving|delivered|delivery|dispatch|dispatched)\b",
    r"\b(?:order|package|parcel|shipment)\s+(?:status|tracking)\b",
    r"\btracking\s+(?:number|info|information|details|link|status)?\b",
    r"\b(?:has|have|did)\s+(?:my|the|it)\s*(?:order|package|parcel|shipment)?\s*(?:shipped|arrived|been\s+delivered)\b",
    r"\b(?:hasn't|haven't|didn't)\s+(?:arrived|received|been\s+delivered)\b",
    r"\b(?:not|never|still\s+not)\s+(?:received|arrived|delivered|got\s+it)\b",
    r"\b(?:late|delayed|delay|behind\s+schedule)\b",
    r"\b(?:delivery|shipping)\s+(?:status|update|date|time|estimate)\b",
    r"\bin\s+transit\b",
    r"\bon\s+its\s+way\b",
    r"\bwhen\s+it\s+ships\b",
    r"\bbezorging\b",
    r"\blevering\b",
    r"\bpakket\b",
    r"\bverzonden\b",
    r"\bwaar\s+is\s+mijn\b",
    r"\bwanneer\s+(?:komt|wordt|is)\b",
]


def detect_delivery_intent(text: str) -> bool:
    """True when the ticket asks about shipping status, tracking or delays."""
    return has_any_pattern(text, DELIVERY_INTENT_PATTERNS)


# ── Returns and refunds (RF1 - RF9) ─────────────────────────────────────────
REFUND_INTENT_PATTERNS = [
    r"\breturns?\b",
    r"\breturning\b",
    r"\brefund(?:s|ed|ing)?\b",
    r"\bmoney\s+back\b",
    r"\bsend\s+(?:it|them|this)\s+back\b",
    r"\bterugbetaling\b",
    r"\bterugstorten\b",
    r"\bterug\s+sturen\b",
    r"\bretour\b",
    r"\bretourneren\b",
]


def detect_refund_intent(text: str) -> bool:
    """True when the ticket explicitly asks for a return or refund."""
    return has_any_pattern(text, REFUND_INTENT_PATTERNS)


# ── Replacements (RP1 - RP4) ────────────────────────────────────────────────
REPLACEMENT_INTENT_PATTERNS = [
    r"\breplace(?:ment|d|s|ing)?\b",
    r"\bexchange\b",
    r"\bswap\b",
    r"\bruilen\b",
    r"\bomruilen\b",
    r"\bwrong\s+(?:size|item|colour|color)\b",
]


def detect_replacement_intent(text: str) -> bool:
    """True when the ticket explicitly asks for a replacement or exchange."""
    return has_any_pattern(text, REPLACEMENT_INTENT_PATTERNS)


__all__ = [
    "classify_cancel_intent",
    "detect_address_intent",
    "extract_shipping_address",
    "detect_delivery_intent",
    "detect_refund_intent",
    "detect_replacement_intent",
]
