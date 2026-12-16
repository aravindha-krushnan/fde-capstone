"""Split masked text into chunks that keep their character offsets (retrieval plan, Phase 2).

Paragraphs are separated by blank lines. Paragraphs are grouped until a chunk would exceed
max_chars. A paragraph longer than max_chars is cut into pieces of max_chars. Every chunk is an
exact slice of the input, so text[start:end] == chunk text, and offsets can be cited.
"""

import re
from dataclasses import dataclass

DEFAULT_MAX_CHARS = 800

_PARAGRAPH = re.compile(r"\S.*?(?=\n\s*\n|\Z)", re.DOTALL)


@dataclass(frozen=True)
class Chunk:
    chunk_no: int
    start: int
    end: int
    text: str


def chunk_text(text: str, max_chars: int = DEFAULT_MAX_CHARS) -> list[Chunk]:
    if max_chars < 1:
        raise ValueError("max_chars must be at least 1")
    spans: list[tuple[int, int]] = []
    for match in _PARAGRAPH.finditer(text):
        start, end = match.start(), match.end()
        while end - start > max_chars:
            spans.append((start, start + max_chars))
            start += max_chars
        spans.append((start, end))

    groups: list[tuple[int, int]] = []
    for start, end in spans:
        if groups and end - groups[-1][0] <= max_chars:
            groups[-1] = (groups[-1][0], end)
        else:
            groups.append((start, end))
    return [Chunk(no, s, e, text[s:e]) for no, (s, e) in enumerate(groups)]
