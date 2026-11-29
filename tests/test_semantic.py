import os

import pytest
from fake_encoder import FakeEncoder
from localsearch.embeddings.store import embed_pending, ensure_vec_table
from localsearch.search import hybrid
from localsearch.storage.db import connect


@pytest.fixture
def sem(env):
    cfg, conn, ix, docs, dl = env
    if not conn.vec_enabled:
        pytest.skip("sqlite-vec not available")
    enc = FakeEncoder()
    ensure_vec_table(conn, enc)
    (docs / "telekom.md").write_text("# März\n\nIhre Rechnung für Mobilfunk beträgt 39 Euro.", encoding="utf-8")
    (docs / "kuchen.md").write_text("# Apfelkuchen\n\nRezept mit Zimt und Butter.", encoding="utf-8")
    (dl / "booking.txt").write_text("Your flight to Lisbon is confirmed. Hotel included.", encoding="utf-8")
    ix.reconcile()
    embed_pending(conn, enc)
    return cfg, conn, ix, docs, dl, enc


def run(conn, enc, q, **kw):
    return hybrid.search(conn, q, encoder=enc, min_similarity=0.5, **kw)


def names(results):
    return [r.name for r in results]


def test_cross_language_meaning(sem):
    cfg, conn, ix, docs, dl, enc = sem
    # no shared words: English query, German document
    res = run(conn, enc, "phone bill")
    assert names(res)[0] == "telekom.md" and res[0].matched == {"semantic"}
    # German query, English document
    assert names(run(conn, enc, "Urlaub Reise"))[0] == "booking.txt"
    assert names(run(conn, enc, "baking dessert"))[0] == "kuchen.md"


def test_keyword_and_semantic_combine(sem):
    cfg, conn, ix, docs, dl, enc = sem
    res = run(conn, enc, "Rechnung")
    assert names(res)[0] == "telekom.md"
    assert res[0].matched == {"keyword", "semantic"}
    assert "\x02Rechnung\x03" in res[0].snippets[0]["text"]  # keyword snippet wins for display


def test_threshold_drops_unrelated(sem):
    cfg, conn, ix, docs, dl, enc = sem
    assert run(conn, enc, "quantum chromodynamics") == []


def test_modes_and_filters(sem):
    cfg, conn, ix, docs, dl, enc = sem
    assert run(conn, enc, "phone bill", mode="keyword") == []
    assert names(run(conn, enc, "Rechnung", mode="semantic")) == ["telekom.md"]
    assert run(conn, enc, "phone bill in:downloads") == []
    assert names(run(conn, enc, "vacation type:txt")) == ["booking.txt"]
    # too short for semantic: model isn't called
    before = enc.query_calls
    run(conn, enc, "ap")
    assert enc.query_calls == before


def test_vectors_follow_file_changes(sem):
    cfg, conn, ix, docs, dl, enc = sem
    count = lambda: conn.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0]  # noqa: E731
    assert count() == 3
    f = docs / "kuchen.md"
    f.write_text("# Mietvertrag\n\nWohnung in Berlin, Miete 900 Euro.", encoding="utf-8")
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))
    ix.index_path(f)
    assert count() == 2  # old vectors gone, new chunk pending
    assert embed_pending(conn, enc) == 1
    assert names(run(conn, enc, "apartment lease"))[0] == "kuchen.md"
    assert names(run(conn, enc, "baking dessert")) == []
    f.unlink()
    ix.reconcile()
    assert count() == 2
    assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 2


def test_model_change_triggers_reembed(sem):
    cfg, conn, ix, docs, dl, enc = sem

    class Other(FakeEncoder):
        model_name = "other-model"

    ensure_vec_table(conn, Other())
    assert conn.execute("SELECT COUNT(*) FROM chunks WHERE embedded = 0").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0] == 0
    assert embed_pending(conn, Other()) == 3


def test_upgrade_phase1_database(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    old = sqlite3.connect(db)
    old.executescript("""CREATE TABLE chunks (id INTEGER PRIMARY KEY, file_id INTEGER, ord INTEGER, page INTEGER,
                         heading TEXT, char_start INTEGER, char_end INTEGER, text TEXT);
                         INSERT INTO chunks VALUES (1, 1, 0, NULL, NULL, 0, 1, 'x');""")
    old.commit(); old.close()
    conn = connect(db)
    assert conn.execute("SELECT embedded FROM chunks WHERE id = 1").fetchone()[0] == 0


def test_resume_after_partial_embed(env):
    cfg, conn, ix, docs, dl = env
    enc = FakeEncoder()
    ensure_vec_table(conn, enc)
    for i in range(5):
        (docs / f"n{i}.txt").write_text(f"Rechnung {i}", encoding="utf-8")
    ix.reconcile()

    class Boom(Exception):
        pass

    def stop_after_first(k):
        raise Boom
    with pytest.raises(Boom):
        embed_pending(conn, enc, batch=2, progress=stop_after_first)
    assert embed_pending(conn, enc, batch=2) == 3
