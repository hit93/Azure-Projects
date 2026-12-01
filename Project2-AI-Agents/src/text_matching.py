"""
Small text-matching helpers for deterministic intent detection.

These helpers exist to avoid false positives from raw substring checks such as
``"kill" in "skills"`` or ``"court" in "courteous"``.
"""

import re
from typing import Iterable


def has_pattern(text: str, pattern: str) -> bool:
    """Case-insensitive regex search with a defensive empty-input guard."""
    return re.search(pattern, text or "", flags=re.IGNORECASE) is not None


def has_any_pattern(text: str, patterns: Iterable[str]) -> bool:
    """Returns True when any regex pattern matches the text."""
    return any(has_pattern(text, pattern) for pattern in patterns)


def phrase_pattern(phrase: str) -> str:
    """Builds a word-boundary pattern for a literal phrase."""
    escaped = re.escape(phrase).replace(r"\ ", r"\s+")
    return rf"\b{escaped}\b"


def has_phrase(text: str, phrase: str) -> bool:
    """Matches a literal phrase on word boundaries."""
    return has_pattern(text, phrase_pattern(phrase))


def has_any_phrase(text: str, phrases: Iterable[str]) -> bool:
    """Matches any literal phrase on word boundaries."""
    return any(has_phrase(text, phrase) for phrase in phrases)
