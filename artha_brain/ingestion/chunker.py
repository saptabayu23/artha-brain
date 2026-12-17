"""Split sections into chunks that fit the embedding model.

Strategy, simplest that works for project documents:
  1. never cross a section boundary (keeps heading / page citations exact);
  2. pack whole paragraphs up to target_tokens;
  3. a paragraph that is too long is split by sentence, then by words;
  4. each new chunk starts with up to overlap_tokens of the previous chunk's tail,
     so a fact split across a boundary is still found.
Token counts come from the embedding model's own tokenizer (passed in as count_tokens).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from artha_brain.ingestion.parsers import Section

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")


@dataclass
class Chunk:
    text: str
    heading: str | None
    page: int | None
    token_count: int


def _split_long(text: str, count: Callable[[str], int], limit: int) -> list[str]:
    """Split one oversize paragraph into pieces of at most `limit` tokens."""
    pieces: list[str] = []
    current: list[str] = []
    for sentence in (s for s in _SENTENCE_END.split(text) if s.strip()):
        if count(sentence) > limit:
            # A single sentence beyond the limit (a long table row, a log line): split by words.
            words, part = sentence.split(), []
            for word in words:
                if part and count(" ".join(part + [word])) > limit:
                    pieces.append(" ".join(part))
                    part = []
                part.append(word)
            if part:
                pieces.append(" ".join(part))
            continue
        candidate = " ".join(current + [sentence])
        if current and count(candidate) > limit:
            pieces.append(" ".join(current))
            current = [sentence]
        else:
            current.append(sentence)
    if current:
        pieces.append(" ".join(current))
    return pieces


def _tail(text: str, count: Callable[[str], int], overlap: int) -> str:
    """The last whole sentences of `text` that fit in `overlap` tokens."""
    if overlap <= 0:
        return ""
    sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
    tail: list[str] = []
    for sentence in reversed(sentences):
        if count(" ".join([sentence] + tail)) > overlap:
            break
        tail.insert(0, sentence)
    return " ".join(tail)


def chunk_sections(
    sections: list[Section],
    count_tokens: Callable[[str], int],
    target_tokens: int = 350,
    overlap_tokens: int = 50,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section in sections:
        units: list[str] = []
        for para in (p.strip() for p in section.text.split("\n\n")):
            if not para:
                continue
            if count_tokens(para) > target_tokens:
                units.extend(_split_long(para, count_tokens, target_tokens - overlap_tokens))
            else:
                units.append(para)

        current: list[str] = []
        for unit in units:
            candidate = "\n\n".join(current + [unit])
            if current and count_tokens(candidate) > target_tokens:
                text = "\n\n".join(current)
                chunks.append(Chunk(text, section.heading, section.page, count_tokens(text)))
                tail = _tail(text, count_tokens, overlap_tokens)
                current = [tail, unit] if tail else [unit]
                if count_tokens("\n\n".join(current)) > target_tokens:
                    current = [unit]
            else:
                current.append(unit)
        if current:
            text = "\n\n".join(current)
            chunks.append(Chunk(text, section.heading, section.page, count_tokens(text)))
    return chunks
