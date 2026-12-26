"""Decides how many pages to convert at a time, so long PDFs fit in the computer's memory."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

import psutil

from anypdf2md.config.settings import ConversionConfig

_GB = 1024**3
# Smaller parts save little memory, and a converter may misjudge a document from so few pages
_MIN_PAGES = 8


@dataclass(frozen=True, slots=True)
class MemoryProfile:
    """Peak memory of a converter, estimated as a fixed part plus a part for each page."""

    base_gb: float
    per_page_gb: float

    def needed_gb(self, pages: int) -> float:
        return self.base_gb + self.per_page_gb * pages


def fits_in_memory(page_count: int, profile: MemoryProfile, config: ConversionConfig) -> bool:
    """Tell whether all pages can be converted at once, judged by the total memory."""
    return profile.needed_gb(page_count) <= _budget_gb(config)


def _budget_gb(config: ConversionConfig) -> float:
    return psutil.virtual_memory().total / _GB * config.max_memory_share


def plan_page_ranges(
    page_count: int, profile: MemoryProfile, config: ConversionConfig
) -> list[tuple[int, int]]:
    """Return inclusive page ranges of similar size.

    Uses the total memory, not the free memory, so a PDF gives the same result every time.
    """
    limit = config.pages_per_chunk
    if limit == "auto":
        spare_gb = _budget_gb(config) - profile.base_gb
        limit = max(math.floor(spare_gb / profile.per_page_gb), _MIN_PAGES)
    parts = math.ceil(page_count / limit) if limit else 1
    bounds = [page_count * part // parts for part in range(parts + 1)]
    return [(start + 1, end) for start, end in pairwise(bounds)]


def memory_notices(ranges: list[tuple[int, int]], profile: MemoryProfile, label: str) -> list[str]:
    """Tell the user that the PDF was divided, or that free memory looks too low."""
    notices = []
    largest = max(end - start + 1 for start, end in ranges)
    if len(ranges) > 1:
        notices.append(
            f"Converting {ranges[-1][1]} pages in {len(ranges)} parts of up to {largest} pages "
            "to save memory."
        )
    needed_gb = profile.needed_gb(largest)
    free_gb = psutil.virtual_memory().available / _GB
    if free_gb < needed_gb:
        notices.append(
            f"Low memory: {label} may need about {needed_gb:.0f} GB and {free_gb:.1f} GB is free, "
            "so this can be slow. Close other programs, or use a lighter backend such as "
            "Marker (--backend marker, less accurate with equations)."
        )
    return notices
