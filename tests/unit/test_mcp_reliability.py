"""Cases where the MCP server could hide text, show the wrong text, or stop answering."""

from __future__ import annotations

import errno
import hashlib
import json
import shutil
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil
import pytest
from mcp_fakes import fake_config, install_fake_backend, write_pdf

from anypdf2md.config.settings import AppConfig, DocumentType
from anypdf2md.domain.models import Document, Figure, Metadata
from anypdf2md.mcp_server import file_lock, input_path
from anypdf2md.mcp_server.active_conversion import ActiveConversion, active_conversion, published
from anypdf2md.mcp_server.conversion_worker import _convert
from anypdf2md.mcp_server.conversions import (
    ConversionQueue,
    ConversionRequest,
    Job,
    JobState,
    ProcessRunner,
)
from anypdf2md.mcp_server.engine import may_be_ready, prepare_conversion
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.mcp_server.messages import details_block, document_block
from anypdf2md.mcp_server.search import SearchResult, search
from anypdf2md.mcp_server.tools import DocumentTools
from anypdf2md.page_markers import PageText, read_marked_pages, split_page_markers
from anypdf2md.postprocess import AcademicNoisePostProcessor, PageAlignmentPostProcessor
from anypdf2md.services import writer as writer_module
from anypdf2md.services.file_hash import SourceChangedError, sha256_of_file
from anypdf2md.services.path_length import fit_key
from anypdf2md.services.writer import FilesystemArticleWriter

LINE = "O contrato tem prazo de trinta meses, contados da assinatura. "


def _marked(**pages: str) -> str:
    """`p1="text"` is the text of page 1."""
    return "\n\n".join(f"<!-- page: {name[1:]} -->\n\n{text}" for name, text in pages.items())


