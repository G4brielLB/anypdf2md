"""Runs an in-process backend in a separate Python process that can be stopped if it hangs.

The process stays alive between documents, so a batch loads the models only once.
"""

from __future__ import annotations

import importlib
import json
import os
import pickle
import signal
import subprocess
import sys
import threading
import weakref
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, Protocol, cast

from anypdf2md.backends.child_env import converter_env
from anypdf2md.config.settings import ConversionConfig
from anypdf2md.domain.models import Document

_EXIT_GRACE_SECONDS = 5


class InProcessConverter(Protocol):
    """What the worker process needs from the class it runs."""

    def __init__(self, config: ConversionConfig) -> None: ...

    def convert(self, pdf_path: Path) -> Document: ...


class WorkerProcess:
    """Converts PDFs in a child process, restarted after a crash or a timeout."""

    def __init__(self, label: str, converter: str, config: ConversionConfig) -> None:
        """`converter` is the `module:Class` path of an `InProcessConverter`."""
        self._label = label
        self._converter = converter
        self._config = config
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def convert(self, pdf_path: Path) -> Document:
        with self._lock:
            process = self._running_process()
            timed_out = threading.Event()

            def _give_up() -> None:
                timed_out.set()
                process.kill()

            timer = threading.Timer(self._config.backend_timeout_seconds, _give_up)
            timer.start()
            try:
                error, document = self._exchange(process, pdf_path)
            except (EOFError, OSError, pickle.UnpicklingError) as exc:
                code = _exit_code(process)
                if timed_out.is_set():
                    raise TimeoutError(
                        f"{self._label} did not finish within "
                        f"{self._config.backend_timeout_seconds} s and was stopped. Try again, or "
                        "raise conversion.backend_timeout_seconds for very long documents."
                    ) from exc
                raise RuntimeError(f"{self._label} stopped unexpectedly (exit {code}).") from exc
            finally:
                timer.cancel()
                if timed_out.is_set():
                    process.wait()
        if document is None:
            raise RuntimeError(f"{self._label} failed: {error}")
        return document

    @staticmethod
    def _exchange(process: subprocess.Popen[bytes], pdf_path: Path) -> tuple[str, Document | None]:
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(json.dumps(str(pdf_path)).encode() + b"\n")
        process.stdin.flush()
        return cast("tuple[str, Document | None]", pickle.load(process.stdout))

    def _running_process(self) -> subprocess.Popen[bytes]:
        if self._process is None or self._process.poll() is not None:
            # -P keeps the current folder out of the import path
            self._process = subprocess.Popen(
                [
                    *(sys.executable, "-P", "-c", f"from {__name__} import main; main()"),
                    *(self._converter, self._config.model_dump_json()),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env=converter_env(),
            )
            weakref.finalize(self, _stop, self._process)
        return self._process


def _exit_code(process: subprocess.Popen[bytes]) -> int:
    """Let a crashed worker report its own code before stopping it.

    On Windows, the process we started is a launcher that ends a little after the real one.
    """
    try:
        return process.wait(timeout=_EXIT_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        return process.wait()


def _stop(process: subprocess.Popen[bytes]) -> None:
    for stream in (process.stdin, process.stdout):
        if stream is not None:
            with suppress(OSError):
                stream.close()
    # Without input the worker ends by itself and can release its resources
    try:
        process.wait(timeout=_EXIT_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _serve(converter: InProcessConverter, requests: BinaryIO, replies: BinaryIO) -> None:
    for line in requests:
        reply: tuple[str, Document | None]
        try:
            reply = ("", converter.convert(Path(json.loads(line))))
        except Exception as exc:
            reply = (f"{type(exc).__name__}: {exc}", None)
        pickle.dump(reply, replies)
        replies.flush()


def main() -> None:
    # Ctrl+C also reaches this process: end quietly, the parent reports it
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    converter_path, config_json = sys.argv[1:]
    # Libraries may print, so replies use a private copy of stdout
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    module, _, class_name = converter_path.partition(":")
    converter = getattr(importlib.import_module(module), class_name)
    config = ConversionConfig.model_validate_json(config_json)
    _serve(converter(config), sys.stdin.buffer, replies)
