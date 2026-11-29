"""Local OCR. Prefers Tesseract (best German: umlauts and ß); falls back to RapidOCR (pip-only, no install).

Configure once with `configure(cfg)`; `get_engine()` returns None when OCR is off or unavailable.
"""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)

WINDOWS_TESSERACT = [
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
]


class OcrEngine(Protocol):
    name: str

    def image_to_text(self, image) -> str: ...  # PIL.Image


class TesseractEngine:
    def __init__(self, cmd: str, languages: list[str], tessdata: str | None = None):
        self.cmd = cmd
        self.extra = ["--tessdata-dir", tessdata] if tessdata else []
        self.langs = "+".join(languages)
        self.name = f"tesseract:{self.langs}"

    @staticmethod
    def find(cmd: str | None = None) -> str | None:
        if cmd and Path(cmd).is_file():
            return cmd
        found = shutil.which("tesseract")
        if found:
            return found
        if sys.platform == "win32":
            for p in WINDOWS_TESSERACT:
                if p.is_file():
                    return str(p)
        return None

    @staticmethod
    def languages(cmd: str, tessdata: str | None = None) -> set[str]:
        extra = ["--tessdata-dir", tessdata] if tessdata else []
        out = _run([cmd, "--list-langs", *extra], timeout=20).decode("utf-8", "replace")
        return {line.strip() for line in out.splitlines()[1:] if line.strip()}

    def image_to_text(self, image) -> str:
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        # --psm 3: automatic page segmentation; stdin/stdout avoid temp files.
        out = _run([self.cmd, "stdin", "stdout", *self.extra, "-l", self.langs, "--psm", "3"], input=buf.getvalue(), timeout=120)
        return out.decode("utf-8", "replace")


class RapidOcrEngine:
    name = "rapidocr"

    def __init__(self):
        from rapidocr_onnxruntime import RapidOCR

        self._engine = RapidOCR()
        self._lock = threading.Lock()

    def image_to_text(self, image) -> str:
        import numpy as np

        with self._lock:
            result, _ = self._engine(np.asarray(image.convert("RGB")))
        lines = _group_lines(result or [])
        return fix_eszett("\n".join(lines))


def _group_lines(result) -> list[str]:
    """RapidOCR returns boxes; merge boxes on the same visual line, left to right."""
    items = []
    for box, text, conf in result:
        if conf < 0.5 or not text.strip():
            continue
        ys = [p[1] for p in box]
        items.append(((min(ys) + max(ys)) / 2, max(ys) - min(ys), min(p[0] for p in box), text.strip()))
    items.sort()
    lines, current, last_y, last_h = [], [], None, 0
    for y, h, x, text in items:
        if last_y is not None and abs(y - last_y) > max(h, last_h) * 0.6:
            lines.append(" ".join(t for _, t in sorted(current)))
            current = []
        current.append((x, text))
        last_y, last_h = y, h
    if current:
        lines.append(" ".join(t for _, t in sorted(current)))
    return lines


# B preceded by two letters (the last lowercase) and followed by e/i/t or the word end, which covers
# nearly all German ß: GroBe, StraBe, heiBt, FüBe, FuB -> ß. eBay, iBook, AdBlue, PayBack, BMW stay.
# (Rare ßl as in "schließlich" is not restored; Tesseract reads those correctly.)
_ESZETT = re.compile(r"(?<=[A-Za-zÄÖÜäöü][a-zäöü])B(?=[eit]|\b)")


def fix_eszett(text: str) -> str:
    """RapidOCR's bundled model has no 'ß' and reads it as 'B' (GroBe, StraBe). A capital B between
    lowercase letters is almost never right in German or English prose, so restore it."""
    return _ESZETT.sub("ß", text)


def _run(args: list[str], input: bytes | None = None, timeout: int = 60) -> bytes:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # no console flashes
    proc = subprocess.run(args, input=input, capture_output=True, timeout=timeout, creationflags=flags)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip()[:300])
    return proc.stdout


# -- configuration -------------------------------------------------------------
_settings = {"engine": "auto", "languages": ["deu", "eng"], "tesseract_cmd": None, "tessdata": None}
_engine: OcrEngine | None = None
_resolved = False
_lock = threading.Lock()


def configure(cfg) -> None:
    global _resolved, _engine
    # Language files the installer put in our data dir take precedence (no admin rights needed).
    own = Path(cfg.data_dir) / "tessdata"
    tessdata = str(own) if any(own.glob("*.traineddata")) else None
    new = {"engine": cfg.ocr_engine, "languages": list(cfg.ocr_languages), "tesseract_cmd": cfg.tesseract_cmd,
           "tessdata": tessdata}
    with _lock:
        if new != _settings:
            _settings.update(new)
            _resolved, _engine = False, None


def set_engine(engine: OcrEngine | None) -> None:
    """For tests: force an engine (or None)."""
    global _engine, _resolved
    with _lock:
        _engine, _resolved = engine, True


def get_engine() -> OcrEngine | None:
    global _engine, _resolved
    with _lock:
        if _resolved:
            return _engine
        _resolved = True
        choice = _settings["engine"]
        if choice == "off":
            return None
        if choice in ("auto", "tesseract"):
            cmd = TesseractEngine.find(_settings["tesseract_cmd"])
            if cmd:
                try:
                    have = TesseractEngine.languages(cmd, _settings["tessdata"])
                    langs = [lang for lang in _settings["languages"] if lang in have] or (["eng"] if "eng" in have else [])
                    missing = set(_settings["languages"]) - have
                    if missing:
                        log.warning("tesseract is missing language data for %s", ", ".join(sorted(missing)))
                    if langs:
                        _engine = TesseractEngine(cmd, langs, _settings["tessdata"])
                        log.info("OCR: %s", _engine.name)
                        return _engine
                except Exception as e:
                    log.warning("tesseract unusable: %s", e)
            elif choice == "tesseract":
                log.warning("tesseract not found; set tesseract_cmd in config")
        if choice in ("auto", "rapidocr"):
            try:
                _engine = RapidOcrEngine()
                log.info("OCR: rapidocr (install Tesseract with German data for better umlauts)")
                return _engine
            except ImportError:
                pass
            except Exception as e:
                log.warning("rapidocr unusable: %s", e)
        log.warning("no OCR engine available: images and scanned PDFs are indexed by file name only")
        return None


def engine_name() -> str:
    eng = get_engine()
    return eng.name if eng else "none"
