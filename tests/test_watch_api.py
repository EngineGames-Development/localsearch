import time

import pytest
from fake_encoder import FakeEncoder
from fastapi.testclient import TestClient
from localsearch.api import app as app_mod
from localsearch.api.app import create_app
from localsearch.indexer.watcher import IndexService


def wait_for(pred, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    raise AssertionError("condition not met in time")


@pytest.fixture
def server(env):
    cfg, conn, ix, docs, dl = env
    (docs / "rechnung.md").write_text("# Telekom\n\nIhre Rechnung für Mobilfunk.", encoding="utf-8")
    svc = IndexService(cfg, debounce=0.2, encoder_factory=FakeEncoder)
    app = create_app(cfg, service=svc, token="t0k")
    with TestClient(app, headers={"x-token": "t0k"}) as client:
        assert svc.idle.wait(10)
        yield client, svc, cfg, conn, docs, dl


def names(client, q, **params):
    return [r["name"] for r in client.get("/api/search", params={"q": q, **params}).json()["results"]]


def settle(svc):
    # wait until the watcher saw the event and the worker drained it
    time.sleep(0.5)
    assert svc.idle.wait(10)


def test_startup_scan_and_search(server):
    client, svc, *_ = server
    body = client.get("/api/search", params={"q": "Rechnung"}).json()
    r = body["results"][0]
    assert body["semantic"] is True and r["name"] == "rechnung.md"
    assert r["matched"] == ["keyword", "semantic"]
    assert ["Rechnung", True] in r["snippets"][0]["text"]
    assert names(client, "phone bill") == ["rechnung.md"]       # semantic via fake model
    st = client.get("/api/status").json()
    assert st["phase"] == "watching" and st["files"] == 1 and st["embedded"] == st["chunks"]


def test_live_create_modify_rename_delete(server):
    client, svc, cfg, conn, docs, dl = server
    f = dl / "trip.txt"
    f.write_text("Flug nach Lissabon", encoding="utf-8")
    wait_for(lambda: names(client, "Lissabon") == ["trip.txt"])
    f.write_text("Hotel in Porto", encoding="utf-8")
    wait_for(lambda: names(client, "Porto") == ["trip.txt"])
    assert names(client, "Lissabon", mode="keyword") == []   # old text gone (semantic still links hotel ~ travel)
    f.rename(dl / "porto.txt")
    wait_for(lambda: names(client, "Porto") == ["porto.txt"])
    (dl / "porto.txt").unlink()
    wait_for(lambda: names(client, "Porto") == [])


def test_folder_drop_and_delete(server):
    client, svc, cfg, conn, docs, dl = server
    sub = dl / "unzipped"
    (sub / "deep").mkdir(parents=True)
    (sub / "a.md").write_text("Zebra one", encoding="utf-8")
    (sub / "deep" / "b.md").write_text("Zebra two", encoding="utf-8")
    wait_for(lambda: sorted(names(client, "Zebra")) == ["a.md", "b.md"])
    import shutil
    shutil.rmtree(sub)
    wait_for(lambda: names(client, "Zebra") == [])


def test_debounce_coalesces_events(env):
    cfg, conn, ix, docs, dl = env
    svc = IndexService(cfg, debounce=0.3, watch=False)
    for _ in range(50):
        svc.schedule(docs / "x.md")
    assert len(svc._pending) == 1


def test_security(server):
    client, svc, cfg, conn, docs, dl = server
    raw = TestClient(client.app)
    assert raw.get("/api/search", params={"q": "x"}).status_code == 401
    assert raw.get("/api/search", params={"q": "x"}, headers={"x-token": "nope"}).status_code == 401
    assert raw.get("/api/search", params={"q": "x", "token": "t0k"}, headers={"host": "evil.example:7700"}).status_code == 403
    assert client.get("/api/file/99999").status_code == 404
    # a file that's in the DB but no longer under a root is refused
    fid = client.get("/api/search", params={"q": "Rechnung"}).json()["results"][0]["id"]
    conn.execute("UPDATE files SET path = '/etc/passwd' WHERE id = ?", (fid,)); conn.commit()
    assert client.get(f"/api/file/{fid}").status_code == 404


def test_preview_and_file(server):
    client, svc, cfg, conn, docs, dl = server
    fid = client.get("/api/search", params={"q": "Rechnung"}).json()["results"][0]["id"]
    p = client.get(f"/api/preview/{fid}").json()
    assert p["name"] == "rechnung.md" and p["chunks"][0]["heading"] == "Telekom"
    r = client.get(f"/api/file/{fid}")
    assert r.status_code == 200 and "Mobilfunk" in r.text
    assert r.headers["content-type"].startswith("text/plain")
    assert "sandbox" in r.headers["content-security-policy"]


def test_open_and_reindex(server, monkeypatch):
    client, svc, cfg, conn, docs, dl = server
    opened = []
    monkeypatch.setattr(app_mod, "_open", lambda path, reveal: opened.append((path.name, reveal)))
    fid = client.get("/api/search", params={"q": "Rechnung"}).json()["results"][0]["id"]
    assert client.post(f"/api/open/{fid}", params={"reveal": True}).json() == {"ok": True}
    assert opened == [("rechnung.md", True)]
    assert client.post("/api/reindex").json() == {"ok": True}
    settle(svc)


def test_ui_placeholder_has_no_token_leak_to_other_hosts(server):
    client, *_ = server
    assert TestClient(client.app).get("/", headers={"host": "evil.example"}).status_code == 403


def test_recent(server):
    client, *_ = server
    r = client.get("/api/recent").json()["results"]
    assert r[0]["name"] == "rechnung.md" and "Rechnung" in r[0]["snippets"][0]["text"][0][0]
