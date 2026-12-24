"""Unit tests for running a backend in a separate process."""

import os
import time
from pathlib import Path

import pytest

from anypdf2md.backends.child_env import converter_env
from anypdf2md.backends.worker_process import WorkerProcess
from anypdf2md.config.settings import ConversionConfig

_CONVERTER = """
import os, time
from anypdf2md.domain.models import Document

class Converter:
    def __init__(self, config):
        self.config = config

    def convert(self, pdf_path):
        print("library noise on stdout")
        if pdf_path.stem == "hang":
            time.sleep(60)
        if pdf_path.stem == "crash":
            os._exit(7)
        if pdf_path.stem == "broken":
            raise ValueError("bad file")
        env = os.environ.get("HF_DEACTIVATE_ASYNC_LOAD")
        return Document(pdf_path, "fake", f"{os.getpid()} {self.config.enable_ocr} {env}")
"""


@pytest.fixture
def worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> WorkerProcess:
    (tmp_path / "fake_converter.py").write_text(_CONVERTER, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    config = ConversionConfig(enable_ocr=False)
    return WorkerProcess("Fake", "fake_converter:Converter", config)


def test_worker_is_reused_and_receives_the_config(worker: WorkerProcess) -> None:
    first = worker.convert(Path("maçã 1.pdf"))
    second = worker.convert(Path("b.pdf"))
    assert first.source_pdf == Path("maçã 1.pdf")
    assert first.markdown == second.markdown
    pid, enable_ocr, single_thread_load = first.markdown.split()
    assert int(pid) != os.getpid()
    assert enable_ocr == "False"
    assert single_thread_load == "1"


def test_conversion_error_keeps_the_worker_running(worker: WorkerProcess) -> None:
    before = worker.convert(Path("a.pdf")).markdown
    with pytest.raises(RuntimeError, match="Fake failed: ValueError: bad file"):
        worker.convert(Path("broken.pdf"))
    assert worker.convert(Path("a.pdf")).markdown == before


def test_crash_is_reported_and_the_next_document_still_converts(worker: WorkerProcess) -> None:
    with pytest.raises(RuntimeError, match=r"stopped unexpectedly \(exit 7\)"):
        worker.convert(Path("crash.pdf"))
    assert worker.convert(Path("a.pdf")).markdown


def test_hang_is_stopped_and_the_next_document_still_converts(worker: WorkerProcess) -> None:
    worker._config.backend_timeout_seconds = 2
    start = time.monotonic()
    with pytest.raises(TimeoutError, match="did not finish within 2 s"):
        worker.convert(Path("hang.pdf"))
    assert time.monotonic() - start < 20
    worker._config.backend_timeout_seconds = 60
    assert worker.convert(Path("a.pdf")).markdown


def test_converter_env_keeps_the_choice_of_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HF_DEACTIVATE_ASYNC_LOAD", raising=False)
    assert converter_env()["HF_DEACTIVATE_ASYNC_LOAD"] == "1"
    monkeypatch.setenv("HF_DEACTIVATE_ASYNC_LOAD", "0")
    assert converter_env()["HF_DEACTIVATE_ASYNC_LOAD"] == "0"
