"""Application settings loaded from config.toml without hardcoded user paths."""

from __future__ import annotations

import os
import sys
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, NonNegativeInt, field_validator


class PdfAction(StrEnum):
    """Strategy for placing the original PDF inside the article output directory."""

    COPY = "copy"
    SYMLINK = "symlink"
    NONE = "none"


class NoteMode(StrEnum):
    """Output note mode: clean reference article vs full Obsidian reading note."""

    ARTICLE = "article"
    READING = "reading"


class DocumentType(StrEnum):
    """What the PDF is, which decides folder names, metadata, and quality checks."""

    PAPER = "paper"
    GENERAL = "general"


class FastPlainPages(StrEnum):
    """When plain pages are read with the light tier of MinerU."""

    AUTO = "auto"
    ON = "on"
    OFF = "off"


class PathsConfig(BaseModel):
    """Filesystem locations for default output, Obsidian vault, and templates."""

    default_output_dir: str = ""
    vault_path: str = ""
    articles_subdir: str = "Leituras/Artigos"
    note_template: str = ""
    article_template: str = ""
    html_template: str = ""

    def resolve_output_root(
        self,
        fallback_root: Path | None = None,
        *,
        reading_mode: bool = False,
    ) -> Path:
        """Resolve the target directory for either clean articles or Obsidian reading notes."""
        if reading_mode:
            if self.vault_path.strip():
                base = Path(self.vault_path).expanduser()
            elif fallback_root is not None:
                base = fallback_root
            else:
                base = Path.cwd() / "output"
            return base / self.articles_subdir if self.articles_subdir.strip() else base

        if self.default_output_dir.strip():
            return Path(self.default_output_dir).expanduser()
        if fallback_root is not None:
            return fallback_root
        return Path.cwd() / "output"


class ConversionConfig(BaseModel):
    """PDF extraction and media handling settings."""

    backend: str = "mineru"
    fallback_backends: list[str] = Field(default_factory=lambda: ["docling"])
    default_mode: NoteMode = NoteMode.ARTICLE
    document_type: DocumentType = DocumentType.PAPER
    page_markers: bool = True
    pdf_action: PdfAction = PdfAction.COPY
    compress_pdf: bool = True
    export_html: bool = False
    extract_figures: bool = True
    enable_ocr: bool = True
    enable_formula_enrichment: bool = False
    min_figure_width: int = 80
    min_figure_height: int = 80
    mineru_cmd: str = "mineru-kit"
    mineru_tier: str = ""
    mineru_fast_plain_pages: FastPlainPages = FastPlainPages.AUTO
    marker_cmd: str = "marker_single"
    marker_mode: str = "balanced"
    backend_timeout_seconds: int = 600
    backend_timeout_pages: int = Field(default=20, ge=1)
    pages_per_chunk: Literal["auto"] | NonNegativeInt = "auto"
    max_memory_share: float = Field(default=0.6, gt=0, le=1)

    @field_validator("mineru_fast_plain_pages", mode="before")
    @classmethod
    def accept_booleans(cls, value: object) -> object:
        if isinstance(value, bool):
            return FastPlainPages.ON if value else FastPlainPages.OFF
        return value


class CitekeyConfig(BaseModel):
    """Better BibTeX compatible citekey generation rules."""

    pattern: str = "[auth][year][shorttitle]"
    lowercase: bool = True
    ascii_only: bool = True


class MetadataConfig(BaseModel):
    """Bibliographic metadata extraction and optional DOI lookup settings."""

    fetch_doi: bool = True
    doi_timeout_seconds: float = 5.0


class NoteConfig(BaseModel):
    """Dataview-friendly frontmatter defaults."""

    default_type: str = "article"
    # Replaces default_type when document_type is "general"
    general_type: str = "document"
    default_status: str = "a-ler"
    default_tags: list[str] = Field(default_factory=list)
    # Only used in reading mode
    reading_tags: list[str] = Field(default_factory=lambda: ["leitura/artigo"])
    extra_frontmatter: dict[str, Any] = Field(default_factory=dict)


class QualityConfig(BaseModel):
    """Thresholds used by the conversion report and by `--review`."""

    low_confidence_threshold: float = Field(default=0.85, ge=0.0, le=1.0)


class PluginsConfig(BaseModel):
    """Installed extensions to run, in order. Nothing runs unless it is listed here."""

    post_processors: list[str] = Field(default_factory=list)
    metadata_extractors: list[str] = Field(default_factory=list)
    quality_checkers: list[str] = Field(default_factory=list)


