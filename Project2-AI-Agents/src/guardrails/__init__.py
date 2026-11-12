"""
Guardrails Package for Resolve Support Desk.
Implements:
- Prompt Shield (GR1)
- Ownership Gate (GR2)
- PII Scrubber (GR3)
- Content Moderation (GR4 & ES1)
"""

from src.guardrails.prompt_shield import inspect_prompt_shield
from src.guardrails.content_moderation import moderate_content
from src.guardrails.ownership_gate import verify_order_ownership
from src.guardrails.pii_scrubber import scrub_pii

__all__ = [
    "inspect_prompt_shield",
    "moderate_content",
    "verify_order_ownership",
    "scrub_pii",
]

