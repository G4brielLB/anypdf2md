"""Lock between processes, released by the system even when its owner crashes."""

from __future__ import annotations

import errno
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

_BUSY = {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK}


def try_lock(file: BinaryIO) -> bool:
    """Lock an open file until it is closed, or return False when another process has it.

    Some network and external disks have no locks. Work goes on without them there, because waiting
    for a lock that nobody has would never end.
    """
    try:
        if sys.platform == "win32":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        return exc.errno not in _BUSY
    return True


def is_locked(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("ab") as file:
        return not try_lock(file)


@contextmanager
def lock_or_nothing(path: Path) -> Iterator[bool]:
    """Yield whether the lock was obtained."""
    with path.open("ab") as file:
        yield try_lock(file)
