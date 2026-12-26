"""Keeps the converted files within the longest path that Windows programs can open."""

from __future__ import annotations

import sys
from pathlib import Path

_MAX_PATH = 259 if sys.platform == "win32" else None
# "<key>/<key>.previous-9.html" and "<key>/figures/<file>", besides the keys
_NAME_CHARS = 20
_FIGURE_CHARS = 60
_MIN_KEY_CHARS = 8


def fit_key(key: str, output_root: Path, max_path: int | None = _MAX_PATH) -> str:
    """Shorten the name of the folder of a document when its files would not be openable."""
    if max_path is None:
        return key
    free = max_path - len(str(output_root.expanduser().absolute()))
    longest = min((free - _NAME_CHARS) // 2, free - _FIGURE_CHARS)
    if longest < _MIN_KEY_CHARS:
        raise OSError(
            f"The path of the output folder is too long for Windows. Choose a shorter one than "
            f"{output_root}"
        )
    return key[:longest].rstrip("-. ") or key[:longest]
