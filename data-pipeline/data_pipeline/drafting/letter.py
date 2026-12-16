"""Compose the representment letter from verbatim quotes. The model writes no letter prose.

Only fixed text and quotes appear in the letter. Each quote is followed by its citation.
"""

REQUEST_TEXT = {
    "goods_not_received": "The merchant asks the network to review the cited delivery evidence before deciding this dispute.",
    "service_not_provided": "The merchant asks the network to review the cited service evidence before deciding this dispute.",
    "fraudulent_transaction": "The merchant asks the network to review the cited customer evidence before deciding this dispute.",
    "duplicate_processing": "The merchant asks the network to review the cited transaction evidence before deciding this dispute.",
}


def compose_letter(
    *,
    dispute_id: str,
    reason_code: str,
    txn_id: str,
    amount: str,
    currency: str,
    due_at: str,
    quotes: list[tuple[str, str]],
) -> str:
    """quotes: (citation, quote) pairs in the order they should appear."""
    lines = [
        f"Representment draft for dispute {dispute_id}",
        f"Reason code: {reason_code}. Transaction: {txn_id}. Amount: {amount} {currency}. Response due: {due_at}.",
        "",
        "Evidence cited:",
    ]
    for number, (citation, quote) in enumerate(quotes, start=1):
        lines.append(f'{number}. According to {citation}, "{quote}"')
    lines += ["", f"Request: {REQUEST_TEXT[reason_code]}"]
    return "\n".join(lines)
