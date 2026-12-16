"""Synthetic customer-name pool and name pseudonyms (W1, names masking).

The pool is the generator's input for the customer-names revision (seed-small-evidence-v4) and
the known-name list for masking. Both use these lists, so the generator and the masker cannot
drift apart. The names are generic and synthetic; they are not records about real customers.

Pseudonyms: a name becomes CUSTOMER-TOKEN-<8 hex>, a keyed HMAC-SHA256 of the normalised full name.
The same customer gets the same token in every source. The key comes from COPILOT_TOKEN_KEY and is
never stored; without it, a name cannot be tokenised and masking refuses (see silver/masking.py).
"""

import hashlib
import hmac
import re

FIRST_NAMES = (
    "Asha", "Bharat", "Chitra", "Dinesh", "Esha", "Farhan", "Geeta", "Harish", "Ishaan", "Jaya",
    "Karthik", "Lakshmi", "Manoj", "Nandini", "Omar", "Priya", "Rahul", "Sana", "Tarun", "Uma",
    "Vikram", "Waheeda", "Yash", "Zara", "Anil", "Bindu", "Charu", "Deepak", "Elena", "Gopal",
)
LAST_NAMES = (
    "Iyer", "Menon", "Patel", "Sharma", "Nair", "Reddy", "Khan", "Gupta", "Verma", "Pillai",
    "Rao", "Joshi", "Mehta", "Kulkarni", "Das", "Bose", "Shetty", "Varma", "Chopra", "Naidu",
    "Hegde", "Malhotra", "Kapoor", "Desai", "Sen", "Ghosh", "Thomas", "Mathew", "Bhat", "Saxena",
)

KNOWN_FULL_NAMES = frozenset(f"{first} {last}" for first in FIRST_NAMES for last in LAST_NAMES)
KNOWN_FULL_NAME_PATTERN = re.compile(
    r"\b(?:" + "|".join(f"{first} {last}" for first in FIRST_NAMES for last in LAST_NAMES) + r")\b"
)

NAME_TOKEN_PREFIX = "CUSTOMER-TOKEN-"


def name_token(name: str, key: bytes) -> str:
    """Stable token for a customer name. Case and spacing do not change the token."""
    normalised = " ".join(name.split()).casefold()
    digest = hmac.new(key, normalised.encode("utf-8"), hashlib.sha256).hexdigest()[:8].upper()
    return NAME_TOKEN_PREFIX + digest
