"""Docling conversion itself; runs inside the worker process started by `DoclingBackend`."""

from __future__ import annotations

import importlib.util
import io
import re
import time
from pathlib import Path
from typing import Any

from anypdf2md.backends.common import (
    build_summary_pages,
    extract_basic_metadata,
    parse_sections_from_markdown,
)
from anypdf2md.config.settings import ConversionConfig
from anypdf2md.domain.models import Document, Figure, Table
from anypdf2md.page_markers import page_marker

_IMAGE_PLACEHOLDER = "<!-- image -->"
_PAGE_BREAK = "<!-- anypdf2md-page-break -->"


class DoclingConverter:
    """Turns a PDF into a `Document` with layout, tables, figures, OCR, and LaTeX."""

    def __init__(self, config: ConversionConfig | None = None) -> None:
        self._config = config or ConversionConfig()
        self._converter: Any = None

    def convert(self, pdf_path: Path) -> Document:
        start = time.perf_counter()
        converter = self._get_converter()
        result = converter.convert(str(pdf_path))
        dl_doc = result.document

        tables = self._extract_tables(dl_doc)
        figures, picture_refs = self._extract_figures(dl_doc)

        raw_markdown = dl_doc.export_to_markdown(page_break_placeholder=_PAGE_BREAK)
        markdown = self._link_figures_in_markdown(raw_markdown, picture_refs)
        markdown = self._replace_complex_tables_with_html(markdown, tables)

        markdown = self._number_page_breaks(dl_doc, markdown)

        sections = parse_sections_from_markdown(markdown)
        metadata, page_count = extract_basic_metadata(pdf_path, markdown, sections)

        warnings: list[str] = []
        missing_formulas = markdown.count("<!-- formula-not-decoded -->")
        if missing_formulas > 0:
            warnings.append(
                f"{missing_formulas} formula(s) could not be decoded into LaTeX "
                "(enable formula enrichment or run --review)."
            )

        elapsed = time.perf_counter() - start
        return Document(
            source_pdf=pdf_path,
            backend_name="docling",
            markdown=markdown,
            pages=build_summary_pages(
                markdown,
                page_count,
                has_tables=bool(tables),
                has_figures=bool(figures),
            ),
            sections=sections,
            figures=figures,
            tables=tables,
            metadata=metadata,
            warnings=warnings,
            elapsed_seconds=elapsed,
        )

    def _get_converter(self) -> Any:
        if self._converter is not None:
            return self._converter

        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import OcrMacOptions, PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pipeline_options = PdfPipelineOptions()
        pipeline_options.do_ocr = self._config.enable_ocr
        if self._config.enable_ocr and importlib.util.find_spec("ocrmac") is not None:
            pipeline_options.ocr_options = OcrMacOptions()
        pipeline_options.do_table_structure = True
        pipeline_options.generate_picture_images = self._config.extract_figures
        if hasattr(pipeline_options, "do_formula_enrichment"):
            pipeline_options.do_formula_enrichment = self._config.enable_formula_enrichment

        self._converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)}
        )
        return self._converter

    @staticmethod
    def _extract_tables(dl_doc: Any) -> list[Table]:
        tables: list[Table] = []
        for idx, tbl in enumerate(getattr(dl_doc, "tables", []), start=1):
            page_no = 1
            prov = getattr(tbl, "prov", None)
            if prov:
                page_no = int(getattr(prov[0], "page_no", 1))

            md = ""
            html = ""
            try:
                md = tbl.export_to_markdown(doc=dl_doc)
            except TypeError:
                md = tbl.export_to_markdown()
            except Exception:
                md = ""

            try:
                html = tbl.export_to_html(doc=dl_doc)
            except TypeError:
                html = tbl.export_to_html()
            except Exception:
                html = ""

            data = getattr(tbl, "data", None)
            num_rows = int(getattr(data, "num_rows", 0)) if data else 0
            num_cols = int(getattr(data, "num_cols", 0)) if data else 0
            has_merged = (
                any(
                    getattr(cell, "row_span", 1) > 1 or getattr(cell, "col_span", 1) > 1
                    for cell in getattr(data, "table_cells", [])
                )
                if data
                else False
            )

            caption = ""
            try:
                caption = tbl.caption_text(dl_doc).strip()
            except Exception:
                caption = ""

            tables.append(
                Table(
                    table_id=f"table_{idx}",
                    page_number=page_no,
                    markdown=md,
                    html=html,
                    caption=caption,
                    has_merged_cells=has_merged,
                    row_count=num_rows,
                    col_count=num_cols,
                )
            )
        return tables

    def _extract_figures(self, dl_doc: Any) -> tuple[list[Figure], list[Figure | None]]:
        """Extract figures above minimum dimensions and align slots with Docling pictures."""
        figures: list[Figure] = []
        picture_refs: list[Figure | None] = []
        saved_idx = 0

        for pic in getattr(dl_doc, "pictures", []):
            if not self._config.extract_figures:
                picture_refs.append(None)
                continue

            page_no = 1
            prov = getattr(pic, "prov", None)
            if prov:
                page_no = int(getattr(prov[0], "page_no", 1))

            caption = ""
            try:
                caption = pic.caption_text(dl_doc).strip()
            except Exception:
                caption = ""

            image_bytes = b""
            width = 0
            height = 0
            try:
                pil_img = pic.get_image(dl_doc)
                if pil_img is not None:
                    width, height = pil_img.size
                    if (
                        width >= self._config.min_figure_width
                        and height >= self._config.min_figure_height
                    ):
                        buf = io.BytesIO()
                        pil_img.save(buf, format="PNG")
                        image_bytes = buf.getvalue()
            except Exception:
                image_bytes = b""

            if not image_bytes:
                picture_refs.append(None)
                continue

            saved_idx += 1
            filename = f"fig_p{page_no:02d}_{saved_idx:02d}.png"
            fig = Figure(
                figure_id=f"p{page_no}_fig{saved_idx}",
                page_number=page_no,
                filename=filename,
                image_bytes=image_bytes,
                caption=caption,
                width=width,
                height=height,
            )
            figures.append(fig)
            picture_refs.append(fig)

        return figures, picture_refs

    @staticmethod
    def _link_figures_in_markdown(markdown: str, picture_refs: list[Figure | None]) -> str:
        """Replace Docling `<!-- image -->` placeholders with local figure Markdown links."""
        if _IMAGE_PLACEHOLDER not in markdown:
            return markdown

        ref_iter = iter(picture_refs)

        def _replace(_match: re.Match[str]) -> str:
            fig = next(ref_iter, None)
            if fig is None:
                return ""
            alt = fig.caption.replace("\n", " ").strip() or fig.figure_id
            return f"![{alt}](figures/{fig.filename})"

        linked = re.sub(re.escape(_IMAGE_PLACEHOLDER), _replace, markdown)
        return re.sub(r"\n{3,}", "\n\n", linked).strip()

    @staticmethod
    def _replace_complex_tables_with_html(markdown: str, tables: list[Table]) -> str:
        """Use HTML for tables containing merged cells while keeping simple tables in Markdown."""
        updated = markdown
        for tbl in tables:
            tbl_md = tbl.markdown.strip()
            tbl_html = tbl.html.strip()
            if tbl.has_merged_cells and tbl_html and tbl_md and tbl_md in updated:
                updated = updated.replace(tbl_md, tbl_html, 1)
        return updated

    @staticmethod
    def _number_page_breaks(dl_doc: Any, markdown: str) -> str:
        """Turn anonymous page breaks into numbered markers, or drop them if they do not add up."""
        numbers: list[int] = []
        for item, _level in dl_doc.iterate_items():
            prov = getattr(item, "prov", None)
            if prov and (not numbers or prov[0].page_no > numbers[-1]):
                numbers.append(int(prov[0].page_no))
        parts = [part.strip() for part in markdown.split(_PAGE_BREAK)]
        if len(parts) != len(numbers):
            return re.sub(r"\n{3,}", "\n\n", markdown.replace(_PAGE_BREAK, ""))
        return "\n\n".join(
            f"{page_marker(number)}\n\n{part}" for number, part in zip(numbers, parts, strict=True)
        )
