"""Jinja2-based Obsidian note renderer with Dataview frontmatter and preserved user blocks."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from anypdf2md.config.settings import DocumentType, NoteConfig, NoteMode, PathsConfig, PdfAction
from anypdf2md.domain.models import Document
from anypdf2md.postprocess.active_content import neutralize, without_own_markers
from anypdf2md.services.title_heading import without_title_heading

_FRONTMATTER_RE = re.compile(r"---\n(.*?)\n---", re.DOTALL)
_USER_FIELDS = {"status", "rating", "project", "added", "read_date", "zotero_key"}
_PRESERVED_BLOCKS: tuple[str, ...] = (
    "reading-notes",
    "zotero",
    "tasks",
)


class JinjaNoteRenderer:
    """Renders the Obsidian Markdown note from a configurable Jinja2 template."""

    def __init__(
        self,
        note_config: NoteConfig,
        paths_config: PathsConfig,
        pdf_action: PdfAction = PdfAction.COPY,
        *,
        mode: NoteMode = NoteMode.READING,
        document_type: DocumentType = DocumentType.PAPER,
    ) -> None:
        self._note_config = note_config
        self._paths_config = paths_config
        self._pdf_action = pdf_action
        self._mode = mode
        self._document_type = document_type

    def render(
        self,
        document: Document,
        citekey: str,
        *,
        reviewed_by_llm: bool = False,
        existing_note_content: str | None = None,
    ) -> str:
        template_path = self._resolve_template_path()
        env = Environment(
            loader=FileSystemLoader(str(template_path.parent)),
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
            undefined=StrictUndefined,
        )
        template = env.get_template(template_path.name)

        frontmatter = self._build_frontmatter(
            document=document,
            citekey=citekey,
            reviewed_by_llm=reviewed_by_llm,
        )
        if existing_note_content:
            frontmatter.update(self._user_fields(frontmatter, existing_note_content))
        frontmatter_yaml = yaml.safe_dump(
            frontmatter,
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        )

        title = document.metadata.title.strip() or document.source_pdf.stem
        rendered = template.render(
            frontmatter_yaml=without_own_markers(frontmatter_yaml),
            frontmatter=frontmatter,
            citekey=citekey,
            title=neutralize(title),
            abstract=neutralize(document.metadata.abstract.strip()),
            body_markdown=without_own_markers(
                without_title_heading(document.markdown.strip(), title)
            ),
            document=document,
        )

        if existing_note_content:
            rendered = self._restore_preserved_blocks(rendered, existing_note_content)

        return rendered.rstrip() + "\n"

    def _resolve_template_path(self) -> Path:
        is_article = self._mode == NoteMode.ARTICLE
        configured = (
            self._paths_config.article_template.strip()
            if is_article
            else self._paths_config.note_template.strip()
        )
        default_filename = "article_note.md.j2" if is_article else "reading_note.md.j2"

        if configured:
            path = Path(configured).expanduser()
            if not path.is_file():
                raise FileNotFoundError(f"Configured note template not found: {path}")
            return path

        # Locate default template in repo or bundled wheel package
        repo_template = Path(__file__).resolve().parents[3] / "templates" / default_filename
        if repo_template.is_file():
            return repo_template

        bundled_template = Path(__file__).resolve().parents[1] / "_templates" / default_filename
        if bundled_template.is_file():
            return bundled_template

        raise FileNotFoundError(f"Default note template 'templates/{default_filename}' not found.")

    def _build_frontmatter(
        self,
        *,
        document: Document,
        citekey: str,
        reviewed_by_llm: bool,
    ) -> dict[str, Any]:
        meta = document.metadata
        title = meta.title.strip() or document.source_pdf.stem
        pdf_link = f"[[{citekey}.pdf]]" if self._pdf_action != PdfAction.NONE else ""

        frontmatter: dict[str, Any] = {
            "type": self._note_config.default_type
            if self._document_type == DocumentType.PAPER
            else self._note_config.general_type,
            "citekey": citekey,
            "title": title,
            "authors": list(meta.authors),
            "year": meta.year,
            "journal": meta.journal or None,
            "doi": meta.doi or None,
            "url": meta.url or (f"https://doi.org/{meta.doi}" if meta.doi else None),
            "tags": self._build_tags(meta.extra.get("suggested_tags")),
            "keywords": list(meta.keywords),
            "pdf": pdf_link or None,
            "converter": document.backend_name,
            "reviewed_by_llm": reviewed_by_llm,
        }
        if self._mode == NoteMode.READING:
            frontmatter.update(
                {
                    "status": self._note_config.default_status,
                    "rating": None,
                    "project": None,
                    "added": date.today().isoformat(),
                    "read_date": None,
                    "zotero_key": meta.zotero_key or None,
                }
            )
        frontmatter.update(self._note_config.extra_frontmatter)
        return frontmatter

    @staticmethod
    def _user_fields(generated: dict[str, Any], existing_note: str) -> dict[str, Any]:
        """Return what the user filled in or added to the note properties."""
        match = _FRONTMATTER_RE.match(existing_note)
        try:
            existing = yaml.safe_load(match.group(1)) if match else None
        except yaml.YAMLError:
            return {}
        if not isinstance(existing, dict):
            return {}
        return {
            key: value
            for key, value in existing.items()
            if key not in generated or (key in _USER_FIELDS and value is not None)
        }

    def _build_tags(self, suggested: object) -> list[str]:
        reading_tags = self._note_config.reading_tags
        tags = list(self._note_config.default_tags)
        if self._mode == NoteMode.READING:
            tags = [*reading_tags, *tags]
        else:
            tags = [tag for tag in tags if tag not in reading_tags]
        if isinstance(suggested, list):
            tags.extend(str(tag).strip() for tag in suggested)
        return list(dict.fromkeys(tag for tag in tags if tag))

    @staticmethod
    def _restore_preserved_blocks(new_content: str, existing_content: str) -> str:
        """Keep user-edited delimited blocks intact when regenerating an existing note."""
        result = new_content
        for block_name in _PRESERVED_BLOCKS:
            pattern = re.compile(
                rf"(<!-- anypdf2md:{block_name}:start -->.*?<!-- anypdf2md:{block_name}:end -->)",
                re.DOTALL,
            )
            old_match = pattern.search(existing_content)
            if old_match and pattern.search(result):
                preserved = old_match.group(1)

                def _replace(_match: re.Match[str], text: str = preserved) -> str:
                    return text

                result = pattern.sub(_replace, result, count=1)
        return result
