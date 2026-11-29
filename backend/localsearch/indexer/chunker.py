"""Split extracted sections into overlapping, word-aligned chunks."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..extractors import Section

_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n{3,}")


@dataclass
class Chunk:
    text: str
    page: int | None
    heading: str | None
    char_start: int
    char_end: int


def normalize(text: str) -> str:
    return _NL.sub("\n\n", _WS.sub(" ", text)).strip()


def chunk_sections(sections: list[Section], size: int = 1600, overlap: int = 240) -> list[Chunk]:
    """size/overlap are in characters (~400/60 tokens)."""
    chunks: list[Chunk] = []
    for sec in sections:
        text = normalize(sec.text)
        if not text:
            continue
        start = 0
        while start < len(text):
            end = min(start + size, len(text))
            if end < len(text):  # break at paragraph, sentence or word boundary
                window = text[start:end]
                for sep in ("\n\n", ". ", "\n", " "):
                    cut = window.rfind(sep)
                    if cut > size // 2:
                        end = start + cut + len(sep)
                        break
            chunks.append(Chunk(text[start:end].strip(), sec.page, sec.heading, start, end))
            if end >= len(text):
                break
            nxt = end - overlap
            sp = text.find(" ", nxt)
            start = sp + 1 if 0 <= sp < end else nxt
    return chunks
