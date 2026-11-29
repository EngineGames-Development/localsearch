"""File -> extract -> chunk -> store. Idempotent and incremental."""
from __future__ import annotations

import fnmatch
import hashlib
import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from ..config import Config
from ..embeddings.store import delete_vectors
from ..extractors import extractor_for, ocr, supported_exts
from .chunker import chunk_sections

log = logging.getLogger(__name__)

# Bump when extraction/chunking changes, so existing files are re-read once.
EXTRACT_VERSION = "2"


@dataclass
class IndexStats:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    errors: int = 0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class Indexer:
    def __init__(self, conn: sqlite3.Connection, cfg: Config):
        self.conn = conn
        self.cfg = cfg
        self.exts = supported_exts()
        ocr.configure(cfg)
        row = conn.execute("SELECT value FROM meta WHERE key = 'extract_version'").fetchone()
        if not row or row[0] != EXTRACT_VERSION:
            with conn:
                conn.execute("UPDATE files SET mtime = 0, sha256 = ''")  # forces re-extract on next scan
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('extract_version', ?)", (EXTRACT_VERSION,))
        self._check_ocr_engine()

    def _check_ocr_engine(self) -> None:
        """If the OCR engine changed (e.g. Tesseract was just installed), re-read images and PDFs once."""
        name = ocr.engine_name()
        row = self.conn.execute("SELECT value FROM meta WHERE key = 'ocr_engine'").fetchone()
        if row and row[0] == name:
            return
        with self.conn:
            if row:
                log.info("OCR engine changed (%s -> %s): re-reading images and PDFs", row[0], name)
                self.conn.execute("UPDATE files SET mtime = 0, sha256 = '' WHERE kind IN ('image', 'pdf')")
            self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('ocr_engine', ?)", (name,))

    # -- filtering -------------------------------------------------------
    def root_for(self, path: Path) -> Path | None:
        for root in self.cfg.roots:
            try:
                path.resolve().relative_to(root.resolve())
                return root
            except ValueError:
                continue
        return None

    def is_candidate(self, path: Path, root: Path) -> bool:
        if path.suffix.lower() not in self.exts:
            return False
        rel_parts = path.relative_to(root).parts
        for pat in self.cfg.ignore:
            if pat.endswith("/*"):  # directory pattern, e.g. ".git/*"
                if any(fnmatch.fnmatch(d, pat[:-2]) for d in rel_parts[:-1]):
                    return False
            elif fnmatch.fnmatch(path.name, pat):
                return False
        return True

    def walk(self) -> Iterator[tuple[Path, Path]]:
        for root in self.cfg.roots:
            if not root.is_dir():
                log.warning("root missing: %s", root)
                continue
            for p in root.rglob("*"):
                try:
                    if p.is_file() and self.is_candidate(p, root):
                        yield p, root
                except OSError:
                    continue

    # -- indexing --------------------------------------------------------
    def index_path(self, path: Path, root: Path | None = None) -> str:
        """Returns 'added' | 'updated' | 'unchanged' | 'removed' | 'error' | 'skipped'."""
        root = root or self.root_for(path)
        if root is None:
            return "skipped"
        if not path.exists():
            return "removed" if self.remove_path(path) else "skipped"
        if not self.is_candidate(path, root):
            return "skipped"
        st = path.stat()
        if st.st_size > self.cfg.max_file_mb * 1024 * 1024:
            return "skipped"
        key = str(path.resolve())
        row = self.conn.execute("SELECT id, size, mtime, sha256 FROM files WHERE path=?", (key,)).fetchone()
        if row and row["size"] == st.st_size and row["mtime"] == st.st_mtime:
            return "unchanged"
        digest = sha256_file(path)
        if row and row["sha256"] == digest:
            self.conn.execute("UPDATE files SET mtime=? WHERE id=?", (st.st_mtime, row["id"]))
            self.conn.commit()
            return "unchanged"

        status, error, kind, chunks = "ok", None, "other", []
        try:
            extracted = extractor_for(path)(path)
            kind = extracted.kind
            chunks = chunk_sections(extracted.sections)
            if not chunks:
                status = "empty"
        except Exception as e:  # corrupt PDFs, permission errors, ...
            log.warning("extract failed %s: %s", path, e)
            status, error = "error", f"{type(e).__name__}: {e}"

        with self.conn:
            if row:
                self._delete_chunks(row["id"])
                self.conn.execute(
                    "UPDATE files SET size=?, mtime=?, sha256=?, kind=?, status=?, error=?, indexed_at=? WHERE id=?",
                    (st.st_size, st.st_mtime, digest, kind, status, error, time.time(), row["id"]))
                file_id = row["id"]
            else:
                cur = self.conn.execute(
                    "INSERT INTO files(path, root, name, ext, size, mtime, sha256, kind, status, error, indexed_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (key, str(root), path.name, path.suffix.lower(), st.st_size, st.st_mtime, digest,
                     kind, status, error, time.time()))
                file_id = cur.lastrowid
            # The file name is indexed with the first chunk, or alone if there is no text.
            name_terms = path.stem.replace("_", " ").replace("-", " ")
            if not chunks:
                self.conn.execute(
                    "INSERT INTO chunks(file_id, ord, page, heading, char_start, char_end, text) VALUES (?,?,?,?,?,?,?)",
                    (file_id, 0, None, None, 0, 0, ""))
                cid = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                self.conn.execute("INSERT INTO chunks_fts(rowid, text, name) VALUES (?,?,?)", (cid, "", name_terms))
            for i, c in enumerate(chunks):
                cur = self.conn.execute(
                    "INSERT INTO chunks(file_id, ord, page, heading, char_start, char_end, text) VALUES (?,?,?,?,?,?,?)",
                    (file_id, i, c.page, c.heading, c.char_start, c.char_end, c.text))
                self.conn.execute("INSERT INTO chunks_fts(rowid, text, name) VALUES (?,?,?)",
                                  (cur.lastrowid, c.text, name_terms if i == 0 else ""))
        if status == "error":
            return "error"
        return "updated" if row else "added"

    def _delete_chunks(self, file_id: int) -> None:
        ids = [r[0] for r in self.conn.execute("SELECT id FROM chunks WHERE file_id=?", (file_id,))]
        self.conn.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in ids])
        delete_vectors(self.conn, ids)
        self.conn.execute("DELETE FROM chunks WHERE file_id=?", (file_id,))

    def remove_path(self, path: Path) -> bool:
        key = str(path.resolve())
        row = self.conn.execute("SELECT id FROM files WHERE path=?", (key,)).fetchone()
        if not row:
            return False
        with self.conn:
            self._delete_chunks(row["id"])
            self.conn.execute("DELETE FROM files WHERE id=?", (row["id"],))
        return True

    def reconcile(self, progress=None) -> IndexStats:
        """Full scan: index new/changed files, drop ones that disappeared."""
        stats = IndexStats()
        seen: set[str] = set()
        for path, root in self.walk():
            seen.add(str(path.resolve()))
            result = self.index_path(path, root)
            if result in ("added", "updated", "unchanged", "removed"):
                setattr(stats, result, getattr(stats, result) + 1)
            elif result == "error":
                stats.errors += 1
            if progress:
                progress(path, result)
        for row in self.conn.execute("SELECT path FROM files").fetchall():
            if row["path"] not in seen:
                self.remove_path(Path(row["path"]))
                stats.removed += 1
        return stats
