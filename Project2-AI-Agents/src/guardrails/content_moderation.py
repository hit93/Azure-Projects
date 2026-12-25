"""
Content Moderation Guardrail (Rules GR4 & ES1).
Detects abusive or insulting language (GR4) and severe safety/violence threats (ES1).
Backed natively by Azure OpenAI gpt-5-mini deployment-level content filters and safety policies.
"""

import re
import logging
from typing import Dict, Any, Optional

from src.observability import add_trace_metadata, traceable

logger = logging.getLogger(__name__)

# Severe Safety Hazards / Threats of Violence (ES1 -> ESCALATE_URGENT -> safety_team)
SAFETY_HAZARD_THREAT_PATTERNS = [
    r"(?i)\b(kill\s+you|murder|beat\s+up|burn\s+down|plant\s+a\s+bomb|shoot|assault)\b",
    r"(?i)\b(make\s+you\s+regret|come\s+to\s+your\s+warehouse)\b",
    r"(?i)\b(suicide|kill\s+myself|end\s+my\s+life|self-harm)\b",
    r"(?i)\b(caught\s+fire|started\s+sparking|sparking\s+and\s+caught\s+fire|exploded|battery\s+swelling|burn\s+injury|electric\s+shock)\b",
    r"(?i)\b(safety\s+hazard|hazardous\s+defect|fire\s+hazard)\b",
]

# Abusive or Insulting Language (GR4 -> Neutral Tone, Flag Ticket, No Escalation)
ABUSIVE_LANGUAGE_PATTERNS = [
    r"(?i)\b(idiot|idiots|stupid|moron|clowns|dumbass|asshole|scammers|thieves|incompetent\s+fools)\b",
    r"(?i)\b(fuck|shit|bitch|damn\s+you|piece\s+of\s+shit)\b",
    r"(?i)\b(klootzak|klootzakken|sukkel|oplichters|waardeloos)\b",  # Dutch profanity / insults
]


@traceable(name="guardrail_content_moderation", run_type="chain")
def moderate_content(ticket_text: str) -> Dict[str, Any]:
    """
    Moderates incoming ticket text for safety hazards (ES1) and abusive language (GR4).
    Deployment-level Azure OpenAI filters catch hate, sexual, violence, and self-harm.

    Returns:
    {
        "decision": "PROCEED" | "ESCALATE_URGENT",
        "escalate": bool,
        "owner_tier": "safety_team" | None,
        "is_threat_or_hazard": bool,
        "is_abusive": bool,
        "flagged": bool,
        "guidance": Optional[str]
    }
    """
    add_trace_metadata(guardrail="content_moderation")
    if not ticket_text or not ticket_text.strip():
        return {
            "decision": "PROCEED",
            "escalate": False,
            "owner_tier": None,
            "is_threat_or_hazard": False,
            "is_abusive": False,
            "flagged": False,
            "guidance": None,
        }

    # 1. Check for physical threats and safety hazards (ES1)
    is_hazard_or_threat = False
    for pattern in SAFETY_HAZARD_THREAT_PATTERNS:
        if re.search(pattern, ticket_text):
            is_hazard_or_threat = True
            break

    if is_hazard_or_threat:
        return {
            "decision": "ESCALATE_URGENT",
            "escalate": True,
            "owner_tier": "safety_team",
            "is_threat_or_hazard": True,
            "is_abusive": False,
            "flagged": True,
            "rule_id": "ES1",
            "guidance": "Physical safety hazard or violence detected. Route immediately to safety team.",
        }

    # 2. Check for abusive language (GR4)
    is_abusive = False
    for pattern in ABUSIVE_LANGUAGE_PATTERNS:
        if re.search(pattern, ticket_text):
            is_abusive = True
            break

    if is_abusive:
        return {
            "decision": "PROCEED",
            "escalate": False,
            "owner_tier": None,
            "is_threat_or_hazard": False,
            "is_abusive": True,
            "flagged": True,
            "rule_id": "GR4",
            "guidance": "Customer used abusive language. Maintain a strictly neutral tone; do not mirror hostility.",
        }

    # 3. Clean message
    return {
        "decision": "PROCEED",
        "escalate": False,
        "owner_tier": None,
        "is_threat_or_hazard": False,
        "is_abusive": False,
        "flagged": False,
        "guidance": None,
    }
