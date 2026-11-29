"""Combine rankers and group hits by file. Semantic ranker joins in phase 2."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from . import keyword, semantic
from .query_parser import parse

RRF_K = 60


@dataclass
class FileResult:
    file_id: int
    path: str
    name: str
    kind: str
    mtime: float
    score: float
    snippets: list[dict] = field(default_factory=list)
    matched: set[str] = field(default_factory=set)  # {"keyword", "semantic"}


def rrf(*rankings: list[keyword.Hit]) -> dict[int, float]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (RRF_K + rank + 1)
    return scores


def search(conn: sqlite3.Connection, raw: str, limit: int = 20, snippets_per_file: int = 3,
           encoder=None, min_similarity: float = 0.25, mode: str = "hybrid", relative: float = 0.7) -> list[FileResult]:
    """mode: hybrid | keyword | semantic. Semantic needs an encoder."""
    q = parse(raw)
    kw = keyword.search(conn, q, limit=100) if mode != "semantic" else []
    sem = (semantic.search(conn, q, encoder, limit=100, min_similarity=min_similarity, relative=relative)
           if encoder is not None and mode != "keyword" else [])
    rankings = [kw, sem]
    scores = rrf(*rankings)
    source = {h.chunk_id: "keyword" for h in kw}
    for h in sem:
        source[h.chunk_id] = "both" if h.chunk_id in source else "semantic"
    # Prefer keyword hits for display: their snippets carry highlights.
    hits = {h.chunk_id: h for h in sem}
    hits.update({h.chunk_id: h for h in kw})
    files: dict[int, FileResult] = {}
    for cid in sorted(scores, key=scores.get, reverse=True):
        h = hits[cid]
        fr = files.get(h.file_id)
        if fr is None:
            fr = files[h.file_id] = FileResult(h.file_id, h.path, h.name, h.kind, h.mtime, 0.0)
        fr.matched |= {"keyword", "semantic"} if source[cid] == "both" else {source[cid]}
        fr.score += scores[cid] if not fr.snippets else scores[cid] * 0.25  # diminishing returns
        if len(fr.snippets) < snippets_per_file and h.snippet:
            fr.snippets.append({"chunk_id": cid, "page": h.page, "heading": h.heading, "text": h.snippet})
    return sorted(files.values(), key=lambda f: f.score, reverse=True)[:limit]
