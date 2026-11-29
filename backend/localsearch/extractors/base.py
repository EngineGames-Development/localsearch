"""Extractor protocol and registry."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


@dataclass
class Section:
    text: str
    page: int | None = None
    heading: str | None = None


@dataclass
class Extracted:
    kind: str
    sections: list[Section] = field(default_factory=list)


ExtractFn = Callable[[Path], Extracted]
_REGISTRY: dict[str, ExtractFn] = {}


def register(*exts: str):
    def deco(fn: ExtractFn) -> ExtractFn:
        for e in exts:
            _REGISTRY[e.lower()] = fn
        return fn
    return deco


def extractor_for(path: Path) -> ExtractFn | None:
    return _REGISTRY.get(path.suffix.lower())


def supported_exts() -> set[str]:
    return set(_REGISTRY)
