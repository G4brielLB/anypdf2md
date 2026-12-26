"""Content hashing used to recognize a previously converted PDF."""

from __future__ import annotations

import hashlib
from pathlib import Path


class SourceChangedError(RuntimeError):
    """The PDF was replaced while it was being converted."""


def sha256_of_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a file, or an empty string if it does not exist."""
    if not path.is_file():
        return ""
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()
