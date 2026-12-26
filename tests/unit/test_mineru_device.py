"""MinerU itself tells whether it has a GPU, and anything unclear is unknown."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from anypdf2md.backends.mineru_device import has_usable_gpu


def _info(backend: str, torch: str | None, onnx: str | None) -> str:
    runtimes = [
        {"name": "selection", "data": {"small_backend": backend}},
        {"name": "torch", "data": {"selected_device": {"device": torch}}},
        {"name": "onnx", "data": {"selected_device": {"device": onnx}}},
    ]
    return json.dumps({"runtimes": runtimes})


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (_info("torch", "cuda:0", "cpu"), True),
        (_info("torch", "mps", None), True),
        (_info("onnx", "cpu", "gpu"), True),
        (_info("onnx", "cpu", "cpu"), False),
        (_info("onnx", "cpu", None), None),  # MinerU did not measure the GPU yet
        (json.dumps({"runtimes": [{"name": "selection", "data": {}}]}), None),
        ("No such command", None),
    ],
)
def test_answer_of_mineru_is_read(output: str, expected: bool | None) -> None:
    has_usable_gpu.cache_clear()
    with patch("subprocess.run", return_value=SimpleNamespace(stdout=output)):
        assert has_usable_gpu("mineru-kit") is expected


@pytest.mark.parametrize("error", [OSError(), subprocess.TimeoutExpired("mineru-kit", 1)])
def test_failure_is_unknown_and_never_stops_a_conversion(error: Exception) -> None:
    has_usable_gpu.cache_clear()
    with patch("subprocess.run", side_effect=error):
        assert has_usable_gpu("mineru-kit") is None
    has_usable_gpu.cache_clear()
