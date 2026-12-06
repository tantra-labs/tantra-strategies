"""Package-safe resource resolution for packaged manifests, schemas & steps (gap 0016)."""

from __future__ import annotations

from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent


def data_root() -> Traversable:
    """Return the packaged ``_data`` tree, falling back to repo root in source checkouts."""
    pkg_data = files("tantra_strategies._data")
    if pkg_data.joinpath("registry.json").is_file():
        return pkg_data
    return _REPO_ROOT


def resolve_data_path(relative: str) -> Path | None:
    """Return a concrete filesystem ``Path`` under ``_data`` or repo root if present."""
    pkg_candidate = _REPO_ROOT / "tantra_strategies" / "_data" / relative
    if pkg_candidate.exists():
        return pkg_candidate
    repo_candidate = _REPO_ROOT / relative
    if repo_candidate.exists():
        return repo_candidate
    return None


def read_data_text(relative: str) -> str:
    """Read UTF-8 text from ``tantra_strategies._data/<relative>`` or repo root."""
    return data_root().joinpath(relative).read_text(encoding="utf-8")


__all__ = ["data_root", "read_data_text", "resolve_data_path"]
