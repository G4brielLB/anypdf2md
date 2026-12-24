"""Tests for extensions installed by other packages through entry points."""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from anypdf2md.backends.docling import DoclingBackend
from anypdf2md.backends.registry import create_default_registry
from anypdf2md.config.settings import AppConfig, ConversionConfig
from anypdf2md.domain.models import Document, QualityIssue
from anypdf2md.plugins import PluginError
from anypdf2md.services.factory import build_pipeline


class _Backend:
    name = "extra"

    def __init__(self, config: ConversionConfig) -> None:
        self.config = config

    def is_available(self) -> bool:
        return True

    def convert(self, pdf_path: Path) -> Document:
        return Document(source_pdf=pdf_path, backend_name=self.name, markdown="# Some Title\n\nHi")


class _Checker:
    name = "always"

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def check(self, document: Document) -> list[QualityIssue]:
        return [QualityIssue(code="FROM_PLUGIN", message="hi", checker=self.name)]


@pytest.fixture(autouse=True)
def _installed_plugins() -> Iterator[None]:
    module: Any = types.ModuleType("fake_anypdf2md_plugin")
    module.Backend = _Backend
    module.Checker = _Checker
    entries = [
        EntryPoint("extra", "fake_anypdf2md_plugin:Backend", "anypdf2md.backends"),
        EntryPoint("docling", "fake_anypdf2md_plugin:Backend", "anypdf2md.backends"),
        EntryPoint("broken", "module_that_does_not_exist:X", "anypdf2md.backends"),
        EntryPoint("always", "fake_anypdf2md_plugin:Checker", "anypdf2md.quality_checkers"),
    ]
    with (
        patch.dict(sys.modules, {"fake_anypdf2md_plugin": module}),
        patch(
            "anypdf2md.plugins.entry_points",
            side_effect=lambda group: [e for e in entries if e.group == group],
        ),
    ):
        yield


def test_backend_plugin_is_listed_and_never_replaces_a_built_in() -> None:
    registry = create_default_registry()
    config = ConversionConfig()
    assert {"broken", "docling", "extra", "marker", "mineru"} == set(registry.list_names())
    assert registry.get("extra", config).name == "extra"
    assert isinstance(registry.get("docling", config), DoclingBackend)
    assert registry.is_available("broken", config) is False
    assert registry.resolve("broken", config, ["extra"]).name == "extra"


def test_checker_plugin_runs_only_when_enabled(sample_minimal_pdf: Path, tmp_path: Path) -> None:
    config = AppConfig()
    config.conversion.backend = "extra"
    config.metadata.fetch_doi = False

    def _codes() -> set[str]:
        result = build_pipeline(config).run(sample_minimal_pdf, output_root=tmp_path / "out")
        return {issue.code for issue in result.issues}

    assert "FROM_PLUGIN" not in _codes()
    config.plugins.quality_checkers = ["always"]
    assert "FROM_PLUGIN" in _codes()


def test_unknown_plugin_name_is_a_clear_error() -> None:
    config = AppConfig()
    config.conversion.backend = "extra"
    config.plugins.quality_checkers = ["typo"]
    with pytest.raises(PluginError, match=r"'typo' not found.*always"):
        build_pipeline(config)
