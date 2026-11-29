"""Vector storage with sqlite-vec. One row per chunk, rowid = chunks.id."""
from __future__ import annotations

import logging
import sqlite3

import numpy as np

from .encoder import Encoder

log = logging.getLogger(__name__)


def load_extension(conn: sqlite3.Connection) -> bool:
    try:
        import sqlite_vec
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return True
    except (ImportError, AttributeError, sqlite3.OperationalError) as e:
        log.warning("sqlite-vec unavailable, semantic search disabled: %s", e)
        return False


def has_vec_table(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name='chunks_vec'").fetchone() is not None


def ensure_vec_table(conn: sqlite3.Connection, encoder: Encoder) -> None:
    """Create the vector table; if the model or its size changed, drop it and re-embed everything."""
    meta = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('embed_model', 'embed_dim')").fetchall())
    if meta.get("embed_model") != encoder.model_name or meta.get("embed_dim") != str(encoder.dim):
        if meta:
            log.warning("embedding model changed (%s -> %s): re-embedding all chunks",
                        meta.get("embed_model"), encoder.model_name)
        with conn:
            conn.execute("DROP TABLE IF EXISTS chunks_vec")
            conn.execute("UPDATE chunks SET embedded = 0")
            conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                             [("embed_model", encoder.model_name), ("embed_dim", str(encoder.dim))])
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0("
                 f"embedding float[{encoder.dim}] distance_metric=cosine)")
    conn.commit()


def passage_text(name: str, heading: str | None, text: str) -> str:
    """Prefix the file name and heading so the vector knows where the chunk comes from."""
    stem = name.rsplit(".", 1)[0].replace("_", " ").replace("-", " ")
    head = f" — {heading}" if heading else ""
    return f"{stem}{head}\n{text}" if text else stem


def embed_pending(conn: sqlite3.Connection, encoder: Encoder, batch: int = 64, progress=None,
                  max_batches: int | None = None) -> int:
    """Embed every chunk that has no vector yet. Safe to stop and resume at any time."""
    total = batches = 0
    while max_batches is None or batches < max_batches:
        batches += 1
        rows = conn.execute(
            "SELECT c.id, c.heading, c.text, f.name FROM chunks c JOIN files f ON f.id = c.file_id"
            " WHERE c.embedded = 0 ORDER BY f.mtime DESC, c.id LIMIT ?", (batch,)).fetchall()
        if not rows:
            return total
        vecs = encoder.embed_passages([passage_text(r["name"], r["heading"], r["text"]) for r in rows])
        with conn:
            for r, v in zip(rows, vecs, strict=True):
                conn.execute("DELETE FROM chunks_vec WHERE rowid = ?", (r["id"],))
                conn.execute("INSERT INTO chunks_vec(rowid, embedding) VALUES (?, ?)", (r["id"], v.astype(np.float32).tobytes()))
            conn.executemany("UPDATE chunks SET embedded = 1 WHERE id = ?", [(r["id"],) for r in rows])
        total += len(rows)
        if progress:
            progress(total)
    return total


def delete_vectors(conn: sqlite3.Connection, chunk_ids: list[int]) -> None:
    if chunk_ids and has_vec_table(conn):
        conn.executemany("DELETE FROM chunks_vec WHERE rowid = ?", [(i,) for i in chunk_ids])
