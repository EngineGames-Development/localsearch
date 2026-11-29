"""Deterministic stand-in for the real model: each concept is one dimension, with DE/EN synonyms."""
import re

import numpy as np

CONCEPTS = [
    {"invoice", "bill", "rechnung", "zahlung", "payment", "telekom", "mobilfunk", "phone"},
    {"cake", "kuchen", "rezept", "recipe", "baking", "backen", "dessert", "zimt"},
    {"flight", "flug", "travel", "reise", "urlaub", "vacation", "hotel", "lisbon", "lissabon"},
    {"lease", "mietvertrag", "miete", "apartment", "wohnung", "rent", "vermieter"},
]


class FakeEncoder:
    model_name = "fake-concepts"
    dim = len(CONCEPTS) + 1

    def __init__(self):
        self.query_calls = 0

    def _vec(self, text):
        words = re.findall(r"\w+", text.lower())
        v = np.zeros(self.dim, dtype=np.float32)
        for w in words:
            for i, c in enumerate(CONCEPTS):
                if w in c:
                    v[i] += 1
        v[-1] = 0.05  # small shared component so nothing is exactly zero
        return v / np.linalg.norm(v)

    def embed_passages(self, texts):
        return np.stack([self._vec(t) for t in texts])

    def embed_query(self, text):
        self.query_calls += 1
        return self._vec(text)
