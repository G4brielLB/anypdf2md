"""Tells which settings can change the converted text, to know if a saved result is still valid."""

from __future__ import annotations

from typing import Any

from anypdf2md.config.settings import ConversionConfig

# Everything else counts, so a new setting is compared unless somebody lists it here
_WITHOUT_EFFECT_ON_TEXT = {
    "backend_timeout_pages",
    "backend_timeout_seconds",
    "compress_pdf",
    "default_mode",
    "export_html",
    "fallback_backends",
    "marker_cmd",
    "max_memory_share",
    "mineru_cmd",
    "pages_per_chunk",
    "pdf_action",
}


def text_settings(config: ConversionConfig) -> dict[str, Any]:
    return config.model_dump(mode="json", exclude=_WITHOUT_EFFECT_ON_TEXT)


def changed_settings(saved: object, config: ConversionConfig) -> list[str]:
    """Return the names of the settings that are different now, or nothing if none was saved."""
    if not isinstance(saved, dict):
        return []
    current = text_settings(config)
    return sorted(name for name, value in current.items() if saved.get(name, value) != value)
