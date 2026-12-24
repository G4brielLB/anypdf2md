"""Problems that only show up on systems other than the one used for development."""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from anypdf2md.backends.marker import MarkerBackend
from anypdf2md.cli.output import use_utf8_output
from anypdf2md.ui.desktop import add_local_tools_to_path


def test_legacy_code_page_does_not_break_the_output(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    use_utf8_output()
    print("≥ █ ✓", flush=True)
    assert "≥ █ ✓" in raw.getvalue().decode("utf-8")


def test_converter_output_in_any_encoding_is_accepted() -> None:
    script = "import sys; sys.stderr.buffer.write('█ 100%'.encode() + bytes([0x81])); sys.exit(3)"
    with pytest.raises(RuntimeError, match="█ 100%"):
        MarkerBackend()._run([sys.executable, "-c", script])


def test_local_tools_use_the_path_separator_of_the_system(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", r"C:\Windows;C:\Python")
    with patch.object(os, "pathsep", ";"):
        add_local_tools_to_path()
    folders = os.environ["PATH"].split(";")
    assert folders[0] == str(Path.home() / ".local" / "bin")
    assert folders[-2:] == [r"C:\Windows", r"C:\Python"]
