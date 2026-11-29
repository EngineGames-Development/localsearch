"""Plain text, Markdown and code files."""
from __future__ import annotations

import re
from pathlib import Path

from .base import Extracted, Section, register

# Markdown -> plain text for the index and snippets (previews render the raw file).
_MD_RULES = [
    (re.compile(r"!\[([^\]]*)\]\([^)]*\)"), r"\1"),           # images -> alt text
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),            # links -> label
    (re.compile(r"^\s{0,3}#{1,6}\s+", re.M), ""),               # heading markers
    (re.compile(r"^\s{0,3}>\s?", re.M), ""),                    # blockquotes
    (re.compile(r"^\s*[-*+]\s+\[[ xX]\]\s+", re.M), ""),         # task list boxes
    (re.compile(r"^\s*[-*+]\s+", re.M), ""),                    # bullets
    (re.compile(r"^\s*(```|~~~).*$", re.M), ""),                 # code fences
    (re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1"), r"\2"),        # bold
    (re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?!\w)"), r"\1"), # italic
    (re.compile(r"`([^`]+)`"), r"\1"),                          # inline code
    (re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", re.M), ""),       # table separator rows
    (re.compile(r"\s*\|\s*"), " · "),                            # table cells
    (re.compile(r"<[^>]+>"), " "),                               # inline HTML
]


def md_to_text(md: str) -> str:
    for pat, repl in _MD_RULES:
        md = pat.sub(repl, md)
    return md

TEXT_EXTS = (".txt", ".text", ".log", ".csv", ".json", ".yaml", ".yml", ".toml", ".ini",
             ".py", ".js", ".ts", ".html", ".css", ".xml", ".rst", ".tex")


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):  # cp1252 covers older German Windows files
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


@register(*TEXT_EXTS)
def extract_text(path: Path) -> Extracted:
    return Extracted("text", [Section(read_text(path))])


@register(".md", ".markdown")
def extract_markdown(path: Path) -> Extracted:
    """Split by headings so chunks carry their section title."""
    sections: list[Section] = []
    heading, buf = None, []
    in_code = False
    for line in read_text(path).splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        if not in_code and line.startswith("#"):
            if any(s.strip() for s in buf):
                sections.append(Section(md_to_text("\n".join(buf)), heading=heading))
            heading, buf = line.lstrip("#").strip(), [line]
        else:
            buf.append(line)
    if any(s.strip() for s in buf):
        sections.append(Section(md_to_text("\n".join(buf)), heading=heading))
    return Extracted("text", sections)
