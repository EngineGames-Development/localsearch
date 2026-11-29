import shutil
from pathlib import Path

import pymupdf
import pytest
from localsearch.extractors import ocr
from localsearch.extractors.ocr import TesseractEngine, fix_eszett
from localsearch.indexer.pipeline import Indexer
from localsearch.search import hybrid

GERMAN = ["Quittung Fahrradwerkstatt", "Größe Übersicht Straße", "Betrag 49,90 EUR"]


def text_png(path, lines, size=30):
    doc = pymupdf.open()
    pg = doc.new_page(width=900, height=80 + 70 * len(lines))
    for i, line in enumerate(lines):
        pg.insert_text((30, 70 + 70 * i), line, fontsize=size)
    pg.get_pixmap(dpi=110).save(path)


def scanned_pdf(path, pages):
    """PDF whose pages are images only (no text layer), like a scanner produces."""
    out = pymupdf.open()
    for lines in pages:
        src = pymupdf.open()
        pg = src.new_page(width=595, height=842)
        for i, line in enumerate(lines):
            pg.insert_text((60, 100 + 40 * i), line, fontsize=18)
        pix = pg.get_pixmap(dpi=150)
        new = out.new_page(width=595, height=842)
        new.insert_image(new.rect, pixmap=pix)
    out.save(path)


class FakeOcr:
    name = "fake-ocr"

    def __init__(self, text="Quittung Fahrradwerkstatt"):
        self.text, self.calls = text, 0

    def image_to_text(self, image):
        self.calls += 1
        return self.text


@pytest.fixture(autouse=True)
def reset_ocr():
    yield
    ocr.set_engine(None)
    ocr._resolved = False


def names(conn, q):
    return [r.name for r in hybrid.search(conn, q)]


def test_image_ocr_pipeline(env):
    cfg, conn, ix, docs, dl = env
    ocr.set_engine(FakeOcr())
    text_png(dl / "beleg.png", ["whatever"])
    Indexer(conn, cfg).reconcile()
    assert names(conn, "Fahrradwerkstatt") == ["beleg.png"]
    assert conn.execute("SELECT kind FROM files").fetchone()[0] == "image"


def test_scanned_pdf_pages_use_ocr_text_pages_dont(env):
    cfg, conn, ix, docs, dl = env
    fake = FakeOcr("Kontoauszug gescannt")
    ocr.set_engine(fake)
    scanned_pdf(dl / "scan.pdf", [["x"], ["y"]])
    doc = pymupdf.open(); doc.new_page().insert_text((72, 72), "Digital text layer with enough characters here")
    doc.save(dl / "digital.pdf")
    Indexer(conn, cfg).reconcile()
    assert fake.calls == 2                       # only the two scanned pages
    r = hybrid.search(conn, "Kontoauszug")[0]
    assert r.name == "scan.pdf" and r.snippets[0]["page"] in (1, 2)
    assert names(conn, "digital") == ["digital.pdf"]


def test_no_engine_keeps_filename_searchable_then_reindexes_when_ocr_arrives(env):
    cfg, conn, ix, docs, dl = env
    ocr.set_engine(None)
    text_png(dl / "Kassenbon_Edeka.png", ["x"])
    Indexer(conn, cfg).reconcile()
    assert names(conn, "kassenbon") == ["Kassenbon_Edeka.png"]
    assert conn.execute("SELECT status FROM files").fetchone()[0] == "empty"
    ocr.set_engine(FakeOcr("Milch Brot Butter"))
    stats = Indexer(conn, cfg).reconcile()       # engine changed: none -> fake-ocr
    assert stats.updated == 1
    assert names(conn, "Butter") == ["Kassenbon_Edeka.png"]
    assert Indexer(conn, cfg).reconcile().unchanged == 1   # only once


def test_broken_image_is_an_error_not_a_crash(env):
    cfg, conn, ix, docs, dl = env
    ocr.set_engine(FakeOcr())
    (dl / "kaputt.jpg").write_bytes(b"\xff\xd8 not really a jpeg")
    assert Indexer(conn, cfg).reconcile().errors == 1


def test_fix_eszett():
    assert fix_eszett("GroBe StraBe heiBt FuB") == "Große Straße heißt Fuß"
    assert fix_eszett("Bahn ABC BMW iBook") == "Bahn ABC BMW iBook"  # capitalized/acronyms untouched
    assert fix_eszett("eBay und weiB, muB") == "eBay und weiß, muß"
    assert fix_eszett("WEB DVB-T AdBlue PayBack grüBen") == "WEB DVB-T AdBlue PayBack grüßen"


def test_engine_selection_off(env):
    cfg, *_ = env
    cfg.ocr_engine = "off"
    ocr.configure(cfg)
    assert ocr.get_engine() is None


@pytest.mark.skipif(not TesseractEngine.find(), reason="tesseract not installed")
def test_real_tesseract_german(env, tmp_path):
    cfg, conn, ix, docs, dl = env
    ocr.configure(cfg)
    eng = ocr.get_engine()
    if "deu" not in eng.name:
        pytest.skip("German language data not installed")
    text_png(dl / "quittung.png", GERMAN)
    scanned_pdf(dl / "scan.pdf", [["Steuerbescheid Finanzamt Neukölln"], ["Erstattung 312,00 EUR"]])
    Indexer(conn, cfg).reconcile()
    assert names(conn, "Fahrradwerkstatt") == ["quittung.png"]
    assert names(conn, "Größe") == ["quittung.png"]
    assert names(conn, "Straße") == ["quittung.png"]
    r = hybrid.search(conn, "Erstattung")[0]
    assert r.name == "scan.pdf" and r.snippets[0]["page"] == 2
    assert names(conn, "Neukölln") == ["scan.pdf"]


@pytest.mark.skipif(shutil.which("true") is None, reason="posix only")
def test_real_rapidocr_with_eszett_fix(tmp_path):
    pytest.importorskip("rapidocr_onnxruntime")
    from localsearch.extractors.image import load_image
    p = tmp_path / "r.png"
    text_png(p, GERMAN)
    text = ocr.RapidOcrEngine().image_to_text(load_image(p))
    assert "Fahrradwerkstatt" in text
    assert "Größe" in text or "Grobe" in text.replace("ß", "b")  # ß restored when read as B
    assert "Straße" in text


@pytest.mark.skipif(not TesseractEngine.find(), reason="tesseract not installed")
def test_own_tessdata_dir_is_used(env):
    """The installer drops language files into <data_dir>/tessdata; Tesseract must use them."""
    cfg, conn, ix, docs, dl = env
    import re
    import subprocess
    header = subprocess.run([TesseractEngine.find(), "--list-langs"], capture_output=True, text=True).stdout.splitlines()[0]
    system = re.search(r'"(.+?)[\\/]?"', header).group(1)   # List of available languages in "<dir>/" (n):
    if not (Path(system) / "eng.traineddata").exists():
        pytest.skip("system English data not found")
    own = cfg.data_dir / "tessdata"; own.mkdir(parents=True)
    shutil.copy(Path(system) / "eng.traineddata", own)       # only English in our dir
    cfg.ocr_languages = ["deu", "eng"]
    ocr.configure(cfg)
    eng = ocr.get_engine()
    assert eng.name == "tesseract:eng" and eng.extra == ["--tessdata-dir", str(own)]
    text_png(dl / "x.png", ["Fahrradwerkstatt"])
    Indexer(conn, cfg).reconcile()
    assert names(conn, "Fahrradwerkstatt") == ["x.png"]
