"""Unit tests for TOML configuration loading and validation."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from anypdf2md.config.settings import AppConfig, PdfAction, load_config


def test_default_config_values() -> None:
    cfg = AppConfig()
    assert cfg.conversion.backend == "mineru"
    assert cfg.conversion.fallback_backends == ["docling"]
    assert cfg.conversion.pdf_action == PdfAction.COPY
    assert cfg.conversion.compress_pdf is True
    assert cfg.conversion.enable_ocr is True
    assert cfg.conversion.enable_formula_enrichment is False
    assert cfg.metadata.fetch_doi is True
    assert cfg.llm.base_url == "http://localhost:1234/v1"
    assert cfg.llm.model == ""
    assert cfg.llm.is_local_endpoint() is True


def test_load_config_from_toml(tmp_path: Path) -> None:
    toml_file = tmp_path / "custom.toml"
    toml_file.write_text(
        """
[paths]
vault_path = "/tmp/my-vault"
articles_subdir = "Leituras/Artigos"

[conversion]
backend = "docling"
pdf_action = "symlink"
compress_pdf = false

[llm]
base_url = "http://127.0.0.1:1234/v1/"
model = "qwen/qwen3.5-9b"
""",
        encoding="utf-8",
    )

    cfg = load_config(toml_file)
    assert cfg.conversion.backend == "docling"
    assert cfg.conversion.pdf_action == PdfAction.SYMLINK
    assert cfg.conversion.compress_pdf is False
    assert cfg.paths.resolve_output_root(reading_mode=True) == Path(
        "/tmp/my-vault/Leituras/Artigos"
    )
    assert cfg.llm.base_url == "http://127.0.0.1:1234/v1"
    assert cfg.llm.is_local_endpoint() is True


def test_load_missing_explicit_config_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "does-not-exist.toml")


def test_remote_llm_host_detection() -> None:
    cfg = AppConfig.model_validate({"llm": {"base_url": "https://api.example.com/v1"}})
    assert cfg.llm.is_local_endpoint() is False


def test_example_config_documents_every_setting_with_its_default() -> None:
    example = Path(__file__).resolve().parents[2] / "config.example.toml"
    raw = tomllib.loads(example.read_text(encoding="utf-8"))
    defaults = AppConfig()
    assert AppConfig.model_validate(raw) == defaults
    for section, values in defaults.model_dump().items():
        assert set(raw[section]) == set(values), section


def test_windows_paths_are_explained_and_accepted_in_single_quotes(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[paths]\nvault_path = "C:\\Users\\me"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="single quotes"):
        load_config(config)
    config.write_text("[paths]\nvault_path = 'C:\\Users\\me'\n", encoding="utf-8")
    assert load_config(config).paths.vault_path == "C:\\Users\\me"


@pytest.mark.parametrize(
    ("value", "expected"),
    [(True, "on"), (False, "off"), ("auto", "auto"), ("on", "on"), ("off", "off")],
)
def test_fast_plain_pages_accepts_words_and_booleans(value: object, expected: str) -> None:
    config = AppConfig.model_validate({"conversion": {"mineru_fast_plain_pages": value}})
    assert config.conversion.mineru_fast_plain_pages == expected
    assert AppConfig().conversion.mineru_fast_plain_pages == "auto"
