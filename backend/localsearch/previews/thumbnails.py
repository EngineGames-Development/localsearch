"""Small WebP thumbnails for PDFs (page 1) and images, cached by content hash."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

log = logging.getLogger(__name__)

SIZE = 96          # px, longest side (2x for sharp 48px display)
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def thumb_path(cache_dir: Path, sha256: str) -> Path:
    return cache_dir / sha256[:2] / f"{sha256}.webp"


def get_thumbnail(path: Path, ext: str, sha256: str, cache_dir: Path) -> Path | None:
    """Returns the cached thumbnail, creating it if needed; None if the file type has none."""
    out = thumb_path(cache_dir, sha256)
    if out.is_file():
        return out
    with _guard:
        lock = _locks.setdefault(sha256, threading.Lock())
    with lock:                       # one render per file even with parallel requests
        if out.is_file():
            return out
        try:
            im = _render(path, ext)
        except Exception as e:
            log.debug("thumbnail failed for %s: %s", path, e)
            return None
        if im is None:
            return None
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        im.save(tmp, "WEBP", quality=80)
        tmp.replace(out)
        return out


def _render(path: Path, ext: str):
    from PIL import Image, ImageOps

    if ext == ".pdf":
        import pymupdf
        with pymupdf.open(path) as doc:
            if doc.needs_pass or not len(doc):
                return None
            page = doc[0]
            zoom = SIZE / max(page.rect.width, page.rect.height) * 1.0
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    from ..extractors.image import IMAGE_EXTS
    if ext not in IMAGE_EXTS:
        return None
    if ext in (".heic", ".heif"):
        from pillow_heif import register_heif_opener
        register_heif_opener()
    with Image.open(path) as im:
        im.draft("RGB", (SIZE * 2, SIZE * 2))      # fast JPEG downscale
        im = ImageOps.exif_transpose(im)
        im.thumbnail((SIZE, SIZE))
        return im.convert("RGB") if im.mode not in ("RGB", "RGBA") else im


def prune(cache_dir: Path, live_hashes: set[str]) -> int:
    """Delete thumbnails of files no longer in the index."""
    n = 0
    if not cache_dir.is_dir():
        return 0
    for f in cache_dir.glob("*/*.webp"):
        if f.stem not in live_hashes:
            f.unlink(missing_ok=True)
            n += 1
    return n
