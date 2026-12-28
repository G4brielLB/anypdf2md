"""Asks MinerU whether its models run on a GPU, without loading them here."""

from __future__ import annotations

import json
import subprocess
from functools import cache
from typing import Any

from anypdf2md.backends.child_env import converter_env

# MinerU checks each runtime in its own process, for up to 15 seconds, and usually takes one or two
_TIMEOUT_SECONDS = 40


@cache
def has_usable_gpu(executable: str) -> bool | None:
    """Return the choice of MinerU itself, or nothing when it is not known.

    `hardware info` only reads. It never measures the speed of the GPU or downloads a model, which
    MinerU does before the first conversion on a computer with an integrated GPU: until then, the
    answer is not known.
    """
    try:
        proc = subprocess.run(
            [executable, "hardware", "info", "--json"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT_SECONDS,
            env=converter_env(),
            check=False,
        )
        return _selected_gpu(json.loads(proc.stdout))
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError):
        return None


def _selected_gpu(info: Any) -> bool | None:
    runtimes = {item["name"]: item["data"] for item in info["runtimes"]}
    device = runtimes[runtimes["selection"]["small_backend"]]["selected_device"]["device"]
    return None if device is None else str(device).partition(":")[0] != "cpu"
