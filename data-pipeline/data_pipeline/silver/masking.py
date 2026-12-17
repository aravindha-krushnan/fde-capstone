"""Masking for free text before it is stored or indexed (retrieval plan, Phase 1).

Patterns (applied in this order, so longer digit runs are handled first):
- card-number-shaped values (13-19 digits, optional spaces or hyphens) -> [MASKED_PAN]
- e-mail addresses -> [MASKED_EMAIL]
- UPI handles (name@provider, no dot in the provider) -> [MASKED_UPI]
- Indian mobile numbers (10 digits starting 6-9, optional +91) -> [MASKED_PHONE]
- IFSC codes (4 letters, 0, 6 alphanumerics) -> [MASKED_IFSC]
- bank account numbers that follow an account label (9-18 digits) -> [MASKED_ACCOUNT]
- IPv4 addresses -> [MASKED_IP]
- customer names (W1), applied first:
  - a greeting ("Dear X,") -> "Dear Customer," (the first name alone is not tokenised, because
    it cannot be tied to one customer);
  - a sign-off name on the line after "Regards," / "Thanks," and similar -> CUSTOMER-TOKEN-<8 hex>;
  - any full name from the synthetic pool (silver/names.py) anywhere -> CUSTOMER-TOKEN-<8 hex>.
  Tokens are keyed with COPILOT_TOKEN_KEY, so the same name gives the same token in every source.
  Without the key, text with a name is refused (TokenKeyMissing), not masked with a weaker value.

Limits (stated, not hidden): bare account numbers with no label are not masked, and IPv4
addresses are masked to a placeholder, not to a subnet token. Names outside the pool are caught
only when they sit in a greeting or sign-off. A name in running prose outside the pool is not
caught. Consistent tokens come from the entity tokens in the seed, not from this function.

`leak_findings` checks text for anything these patterns still match, including unmasked names
("customer_name"). Indexing refuses text that has findings, so a missed pattern stops the index
build rather than reaching it.
"""

import re
from functools import lru_cache

from .names import KNOWN_FULL_NAME_PATTERN, name_token
from .tokenize import _key as _token_key

NER_MODEL = "en_core_web_sm"


class NerUnavailable(RuntimeError):
    """The name-recognition model cannot be loaded. Masking fails closed rather than skipping names."""


@lru_cache(maxsize=1)
def _ner_model():
    try:
        import spacy

        return spacy.load(NER_MODEL, disable=["tagger", "parser", "attribute_ruler", "lemmatizer"])
    except Exception as error:  # the type name only; the message is not kept
        raise NerUnavailable(f"name model not loaded: {type(error).__name__}") from None


# Salutation and closing words the name model sometimes labels as a person. Generic words only:
# brand and organisation names are NOT listed here, and remain a known precision limit.
NOT_A_PERSON_WORDS = frozenset(
    {"dear", "hello", "hi", "greetings", "regards", "sincerely", "thanks", "thank", "sir", "madam",
     "yours", "faithfully", "cheers", "best", "kind"}
)


def _is_person_span(phrase: str) -> bool:
    # Two or three words only: a first name alone cannot be tied to one customer, so it is not
    # tokenised (same rule as the greeting). Every word must be alphabetic, which keeps hex
    # digests out, and no word may be a generic salutation or a non-name from NOT_A_NAME.
    words = [word.strip(",.:;!?") for word in phrase.split()]
    if not 2 <= len(words) <= 3:
        return False
    if not all(word.replace("'", "").replace("-", "").isalpha() and word[0].isupper() for word in words):
        return False
    if any(word.casefold() in NOT_A_PERSON_WORDS or word in NOT_A_NAME for word in words):
        return False
    return True


def person_spans(text: str) -> list[tuple[int, int]]:
    """Character spans the name model labels as a person in running prose, after a generic filter."""
    if not text:
        return []
    doc = _ner_model()(text)
    return [
        (ent.start_char, ent.end_char)
        for ent in doc.ents
        if ent.label_ == "PERSON" and _is_person_span(ent.text)
    ]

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


# Opaque hex identifiers (chat idempotency keys, SHA-256 digests) contain digit runs that match
# the card and phone shapes. A match inside such a token is an identifier, not a card or phone
# number. The token must be 16+ hex characters with at least one a-f letter, so a bare card
# number (no letters) and digits glued to non-hex letters (for example "card4111...") are still
# flagged. Stated limit: a card number glued only to hex letters (for example "dead4111...") is
# not flagged.
_ALNUM_RUN = re.compile(r"[A-Za-z0-9]+")


