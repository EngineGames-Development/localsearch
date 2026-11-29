"""Local text embeddings. fastembed (ONNX, CPU) by default; anything with the same interface works."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

log = logging.getLogger(__name__)

# Some models need instruction prefixes; the default model needs none.
PREFIXES = {
    "intfloat/multilingual-e5-large": ("query: ", "passage: "),
}


class Encoder(Protocol):
    model_name: str
    dim: int

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...


class FastEmbedEncoder:
    def __init__(self, model_name: str, cache_dir: Path, batch_size: int = 32, threads: int | None = None):
        from fastembed import TextEmbedding

        self.model_name = model_name
        self.batch_size = batch_size
        log.info("loading embedding model %s (downloads once to %s)", model_name, cache_dir)
        self._model = TextEmbedding(model_name, cache_dir=str(cache_dir), threads=threads)
        self._q, self._p = PREFIXES.get(model_name, ("", ""))
        self.dim = int(self.embed_query("dim probe").shape[0])

    def _embed(self, texts: Sequence[str]) -> np.ndarray:
        vecs = np.asarray(list(self._model.embed(list(texts), batch_size=self.batch_size)), dtype=np.float32)
        vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-12  # unit length: L2 distance ~ cosine
        return vecs

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed([self._p + t for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed([self._q + text])[0]


_cached: dict[str, Encoder] = {}


def get_encoder(model_name: str, cache_dir: Path) -> Encoder:
    if model_name not in _cached:
        _cached[model_name] = FastEmbedEncoder(model_name, cache_dir)
    return _cached[model_name]
