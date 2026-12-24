"""Finds out whether the user changed a file after it was generated, and keeps a copy of it."""

from __future__ import annotations

import json
import shutil
from itertools import count
from pathlib import Path
from typing import Any

from anypdf2md.services.file_hash import sha256_of_file


def recorded_hashes(meta_path: Path) -> dict[str, str]:
    """Return the hashes that the previous conversion wrote in `meta.json`."""
    try:
        data: Any = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    hashes = data.get("generated_sha256") if isinstance(data, dict) else None
    return {str(k): str(v) for k, v in hashes.items()} if isinstance(hashes, dict) else {}


def was_edited(path: Path, hashes: dict[str, str]) -> bool:
    """Without a recorded hash, assume that it was: losing work is worse than an extra file."""
    return path.is_file() and hashes.get(path.name) != sha256_of_file(path)


def back_up(path: Path) -> Path:
    """Copy a file to the first free `<name>.previous[-N]<suffix>` next to it."""
    for number in count(1):
        extra = "" if number == 1 else f"-{number}"
        backup = path.with_name(f"{path.stem}.previous{extra}{path.suffix}")
        if not backup.exists():
            shutil.copy2(path, backup)
            return backup
    raise AssertionError("unreachable: backup names are unbounded")
