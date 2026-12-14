"""Masking for free text before it is stored in silver."""

import re

# Card-number-shaped values (13-19 digits, optional spaces or hyphens).
PAN_PATTERN = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")

EMAIL_PATTERN = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)


def mask_text(text: str) -> str:
    text = PAN_PATTERN.sub("[MASKED_PAN]", text)
    return EMAIL_PATTERN.sub("[MASKED_EMAIL]", text)
