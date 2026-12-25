"""Regression tests ensuring conversions never destroy other papers or the original PDF."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from anypdf2md.config.settings import AppConfig, PdfAction
from anypdf2md.domain.models import ConversionResult, Document, Metadata
from anypdf2md.services import (
    BetterBibTexCitekeyGenerator,
    ConversionPipeline,
    FilesystemArticleWriter,
    FilesystemCitekeyResolver,
    JinjaNoteRenderer,
    PypdfCompressor,
)


class _Backend:
    name = "stub"

    def __init__(self, title: str, doi: str = "") -> None:
        self._title = title
        self._doi = doi

    def is_available(self) -> bool:
        return True

    def convert(self, pdf_path: Path) -> Document:
        meta = Metadata(title=self._title, authors=["Smith, J"], year=2016, doi=self._doi)
        return Document(
            source_pdf=pdf_path, backend_name=self.name, markdown=self._title, metadata=meta
        )


def _convert(
    root: Path,
    pdf: Path,
    title: str,
    doi: str = "",
    action: PdfAction = PdfAction.COPY,
    citekey: str | None = None,
) -> ConversionResult:
    cfg = AppConfig()
    cfg.conversion.pdf_action = action
    return ConversionPipeline(
        backend=_Backend(title, doi),
        citekey_generator=BetterBibTexCitekeyGenerator(cfg.citekey),
        citekey_resolver=FilesystemCitekeyResolver(),
        note_renderer=JinjaNoteRenderer(cfg.note, cfg.paths, action),
        article_writer=FilesystemArticleWriter(cfg, pdf_compressor=PypdfCompressor()),
    ).run(pdf, output_root=root, citekey_override=citekey)


def _pdf(tmp_path: Path, name: str) -> Path:
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(b"%PDF-1.4 " + name.encode())
    return path


def test_different_papers_with_same_citekey_get_separate_folders(tmp_path: Path) -> None:
    root = tmp_path / "out"
    titles = ("Deep Residual Learning", "Deep Stochastic Depth", "Deep Sets")
    results = [_convert(root, _pdf(tmp_path, t), t) for t in titles]
    assert [r.citekey for r in results] == ["smith2016deep", "smith2016deepa", "smith2016deepb"]
    for title, result in zip(titles, results, strict=True):
        assert title in result.note_path.read_text(encoding="utf-8")
    assert "already belongs to a different paper" in results[1].report_path.read_text("utf-8")

    again = _convert(root, _pdf(tmp_path, titles[1]), titles[1])
    assert again.citekey == "smith2016deepa"


def test_same_paper_is_recognized_by_hash_or_doi(tmp_path: Path) -> None:
    root = tmp_path / "out"
    first, second = _pdf(tmp_path, "v1"), _pdf(tmp_path, "v2")
    _convert(root, first, "Deep Residual Learning", "10.1000/A")
    # Same bytes with other extracted metadata; other bytes with the same DOI
    assert _convert(root, first, "Deep Residua1", "10.1000/a").citekey == "smith2016deep"
    assert _convert(root, second, "Deep residual", "10.1000/a").citekey == "smith2016deep"
    # A different DOI always means a different paper
    assert _convert(root, first, "Deep Residual", "10.1000/b").citekey == "smith2016deepa"


def test_same_title_does_not_mean_the_same_document(tmp_path: Path) -> None:
    root = tmp_path / "out"
    january = _convert(root, _pdf(tmp_path, "january"), "Bank statement")
    february = _convert(root, _pdf(tmp_path, "february"), "Bank statement")
    assert january.output_dir != february.output_dir
    assert january.note_path.is_file()


def test_folder_with_unknown_note_is_not_overwritten(tmp_path: Path) -> None:
    note = tmp_path / "out" / "smith2016deep" / "smith2016deep.md"
    note.parent.mkdir(parents=True)
    note.write_text("my own note", encoding="utf-8")
    result = _convert(tmp_path / "out", _pdf(tmp_path, "a"), "Deep Sets")
    assert result.citekey == "smith2016deepa"
    assert note.read_text(encoding="utf-8") == "my own note"


@pytest.mark.parametrize("action", list(PdfAction))
def test_reconverting_the_stored_pdf_never_destroys_it(tmp_path: Path, action: PdfAction) -> None:
    root = tmp_path / "out"
    first = _convert(root, _pdf(tmp_path, "a"), "Deep Sets")
    assert first.pdf_path is not None
    original = first.pdf_path.read_bytes()

    again = _convert(root, first.pdf_path, "Deep Sets", action=action)
    assert again.citekey == first.citekey
    assert not first.pdf_path.is_symlink()
    assert first.pdf_path.read_bytes() == original


@pytest.mark.usefixtures("needs_symlinks")
def test_copy_replaces_symlink_without_touching_its_target(tmp_path: Path) -> None:
    source = _pdf(tmp_path, "a")
    content = source.read_bytes()
    linked = _convert(tmp_path / "out", source, "Deep Sets", action=PdfAction.SYMLINK)
    assert linked.pdf_path is not None and linked.pdf_path.is_symlink()
    copied = _convert(tmp_path / "out", source, "Deep Sets")
    assert copied.pdf_path is not None and not copied.pdf_path.is_symlink()
    assert copied.pdf_path.read_bytes() == source.read_bytes() == content


def test_meta_json_records_source_hash(tmp_path: Path) -> None:
    result = _convert(tmp_path / "out", _pdf(tmp_path, "a"), "Deep Sets")
    assert len(json.loads(result.meta_path.read_text("utf-8"))["source_sha256"]) == 64


@pytest.mark.parametrize("citekey", ["../escape", "/abs", "a\\b", "..", ""])
def test_citekey_override_cannot_leave_output_root(tmp_path: Path, citekey: str) -> None:
    with pytest.raises(ValueError, match="Invalid citekey"):
        _convert(tmp_path / "out", _pdf(tmp_path, "a"), "Deep Sets", citekey=citekey)


def test_changes_made_by_the_user_are_kept_on_reconversion(tmp_path: Path) -> None:
    root, source = tmp_path / "out", _pdf(tmp_path, "a")
    first = _convert(root, source, "Deep Sets")
    assert first.pdf_path is not None
    _convert(root, source, "Deep Sets")
    assert list(first.output_dir.glob("*.previous*")) == []

    first.note_path.write_text("my highlights", encoding="utf-8")
    first.pdf_path.write_bytes(b"annotated copy")
    again = _convert(root, source, "Deep Sets")
    kept = {path.name: path.read_bytes() for path in again.output_dir.glob("*.previous*")}
    assert kept == {
        "smith2016deep.previous.md": b"my highlights",
        "smith2016deep.previous.pdf": b"annotated copy",
    }
    assert len(again.document.warnings) == 2
