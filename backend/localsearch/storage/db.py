"""SQLite connection and schema management."""
from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path


class Connection(sqlite3.Connection):
    vec_enabled: bool = False


def _migrate(conn: sqlite3.Connection) -> None:
    """Upgrade databases created by earlier versions."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chunks)")}
    if cols and "embedded" not in cols:
        conn.execute("ALTER TABLE chunks ADD COLUMN embedded INTEGER NOT NULL DEFAULT 0")
        conn.commit()


def connect(db_path: Path, tokenizer: str = "unicode61 remove_diacritics 2") -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False, factory=Connection)
    conn.row_factory = sqlite3.Row
    _migrate(conn)
    conn.executescript(resources.files("localsearch.storage").joinpath("schema.sql").read_text())
    from ..embeddings.store import load_extension
    conn.vec_enabled = load_extension(conn)
    # FTS5 index over chunk text and file name, kept in sync by triggers.
    conn.executescript(f"""
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
        text, name, content='', contentless_delete=1, tokenize='{tokenizer}'
    );
    """)
    conn.commit()
    return conn
