"""Tells the other applications of this computer which PDF is being converted."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from pathlib import Path

from anypdf2md.mcp_server.file_lock import is_locked

LOCK_NAME = ".anypdf2md.lock"
_FILE_NAME = ".anypdf2md.active.json"


@dataclass(frozen=True, slots=True)
class ActiveConversion:
    document_id: str
    file_name: str
    page_count: int


@contextmanager
def published(output_dir: Path, conversion: ActiveConversion) -> Iterator[None]:
    """Only for the owner of the lock. Without the lock, a file left by a crash means nothing."""
    path = output_dir / _FILE_NAME
    path.write_text(json.dumps(asdict(conversion)), encoding="utf-8")
    try:
        yield
    finally:
        forget_conversion(output_dir)


def forget_conversion(output_dir: Path) -> None:
    """Only for the owner of the lock: delete what a killed conversion left."""
    with suppress(OSError):
        (output_dir / _FILE_NAME).unlink(missing_ok=True)


def active_conversion(output_dir: Path) -> ActiveConversion | None:
    try:
        data = json.loads((output_dir / _FILE_NAME).read_text(encoding="utf-8"))
        conversion = ActiveConversion(
            str(data["document_id"]), str(data["file_name"]), int(data["page_count"])
        )
        return conversion if is_locked(output_dir / LOCK_NAME) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
