"""Environment of the processes that run PDF converters."""

from __future__ import annotations

import os

# transformers reads model weights in several threads, and safetensors 0.8.0 can deadlock on the
# first read: one thread waits for the Python GIL while another holds it and waits for the first.
# MinerU and Docling then hang forever. Reading in a single thread avoids it.
#
# On Windows, Python writes to pipes in the legacy code page, which has no progress bar characters.
_DEFAULTS = {"HF_DEACTIVATE_ASYNC_LOAD": "1", "PYTHONUTF8": "1"}


def converter_env() -> dict[str, str]:
    """Return the current environment plus safe defaults, which the user can override."""
    return {**_DEFAULTS, **os.environ}
