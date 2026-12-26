"""Plain pages may skip the AI models, but never at the cost of the text."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pypdf
import pytest
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from anypdf2md.backends.mineru import MinerUBackend
from anypdf2md.backends.mineru_layout import BBox, Block
from anypdf2md.backends.page_triage import (
    format_pages,
    join_cut_paragraphs,
    plain_page_candidates,
    plain_pages,
    without_running_images,
)
from anypdf2md.config.settings import ConversionConfig

SENTENCE = "The defendant shall answer within fifteen days"


def _pdf(path: Path, pages: list[str]) -> Path:
    """Write one page for each kind: plain, scan (no text), chart (many lines), or math."""
    writer = pypdf.PdfWriter()
    fonts = DictionaryObject(
        {
            NameObject(key): DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject(name),
                }
            )
            for key, name in (("/F1", "/Helvetica"), ("/F2", "/Symbol"))
        }
    )
    for number, kind in enumerate(pages, 1):
        content = ""
        if kind != "scan":
            content += f"BT /F1 12 Tf 40 300 Td ({SENTENCE} {number}) Tj ET\n"
        if kind == "chart":
            content += "".join(f"{x} 10 m {x} 50 l S\n" for x in range(60))
        if kind == "math":
            content += "BT /F2 12 Tf 40 200 Td (abc) Tj ET\n"
        stream = DecodedStreamObject()
        stream.set_data(content.encode())
        page = writer.add_blank_page(400, 400)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    return path


def _text(page: int, text: str, bbox: BBox = (0.1, 0.2, 0.9, 0.3), kind: str = "text") -> Block:
    return Block(page=page, kind=kind, bbox=bbox, texts=(text,))


def test_only_pages_without_scans_charts_and_formulas_are_candidates(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "scan", "chart", "math", "plain"])
    assert plain_page_candidates(pdf) == [1, 5]


def test_page_with_shuffled_words_is_not_plain(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "plain"])
    shuffled = "The shall answer defendant within fifteen days 2"
    blocks = [_text(1, f"**{SENTENCE}** <u>1</u>"), _text(2, shuffled)]
    assert plain_pages(blocks, pdf) == [1]


def test_tables_are_not_plain_even_without_lines(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain"] * 3)
    columns = [(0.1, 0.2, 0.3, 0.3), (0.4, 0.2, 0.6, 0.3), (0.7, 0.2, 0.9, 0.3)]
    blocks = [_text(1, "The", box) for box in columns]
    blocks += [_text(2, "The", box) for box in columns[:2]]
    blocks += [_text(3, "The", kind="table")]
    assert plain_pages(blocks, pdf) == [2]


@pytest.mark.parametrize(
    ("pages", "expected"), [([1, 2, 3, 7], "1-3,7"), ([5], "5"), ([4, 2, 1], "1-2,4")]
)
def test_pages_are_written_as_ranges(pages: list[int], expected: str) -> None:
    assert format_pages(pages) == expected


def test_repeated_logo_is_kept_once() -> None:
    logos = [Block(n, "image", (0.4, 0.0, 0.6, 0.1), (), image=f"{n}.webp") for n in (1, 2, 3)]
    figure = Block(3, "image", (0.1, 0.5, 0.3, 0.6), (), image="figure.webp")
    markdown = "![](1.webp)\n\nA\n\n![](2.webp)\n\nB\n\n![](figure.webp)\n\n![](3.webp)"
    result, blocks = without_running_images(markdown, [*logos, figure])
    assert result == "![](1.webp)\n\nA\n\nB\n\n![](figure.webp)"
    assert blocks == [logos[0], figure]


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("the duty to\n\n**defend it.**", "the duty to **defend it.**"),
        (
            "## 2. The appeal does not serve to\n\nreview it.",
            "2. The appeal does not serve to review it.",
        ),
        ("It ends.\n\nnext", "It ends.\n\nnext"),
        ("the penalties; and\n\nb) the end", "the penalties; and\n\nb) the end"),
        ("## Title\n\nThe text", "## Title\n\nThe text"),
        ("the table\n\n| a | b |", "the table\n\n| a | b |"),
        ("the end\n\n<!-- page: 2 -->\n\nof it", "the end\n\n<!-- page: 2 -->\n\nof it"),
    ],
)
def test_cut_paragraphs_are_joined_only_when_clear(markdown: str, expected: str) -> None:
    assert join_cut_paragraphs(markdown) == expected


def _expand(pages: str, total: int) -> list[int]:
    if pages == "all":
        return list(range(1, total + 1))
    bounds = [part.split("-") for part in pages.split(",")]
    return [n for part in bounds for n in range(int(part[0]), int(part[-1]) + 1)]


def _convert(
    pdf: Path, total: int, config: ConversionConfig, *, flash: str = "ok", known: bool = True
) -> tuple[str, list[tuple[str, str]]]:
    """Convert with a fake MinerU; return the Markdown and the pages and tier of each run."""
    runs: list[tuple[str, str]] = []

    def _run(cmd: list[str], **_kwargs: object) -> SimpleNamespace:
        pages = cmd[cmd.index("--pages") + 1]
        tier = cmd[cmd.index("--tier") + 1] if "--tier" in cmd else "full"
        runs.append((pages, tier))
        if tier == "flash" and flash == "fails":
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")
        content, texts = [], []
        for number in _expand(pages, total):
            text = f"{SENTENCE} {number}"
            kind = "table" if tier == "flash" and flash == f"table on {number}" else "text"
            content.append(
                {
                    "page_idx": number - 1,
                    "blocks": [{"type": kind, "bbox": [0.1, 0.2, 0.9, 0.3], "content": text}],
                }
            )
            texts.append(text)
        output = Path(cmd[cmd.index("--output") + 1])
        output.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output / "x.zip", "w") as bundle:
            bundle.writestr("markdown.md", "\n\n".join(texts))
            meta = {"parse_mode": "ocr" if flash == "scan" else "txt", "tier": tier}
            body = {"pages": content, "extensions": {"mineru": meta}}
            if not known and tier == "full" and pages != "all":
                body["pages"] = [{"broken": True}]
            bundle.writestr("structured_content.json", json.dumps(body))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    backend = MinerUBackend(config)
    with (
        patch.object(backend, "_resolve_executable", return_value="mineru-kit"),
        patch("anypdf2md.backends.mineru.installed_version", return_value=None),
        patch("anypdf2md.backends.cli_backend.subprocess.run", side_effect=_run),
    ):
        return backend.convert(pdf).markdown, runs


def _in_order(total: int) -> str:
    return "\n\n".join(f"<!-- page: {n} -->\n\n{SENTENCE} {n}" for n in range(1, total + 1))


@pytest.fixture
def mixed_pdf(tmp_path: Path) -> Path:
    return _pdf(tmp_path / "mixed.pdf", ["plain", "chart", "plain", "plain"])


def test_each_page_goes_to_its_tier_and_back_to_its_place(mixed_pdf: Path) -> None:
    markdown, runs = _convert(mixed_pdf, 4, ConversionConfig(mineru_tier="basic"))
    assert runs == [("1,3-4", "flash"), ("2", "basic")]
    assert markdown == _in_order(4)


def test_page_refused_after_the_light_tier_is_read_again(mixed_pdf: Path) -> None:
    markdown, runs = _convert(mixed_pdf, 4, ConversionConfig(), flash="table on 4")
    assert runs == [("1,3-4", "flash"), ("1,3", "flash"), ("2,4", "full")]
    assert markdown == _in_order(4)


def test_pdf_with_only_plain_pages_never_loads_the_models(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["plain", "plain"])
    markdown, runs = _convert(pdf, 2, ConversionConfig())
    assert runs == [("1-2", "flash")]
    assert markdown == _in_order(2)
    assert MinerUBackend().preflight(pdf) == []


@pytest.mark.parametrize("flash", ["fails", "scan"])
def test_full_tier_reads_everything_when_the_light_one_cannot(mixed_pdf: Path, flash: str) -> None:
    markdown, runs = _convert(mixed_pdf, 4, ConversionConfig(), flash=flash)
    assert runs == [("1,3-4", "flash"), ("all", "full")]
    assert markdown == _in_order(4)


def test_pages_of_unknown_position_are_never_put_out_of_order(mixed_pdf: Path) -> None:
    markdown, runs = _convert(mixed_pdf, 4, ConversionConfig(), known=False)
    assert runs[-1] == ("all", "full")
    assert markdown == _in_order(4)


def test_light_tier_is_not_used_when_off_or_for_few_pages(tmp_path: Path, mixed_pdf: Path) -> None:
    config = ConversionConfig(mineru_fast_plain_pages=False)
    assert _convert(mixed_pdf, 4, config)[1] == [("all", "full")]
    charts = _pdf(tmp_path / "charts.pdf", ["plain", "chart", "chart"])
    assert _convert(charts, 3, ConversionConfig())[1] == [("all", "full")]
