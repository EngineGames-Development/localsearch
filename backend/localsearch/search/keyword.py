"""FTS5 keyword search with BM25 ranking and highlighted snippets."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from .query_parser import Query

HL_START, HL_END = "\x02", "\x03"   # converted to <mark> by the UI


@dataclass
class Hit:
    chunk_id: int
    file_id: int
    path: str
    name: str
    kind: str
    mtime: float
    page: int | None
    heading: str | None
    snippet: str
    score: float


def _fts_token(t: str) -> str:
    t = t.replace('"', "")
    return f'"{t}"' if t else ""


def to_match(q: Query) -> str:
    parts = [_fts_token(p) for p in q.phrases]
    words = [w for w in (re.sub(r"[^\w\-.']", " ", t).strip() for t in q.terms) if w]
    for i, w in enumerate(words):
        for sub in w.split():
            tok = _fts_token(sub)
            # Prefix-match the last word so results appear while typing.
            parts.append(tok + "*" if i == len(words) - 1 else tok)
    return " ".join(p for p in parts if p)


def filters_sql(q: Query) -> tuple[str, list]:
    clauses, args = [], []
    if q.kinds:
        clauses.append(f"f.kind IN ({','.join('?' * len(q.kinds))})"); args += q.kinds
    if q.exts:
        clauses.append(f"f.ext IN ({','.join('?' * len(q.exts))})"); args += q.exts
    for w in q.within:
        clauses.append("lower(f.path) LIKE ?"); args.append(f"%{w}%")
    if q.after is not None:
        clauses.append("f.mtime >= ?"); args.append(q.after)
    if q.before is not None:
        clauses.append("f.mtime < ?"); args.append(q.before)
    return (" AND " + " AND ".join(clauses)) if clauses else "", args


def search(conn: sqlite3.Connection, q: Query, limit: int = 50) -> list[Hit]:
    match = to_match(q)
    if not match:
        return []
    where, args = filters_sql(q)
    # Contentless FTS can't produce snippet(); we build snippets from chunks.text.
    sql = f"""
        SELECT c.id AS chunk_id, f.id AS file_id, f.path, f.name, f.kind, f.mtime,
               c.page, c.heading, c.text, bm25(chunks_fts, 1.0, 4.0) AS score
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.rowid
        JOIN files f ON f.id = c.file_id
        WHERE chunks_fts MATCH ? {where}
        ORDER BY score LIMIT ?"""
    try:
        rows = conn.execute(sql, [match, *args, limit]).fetchall()
    except sqlite3.OperationalError:
        return []
    terms = [t.strip('"*').lower() for t in match.split() if t.strip('"*')]
    return [Hit(r["chunk_id"], r["file_id"], r["path"], r["name"], r["kind"], r["mtime"],
                r["page"], r["heading"], make_snippet(r["text"], terms), -r["score"]) for r in rows]


def make_snippet(text: str, terms: list[str], width: int = 220) -> str:
    """Window around the first match, with matches wrapped in HL markers."""
    if not text:
        return ""
    import unicodedata

    def fold(s: str) -> str:  # match FTS's diacritic folding (Müller ~ Muller)
        return "".join(ch for ch in unicodedata.normalize("NFD", s.lower()) if not unicodedata.combining(ch))

    folded = fold(text)
    if len(folded) != len(text):  # rare (e.g. ligatures): fall back to plain lower()
        folded = text.lower()
        fterms = [t.lower() for t in terms]
    else:
        fterms = [fold(t) for t in terms]
    pat = re.compile(r"\b(" + "|".join(re.escape(t) for t in fterms if t) + r")\w*", re.UNICODE) if fterms else None
    m = pat.search(folded) if pat else None
    center = m.start() if m else 0
    start = max(0, center - width // 3)
    end = min(len(text), start + width)
    if start > 0:
        sp = text.find(" ", start)
        start = sp + 1 if 0 <= sp < center else start
    out, pos = [], start
    for mm in (pat.finditer(folded, start, end) if pat else []):
        out += [text[pos:mm.start()], HL_START, text[mm.start():mm.end()], HL_END]
        pos = mm.end()
    out.append(text[pos:end])
    s = "".join(out).replace("\n", " ")
    return ("…" if start > 0 else "") + s + ("…" if end < len(text) else "")
