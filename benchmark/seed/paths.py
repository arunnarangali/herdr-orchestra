"""Helpers for files that users name."""
from pathlib import Path


def ext(name):
    return Path(name).suffix.lower()
