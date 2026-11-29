"""Images -> OCR text. Without an OCR engine, images stay searchable by file name."""
from __future__ import annotations

from pathlib import Path

from . import ocr
from .base import Extracted, Section, register

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif", ".heic", ".heif")
MIN_SIDE, MAX_SIDE = 1000, 4000   # upscale small screenshots, cap huge photos


def load_image(path: Path):
    from PIL import Image, ImageOps

    if path.suffix.lower() in (".heic", ".heif"):
        try:
            from pillow_heif import register_heif_opener
            register_heif_opener()
        except ImportError as e:
            raise RuntimeError("HEIC needs: uv pip install pillow-heif") from e
    with Image.open(path) as im:
        im.seek(0)                          # first frame of GIF/TIFF
        im = ImageOps.exif_transpose(im)    # phone photos: honour rotation
        return prepare(im)


def prepare(im):
    from PIL import Image

    if im.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", im.size, "white")   # transparent screenshots: text on white
        rgba = im.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    im = im.convert("L")
    longest = max(im.size)
    if longest < MIN_SIDE:
        f = MIN_SIDE / longest
        im = im.resize((round(im.width * f), round(im.height * f)), Image.LANCZOS)
    elif longest > MAX_SIDE:
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    return im


@register(*IMAGE_EXTS)
def extract_image(path: Path) -> Extracted:
    engine = ocr.get_engine()
    if engine is None:
        return Extracted("image")
    text = engine.image_to_text(load_image(path))
    return Extracted("image", [Section(text)] if text.strip() else [])
