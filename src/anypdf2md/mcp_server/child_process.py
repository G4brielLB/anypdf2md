"""Runs work in a separate Python process that never outlives the server.

Conversions and PDF rendering run third-party code on untrusted files, so a crash there must not
end the server. The child holds the other end of a pipe: when the server ends for any reason, even
killed, the pipe closes and the child stops every program that it started, then itself.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from typing import Any

import psutil

from anypdf2md.backends.child_env import converter_env

_STOP_SECONDS = 3.0  # Enough for the child to delete its temporary files
_KILL_INTERVAL_SECONDS = 0.1

Message = dict[str, Any]

# Set in a child whose server ended, which makes its programs fail without being at fault
parent_left = threading.Event()


class ChildProcess:
    """The side of the server. `module` must have a `main` that calls `connect_to_parent`."""

    def __init__(self, module: str, request: Message) -> None:
        self._process = subprocess.Popen(
            # -P keeps the current folder out of the import path
            [sys.executable, "-P", "-m", module],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=converter_env(),
            # Killing the group of the server must not stop the child before it can clean up
            start_new_session=sys.platform != "win32",
            creationflags=window_flags(),
        )
        assert self._process.stdin is not None and self._process.stdout is not None
        self._input, self._output = self._process.stdin, self._process.stdout
        with suppress(OSError):  # It already ended, which `messages` reports as no message
            self._input.write(json.dumps(request).encode() + b"\n")
            self._input.flush()

    def messages(self) -> Iterator[Message]:
        """Yield what the child sends until it ends."""
        for line in self._output:
            with suppress(ValueError):
                message = json.loads(line)
                if isinstance(message, dict):
                    yield message

    def wait(self) -> int:
        return self._process.wait()

    def is_running(self) -> bool:
        return self._process.poll() is None

    def stop(self) -> None:
        with suppress(OSError):
            self._input.close()
        try:
            self._process.wait(timeout=_STOP_SECONDS + 1)
        except subprocess.TimeoutExpired:
            with suppress(psutil.Error):
                kill_descendants(psutil.Process(self._process.pid))
            self._process.kill()
            self._process.wait()


def window_flags() -> int:
    """Desktop applications have no console, so Windows would open one for each process."""
    if sys.platform == "win32":
        return subprocess.CREATE_NO_WINDOW
    return 0


def connect_to_parent() -> tuple[Message, Callable[[Message], None]]:
    """The side of the child: return the request and the function that sends messages back."""
    requests = os.dup(0)
    replies = os.fdopen(os.dup(1), "wb")
    # Programs started here must not hold the pipes, and libraries may print
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)

    line = b""
    while not line.endswith(b"\n"):
        chunk = os.read(requests, 65536)
        if not chunk:
            os._exit(1)
        line += chunk
    threading.Thread(target=_end_with_parent, args=(requests,), daemon=True).start()
    lock = threading.Lock()

    def send(message: Message) -> None:
        with lock, suppress(OSError, ValueError):
            replies.write(json.dumps(message).encode() + b"\n")
            replies.flush()

    request: Message = json.loads(line)
    return request, send


def kill_descendants(process: psutil.Process) -> None:
    with suppress(psutil.Error):
        for child in process.children(recursive=True):
            with suppress(psutil.Error):
                child.kill()


def _end_with_parent(requests: int) -> None:
    with suppress(OSError):
        while os.read(requests, 4096):
            pass
    parent_left.set()
    # Without its converter, the main thread fails and removes the temporary files on its way out
    deadline = time.monotonic() + _STOP_SECONDS
    while time.monotonic() < deadline:
        kill_descendants(psutil.Process())
        time.sleep(_KILL_INTERVAL_SECONDS)
    os._exit(1)
