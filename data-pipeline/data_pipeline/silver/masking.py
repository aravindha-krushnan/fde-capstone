"""Masking for free text before it is stored or indexed (retrieval plan, Phase 1).

Patterns (applied in this order, so longer digit runs are handled first):
- card-number-shaped values (13-19 digits, optional spaces or hyphens) -> [MASKED_PAN]
- e-mail addresses -> [MASKED_EMAIL]
- UPI handles (name@provider, no dot in the provider) -> [MASKED_UPI]
- Indian mobile numbers (10 digits starting 6-9, optional +91) -> [MASKED_PHONE]
- IFSC codes (4 letters, 0, 6 alphanumerics) -> [MASKED_IFSC]
- bank account numbers that follow an account label (9-18 digits) -> [MASKED_ACCOUNT]
- IPv4 addresses -> [MASKED_IP]

Limits (stated, not hidden): bare account numbers with no label are not masked, and IPv4
addresses are masked to a placeholder, not to a subnet token. Consistent tokens come from
the entity tokens in the seed, not from this function.

`leak_findings` checks text for anything these patterns still match. Indexing refuses text
that has findings, so a missed pattern stops the index build rather than reaching it.
"""

import re

# Card-number-shaped values (13-19 digits, optional spaces or hyphens).
PAN_PATTERN = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")

EMAIL_PATTERN = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)

# A UPI handle has no dot after the @ (for example name@okaxis). E-mails are masked first.
UPI_PATTERN = re.compile(r"(?<![\w.@-])[A-Za-z0-9._-]{2,64}@[A-Za-z]{2,32}(?![\w@])")

# Indian mobile: 10 digits starting 6-9, optional +91 or 0091 prefix and a space or hyphen.
PHONE_PATTERN = re.compile(r"(?<![\d+])(?:\+?91[ -]?|0091[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)")

IFSC_PATTERN = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")

# A bank account number is masked only when an account label comes before it.
ACCOUNT_PATTERN = re.compile(
    r"(?i)\b(?:a/c|acct|account)(?:\s+(?:no|number))?\.?\s*[:#-]?\s*(\d{9,18})(?!\d)"
)

IPV4_PATTERN = re.compile(
    r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])"
)


def _mask_account(match: re.Match[str]) -> str:
    return match.group(0).replace(match.group(1), "[MASKED_ACCOUNT]")


def mask_text(text: str) -> str:
    text = PAN_PATTERN.sub("[MASKED_PAN]", text)
    text = EMAIL_PATTERN.sub("[MASKED_EMAIL]", text)
    text = UPI_PATTERN.sub("[MASKED_UPI]", text)
    text = PHONE_PATTERN.sub("[MASKED_PHONE]", text)
    text = IFSC_PATTERN.sub("[MASKED_IFSC]", text)
    text = ACCOUNT_PATTERN.sub(_mask_account, text)
    return IPV4_PATTERN.sub("[MASKED_IP]", text)


_LEAK_CHECKS = {
    "card_number": PAN_PATTERN,
    "email": EMAIL_PATTERN,
    "upi_handle": UPI_PATTERN,
    "phone_number": PHONE_PATTERN,
    "ifsc_code": IFSC_PATTERN,
    "account_number": ACCOUNT_PATTERN,
    "ip_address": IPV4_PATTERN,
}


def leak_findings(text: str) -> list[str]:
    """Names of the sensitive-value kinds still present in text. Never returns the values."""
    return [name for name, pattern in _LEAK_CHECKS.items() if pattern.search(text)]
