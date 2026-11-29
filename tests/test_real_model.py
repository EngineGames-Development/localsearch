"""Real embedding model, German + English. Runs when LOCALSEARCH_REAL_MODEL=1 (the installer sets it).

The cases double as the calibration set for semantic_min_similarity / semantic_relative.
"""
import os

import pytest
from localsearch.config import Config

pytestmark = pytest.mark.skipif(not os.environ.get("LOCALSEARCH_REAL_MODEL"), reason="set LOCALSEARCH_REAL_MODEL=1")

DOCS = {
    "telekom.txt": "Ihre Rechnung der Telekom für Mobilfunk im März beträgt 39,90 Euro.",
    "kuchen.md": "Rezept für Apfelkuchen mit Zimt, Zucker und Butter.",
    "booking.txt": "Your flight booking to Lisbon is confirmed for March 12.",
    "lease.txt": "Mietvertrag für die Wohnung in Berlin, Kaltmiete 900 Euro.",
    "steuer.md": "Steuererklärung 2025 Werbungskosten Arbeitszimmer Pendlerpauschale",
    "bewerbung.txt": "Sehr geehrte Damen und Herren, hiermit bewerbe ich mich als Softwareentwickler.",
    "arzt.txt": "Arztbrief: Diagnose Bronchitis, Antibiotikum für 7 Tage verordnet.",
    "insurance.txt": "Car insurance policy renewal, annual premium 640 EUR, comprehensive coverage.",
}
# query -> the only file meaning search should return (no shared words with the document)
MATCHES = [
    ("phone bill", "telekom.txt"), ("Handyrechnung", "telekom.txt"), ("baking dessert", "kuchen.md"),
    ("Kuchen backen", "kuchen.md"), ("Urlaub Reise", "booking.txt"), ("Flug nach Portugal", "booking.txt"),
    ("vacation travel", "booking.txt"), ("apartment rental contract", "lease.txt"), ("Miete Wohnung", "lease.txt"),
    ("tax return", "steuer.md"), ("job application", "bewerbung.txt"), ("Lebenslauf Bewerbung", "bewerbung.txt"),
    ("doctor letter", "arzt.txt"), ("Krankheit Medikamente", "arzt.txt"), ("Autoversicherung", "insurance.txt"),
    ("Versicherung Auto Beitrag", "insurance.txt"),
]
UNRELATED = ["quantum chromodynamics lattice", "knitting patterns wool", "Gitarre lernen Akkorde"]


@pytest.fixture(scope="module")
def encoder():
    from localsearch.embeddings.encoder import get_encoder
    return get_encoder(Config().embedding_model, Config().model_dir)


@pytest.fixture
def indexed(env, encoder):
    from localsearch.embeddings.store import embed_pending, ensure_vec_table
    cfg, conn, ix, docs, dl = env
    ensure_vec_table(conn, encoder)
    for name, text in DOCS.items():
        (docs / name).write_text(text, encoding="utf-8")
    ix.reconcile()
    embed_pending(conn, encoder)
    return conn


def meaning(conn, encoder, q):
    from localsearch.search import hybrid
    c = Config()
    return [r.name for r in hybrid.search(conn, q, encoder=encoder, mode="semantic",
                                          min_similarity=c.semantic_min_similarity, relative=c.semantic_relative)]


@pytest.mark.parametrize("query,expected", MATCHES)
def test_finds_by_meaning_across_languages(indexed, encoder, query, expected):
    assert meaning(indexed, encoder, query) == [expected]      # found, and nothing wrong alongside it


@pytest.mark.parametrize("query", UNRELATED)
def test_unrelated_queries_return_nothing(indexed, encoder, query):
    assert meaning(indexed, encoder, query) == []


def test_borderline_unrelated_query_at_most_one_weak_match(indexed, encoder):
    # "Fußball" scores 0.29 against the lease: shown at most once, as a weak 'meaning' match.
    assert len(meaning(indexed, encoder, "Fußball Bundesliga Ergebnisse")) <= 1


def test_hybrid_keeps_exact_words_first(indexed, encoder):
    from localsearch.search import hybrid
    r = hybrid.search(indexed, "Mietvertrag", encoder=encoder)
    assert r[0].name == "lease.txt" and "keyword" in r[0].matched