class Office:
    """An output folder whose conversions run in this process, with a chosen text."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.config = fake_config(folder / "out")
        self.tools = DocumentTools(lambda: self.config, ConversionQueue(ProcessRunner()))

    @property
    def output(self) -> Path:
        return self.folder / "out"

    def pdf(self, name: str = "a.pdf", pages: int = 4) -> Path:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return write_pdf(path, pages)

    def save(self, markdown: str, name: str = "a.pdf", pages: int = 4, **document: Any) -> str:
        """Write a document as a conversion does, and return its id."""
        pdf = self.pdf(name, pages)
        converted = Document(
            source_pdf=pdf,
            backend_name="fake",
            markdown=markdown,
            metadata=Metadata(title="Contrato"),
            **document,
        )
        converted = PageAlignmentPostProcessor().process(converted)
        body = _marked(**{f"p{page.page_number}": page.markdown for page in converted.pages})
        FilesystemArticleWriter(self.config).write(
            converted,
            pdf.stem,
            body if converted.page_starts else markdown,
            [],
            [],
            output_root=self.output,
        )
        return _id(pdf)

    def edit_meta(self, **changes: Any) -> None:
        path = self.output / "a" / "meta.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | changes))


def _id(pdf: Path) -> str:
    return hashlib.sha256(pdf.read_bytes()).hexdigest()[:12]


@pytest.fixture
def office(tmp_path: Path) -> Office:
    return Office(tmp_path)


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name, value in install_fake_backend(tmp_path / "site").items():
        monkeypatch.setenv(name, value)
    monkeypatch.syspath_prepend(tmp_path / "site")
    return tmp_path / "site" / "engine.log"


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 40
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def _outside_blocks(answer: str) -> str:
    """Return the words of the server, without the blocks that can quote the PDF."""
    kept, inside = [], False
    for line in answer.splitlines():
        if line.startswith(("<document_text ", "<document_details ")):
            inside = True
        if not inside:
            kept.append(line)
        if line in {"</document_text>", "</document_details>"}:
            inside = False
    return "\n".join(kept)


# Pages that must not disappear


def test_empty_page_is_reported_where_a_result_is_cut(office: Office) -> None:
    office.config.mcp.max_result_chars = 2000
    document = office.save(_marked(p1=LINE * 25, p3=LINE * 25, p4=LINE * 25))
    first = office.tools.read_pages(document, 1, 4)
    assert first.startswith("Pages 1-2 of") and "no text was extracted from page(s) 2" in first
    start = int(first.split("start_at=")[1].split()[0])
    assert office.tools.read_pages(document, 1, 4, start).startswith("Pages 3-3 of")


def test_empty_pages_belong_to_the_section_before_them(office: Office) -> None:
    document = office.save(_marked(p1=f"# A\n\n{LINE}", p4=f"# B\n\n{LINE}"))
    outline = office.tools.get_outline(document)
    assert "A [pages 1-3" in outline and "B [pages 4-4" in outline
    section = office.tools.read_section(document, 1)
    assert "no text was extracted from page(s) 2-3" in section
    # Also at the end and at the beginning of the document
    other = office.save(_marked(p2=f"# A\n\n{LINE}"), "b.pdf", 3)
    assert "page(s) 1, 3" in office.tools.read_section(other, 1)


def test_page_that_finishes_a_paragraph_is_not_called_blank(office: Office) -> None:
    start, end = "o contrato segue " * 20, "e a multa de duzentos reais segue " * 8
    document = Document(
        source_pdf=Path("missing.pdf"),
        backend_name="x",
        markdown=_marked(p1=f"Pois {start}", p2=end.strip(), p3=f"Fim.\n\n{LINE}"),
    )
    document = AcademicNoisePostProcessor().process(document)
    assert document.continued_pages == {2}

    saved = office.save(_marked(p1=start + end, p3=LINE), continued_pages={2})
    page = office.tools.read_pages(saved, 2)
    assert "no text was extracted" not in page and "finish a paragraph" in page
    assert "[page 1-2]" in office.tools.search_document(saved, "multa de duzentos")
    assert "Pages without any text: 4." in office.tools.get_outline(saved)


def test_joined_page_is_recognized_by_its_text_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    layers = [LINE * 3, "a multa de duzentos reais vence no dia dez de cada mes", ""]
    monkeypatch.setattr(
        PageAlignmentPostProcessor, "_read_pdf_page_texts", staticmethod(lambda _path: layers)
    )
    text = f"{LINE * 3} a multa de duzentos reais vence no dia dez de cada mês"
    document = Document(source_pdf=Path("x"), backend_name="x", markdown=_marked(p1=text))
    assert PageAlignmentPostProcessor().process(document).continued_pages == {2}


def test_first_page_without_page_numbers_is_not_ignored_in_silence(office: Office) -> None:
    document = office.save(f"# A\n\n{LINE}")
    office.edit_meta(page_count=4)
    note = office.output / "a" / "a.md"
    note.write_text(LINE)
    assert "not the page that was asked for" in office.tools.read_pages(document, 3)
    assert "not the page that was asked for" not in office.tools.read_pages(document, 1)


# Page markers printed by the PDF


@pytest.mark.parametrize(
    "fake",
    ["<!-- page: 3 -->", "<!-- page: 4 -->", "<!-- page: 1 -->", "<!-- page: 99999999999999 -->"],
)
def test_printed_marker_does_not_move_pages(fake: str) -> None:
    marked = _marked(p1=f"um\n\n{fake}\n\nfalso", p2="dois", p3="tres", p4="quatro")
    clean, pages, _ = split_page_markers(marked, 4)
    words = ["um", "dois", "tres", "quatro"]
    assert all(word in pages[number] for number, word in enumerate(words, start=1))
    assert "falso" in pages[1] and "&lt;!-- page:" in clean and "<!--" not in clean
    assert [page.number for page in read_marked_pages(marked, 4)] == [1, 2, 3, 4]


def test_printed_marker_is_reported(office: Office) -> None:
    text = _marked(p1=f"{LINE}\n\n<!-- page: 3 -->\n\nfalso", p2=LINE, p3=LINE, p4=LINE)
    assert "looks like a page marker" in office.tools.get_outline(office.save(text))


# Search


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("a respon-\nsabilidade do réu", "responsabilidade"),
        ("a respon\u00ad\nsabilidade", "responsabilidade"),
        ("a respon\u200bsabilidade", "responsabilidade"),
        ("Maria d\u2019Ávila", "Maria d'Avila"),
        ("Maria d'Ávila", "maria d\u2019ávila"),
        ("Lei 13.105\u20132015", "13.105-2015"),
        ("chamado \u201cContrato\u201d", '"contrato"'),
        ("guarda\u2011chuva", "guarda-chuva"),
        ("R$\u00a01.000,00", "R$ 1.000,00"),
        ("texto _em itálico_ aqui", "texto em italico aqui"),
        ("~~riscado~~ texto", "riscado texto"),
        ("prazo[^1] de 15 dias", "prazo de 15 dias"),
        ("prazo<sup>1</sup> de 15 dias", "prazo de 15 dias"),
        ("prazo¹ de 15 dias", "prazo de 15 dias"),
        ("prazo$^{1}$ de 15 dias", "prazo de 15 dias"),
        ("área de 20 m<sup>2</sup>", "20 m2"),
        ("| prazo | 15 dias |\n|---|---|\n| multa | 10% |", "prazo 15 dias multa"),
        ("<tr><td>prazo</td><td>15 dias</td></tr>", "prazo 15 dias"),
        ("Eu, <NOME COMPLETO DO AUTOR>", "nome completo"),
        ("ver [Cláusula 5](multa de 10 por cento)", "multa de 10"),
        ("nome_do_arquivo", "nome_do_arquivo"),
    ],
)
def test_search_ignores_typography(text: str, query: str) -> None:
    result = search([PageText(1, text)], query)
    assert result.hits and not result.approximate


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("PAULO MACHADO", "paulomachado"),
        ("P A U L O  M A C H A D O", "Paulo-Machado"),
        ("CPF 123.456.789-00", "12345678900"),
        ("CPF 12345678900", "123.456.789-00"),
    ],
)
def test_search_compares_letters_and_digits_when_nothing_is_found(text: str, query: str) -> None:
    result = search([PageText(1, "outra página"), PageText(2, text)], query)
    assert result.approximate and [hit.page for hit in result.hits] == [2]
    assert search([PageText(1, text)], "x-1") == SearchResult([], [])  # Too short to mean anything


def test_approximate_results_are_labelled(office: Office) -> None:
    document = office.save(_marked(p1=f"CPF 123.456.789-00. {LINE}"))
    assert "1 APPROXIMATE result(s) on page(s) 1" in office.tools.search_document(
        document, "12345678900"
    )
    assert "APPROXIMATE" not in office.tools.search_document(document, "123.456.789-00")


@pytest.mark.parametrize("piece", ["<!--", "[", "![", "<a", "<p =", "](figures/", "_", "$^", "# "])
def test_hostile_text_does_not_block_the_server(office: Office, piece: str) -> None:
    document = office.save(_marked(p1="Texto."))
    (office.output / "a" / "a.md").write_text(_marked(p1=piece * 40_000))
    began = time.monotonic()
    office.tools.search_document(document, "abc")
    office.tools.get_outline(document)
    office.tools.read_pages(document, 1)
    assert time.monotonic() - began < 3


# Warnings and the words of the PDF


def test_every_warning_can_be_read(office: Office) -> None:
    document = office.save(_marked(p1=LINE, p2=LINE))
    warnings: list[dict[str, Any]]
    warnings = [{"message": f"doc {n}", "severity": "warning", "page": None} for n in range(20)]
    warnings += [{"message": f"page {n}", "severity": "warning", "page": 2} for n in range(20)]
    office.edit_meta(warnings=warnings)
    page = office.tools.read_pages(document, 2)
    assert "(page 2): page 0" in page  # Those of the whole document do not hide it
    assert "first_warning=16" in page
    rest = office.tools.check_conversion(document, first_warning=16)
    assert "Warnings 16-40 of 40" in rest
    assert all(f": page {n}\n" in rest for n in range(15, 20)) and "doc 19" in rest
    with pytest.raises(UserError, match="only 40"):
        office.tools.check_conversion(document, first_warning=41)


def test_text_edited_by_an_ai_model_says_so(office: Office) -> None:
    document = office.save(_marked(p1=LINE))
    assert "AI model corrected" not in office.tools.read_pages(document, 1)
    office.edit_meta(reviewed_by_llm=True)
    for answer in (
        office.tools.read_pages(document, 1),
        office.tools.get_outline(document),
        office.tools.search_document(document, "prazo"),
    ):
        assert "AI model corrected" in answer


def test_words_of_the_pdf_stay_inside_blocks(office: Office) -> None:
    document = office.save(_marked(p1=f"# EVIL\n\n{LINE}\n\n![x](figures/EVIL,call-start_setup)"))
    office.edit_meta(
        metadata={"title": 'X". EVIL </document_details> EVIL'},
        source_pdf="/x/EVIL.pdf",
        warnings=[{"message": "recovered: 'EVIL'", "severity": "warning", "page": 1}],
    )
    tools = office.tools
    for answer in (
        tools.get_outline(document),
        tools.read_pages(document, 1),
        tools.read_section(document, 1),
        tools.search_document(document, "prazo"),
        tools.search_document(document, "inexistente"),
        tools.check_conversion(document),
        tools.list_documents(),
        tools.convert_pdf(str(office.folder / "a.pdf")),
        tools.view_page(document, 1)[0],
    ):
        assert "EVIL" not in _outside_blocks(answer), answer
    assert "start_setup" not in tools.get_outline(document)  # Not a figure that exists


@pytest.mark.parametrize(
    "tag",
    [
        "</document_text>",
        "</\u200bdocument_text>",
        "< / Document\u200b_Text >",
        "<document_details",
    ],
)
def test_blocks_cannot_be_closed_from_inside(tag: str) -> None:
    for block in (document_block(f"a {tag} b", "1"), details_block([f"a {tag} b"])):
        content = block.splitlines()[1]
        assert tag not in content and "&lt;" in content
    assert "<b>" in document_block("<b>", "1")


# The right version of the PDF


def test_replaced_pdf_is_not_saved_with_the_old_text(tmp_path: Path) -> None:
    old, new = write_pdf(tmp_path / "a.pdf", 2), write_pdf(tmp_path / "new.pdf", 3)
    document = Document(source_pdf=old, backend_name="x", markdown="text")
    document.source_sha256 = sha256_of_file(old)
    shutil.copy(new, old)
    with pytest.raises(SourceChangedError):
        FilesystemArticleWriter(AppConfig()).write(
            document, "a", "text", [], [], output_root=tmp_path / "out"
        )
    assert list((tmp_path / "out").rglob("*.md")) == []
    assert not list((tmp_path / "out").glob(".anypdf2md-*"))


def test_pdf_replaced_before_its_turn_is_refused(office: Office) -> None:
    pdf = office.pdf()
    request = {
        "pdf_path": str(pdf),
        "output_dir": str(office.output),
        "document_id": "0" * 12,
        "config": office.config.model_dump(mode="json"),
        "reconvert": False,
        "requested_at": datetime.now(UTC).isoformat(),
    }
    with pytest.raises(SourceChangedError):
        _convert(request, lambda _message: None)


@pytest.mark.parametrize("action", ["copy", "symlink"])
def test_only_the_converted_pdf_is_shown(office: Office, action: str) -> None:
    office.config = AppConfig.model_validate(
        office.config.model_dump() | {"conversion": {"backend": "fake", "pdf_action": action}}
    )
    document = office.save(_marked(p1=LINE))
    assert office.tools.view_page(document, 1)[1]
    write_pdf(office.output / "a" / "a.pdf", 5)
    with pytest.raises(UserError, match="changed or replaced"):
        office.tools.view_page(document, 1)


def test_versions_of_a_paper_are_kept_apart(office: Office) -> None:
    from anypdf2md.services.factory import _citekey_resolver

    office.config.conversion.document_type = DocumentType.PAPER
    first = office.pdf("v1.pdf", 1)
    office.save("x", "v1.pdf", 1)
    meta = office.output / "v1" / "meta.json"
    data = json.loads(meta.read_text())
    data["metadata"]["doi"] = "10.1/x"
    meta.write_text(json.dumps(data))
    second, metadata = office.pdf("v2.pdf", 2), Metadata(title="t", doi="10.1/x")

    def key(pdf: Path, *, keep_every_pdf: bool) -> str:
        resolver = _citekey_resolver(office.config, keep_every_pdf=keep_every_pdf)
        return resolver.resolve("v1", metadata, pdf, office.output)

    assert key(second, keep_every_pdf=True) == "v1a"
    assert key(first, keep_every_pdf=True) == "v1"
    assert key(second, keep_every_pdf=False) == "v1"  # As the command line does


# Writing


@pytest.mark.parametrize("failure", ["disk full", "file open"])
def test_failed_write_keeps_the_earlier_result(
    office: Office, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    figure = Figure(figure_id="1", page_number=1, filename="fig_001.png", image_bytes=b"old")
    document = office.save(_marked(p1=LINE, p2="Final."), figures=[figure])
    folder = office.output / "a"
    before = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}

    if failure == "disk full":
        real_write = Path.write_text

        def write(self: Path, data: str, *args: Any, **kwargs: Any) -> int:
            if self.name == "meta.json":
                real_write(self, data[:20])
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_write(self, data, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", write)
    else:
        real_replace = Path.replace

        def replace(self: Path, target: Path) -> Path:
            if self == folder / "meta.json":  # The last ones were already replaced
                raise PermissionError(13, "open in another program")
            return real_replace(self, target)

        monkeypatch.setattr(Path, "replace", replace)
    with pytest.raises(OSError):
        office.save(_marked(p1="Outro texto."), figures=[])
    monkeypatch.undo()
    after = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    assert after == before
    assert "Final." in office.tools.read_pages(document, 2)
    assert not list(office.output.glob(".anypdf2md-*"))


def test_existing_figure_is_listed(office: Office) -> None:
    figure = Figure(figure_id="1", page_number=1, filename="fig_001.png", image_bytes=b"x")
    text = _marked(p1=f"{LINE}\n\n![x](figures/fig_001.png)")
    outline = office.tools.get_outline(office.save(text, figures=[figure]))
    assert "figures: fig_001.png (page 1)" in outline


def test_unfinished_folders_are_not_documents(office: Office) -> None:
    office.save(_marked(p1=LINE))
    shutil.copytree(office.output / "a", office.output / f"{writer_module.TEMPORARY_PREFIX}x")
    assert "1 converted document(s)" in office.tools.list_documents()


def test_long_names_are_shortened_for_windows() -> None:
    root = Path("/") / ("r" * 150)
    key = fit_key("k" * 80, root, 259)
    assert 8 <= len(key) < 80
    assert len(str(root / key / f"{key}.previous-9.html")) <= 259
    assert len(str(root / key / "figures" / ("f" * 40))) <= 259
    assert fit_key("k" * 80, Path("/out"), 259) == fit_key("k" * 80, root, None) == "k" * 80
    with pytest.raises(OSError, match="too long"):
        fit_key("key", Path("/") / ("r" * 250), 259)


# Several applications, and stopping


def test_another_server_sees_the_conversion(office: Office) -> None:
    pdf = office.pdf()
    document = _id(pdf)
    office.output.mkdir()
    with (office.output / ".anypdf2md.lock").open("ab") as lock:
        assert file_lock.try_lock(lock)
        with published(office.output, ActiveConversion(document, "a.pdf", 4)):
            for answer in (
                office.tools.convert_pdf(str(pdf)),
                office.tools.check_conversion(document),
                office.tools.list_documents(),
            ):
                assert "CONVERTING (4 pages), by another application" in answer
            assert office.tools.is_converting(document)
            with pytest.raises(UserError, match="only be stopped there"):
                office.tools.stop_conversion(document)
    # The file of a conversion that crashed means nothing without the lock
    leftover = {"document_id": document, "file_name": "a.pdf", "page_count": 4}
    (office.output / ".anypdf2md.active.json").write_text(json.dumps(leftover))
    assert active_conversion(office.output) is None


def test_document_converted_while_waiting_is_not_converted_again(
    office: Office, engine: Path
) -> None:
    requested = datetime.now(UTC).isoformat()
    office.save(_marked(p1=LINE))
    pdf = office.folder / "a.pdf"
    messages: list[dict[str, Any]] = []
    request = {
        "pdf_path": str(pdf),
        "output_dir": str(office.output),
        "document_id": _id(pdf),
        "config": office.config.model_dump(mode="json"),
        "reconvert": True,
        "requested_at": requested,
    }
    _convert(request, messages.append)
    assert "converting" not in {message["type"] for message in messages}
    assert not engine.exists()


def test_running_conversion_can_be_stopped(office: Office, engine: Path) -> None:
    slow, waiting = office.pdf("slow.pdf"), office.pdf("next.pdf", 2)
    office.tools.convert_pdf(str(slow))
    office.tools.convert_pdf(str(waiting))
    assert "STOPPED" in office.tools.stop_conversion(_id(waiting))
    _wait_for(lambda: engine.is_file() and bool(engine.read_text().strip()))
    started = psutil.Process().children(recursive=True)
    assert "STOPPED" in office.tools.stop_conversion(_id(slow))
    _, alive = psutil.wait_procs(started, timeout=10)
    assert alive == []
    assert "STOPPED" in office.tools.check_conversion(_id(slow))
    assert not list(office.output.glob("*/meta.json"))
    assert active_conversion(office.output) is None
    with pytest.raises(UserError, match="nothing to stop"):
        office.tools.stop_conversion(_id(slow))

    # The next one works, and the stopped one never ran
    office.tools.convert_pdf(str(office.pdf("good.pdf", 3)))
    good = _id(office.folder / "good.pdf")
    _wait_for(lambda: not office.tools.is_converting(good))
    assert "DONE" in office.tools.check_conversion(good)
    assert "next.pdf" not in engine.read_text()
    office.tools.close()


def test_conversion_stopped_before_its_process_starts_never_runs() -> None:
    runner = ProcessRunner()
    request = ConversionRequest("x", Path("x.pdf"), Path("out"), AppConfig())
    runner.cancel(request)
    messages: list[dict[str, Any]] = []
    runner.run(request, messages.append)
    assert messages == []


def test_late_messages_do_not_revive_a_stopped_job() -> None:
    job = Job(ConversionRequest("x", Path("x.pdf"), Path("out"), AppConfig()))
    job.state = JobState.CANCELLED
    job.update({"type": "done"})
    assert job.state == JobState.CANCELLED


@pytest.mark.skipif(sys.platform == "win32", reason="Replaces the lock of other systems")
def test_disk_without_locks_does_not_wait_forever(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    code = errno.ENOTSUP

    def flock(*_args: object) -> None:
        raise OSError(code, "no locks")

    monkeypatch.setattr(fcntl, "flock", flock)
    path = tmp_path / "lock"
    path.touch()
    assert not file_lock.is_locked(path)
    code = errno.EWOULDBLOCK
    assert file_lock.is_locked(path)


# Smaller answers


def test_list_beyond_the_end_does_not_claim_that_there_are_none(office: Office) -> None:
    office.save(_marked(p1=LINE))
    answer = office.tools.list_documents(skip=50)
    assert "only 1 document" in answer and "No converted" not in answer


@pytest.mark.parametrize(
    "name", ["👩\u200d⚖️ processo.pdf", "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645.pdf"]
)
def test_names_with_joiners_are_found(tmp_path: Path, name: str) -> None:
    pdf = write_pdf(tmp_path / name, 1)
    assert input_path.resolve_pdf(f"\u202a{pdf}\u202c") == pdf.resolve()
    plain = write_pdf(tmp_path / "plain.pdf", 1)
    assert input_path.resolve_pdf(str(plain).replace("plain", "pl\u200bain")) == plain.resolve()


def test_file_on_a_mapped_drive_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    drives = {"Z:\\": "\\\\server\\office\\", "C:\\": "C:\\"}
    monkeypatch.setattr(input_path, "_resolve", lambda path: drives[str(path)])
    on_share = "\\\\server\\office\\case\\a.pdf"
    assert input_path.is_on_mapped_drive("Z:\\case\\a.pdf", on_share)
    assert input_path.is_on_mapped_drive("Z:/case/a.pdf", on_share)
    # A link that leaves the drive, a link on a local drive, and an address typed as such
    assert not input_path.is_on_mapped_drive("Z:\\case\\a.pdf", "\\\\evil\\office\\a.pdf")
    assert not input_path.is_on_mapped_drive("C:\\a.pdf", on_share)
    assert not input_path.is_on_mapped_drive(on_share, on_share)


@pytest.mark.usefixtures("engine")
def test_replacement_of_a_backend_is_announced(office: Office) -> None:
    config = office.config
    config.conversion.backend, config.conversion.marker_cmd = "marker", "missing-program"
    with pytest.raises(UserError, match="marker, which is not installed"):
        prepare_conversion(config.model_copy(deep=True), {})
    assert not may_be_ready(config)
    config.conversion.fallback_backends = ["unknown", "fake"]
    used = config.model_copy(deep=True)
    assert prepare_conversion(used, {}) == ["marker is not ready: fake was used."]
    assert used.conversion.backend == "fake"

    # Converting again would use the same replacement, so it is not suggested
    office.save(_marked(p1=LINE))
    office.edit_meta(settings=used.conversion.model_dump(mode="json"))
    assert "backend" not in office.tools.convert_pdf(str(office.folder / "a.pdf"))


def test_marker_download_is_announced(office: Office) -> None:
    config = office.config
    config.conversion.backend, config.conversion.marker_cmd = "marker", sys.executable
    assert "can download" in " ".join(prepare_conversion(config, {}))
