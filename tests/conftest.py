import pytest
from localsearch.config import Config
from localsearch.indexer.pipeline import Indexer
from localsearch.storage.db import connect


@pytest.fixture
def env(tmp_path):
    docs = tmp_path / "Documents"; docs.mkdir()
    dl = tmp_path / "Downloads"; dl.mkdir()
    cfg = Config(roots=[docs, dl], data_dir=tmp_path / "data")
    conn = connect(cfg.db_path, cfg.fts_tokenizer)
    return cfg, conn, Indexer(conn, cfg), docs, dl
