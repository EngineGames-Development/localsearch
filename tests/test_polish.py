import time
import tomllib

import pymupdf
import pytest
from fake_encoder import FakeEncoder
from fastapi.testclient import TestClient
from localsearch.api.app import create_app
from localsearch.config import Config
from localsearch.indexer.watcher import IndexService
from localsearch.previews.thumbnails import get_thumbnail, prune


def wait_for(pred, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError("condition not met")


# -- config ------------------------------------------------------------------------
def test_config_update_validates_atomically(tmp_path):
    a = tmp_path / "a"; a.mkdir()
    cfg = Config(roots=[a])
    with pytest.raises(ValueError, match="folder not found"):
        cfg.update({"roots": [str(a), str(tmp_path / "nope")], "semantic": False})
    assert cfg.semantic is True and cfg.roots == [a]            # nothing applied
    for bad in ({"roots": []}, {"ocr_engine": "magic"}, {"semantic_min_similarity": 2},
                {"max_file_mb": "x"}, {"port": 1}, {"semantic": "yes"}):
        with pytest.raises(ValueError):
            cfg.update(bad)
    assert set(cfg.update({"semantic_min_similarity": "0.5", "ignore": [" *.iso ", ""]})) == {"ignore", "semantic_min_similarity"}
    assert cfg.ignore == ["*.iso"] and cfg.semantic_min_similarity == 0.5
    assert cfg.update({"semantic_min_similarity": 0.5}) == []


def test_config_save_roundtrip_keeps_other_keys(tmp_path):
    a = tmp_path / "Dokumente 'neu'"; a.mkdir()
    f = tmp_path / "config.toml"
    f.write_text('port = 7711\nembedding_model = "x/y"\nroots = ["~"]\n', encoding="utf-8")
    cfg = Config.load(f)
    cfg.update({"roots": [str(a)], "ocr_languages": ["deu"]})
    cfg.save()
    raw = tomllib.loads(f.read_text(encoding="utf-8"))
    assert raw["port"] == 7711 and raw["embedding_model"] == "x/y"
    assert raw["roots"] == [str(a.resolve())] and raw["ocr_languages"] == ["deu"]
    again = Config.load(f)
    assert again.roots == [a.resolve()] and again.port == 7711


# -- thumbnails ----------------------------------------------------------------------
def test_thumbnails_pdf_and_image_cached(tmp_path):
    doc = pymupdf.open(); doc.new_page().insert_text((72, 72), "hi"); doc.save(tmp_path / "a.pdf")
    pix = pymupdf.open(); pix.new_page(width=800, height=400).get_pixmap().save(tmp_path / "b.png")
    cache = tmp_path / "thumbs"
    t1 = get_thumbnail(tmp_path / "a.pdf", ".pdf", "ab" * 32, cache)
    t2 = get_thumbnail(tmp_path / "b.png", ".png", "cd" * 32, cache)
    from PIL import Image
    for t in (t1, t2):
        with Image.open(t) as im:
            assert max(im.size) <= 96 and im.format == "WEBP"
    mtime = t1.stat().st_mtime_ns
    assert get_thumbnail(tmp_path / "a.pdf", ".pdf", "ab" * 32, cache).stat().st_mtime_ns == mtime  # cached
    assert get_thumbnail(tmp_path / "x.txt", ".txt", "ef" * 32, cache) is None
    assert prune(cache, {"ab" * 32}) == 1 and t1.exists() and not t2.exists()


# -- API: settings + thumbs + live root change -------------------------------------------
@pytest.fixture
def server(env, tmp_path):
    cfg, conn, ix, docs, dl = env
    cfg.source = tmp_path / "config.toml"
    (docs / "alpha.md").write_text("Zebrastreifen in Documents", encoding="utf-8")
    doc = pymupdf.open(); doc.new_page().insert_text((72, 72), "Zebrastreifen PDF text layer here"); doc.save(dl / "z.pdf")
    svc = IndexService(cfg, debounce=0.2, encoder_factory=FakeEncoder)
    with TestClient(create_app(cfg, service=svc, token="t"), headers={"x-token": "t"}) as c:
        assert svc.idle.wait(10)
        yield c, svc, cfg, docs, dl, tmp_path


def names(c, q):
    return sorted(r["name"] for r in c.get("/api/search", params={"q": q, "mode": "keyword"}).json()["results"])


def test_settings_api_changes_roots_live(server):
    c, svc, cfg, docs, dl, tmp_path = server
    assert names(c, "Zebrastreifen") == ["alpha.md", "z.pdf"]
    other = tmp_path / "Other"; other.mkdir()
    (other / "neu.txt").write_text("Zebrastreifen anderswo", encoding="utf-8")
    r = c.put("/api/config", json={"roots": [str(docs), str(other)]})
    assert r.status_code == 200 and r.json()["changed"] == ["roots"]
    wait_for(lambda: names(c, "Zebrastreifen") == ["alpha.md", "neu.txt"])   # Downloads dropped, Other added
    assert tomllib.loads(cfg.source.read_text(encoding="utf-8"))["roots"] == [str(docs.resolve()), str(other.resolve())]
    # the new root is watched live
    (other / "live.txt").write_text("Zebrastreifen live", encoding="utf-8")
    wait_for(lambda: "live.txt" in names(c, "Zebrastreifen"))


def test_settings_api_rejects_bad_input(server):
    c, svc, cfg, *_ = server
    r = c.put("/api/config", json={"roots": ["/definitely/not/here"]})
    assert r.status_code == 422 and "folder not found" in r.json()["detail"]
    assert c.put("/api/config", json={"data_dir": "/tmp"}).status_code == 422
    assert not cfg.source.exists()                                           # nothing written
    assert c.get("/api/config").json()["ocr_engine"] == "auto"


def test_settings_toggle_semantic(server):
    c, svc, cfg, *_ = server
    assert c.get("/api/search", params={"q": "x"}).json()["semantic"] is True
    c.put("/api/config", json={"semantic": False})
    wait_for(lambda: svc.encoder is None)
    c.put("/api/config", json={"semantic": True})
    wait_for(lambda: svc.encoder is not None)


def test_thumb_endpoint_and_problems(server):
    c, svc, cfg, docs, dl, _ = server
    pdf = next(r for r in c.get("/api/search", params={"q": "Zebrastreifen"}).json()["results"] if r["name"] == "z.pdf")
    r = c.get(f"/api/thumb/{pdf['id']}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp" and "immutable" in r.headers["cache-control"]
    md = next(r for r in c.get("/api/search", params={"q": "Zebrastreifen"}).json()["results"] if r["name"] == "alpha.md")
    assert c.get(f"/api/thumb/{md['id']}").status_code == 404
    (dl / "kaputt.pdf").write_bytes(b"%PDF broken")
    wait_for(lambda: c.get("/api/problems").json()["errors"])
    assert c.get("/api/problems").json()["errors"][0]["name"] == "kaputt.pdf"


# -- tray helpers (platform-independent parts) -------------------------------------------
def test_tray_helpers(tmp_path):
    from localsearch import tray
    cmd = tray.autostart_command(str(tmp_path / "c.toml"))
    assert cmd.endswith(" tray --quiet") and "-m localsearch" in cmd and "c.toml" in cmd
    im = tray.icon_image(64)
    assert im.size == (64, 64) and im.getbbox() is not None
    assert tray.already_running(1) is False
