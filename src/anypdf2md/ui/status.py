"""Collects what the Web UI shows: defaults and backends on load, then the LLM server state."""

from __future__ import annotations

from typing import Any

from anypdf2md.backends.registry import create_default_registry
from anypdf2md.config.settings import AppConfig, NoteMode
from anypdf2md.llm import LlmConnectionError, OpenAICompatibleClient, PrivacyViolationError
from anypdf2md.ui.desktop import is_macos


def collect_status(cfg: AppConfig) -> dict[str, Any]:
    registry = create_default_registry()
    backends = [
        {"name": name, "available": registry.is_available(name, cfg.conversion)}
        for name in registry.list_names()
    ]

    return {
        "default_output_dir": str(cfg.paths.resolve_output_root(reading_mode=False)),
        "reading_output_dir": str(cfg.paths.resolve_output_root(reading_mode=True)),
        "vault_configured": bool(cfg.paths.vault_path.strip()),
        "defaults": {
            "backend": cfg.conversion.backend,
            "reading_mode": cfg.conversion.default_mode == NoteMode.READING,
            "document_type": cfg.conversion.document_type.value,
            "export_html": cfg.conversion.export_html,
            "review": cfg.llm.enabled,
            "fetch_doi": cfg.metadata.fetch_doi,
            "pdf_action": cfg.conversion.pdf_action.value,
            "compress_pdf": cfg.conversion.compress_pdf,
            "llm_model": cfg.llm.model,
        },
        "backends": backends,
        "can_pick_folder": is_macos(),
    }


def collect_llm_status(cfg: AppConfig) -> dict[str, Any]:
    """Separate from the rest because a server that is off can take seconds to answer."""
    client = OpenAICompatibleClient(cfg.llm)
    llm_status: dict[str, Any] = {
        "reachable": False,
        "is_remote": client.is_remote,
        "host": client.host,
        "loaded_models": [],
        "available_models": [],
        "selected_model": "",
        "error": "",
    }
    try:
        client.validate_config()
        # External APIs are not contacted just because the page was opened
        models = [] if client.is_remote else client.discover_models()
        llm_status.update(
            {
                "selected_model": client.resolve_model(),
                "reachable": True,
                "loaded_models": [m.id for m in models if m.loaded],
                "available_models": [
                    {"id": m.id, "loaded": m.loaded, "type": m.kind}
                    for m in models
                    if m.kind != "embeddings"
                ],
            }
        )
    except (PrivacyViolationError, LlmConnectionError) as exc:
        llm_status["error"] = str(exc)
    return llm_status
