"""Command line: `localsearch index` and `localsearch search <query>`."""
from __future__ import annotations

import argparse
import logging
import sys
import time

from .config import Config
from .embeddings.store import embed_pending, ensure_vec_table
from .indexer.pipeline import Indexer
from .search import hybrid
from .search.keyword import HL_END, HL_START
from .storage.db import connect


def load_encoder(cfg: Config, conn):
    """Returns None (keyword-only) if semantic search is off or the model can't be loaded."""
    if not cfg.semantic or not conn.vec_enabled:
        return None
    try:
        from .embeddings.encoder import get_encoder
        encoder = get_encoder(cfg.embedding_model, cfg.model_dir)
    except Exception as e:
        print(f"warning: embedding model unavailable ({type(e).__name__}: {e}); using keyword search only", file=sys.stderr)
        return None
    ensure_vec_table(conn, encoder)
    return encoder


def ensure_streams(log_dir) -> None:
    """pythonw.exe (tray / autostart) has no console: sys.stdout/stderr are None, and libraries such as
    uvicorn crash when configuring logging. Send everything to a log file instead."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    from pathlib import Path
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "localsearch.log"
    if path.exists() and path.stat().st_size > 5_000_000:      # keep one old log, cap the size
        path.replace(path.with_suffix(".log.1"))
    f = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 (lives for the whole process)
    sys.stdout = sys.stdout or f
    sys.stderr = sys.stderr or f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="localsearch")
    ap.add_argument("--config", help="path to config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index", help="scan roots and update the index")
    sp = sub.add_parser("search", help="search the index")
    sp.add_argument("query", nargs="+")
    sp.add_argument("-n", type=int, default=10)
    sp.add_argument("--mode", choices=["hybrid", "keyword", "semantic"], default="hybrid")
    ip = sub.choices["index"]
    ip.add_argument("--no-embed", action="store_true", help="skip embeddings (keyword index only)")
    sub.add_parser("status", help="show index statistics")
    sub.add_parser("serve", help="watch folders and run the web UI/API on 127.0.0.1")
    tp = sub.add_parser("tray", help="run in the system tray with a global hotkey (Ctrl+Shift+Space)")
    tp.add_argument("--quiet", action="store_true", help="don't open the window at start (used for autostart)")
    ap_ = sub.add_parser("autostart", help="start the tray app when you log in to Windows")
    ap_.add_argument("state", choices=["on", "off", "status"])
    args = ap.parse_args(argv)

    cfg = Config.load(args.config)
    ensure_streams(cfg.data_dir)
    tray = args.cmd == "tray"
    logging.basicConfig(level=logging.INFO if tray else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s" if tray else "%(levelname)s %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    conn = connect(cfg.db_path, cfg.fts_tokenizer)

    if args.cmd == "tray":
        from .tray import run_tray
        logging.getLogger(__name__).info("tray starting (pid %s)", __import__("os").getpid())
        try:
            return run_tray(cfg, args.config, quiet=args.quiet)
        except Exception:
            logging.getLogger(__name__).exception("tray crashed")
            raise
    if args.cmd == "autostart":
        from .tray import autostart_command, autostart_enabled, set_autostart
        if args.state != "status":
            set_autostart(args.state == "on", args.config)
        print("autostart:", "on" if autostart_enabled() else "off")
        if autostart_enabled():
            print("  runs:", autostart_command(args.config))
        return 0
    if args.cmd == "serve":
        from .api.app import serve
        serve(cfg)
        return 0
    if args.cmd == "index":
        t0 = time.time()
        n = 0

        def progress(path, result):
            nonlocal n
            n += 1
            if result != "unchanged":
                print(f"{result:>9}  {path}")
        stats = Indexer(conn, cfg).reconcile(progress)
        print(f"\n{n} files in {time.time() - t0:.1f}s — {stats}")
        encoder = None if args.no_embed else load_encoder(cfg, conn)
        if encoder:
            t1 = time.time()
            pending = conn.execute("SELECT COUNT(*) FROM chunks WHERE embedded = 0").fetchone()[0]
            def show(k):
                print(f"\r  embedded {k}/{pending} chunks", end="", flush=True)
            done = embed_pending(conn, encoder, progress=show)
            print(f"\n{done} chunks embedded in {time.time() - t1:.1f}s")
    elif args.cmd == "search":
        bold, reset = ("\033[1;33m", "\033[0m") if sys.stdout.isatty() else ("[", "]")
        encoder = load_encoder(cfg, conn) if args.mode != "keyword" else None
        results = hybrid.search(conn, " ".join(args.query), limit=args.n, encoder=encoder,
                                min_similarity=cfg.semantic_min_similarity, relative=cfg.semantic_relative, mode=args.mode)
        for r in results:
            how = "+".join(sorted(r.matched))
            print(f"\n{r.name}  ({r.kind}, {how})\n  {r.path}")
            for s in r.snippets:
                loc = f"p.{s['page']} " if s["page"] else ""
                print(f"  {loc}{s['text'].replace(HL_START, bold).replace(HL_END, reset)}")
    elif args.cmd == "status":
        for row in conn.execute("SELECT kind, status, COUNT(*) n FROM files GROUP BY kind, status"):
            print(f"{row['kind']:>6} {row['status']:>6} {row['n']}")
        total, emb = conn.execute("SELECT COUNT(*), COALESCE(SUM(embedded), 0) FROM chunks").fetchone()
        print(f"chunks: {total} ({emb} embedded)")
        model = conn.execute("SELECT value FROM meta WHERE key = 'embed_model'").fetchone()
        print("model:", model[0] if model else "-", "| sqlite-vec:", "yes" if conn.vec_enabled else "no")
        from .extractors import ocr
        ocr.configure(cfg)
        print("ocr:", ocr.engine_name())
        print("db:", cfg.db_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