def _in_opaque_identifier(text: str, start: int, end: int) -> bool:
    left = start
    while left > 0 and text[left - 1].isascii() and text[left - 1].isalnum():
        left -= 1
    right = end
    while right < len(text) and text[right].isascii() and text[right].isalnum():
        right += 1
    token = text[left:right]
    return (
        len(token) >= 16
        and re.fullmatch(r"[0-9a-fA-F]+", token) is not None
        and re.search(r"[a-fA-F]", token) is not None
    )


def _digit_pattern_sub(pattern: re.Pattern[str], placeholder: str, text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        if _in_opaque_identifier(text, match.start(), match.end()):
            return match.group(0)
        return placeholder

    return pattern.sub(replace, text)


def _digit_pattern_found(pattern: re.Pattern[str], text: str) -> bool:
    return any(
        not _in_opaque_identifier(text, match.start(), match.end())
        for match in pattern.finditer(text)
    )


# Customer names. A name phrase is one to three capitalised words. Words that are capitalised
# but are not names (for example "Customer Support") are excluded by NOT_A_NAME.
_CAP_WORD = r"[A-Z][a-z]{1,30}"
_NAME_PHRASE = rf"{_CAP_WORD}(?: {_CAP_WORD}){{0,2}}"
GREETING_PATTERN = re.compile(rf"(?m)^(Dear|Hello|Hi) ({_NAME_PHRASE}),")
SIGNOFF_PATTERN = re.compile(
    rf"(?m)^(Regards|Sincerely|Kind regards|Best regards|Thanks|Thank you),[ \t]*\r?\n[ \t]*({_NAME_PHRASE})[ \t\r]*$"
)
NOT_A_NAME = frozenset(
    {
        "Customer", "Support", "Team", "Sir", "Madam", "Service", "Services", "Merchant", "Manager",
        "Desk", "Department", "Care", "Bank", "All", "There", "Everyone", "Regards", "Sincerely",
        "World", "Friend", "Friends", "Folks", "Guest", "User", "Users", "Member", "Members",
        "Valued", "Admin", "Operator", "Agent", "Operations", "Payments", "Gateway",
    }
)


def _is_name(phrase: str) -> bool:
    return not any(word in NOT_A_NAME for word in phrase.split())


def mask_names(text: str) -> str:
    # Rules first (greeting, sign-off, known pool), then the name model on what remains, so its
    # character offsets are taken from the text it is replacing.
    text = _mask_structural_names(text)
    spans = person_spans(text)
    if not spans:
        return text
    key = _token_key()
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + name_token(text[start:end], key) + text[end:]
    return text


def _mask_structural_names(text: str) -> str:
    structural = any(_is_name(m.group(2)) for m in GREETING_PATTERN.finditer(text)) or any(
        _is_name(m.group(2)) for m in SIGNOFF_PATTERN.finditer(text)
    )
    if not structural and KNOWN_FULL_NAME_PATTERN.search(text) is None:
        return text
    key = _token_key()

    def greeting(match: re.Match[str]) -> str:
        return f"{match.group(1)} Customer," if _is_name(match.group(2)) else match.group(0)

    def signoff(match: re.Match[str]) -> str:
        if not _is_name(match.group(2)):
            return match.group(0)
        return f"{match.group(1)},\n{name_token(match.group(2), key)}"

    text = GREETING_PATTERN.sub(greeting, text)
    text = SIGNOFF_PATTERN.sub(signoff, text)
    return KNOWN_FULL_NAME_PATTERN.sub(lambda m: name_token(m.group(0), key), text)


def leak_names(text: str) -> bool:
    """True if text still holds a greeting or sign-off name, or a full name from the pool."""
    for match in GREETING_PATTERN.finditer(text):
        if _is_name(match.group(2)):
            return True
    for match in SIGNOFF_PATTERN.finditer(text):
        if _is_name(match.group(2)):
            return True
    if KNOWN_FULL_NAME_PATTERN.search(text) is not None:
        return True
    return bool(person_spans(text))


def mask_text(text: str) -> str:
    text = mask_names(text)
    text = _digit_pattern_sub(PAN_PATTERN, "[MASKED_PAN]", text)
    text = EMAIL_PATTERN.sub("[MASKED_EMAIL]", text)
    text = UPI_PATTERN.sub("[MASKED_UPI]", text)
    text = _digit_pattern_sub(PHONE_PATTERN, "[MASKED_PHONE]", text)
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


_DIGIT_KINDS = frozenset({"card_number", "phone_number"})


def leak_findings(text: str) -> list[str]:
    """Names of the sensitive-value kinds still present in text. Never returns the values."""
    findings = []
    for name, pattern in _LEAK_CHECKS.items():
        if name in _DIGIT_KINDS:
            found = _digit_pattern_found(pattern, text)
        else:
            found = pattern.search(text) is not None
        if found:
            findings.append(name)
    if leak_names(text):
        findings.append("customer_name")
    return findings
