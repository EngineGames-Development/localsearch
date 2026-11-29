"""Nearest-neighbour search over chunk embeddings (sqlite-vec)."""
from __future__ import annotations

import sqlite3

import numpy as np

from ..embeddings.encoder import Encoder
from ..embeddings.store import has_vec_table
from .keyword import Hit, filters_sql, make_snippet
from .query_parser import Query


def search(conn: sqlite3.Connection, q: Query, encoder: Encoder, limit: int = 50,
           min_similarity: float = 0.25, relative: float = 0.7) -> list[Hit]:
    """Keep a neighbour only if it is above `min_similarity` AND within `relative` of the best one.

    Absolute scores vary a lot by query (a correct match can score 0.28, a wrong one 0.34), but the
    right document is consistently well ahead of the rest; measured on DE/EN queries this keeps
    every correct match and drops every wrong one, where a fixed 0.35 cutoff missed 2 of 16.
    """
    text = q.text.strip()
    if len(text) < 3 or not has_vec_table(conn):
        return []
    vec = encoder.embed_query(text).astype(np.float32).tobytes()
    where, args = filters_sql(q)
    # Filters run after the KNN step, so fetch extra neighbours when filtering.
    k = limit * (8 if where else 2)
    sql = f"""
        WITH knn AS (SELECT rowid, distance FROM chunks_vec WHERE embedding MATCH ? AND k = ?)
        SELECT c.id AS chunk_id, f.id AS file_id, f.path, f.name, f.kind, f.mtime,
               c.page, c.heading, c.text, 1.0 - knn.distance AS sim
        FROM knn JOIN chunks c ON c.id = knn.rowid JOIN files f ON f.id = c.file_id
        WHERE 1=1 {where}
        ORDER BY knn.distance LIMIT ?"""
    rows = conn.execute(sql, [vec, k, *args, limit]).fetchall()
    if not rows:
        return []
    cutoff = max(min_similarity, rows[0]["sim"] * relative)   # rows are sorted best-first
    terms = [t.lower() for t in q.terms + q.phrases]
    return [Hit(r["chunk_id"], r["file_id"], r["path"], r["name"], r["kind"], r["mtime"],
                r["page"], r["heading"], make_snippet(r["text"], terms), r["sim"])
            for r in rows if r["sim"] >= cutoff]
