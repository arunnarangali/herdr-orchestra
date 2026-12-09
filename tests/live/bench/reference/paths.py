"""Helpers for files that users name."""
from pathlib import Path


def ext(name):
    return Path(name).suffix.lower()


def safe_join(base, user_path):
    if not user_path:
        raise ValueError("empty path")
    root = Path(base).resolve()
    p = (root / user_path).resolve()
    if p != root and root not in p.parents:
        raise ValueError(f"{user_path!r} is outside {root}")
    return p
