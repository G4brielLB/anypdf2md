"""Standalone semantic HTML renderer preserving HTML tables, figures, and LaTeX math."""

from __future__ import annotations

import html
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markdown_it import MarkdownIt

from anypdf2md.config.settings import PathsConfig
from anypdf2md.domain.models import Document
from anypdf2md.services.html_sanitizer import sanitize_article_html
from anypdf2md.services.title_heading import without_title_heading

_DISPLAY_MATH_RE = re.compile(r"\$\$([\s\S]+?)\$\$")
_INLINE_MATH_RE = re.compile(r"(?<!\$)\$(?!\$)([^$\n]+?)(?<!\$)\$(?!\$)")


class JinjaHtmlRenderer:
    """Renders a clean, offline-first semantic HTML document from a converted Document."""

    def __init__(self, paths_config: PathsConfig | None = None) -> None:
        self._paths_config = paths_config or PathsConfig()
        self._md = MarkdownIt("commonmark", {"html": True}).enable("table")

    def render(self, document: Document, citekey: str) -> str:
        template_path = self._resolve_template_path()
        env = Environment(
            loader=FileSystemLoader(str(template_path.parent)),
            autoescape=True,
            trim_blocks=True,
            lstrip_blocks=True,
            undefined=StrictUndefined,
        )
        template = env.get_template(template_path.name)

        meta = document.metadata
        title = meta.title.strip() or document.source_pdf.stem
        body_html = self._markdown_to_html(without_title_heading(document.markdown, title))

        # PDF content is untrusted: _markdown_to_html sanitizes it before it is marked safe
        from markupsafe import Markup

        rendered = template.render(
            citekey=citekey,
            backend=document.backend_name,
            title=title,
            authors=list(meta.authors),
            year=meta.year,
            journal=meta.journal,
            doi=meta.doi,
            keywords=list(meta.keywords),
            abstract=meta.abstract.strip(),
            language=meta.language,
            body_html=Markup(body_html),
        )
        return rendered.rstrip() + "\n"

    def _markdown_to_html(self, markdown: str) -> str:
        """Convert Markdown + inline HTML tables to HTML while keeping LaTeX math untouched."""
        placeholders: dict[str, str] = {}

        def _stash_display(match: re.Match[str]) -> str:
            token = f"ANYPDF2MDMATHDISP{len(placeholders)}END"
            escaped = html.escape(match.group(1).strip())
            placeholders[token] = f'<div class="math-display">$${escaped}$$</div>'
            return f"\n\n{token}\n\n"

        def _stash_inline(match: re.Match[str]) -> str:
            token = f"ANYPDF2MDMATHINL{len(placeholders)}END"
            escaped = html.escape(match.group(1).strip())
            placeholders[token] = f'<span class="math-inline">${escaped}$</span>'
            return token

        protected = _DISPLAY_MATH_RE.sub(_stash_display, markdown)
        protected = _INLINE_MATH_RE.sub(_stash_inline, protected)

        rendered_html = str(self._md.render(protected))
        for token, replacement in placeholders.items():
            # Unwrap <p>TOKEN</p> for display blocks to avoid invalid <div> inside <p>
            rendered_html = rendered_html.replace(f"<p>{token}</p>", replacement)
            rendered_html = rendered_html.replace(token, replacement)
        return sanitize_article_html(rendered_html).strip()

    def _resolve_template_path(self) -> Path:
        configured = self._paths_config.html_template.strip()
        if configured:
            path = Path(configured).expanduser()
            if not path.is_file():
                raise FileNotFoundError(f"Configured HTML template not found: {path}")
            return path

        repo_template = Path(__file__).resolve().parents[3] / "templates" / "article.html.j2"
        if repo_template.is_file():
            return repo_template

        bundled_template = Path(__file__).resolve().parents[1] / "_templates" / "article.html.j2"
        if bundled_template.is_file():
            return bundled_template

        cwd_template = Path.cwd() / "templates" / "article.html.j2"
        if cwd_template.is_file():
            return cwd_template

        raise FileNotFoundError("Default HTML template 'templates/article.html.j2' not found.")
