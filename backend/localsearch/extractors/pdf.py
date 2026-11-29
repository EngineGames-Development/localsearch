"""PDF text via PyMuPDF; pages without a text layer (scans) go through OCR."""
from __future__ import annotations

import logging
from pathlib import Path

from . import ocr
from .base import Extracted, Section, register

log = logging.getLogger(__name__)

MIN_CHARS_PER_PAGE = 25
OCR_DPI = 250
MAX_OCR_PAGES = 150     # bound the time a single huge scan can take


@register(".pdf")
def extract_pdf(path: Path) -> Extracted:
    import pymupdf

    out = Extracted("pdf")
    ocr_pages = 0
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise RuntimeError("password-protected PDF")
        for i, page in enumerate(doc, start=1):
            text = page.get_text("text", sort=True)
            if len(text.strip()) >= MIN_CHARS_PER_PAGE:
                out.sections.append(Section(text, page=i))
                continue
            engine = ocr.get_engine()
            if engine is None or not _has_images(page):
                continue
            if ocr_pages >= MAX_OCR_PAGES:
                log.info("%s: OCR limit reached after %d pages", path.name, MAX_OCR_PAGES)
                break
            ocr_pages += 1
            text = engine.image_to_text(_render(page))
            if text.strip():
                out.sections.append(Section(text, page=i))
    return out


def _has_images(page) -> bool:
    return bool(page.get_images(full=False)) or bool(page.get_drawings())


def _render(page):
    from PIL import Image

    from .image import prepare

    pix = page.get_pixmap(dpi=OCR_DPI, colorspace="gray", alpha=False)
    return prepare(Image.frombytes("L", (pix.width, pix.height), pix.samples))
