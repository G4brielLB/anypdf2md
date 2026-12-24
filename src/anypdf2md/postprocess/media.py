"""Links figure captions to extracted images and normalizes table spacing."""

from __future__ import annotations

import re

from anypdf2md.domain.models import Document

_IMAGE_BLOCK_RE = re.compile(r"^!\[([^\]]*)\]\(figures/([^)]+)\)$")
_FIGURE_CAPTION_RE = re.compile(
    r"^(?:\*\*|__)?(?:Figure|Fig\.?|Figura|FIG\.?)\s*\d+[A-Za-z]?(?:[\.:\u2014\u2013-]|\s).*$",
    re.IGNORECASE,
)
_HTML_TABLE_RE = re.compile(r"(<table\b[\s\S]*?</table>)", re.IGNORECASE)


class FigureAndTablePostProcessor:
    """Attaches adjacent Figure captions to extracted image links and cleans table boundaries."""

    @property
    def name(self) -> str:
        return "figure-and-table"

    def process(self, document: Document) -> Document:
        figures_by_name = {fig.filename: fig for fig in document.figures}
        blocks = [b.strip() for b in re.split(r"\n{2,}", document.markdown.strip()) if b.strip()]

        captions = self._match_captions(blocks)
        updated_blocks: list[str] = []
        for idx, block in enumerate(blocks):
            img_match = _IMAGE_BLOCK_RE.match(block)
            if not img_match:
                updated_blocks.append(block)
                continue

            current_alt = img_match.group(1).strip()
            filename = img_match.group(2).strip()
            caption = captions.get(idx, "")

            if caption:
                short_alt = self._clean_alt_text(caption)
                updated_blocks.append(f"![{short_alt}](figures/{filename})")
                if filename in figures_by_name and not figures_by_name[filename].caption:
                    figures_by_name[filename].caption = caption
            elif not current_alt and filename in figures_by_name:
                fig = figures_by_name[filename]
                fallback_alt = self._clean_alt_text(fig.caption) if fig.caption else fig.figure_id
                updated_blocks.append(f"![{fallback_alt}](figures/{filename})")
            else:
                updated_blocks.append(block)

        joined = "\n\n".join(updated_blocks)
        # Ensure HTML tables are cleanly separated by blank lines
        joined = _HTML_TABLE_RE.sub(r"\n\n\1\n\n", joined)
        document.markdown = re.sub(r"\n{3,}", "\n\n", joined).strip()
        return document

    @classmethod
    def _match_captions(cls, blocks: list[str]) -> dict[int, str]:
        """Give each caption to a single image, following the side the document uses most."""
        lines = [re.sub(r"\s+", " ", block) for block in blocks]
        is_caption = [bool(_FIGURE_CAPTION_RE.match(line)) for line in lines]
        images = [i for i, block in enumerate(blocks) if _IMAGE_BLOCK_RE.match(block)]

        def _has(index: int) -> bool:
            return 0 <= index < len(blocks) and is_caption[index]

        below = sum(_has(i + 1) and not _has(i - 1) for i in images)
        above = sum(_has(i - 1) and not _has(i + 1) for i in images)
        sides = (1, -1) if below >= above else (-1, 1)
        matched: dict[int, str] = {}
        used: set[int] = set()
        for side in sides:
            for i in images:
                if i not in matched and _has(i + side) and i + side not in used:
                    matched[i] = lines[i + side]
                    used.add(i + side)
        return matched

    @staticmethod
    def _clean_alt_text(caption: str) -> str:
        clean = re.sub(r"[*_\[\]]", "", caption)
        clean = re.sub(r"\s+", " ", clean).strip()
        if len(clean) <= 140:
            return clean
        cut = clean[:140].rsplit(" ", maxsplit=1)[0].rstrip(".,;:")
        return f"{cut}..."
