"""Real-time indexing: watchdog events -> debounced queue -> background worker.

The worker owns its own SQLite connection (WAL lets the API read concurrently).
On start it reconciles the whole index, so changes made while the app was closed are picked up.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..config import Config
from ..embeddings.store import embed_pending, ensure_vec_table
from ..storage.db import connect
from .pipeline import Indexer

log = logging.getLogger(__name__)


@dataclass
class Status:
    phase: str = "starting"          # starting | scanning | embedding | watching | stopped
    scanned: int = 0
    queued: int = 0
    embedded_pending: int = 0
    last_indexed: str | None = None
    semantic: bool = False
    errors: int = 0
    version: int = 0                 # bumps on every change, for SSE
    recent: list[dict] = field(default_factory=list)


class IndexService:
    def __init__(self, cfg: Config, debounce: float = 2.0, encoder_factory=None, watch: bool = True):
        self.cfg = cfg
        self.debounce = debounce
        self.watch = watch
        self.status = Status()
        self.encoder = None
        self._encoder_factory = encoder_factory
        self._pending: dict[str, float] = {}       # path -> due time
        self._cv = threading.Condition()
        self._stop = threading.Event()
        self._full_scan = threading.Event()
        self._thread: threading.Thread | None = None
        self._observer = None
        self.idle = threading.Event()             # set when nothing is queued or running (tests)
        self._reload_encoder = False

    # -- public ------------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="indexer", daemon=True)
        self._thread.start()
        if self.watch:
            self._start_observer()

    def stop(self) -> None:
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=5)
        if self._thread:
            self._thread.join(timeout=10)
        self._set(phase="stopped")

    def schedule(self, path: str | Path, delay: float | None = None) -> None:
        due = time.monotonic() + (self.debounce if delay is None else delay)
        with self._cv:
            self._pending[str(path)] = due      # re-scheduling resets the timer (debounce)
            self.idle.clear()
            self._cv.notify_all()
        self._set(queued=len(self._pending))

    def request_full_scan(self) -> None:
        self._full_scan.set()
        self.idle.clear()
        with self._cv:
            self._cv.notify_all()

    def reconfigure(self, changed: list[str]) -> None:
        """Apply settings changed in self.cfg (same object the API edits)."""
        if not changed:
            return
        if {"roots"} & set(changed) and self.watch:
            self._restart_observer()
        if {"semantic"} & set(changed):
            self._reload_encoder = True
        if set(changed) - {"semantic_min_similarity"}:
            self.request_full_scan()

    def _restart_observer(self) -> None:
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._observer = None
        self._start_observer()

    def snapshot(self) -> dict:
        return asdict(self.status)

    # -- internals -----------------------------------------------------------
    def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self.status, k, v)
        self.status.version += 1

    def _record(self, path: str, result: str) -> None:
        if result in ("unchanged", "skipped"):
            return
        self.status.recent = ([{"path": path, "result": result, "at": time.time()}] + self.status.recent)[:20]
        self._set(last_indexed=path, errors=self.status.errors + (result == "error"))

    def _load_encoder(self, conn) -> None:
        if not (self.cfg.semantic and conn.vec_enabled):
            return
        try:
            if self._encoder_factory:
                enc = self._encoder_factory()
            else:
                from ..embeddings.encoder import get_encoder
                enc = get_encoder(self.cfg.embedding_model, self.cfg.model_dir)
            ensure_vec_table(conn, enc)
            self.encoder = enc
            self._set(semantic=True)
        except Exception as e:
            log.warning("semantic search disabled: %s: %s", type(e).__name__, e)

    def _embed(self, conn, ix) -> None:
        if not self.encoder:
            return
        pending = lambda: conn.execute("SELECT COUNT(*) FROM chunks WHERE embedded = 0").fetchone()[0]  # noqa: E731
        n = pending()
        if not n:
            return
        self._set(phase="embedding", embedded_pending=n)
        # Small batches so fresh file events aren't stuck behind a long backlog.
        while not self._stop.is_set():
            done = embed_pending(conn, self.encoder, batch=32, progress=None, max_batches=1)
            self._set(embedded_pending=pending())
            if not done:
                break
            if self._due_paths(peek=True):
                self._process_due(conn, ix)

    def _due_paths(self, peek: bool = False) -> list[str]:
        now = time.monotonic()
        with self._cv:
            due = [p for p, t in self._pending.items() if t <= now]
            if not peek:
                for p in due:
                    del self._pending[p]
        return due

    def _process_due(self, conn, ix: Indexer) -> None:
        for p in self._due_paths():
            path = Path(p)
            try:
                if path.is_dir():
                    for f in path.rglob("*"):
                        if f.is_file():
                            self._record(str(f), ix.index_path(f))
                elif path.exists():
                    self._record(p, ix.index_path(path))
                else:
                    # deleted file or folder: drop everything at or under this path
                    rows = conn.execute("SELECT path FROM files WHERE path = ? OR path LIKE ? ESCAPE '\\'",
                                        (str(path.resolve()), _like_prefix(path.resolve()))).fetchall()
                    for r in rows:
                        ix.remove_path(Path(r["path"]))
                        self._record(r["path"], "removed")
            except Exception as e:  # never let one file kill the worker
                log.exception("indexing %s failed", p)
                self._record(p, "error")
                log.debug("%s", e)
        self._set(queued=len(self._pending))

    def _run(self) -> None:
        conn = connect(self.cfg.db_path, self.cfg.fts_tokenizer)
        ix = Indexer(conn, self.cfg)
        self._full_scan.set()
        self._load_encoder(conn)
        while not self._stop.is_set():
            if self._full_scan.is_set():
                self._full_scan.clear()
                self._set(phase="scanning", scanned=0)
                ix = Indexer(conn, self.cfg)          # picks up changed OCR / ignore settings
                if self._reload_encoder:
                    self._reload_encoder = False
                    if self.cfg.semantic and self.encoder is None:
                        self._load_encoder(conn)
                    elif not self.cfg.semantic:
                        self.encoder = None
                        self._set(semantic=False)

                def progress(path, result):
                    self.status.scanned += 1
                    self._record(str(path), result)
                ix.reconcile(progress)
            self._process_due(conn, ix)
            self._embed(conn, ix)
            with self._cv:
                if self._stop.is_set():
                    break
                if not self._pending and not self._full_scan.is_set():
                    self._set(phase="watching", queued=0)
                    self.idle.set()
                    self._cv.wait()
                else:
                    nxt = min(self._pending.values(), default=time.monotonic())
                    self._cv.wait(timeout=max(0.05, nxt - time.monotonic()))
        conn.close()

    def _start_observer(self) -> None:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer

        svc = self

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                if event.event_type in ("opened", "closed_no_write"):
                    return
                svc.schedule(event.src_path)
                dest = getattr(event, "dest_path", None)
                if dest:                     # rename: old path removed, new path indexed
                    svc.schedule(dest)

        self._observer = Observer()
        for root in self.cfg.roots:
            if root.is_dir():
                self._observer.schedule(Handler(), str(root), recursive=True)
            else:
                log.warning("not watching missing folder %s", root)
        self._observer.start()


def _like_prefix(path: Path) -> str:
    s = str(path).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    sep = "\\\\" if "\\" in str(path) else "/"
    return s + sep + "%"
