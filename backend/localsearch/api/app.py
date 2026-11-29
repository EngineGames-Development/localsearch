"""Local HTTP API. Binds to 127.0.0.1 only; every /api call needs the per-run token."""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import secrets
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse

from ..config import Config
from ..extractors import ocr
from ..indexer.watcher import IndexService
from ..search import hybrid
from ..search.keyword import HL_END, HL_START
from ..storage.db import connect

mimetypes.add_type("text/javascript", ".mjs")  # pdf.js worker; Windows registry may lack it

UI_DIR = Path(__file__).resolve().parents[3] / "frontend" / "dist"
PREVIEW_CHARS = 20_000
FILE_CSP = "sandbox; default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"


def create_app(cfg: Config, service: IndexService | None = None, token: str | None = None) -> FastAPI:
    token = token or os.environ.get("LOCALSEARCH_TOKEN") or secrets.token_urlsafe(24)
    service = service or IndexService(cfg)
    local = threading.local()          # one read connection per server thread
    allowed_hosts = {f"127.0.0.1:{cfg.port}", f"localhost:{cfg.port}", "testserver"}

    def db():
        if not hasattr(local, "conn"):
            local.conn = connect(cfg.db_path, cfg.fts_tokenizer)
        return local.conn

    @asynccontextmanager
    async def lifespan(app):
        service.start()
        yield
        service.stop()

    app = FastAPI(title="localsearch", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.token, app.state.service = token, service

    def guard(request: Request):
        # Host check blocks DNS-rebinding; token blocks other local web pages and apps.
        if request.headers.get("host") not in allowed_hosts:
            raise HTTPException(403, "bad host")
        given = request.headers.get("x-token") or request.query_params.get("token")
        if not given or not secrets.compare_digest(given, token):
            raise HTTPException(401, "missing or wrong token")

    def file_row(file_id: int):
        row = db().execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        if not row:
            raise HTTPException(404, "not in index")
        path = Path(row["path"])
        if not any(_within(path, r) for r in cfg.roots) or not path.is_file():
            raise HTTPException(404, "file missing or outside indexed folders")
        return row, path

    @app.get("/api/search", dependencies=[Depends(guard)])
    def search(q: str = Query("", max_length=500), limit: int = Query(20, ge=1, le=100),
               mode: str = Query("hybrid", pattern="^(hybrid|keyword|semantic)$")):
        if not q.strip():
            return {"query": q, "results": []}
        results = hybrid.search(db(), q, limit=limit, encoder=service.encoder,
                                min_similarity=cfg.semantic_min_similarity, relative=cfg.semantic_relative, mode=mode)
        return {"query": q, "semantic": service.encoder is not None, "results": [{
            "id": r.file_id, "name": r.name, "path": r.path, "kind": r.kind, "mtime": r.mtime,
            "folder": str(Path(r.path).parent), "matched": sorted(r.matched), "score": round(r.score, 5),
            "snippets": [{**s, "text": _marks(s["text"])} for s in r.snippets],
        } for r in results]}

    @app.get("/api/recent", dependencies=[Depends(guard)])
    def recent(limit: int = Query(20, ge=1, le=100)):
        rows = db().execute(
            "SELECT f.id, f.name, f.path, f.kind, f.mtime, (SELECT text FROM chunks WHERE file_id = f.id ORDER BY ord LIMIT 1) t"
            " FROM files f WHERE f.status != 'error' ORDER BY f.mtime DESC LIMIT ?", (limit,)).fetchall()
        return {"results": [{
            "id": r["id"], "name": r["name"], "path": r["path"], "kind": r["kind"], "mtime": r["mtime"],
            "folder": str(Path(r["path"]).parent), "matched": [], "score": 0,
            "snippets": [{"chunk_id": None, "page": None, "heading": None, "text": [[(r["t"] or "")[:200], False]]}],
        } for r in rows]}

    @app.get("/api/status", dependencies=[Depends(guard)])
    def status():
        c = db()
        files = c.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        chunks, emb = c.execute("SELECT COUNT(*), COALESCE(SUM(embedded), 0) FROM chunks").fetchone()
        return {**service.snapshot(), "files": files, "chunks": chunks, "embedded": emb,
                "roots": [str(r) for r in cfg.roots], "model": cfg.embedding_model, "ocr": ocr.engine_name()}

    @app.get("/api/events", dependencies=[Depends(guard)])
    async def events(request: Request):
        async def stream():
            last = -1
            while not await request.is_disconnected():
                if service.status.version != last:
                    last = service.status.version
                    yield f"data: {json.dumps(service.snapshot())}\n\n"
                await asyncio.sleep(0.5)
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    @app.get("/api/preview/{file_id}", dependencies=[Depends(guard)])
    def preview(file_id: int, chunk: int | None = None):
        row, path = file_row(file_id)
        chunks = db().execute("SELECT id, ord, page, heading, text FROM chunks WHERE file_id = ? ORDER BY ord",
                              (file_id,)).fetchall()
        text, out = 0, []
        for c in chunks:
            if text > PREVIEW_CHARS and c["id"] != chunk:
                continue
            out.append(dict(c))
            text += len(c["text"])
        return {"id": file_id, "name": row["name"], "path": row["path"], "kind": row["kind"],
                "ext": row["ext"], "size": row["size"], "mtime": row["mtime"], "status": row["status"],
                "error": row["error"], "truncated": text > PREVIEW_CHARS, "chunks": out}

    @app.get("/api/file/{file_id}", dependencies=[Depends(guard)])
    def raw_file(file_id: int):
        row, path = file_row(file_id)
        # Inline only for types the browser renders safely; never serve HTML/SVG as active content.
        safe = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".txt", ".md"}
        return FileResponse(path, filename=row["name"],
                            content_disposition_type="inline" if row["ext"] in safe else "attachment",
                            headers={"X-Content-Type-Options": "nosniff",
                                     "Content-Security-Policy": FILE_CSP},
                            media_type="text/plain; charset=utf-8" if row["ext"] in (".txt", ".md") else None)

    @app.post("/api/open/{file_id}", dependencies=[Depends(guard)])
    def open_file(file_id: int, reveal: bool = False):
        row, path = file_row(file_id)
        _open(path, reveal)
        return {"ok": True}

    @app.get("/api/thumb/{file_id}", dependencies=[Depends(guard)])
    def thumb(file_id: int):
        from ..previews.thumbnails import get_thumbnail
        row, path = file_row(file_id)
        out = get_thumbnail(path, row["ext"], row["sha256"], cfg.thumb_dir)
        if out is None:
            raise HTTPException(404, "no thumbnail for this file type")
        # Content-addressed: safe to cache hard; a changed file gets a new sha and URL.
        return FileResponse(out, media_type="image/webp", headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/api/config", dependencies=[Depends(guard)])
    def get_config():
        return {**cfg.editable(), "config_file": str(cfg.source or ""), "data_dir": str(cfg.data_dir),
                "ocr_active": ocr.engine_name(), "model": cfg.embedding_model}

    @app.put("/api/config", dependencies=[Depends(guard)])
    def put_config(changes: Annotated[dict, Body()]):
        backup = cfg.editable()
        try:
            changed = cfg.update(changes)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if changed:
            try:
                cfg.save()
            except OSError as e:
                cfg.update(backup)
                raise HTTPException(500, f"could not save settings: {e}") from None
            if "ocr_engine" in changed or "ocr_languages" in changed:
                ocr.configure(cfg)
            service.reconfigure(changed)
        return {"changed": changed, **get_config()}

    @app.get("/api/problems", dependencies=[Depends(guard)])
    def problems(limit: int = Query(50, ge=1, le=500)):
        rows = db().execute("SELECT id, name, path, error FROM files WHERE status = 'error' ORDER BY indexed_at DESC LIMIT ?",
                            (limit,)).fetchall()
        counts = db().execute("SELECT kind, status, COUNT(*) n FROM files GROUP BY kind, status").fetchall()
        return {"errors": [dict(r) for r in rows], "counts": [dict(r) for r in counts]}

    @app.post("/api/reindex", dependencies=[Depends(guard)])
    def reindex():
        service.request_full_scan()
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        if request.headers.get("host") not in allowed_hosts:
            raise HTTPException(403, "bad host")
        page = UI_DIR / "index.html"
        if not page.is_file():
            return HTMLResponse(f"<p>UI not built yet. API is running; token: <code>{token}</code></p>")
        return HTMLResponse(page.read_text(encoding="utf-8").replace("__LOCALSEARCH_TOKEN__", token))

    if (UI_DIR / "assets").is_dir():
        from fastapi.staticfiles import StaticFiles
        app.mount("/assets", StaticFiles(directory=UI_DIR / "assets"), name="assets")
    return app


def _marks(text: str) -> list[list]:
    """Snippet as [[text, highlighted], ...] so the UI never has to inject HTML."""
    parts, hl = [], False
    for piece in text.replace(HL_END, HL_START).split(HL_START):
        if piece:
            parts.append([piece, hl])
        hl = not hl
    return parts


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _open(path: Path, reveal: bool) -> None:
    if sys.platform == "win32":
        if reveal:
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path))  # noqa: S606  (path comes from the index, inside a root)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)] if reveal else ["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent if reveal else path)])


def serve(cfg: Config) -> None:
    import uvicorn
    app = create_app(cfg)
    print(f"localsearch running at http://127.0.0.1:{cfg.port}/  (Ctrl+C to stop)")
    uvicorn.run(app, host="127.0.0.1", port=cfg.port, log_level="warning")
