"""Discovers extensions published by other installed packages through entry points."""

from __future__ import annotations

from collections.abc import Iterable
from importlib.metadata import EntryPoint, entry_points
from typing import Any

BACKENDS_GROUP = "anypdf2md.backends"
POST_PROCESSORS_GROUP = "anypdf2md.post_processors"
METADATA_EXTRACTORS_GROUP = "anypdf2md.metadata_extractors"
QUALITY_CHECKERS_GROUP = "anypdf2md.quality_checkers"


class PluginError(RuntimeError):
    """Raised when a plugin named in the configuration cannot be loaded."""


def installed_plugins(group: str) -> dict[str, EntryPoint]:
    """Return installed extensions by name, without importing their code."""
    return {entry.name.lower(): entry for entry in entry_points(group=group)}


def load_plugin(entry: EntryPoint) -> Any:
    try:
        return entry.load()
    except Exception as exc:
        raise PluginError(f"Plugin {entry.name!r} ({entry.value}) failed to load: {exc}") from exc


def build_plugins(group: str, names: Iterable[str], *args: Any) -> list[Any]:
    """Instantiate the plugins explicitly enabled by the user, in the configured order."""
    installed = installed_plugins(group)
    built: list[Any] = []
    for name in names:
        entry = installed.get(name.lower())
        if entry is None:
            available = ", ".join(sorted(installed)) or "none"
            raise PluginError(f"Plugin {name!r} not found in {group!r}. Installed: {available}")
        built.append(load_plugin(entry)(*args))
    return built
