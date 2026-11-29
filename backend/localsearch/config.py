"""Configuration loaded from a TOML file, with sane defaults."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


def default_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(base).expanduser() / "localsearch"


@dataclass
class Config:
    roots: list[Path] = field(default_factory=lambda: [Path("~/Documents").expanduser(), Path("~/Downloads").expanduser()])
    ignore: list[str] = field(default_factory=lambda: ["*.crdownload", "*.part", "*.tmp", "~$*", ".git/*", "node_modules/*"])
    max_file_mb: int = 200
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    semantic: bool = True
    semantic_min_similarity: float = 0.25  # cosine floor for meaning matches
    semantic_relative: float = 0.7         # ...and within 70% of the best match (tuned on DE/EN queries)
    fts_tokenizer: str = "unicode61 remove_diacritics 2"
    ocr_engine: str = "auto"               # auto | tesseract | rapidocr | off
    ocr_languages: list[str] = field(default_factory=lambda: ["deu", "eng"])
    tesseract_cmd: str | None = None       # auto-detected on PATH / Program Files
    port: int = 7700
    data_dir: Path = field(default_factory=default_data_dir)
    source: Path | None = field(default=None, compare=False, repr=False)  # file it was loaded from

    # Settings the UI may change at runtime (others need a restart).
    EDITABLE = ("roots", "ignore", "max_file_mb", "semantic", "semantic_min_similarity", "ocr_engine", "ocr_languages")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "index.db"

    @property
    def model_dir(self) -> Path:
        return self.data_dir / "models"

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "Config":
        path = path or os.environ.get("LOCALSEARCH_CONFIG") or default_data_dir() / "config.toml"
        path = Path(path).expanduser()
        cfg = cls(source=path)
        if path.is_file():
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
            for key, value in raw.items():
                if key == "roots":
                    value = [Path(v).expanduser() for v in value]
                elif key == "data_dir":
                    value = Path(value).expanduser()
                if hasattr(cfg, key) and key not in ("source", "EDITABLE"):
                    setattr(cfg, key, value)
        return cfg

    @property
    def thumb_dir(self) -> Path:
        return self.data_dir / "thumbs"

    def editable(self) -> dict:
        return {k: ([str(p) for p in v] if k == "roots" else v) for k, v in
                ((k, getattr(self, k)) for k in self.EDITABLE)}

    def update(self, changes: dict) -> list[str]:
        """Validate and apply UI changes atomically. Returns the keys that changed; raises ValueError."""
        clean = {key: _validate(key, value) for key, value in changes.items()}
        changed = [k for k, v in clean.items() if getattr(self, k) != v]
        for k in changed:
            setattr(self, k, clean[k])
        return changed

    def save(self, path: Path | None = None) -> Path:
        """Write settings to TOML, keeping keys that aren't editable from the file as they were."""
        path = Path(path or self.source or default_data_dir() / "config.toml")
        existing = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        existing.update(self.editable())
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# localsearch settings (edited from the UI; comments are not preserved)"]
        lines += [f"{k} = {_toml(v)}" for k, v in existing.items()]
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(path)
        self.source = path
        return path


def _validate(key: str, value):
    if key not in Config.EDITABLE:
        raise ValueError(f"{key} cannot be changed here")
    if key == "roots":
        if not isinstance(value, list) or not value:
            raise ValueError("at least one folder is required")
        paths = [Path(str(v)).expanduser() for v in value]
        missing = [str(p) for p in paths if not p.is_dir()]
        if missing:
            raise ValueError("folder not found: " + ", ".join(missing))
        return list(dict.fromkeys(p.resolve() for p in paths))
    if key in ("ignore", "ocr_languages"):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{key} must be a list of text entries")
        return [v.strip() for v in value if v.strip()]
    if key == "ocr_engine":
        if value not in ("auto", "tesseract", "rapidocr", "off"):
            raise ValueError("ocr_engine must be auto, tesseract, rapidocr or off")
        return value
    if key == "semantic":
        if not isinstance(value, bool):
            raise ValueError("semantic must be true or false")
        return value
    try:
        num = float(value) if key == "semantic_min_similarity" else int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number") from None
    if key == "semantic_min_similarity" and not 0 <= num <= 1:
        raise ValueError("semantic_min_similarity must be between 0 and 1")
    if key == "max_file_mb" and num < 1:
        raise ValueError("max_file_mb must be at least 1")
    return num


def _toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml(x) for x in v) + "]"
    if v is None:
        return '""'
    s = str(v)
    return "'" + s + "'" if "'" not in s and "\n" not in s else '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