class LlmConfig(BaseModel):
    """OpenAI-compatible LLM reviewer settings (local by default)."""

    enabled: bool = False
    base_url: str = "http://localhost:1234/v1"
    api_key_env: str = "ANYPDF2MD_LLM_API_KEY"
    model: str = ""
    preferred_models: list[str] = Field(default_factory=list)
    allow_remote_host: bool = False
    timeout_seconds: float = 180.0
    max_tokens: int = 1536
    temperature: float = 0.0
    reasoning_effort: str = "none"
    max_review_pages: int = 12
    image_max_dim: int = 1024

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid LLM base_url: {value!r}")
        return value.rstrip("/")

    def is_local_endpoint(self) -> bool:
        """Return True if base_url targets the local machine only."""
        host = (urlparse(self.base_url).hostname or "").lower()
        return host in {"localhost", "127.0.0.1", "::1"}


class UiConfig(BaseModel):
    """Local Web UI settings."""

    max_upload_mb: int = Field(default=1024, gt=0)


class McpConfig(BaseModel):
    """Local MCP server, used by assistants such as Claude Desktop."""

    # Empty means paths.default_output_dir, or default_folder when that is empty too
    output_dir: str = ""
    default_folder: str = "~/anypdf2md"
    document_type: DocumentType = DocumentType.GENERAL
    max_result_chars: int = Field(default=30_000, ge=2_000)
    max_search_results: int = Field(default=20, ge=1)
    max_list_items: int = Field(default=100, ge=1)
    max_image_side: int = Field(default=1600, ge=200)
    max_image_kb: int = Field(default=500, ge=50)
    image_timeout_seconds: float = Field(default=45.0, gt=0)
    max_queued: int = Field(default=20, ge=1)
    allow_network_paths: bool = False

    def resolve_output_dir(self, paths: PathsConfig) -> Path:
        """Never the current folder: a desktop app starts the server in a system folder."""
        chosen = self.output_dir.strip() or paths.default_output_dir.strip()
        return _full_path(chosen or self.default_folder, "The output folder of the MCP server")


class SetupConfig(BaseModel):
    """Installation of MinerU by the MCP server, which only starts when the user agrees."""

    # Outside AppData, which Windows can redirect for applications of its store
    folder: str = "~/.anypdf2md"
    mineru_package: str = "mineru==4.5.5"
    model_source: Literal["huggingface", "modelscope", "auto"] = "huggingface"
    # Empty uses the uv that is installed with the `mcp` extra
    uv_cmd: str = ""
    step_timeout_minutes: int = Field(default=120, ge=1)

    def resolve_folder(self) -> Path:
        return _full_path(self.folder, "setup.folder")


def _full_path(value: str, name: str) -> Path:
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{name} must be a full path, not {value!r}")
    return path


class AppConfig(BaseModel):
    """Root application configuration."""

    paths: PathsConfig = Field(default_factory=PathsConfig)
    conversion: ConversionConfig = Field(default_factory=ConversionConfig)
    citekey: CitekeyConfig = Field(default_factory=CitekeyConfig)
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    note: NoteConfig = Field(default_factory=NoteConfig)
    quality: QualityConfig = Field(default_factory=QualityConfig)
    plugins: PluginsConfig = Field(default_factory=PluginsConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    mcp: McpConfig = Field(default_factory=McpConfig)
    setup: SetupConfig = Field(default_factory=SetupConfig)


_LOCAL_CONFIG_NAMES = ("config.local.toml", "config.toml")


def user_config_path() -> Path:
    """Return the only configuration file that is loaded without being asked for."""
    base = os.environ.get("APPDATA") if sys.platform == "win32" else None
    base = base or os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "anypdf2md" / "config.toml"


def ignored_local_config() -> Path | None:
    """Return a configuration file of the current folder that was not loaded.

    It can choose which programs run and where pages are sent, so a folder that came from
    somebody else must not be able to provide it silently.
    """
    for name in _LOCAL_CONFIG_NAMES:
        candidate = Path.cwd() / name
        if candidate.is_file():
            return candidate
    return None


def load_config(config_path: Path | None = None) -> AppConfig:
    """Load an explicit TOML file, or the one in the user's configuration folder, if any."""
    path = config_path.expanduser() if config_path is not None else user_config_path()
    if not path.is_file():
        if config_path is not None:
            raise FileNotFoundError(f"Config file not found: {path}")
        return AppConfig()
    with path.open("rb") as fh:
        try:
            data = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(
                f"Invalid configuration file {path}: {exc}. "
                "Write Windows paths in single quotes: 'C:\\Users\\me\\Papers'"
            ) from exc
    return AppConfig.model_validate(data)
