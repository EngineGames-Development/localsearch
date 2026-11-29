"""Parse `type:pdf in:downloads after:2026-01 before:2026-06 "exact phrase" words`."""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from datetime import datetime

TYPE_ALIASES = {
    "pdf": ["pdf"], "md": ["text"], "text": ["text"], "txt": ["text"],
    "image": ["image"], "img": ["image"], "bild": ["image"],
}


@dataclass
class Query:
    terms: list[str] = field(default_factory=list)
    phrases: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    exts: list[str] = field(default_factory=list)
    within: list[str] = field(default_factory=list)
    after: float | None = None
    before: float | None = None

    @property
    def text(self) -> str:
        return " ".join(self.phrases + self.terms)


def _date(s: str) -> float:
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).timestamp()
        except ValueError:
            pass
    raise ValueError(f"bad date: {s}")


def parse(raw: str) -> Query:
    q = Query()
    try:
        tokens = shlex.split(raw, posix=True)
    except ValueError:  # unbalanced quote while typing
        tokens = raw.replace('"', " ").split()
    quoted = set(re.findall(r'"([^"]+)"', raw))
    for tok in tokens:
        key, sep, val = tok.partition(":")
        k = key.lower()
        if sep and val:
            try:
                if k in ("type", "typ"):
                    v = val.lower().lstrip(".")
                    if v in TYPE_ALIASES:
                        q.kinds += TYPE_ALIASES[v]
                    else:
                        q.exts.append("." + v)
                    continue
                if k in ("in", "im"):
                    q.within.append(val.lower())
                    continue
                if k in ("after", "nach"):
                    q.after = _date(val)
                    continue
                if k in ("before", "vor"):
                    q.before = _date(val)
                    continue
            except ValueError:
                pass
        (q.phrases if tok in quoted and " " in tok else q.terms).append(tok)
    return q
