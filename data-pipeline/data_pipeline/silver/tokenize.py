"""Subnet-aware tokenisation of network identifiers at ingestion (brief: Data Protection, device and network).

- An IPv4 address becomes IP-SUBNET-TOKEN-<8 hex>: a keyed HMAC-SHA256 of its /24 prefix. Addresses in
  the same /24 share a token, so ring correlation still links them, and the address itself is never stored.
- The key comes from COPILOT_TOKEN_KEY. It is never written to code, logs or errors. Without it, a raw
  address cannot be tokenised and ingestion refuses it.
- A value that is already a subnet token passes through unchanged (the seed uses this form).
- Any other value is refused. The error names the field, never the value.

Scope: structured `ip` fields in transactions and device events. Free-text IPv4 addresses are still
replaced by [MASKED_IP] in silver/masking.py; that is a stated limit, not a subnet token.
"""

import hashlib
import hmac
import ipaddress
import os
import re
from typing import Any

KEY_ENV = "COPILOT_TOKEN_KEY"
TOKEN_PREFIX = "IP-SUBNET-TOKEN-"
_EXISTING_TOKEN = re.compile(r"^IP-SUBNET-TOKEN-[A-Z0-9]{5,16}$")


class TokenKeyMissing(RuntimeError):
    """A raw address needs tokenising and COPILOT_TOKEN_KEY is not set."""


def _key() -> bytes:
    value = os.environ.get(KEY_ENV, "")
    if len(value) < 16:
        raise TokenKeyMissing(f"{KEY_ENV} must be set to at least 16 characters to tokenise addresses")
    return value.encode("utf-8")


def subnet_token(address: str, key: bytes | None = None) -> str:
    """Token for the /24 that contains an IPv4 address. Raises ValueError with no echo of the address."""
    try:
        parsed = ipaddress.IPv4Address(address)
    except (ValueError, ipaddress.AddressValueError):
        raise ValueError("not an IPv4 address") from None
    prefix = str(ipaddress.IPv4Network(f"{parsed}/24", strict=False).network_address)
    digest = hmac.new(key or _key(), prefix.encode("ascii"), hashlib.sha256).hexdigest()[:8].upper()
    return TOKEN_PREFIX + digest


def network_token(value: str) -> str:
    """The stored form of a network identifier: a subnet token, passed through if it already is one."""
    if not isinstance(value, str):
        raise ValueError("network identifier must be text")
    if _EXISTING_TOKEN.match(value):
        return value
    return subnet_token(value)


def tokenise_rows(rows: list[dict[str, Any]], field: str = "ip") -> list[dict[str, Any]]:
    """Replace a raw address in each row's field with its subnet token. Rows are copied, not changed."""
    out = []
    for index, row in enumerate(rows):
        if field not in row:
            out.append(row)
            continue
        try:
            out.append({**row, field: network_token(row[field])})
        except ValueError as error:
            raise ValueError(f"row {index}: field {field} is {error}") from None
    return out
