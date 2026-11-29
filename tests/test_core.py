import os

import pymupdf
from localsearch.extractors import Section
from localsearch.indexer.chunker import chunk_sections
from localsearch.search import hybrid
from localsearch.search.query_parser import parse


def make_pdf(path, pages):
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((72, 72), text)
    doc.save(path)


def names(results):
    return [r.name for r in results]


def test_markdown_and_umlauts(env):
    cfg, conn, ix, docs, dl = env
    (docs / "steuer.md").write_text("# Steuererklärung 2025\n\nBelege für die Krankenversicherung.\n", encoding="utf-8")
    (docs / "notes.md").write_text("# Groceries\n\nBuy apples and bread.\n", encoding="utf-8")
    stats = ix.reconcile()
    assert stats.added == 2
    assert names(hybrid.search(conn, "Krankenversicherung")) == ["steuer.md"]
    # diacritic folding: typing without umlaut still matches
    assert names(hybrid.search(conn, "Steuererklarung")) == ["steuer.md"]
    # prefix match on last word (search-as-you-type)
    assert names(hybrid.search(conn, "appl")) == ["notes.md"]
    r = hybrid.search(conn, "Belege")[0]
    assert r.snippets[0]["heading"] == "Steuererklärung 2025"
    assert "\x02Belege\x03" in r.snippets[0]["text"]


def test_pdf_pages_and_filters(env):
    cfg, conn, ix, docs, dl = env
    make_pdf(dl / "invoice.pdf", ["Invoice number 4711 for consulting services", "Payment due within thirty days"])
    (dl / "readme.txt").write_text("payment instructions", encoding="utf-8")
    ix.reconcile()
    res = hybrid.search(conn, "payment")
    assert set(names(res)) == {"invoice.pdf", "readme.txt"}
    pdf = next(r for r in res if r.name == "invoice.pdf")
    assert pdf.snippets[0]["page"] == 2
    assert names(hybrid.search(conn, "payment type:pdf")) == ["invoice.pdf"]
    assert names(hybrid.search(conn, "payment type:txt")) == ["readme.txt"]
    assert names(hybrid.search(conn, "payment in:documents")) == []


def test_filename_match_and_phrase(env):
    cfg, conn, ix, docs, dl = env
    (docs / "Mietvertrag_Wohnung.txt").write_text("Der Vermieter und der Mieter vereinbaren", encoding="utf-8")
    ix.reconcile()
    assert names(hybrid.search(conn, "mietvertrag")) == ["Mietvertrag_Wohnung.txt"]
    assert names(hybrid.search(conn, '"Mieter vereinbaren"')) == ["Mietvertrag_Wohnung.txt"]
    assert names(hybrid.search(conn, '"vereinbaren Mieter"')) == []


def test_incremental_update_and_delete(env):
    cfg, conn, ix, docs, dl = env
    f = docs / "a.md"
    f.write_text("alpha", encoding="utf-8")
    ix.reconcile()
    assert ix.reconcile().unchanged == 1
    f.write_text("beta gamma", encoding="utf-8")
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))
    assert ix.index_path(f) == "updated"
    assert hybrid.search(conn, "alpha") == []
    assert names(hybrid.search(conn, "gamma")) == ["a.md"]
    f.unlink()
    assert ix.reconcile().removed == 1
    assert hybrid.search(conn, "gamma") == []
    assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0


def test_ignores_and_broken_files(env):
    cfg, conn, ix, docs, dl = env
    (dl / "movie.mp4.crdownload").write_text("x")
    (dl / "~$draft.txt").write_text("lock")
    (docs / ".git").mkdir(); (docs / ".git" / "HEAD.txt").write_text("ref")
    (dl / "broken.pdf").write_bytes(b"%PDF-1.4 garbage")
    stats = ix.reconcile()
    assert stats.added == 0 and stats.errors == 1
    row = conn.execute("SELECT status FROM files WHERE name='broken.pdf'").fetchone()
    assert row["status"] == "error"


def test_cp1252_text(env):
    cfg, conn, ix, docs, dl = env
    (docs / "alt.txt").write_bytes("Größe und Maße".encode("cp1252"))
    ix.reconcile()
    assert names(hybrid.search(conn, "Größe")) == ["alt.txt"]


def test_chunker_overlap_and_offsets():
    text = " ".join(f"word{i}" for i in range(1000))
    chunks = chunk_sections([Section(text)], size=500, overlap=100)
    assert len(chunks) > 5
    assert all(len(c.text) <= 500 for c in chunks)
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert b.char_start < a.char_end  # overlap
        assert not b.text.startswith("ord")  # word-aligned


def test_query_parser():
    q = parse('rechnung "Telekom GmbH" type:pdf in:downloads nach:2026-01 vor:01.06.2026')
    assert q.terms == ["rechnung"] and q.phrases == ["Telekom GmbH"]
    assert q.kinds == ["pdf"] and q.within == ["downloads"]
    assert q.after and q.before and q.after < q.before
    assert parse('unclosed "quote').terms == ["unclosed", "quote"]


def test_markdown_is_plain_text_in_index(env):
    from localsearch.extractors.text import md_to_text
    md = "## Belege\nDie **Rechnung** von [Telekom](https://x.de) `code` *wichtig*\n- [x] erledigt\n```py\nx=1\n```"
    assert md_to_text(md) == "Belege\nDie Rechnung von Telekom code wichtig\nerledigt\n\nx=1\n"
    assert md_to_text("| a | b |\n|---|:-:|\n| 1 | 2 |").split() == ["·", "a", "·", "b", "·", "·", "1", "·", "2", "·"]
    assert md_to_text("2 * 3 * 4 and snake_case_name") == "2 * 3 * 4 and snake_case_name"


def test_extractor_upgrade_reindexes(env):
    from localsearch.indexer import pipeline
    cfg, conn, ix, docs, dl = env
    (docs / "a.md").write_text("**fett**", encoding="utf-8")
    ix.reconcile()
    assert ix.reconcile().unchanged == 1
    conn.execute("UPDATE meta SET value = 'old' WHERE key = 'extract_version'"); conn.commit()
    assert pipeline.Indexer(conn, cfg).reconcile().updated == 1
