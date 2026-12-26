"""Settings that the application starting the server gives in environment variables.

Extensions of Claude Desktop have a settings page, and this is how its values arrive. They replace
those of config.toml. A field left empty can arrive as its own placeholder, `${user_config.name}`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from anypdf2md.config.settings import AppConfig, DocumentType

OUTPUT_DIR = "ANYPDF2MD_OUTPUT_DIR"
ENGINE_DIR = "ANYPDF2MD_ENGINE_DIR"
GENERAL_DOCUMENTS = "ANYPDF2MD_GENERAL_DOCUMENTS"
FETCH_DOI = "ANYPDF2MD_FETCH_DOI"

_ONEDRIVE_VARIABLES = ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")


def given(value: str | None) -> str:
    """Return a value without spaces, or nothing when it is an unfilled placeholder."""
    text = (value or "").strip()
    return "" if text.startswith("${") else text


def apply_environment(config: AppConfig, environment: Mapping[str, str] = os.environ) -> None:
    """Replace settings of `config` with those of the environment."""
    if output_dir := given(environment.get(OUTPUT_DIR)):
        config.mcp.output_dir = output_dir
    if engine_dir := given(environment.get(ENGINE_DIR)):
        config.setup.folder = engine_dir
    if (general := _switch(environment, GENERAL_DOCUMENTS)) is not None:
        config.mcp.document_type = DocumentType.GENERAL if general else DocumentType.PAPER
    if (fetch_doi := _switch(environment, FETCH_DOI)) is not None:
        config.metadata.fetch_doi = fetch_doi


def _switch(environment: Mapping[str, str], name: str) -> bool | None:
    value = given(environment.get(name)).lower()
    if not value:
        return None
    if value in {"true", "1", "yes", "on"}:
        return True
    if value in {"false", "0", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false, not {value!r}")


def is_in_onedrive(folder: Path, environment: Mapping[str, str] = os.environ) -> bool:
    """Tell whether a folder is probably synced by OneDrive.

    Applications often do not pass the OneDrive variables on, so the usual names count too:
    `OneDrive`, `OneDrive - Company`, and `OneDrive-Personal` on macOS.
    """
    places = {folder, folder.resolve()}
    if any(part.lower().startswith("onedrive") for place in places for part in place.parts):
        return True
    roots = [Path(value) for name in _ONEDRIVE_VARIABLES if (value := environment.get(name))]
    return any(place.is_relative_to(root) for place in places for root in roots)
