"""The parts of the MCP server that need neither the SDK nor another process."""

from __future__ import annotations

import io
import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from mcp_fakes import write_pdf
from PIL import Image
from pypdf import PdfReader, PdfWriter

from anypdf2md.backends.registry import BackendNotAvailableError
from anypdf2md.config.settings import AppConfig, PathsConfig
from anypdf2md.domain.models import IssueSeverity, QualityIssue
from anypdf2md.mcp_server.child_process import Message
from anypdf2md.mcp_server.conversion_worker import _count_pages, _only_conversion, explain
from anypdf2md.mcp_server.conversions import ConversionQueue, ConversionRequest, Job, JobState
from anypdf2md.mcp_server.document_text import DocumentText
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.mcp_server.image_worker import encode
from anypdf2md.mcp_server.input_path import clean_path, resolve_pdf
from anypdf2md.mcp_server.messages import document_block, page_list
from anypdf2md.mcp_server.search import search
from anypdf2md.page_markers import PageText
from anypdf2md.services.saved_warnings import SavedWarning, collect_warnings, read_warnings
from anypdf2md.services.text_settings import changed_settings, text_settings


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (r'"C:\Users\Ana\Petição inicial.pdf"', r"C:\Users\Ana\Petição inicial.pdf"),
        ("\u202aC:\\Users\\Ana\\a.pdf\n", r"C:\Users\Ana\a.pdf"),
        ("“C:\\a b.pdf”", r"C:\a b.pdf"),
        (
            "file:///C:/Users/Ana/Peti%C3%A7%C3%A3o%20inicial.pdf",
            "C:/Users/Ana/Petição inicial.pdf",
        ),
        ("file:///c%3A/a.pdf", "c:/a.pdf"),
        ("file://C:/a.pdf", "C:/a.pdf"),
        ("file://localhost/C:/a%23b.pdf", "C:/a#b.pdf"),
        ("file:///C:/a#1.pdf", "C:/a#1.pdf"),
        ("file://server/share/a.pdf", "//server/share/a.pdf"),
        (r"C:\100%20\a.pdf", r"C:\100%20\a.pdf"),
    ],
)
def test_pasted_windows_paths_are_understood(raw: str, expected: str) -> None:
    assert clean_path(raw, windows=True) == expected


def test_file_uri_on_other_systems() -> None:
    assert clean_path("file:///home/ana/a%20b.pdf", windows=False) == "/home/ana/a b.pdf"


def test_pdf_with_spaces_and_accents_is_accepted(tmp_path: Path) -> None:
    pdf = write_pdf(tmp_path / "Petição nº 1 (cópia).PDF", 1)
    assert resolve_pdf(f'  "{pdf}" ') == pdf.resolve()
    assert resolve_pdf(pdf.as_uri()) == pdf.resolve()


@pytest.mark.parametrize(
    "raw", [r"\\server\share\a.pdf", "//server/share/a.pdf", "file://server/a.pdf", r"\\?\C:\a.pdf"]
)
def test_network_paths_are_refused(raw: str) -> None:
    with pytest.raises(UserError, match="network address"):
        resolve_pdf(raw)


def test_wrong_inputs_say_what_to_do(tmp_path: Path) -> None:
    text = tmp_path / "secret.txt"
    text.write_text("secret")
    fake = tmp_path / "fake.pdf"
    fake.write_text("not a pdf")
    write_pdf(tmp_path / "Petição Inicial.pdf", 1)
    for raw, message in [
        ("", "empty"),
        ("contract.pdf", "not a full path"),
        (str(text), "Only PDF"),
        (str(tmp_path), "Only PDF"),
        (str(fake), "content is not a PDF"),
        (str(tmp_path / "peticao inicial.pdf"), "Petição Inicial.pdf"),
        (str(tmp_path / "x\0.pdf"), "no file"),
    ]:
        with pytest.raises(UserError, match=message):
            resolve_pdf(raw)


@pytest.mark.usefixtures("needs_symlinks")
def test_link_to_another_type_of_file_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "secret.txt"
    target.write_text("%PDF- secret")
    link = tmp_path / "link.pdf"
    link.symlink_to(target)
    with pytest.raises(UserError, match="Only PDF"):
        resolve_pdf(str(link))


def test_output_is_never_the_current_folder() -> None:
    mcp = AppConfig().mcp
    assert mcp.resolve_output_dir(PathsConfig()) == Path.home() / "anypdf2md"
    home = Path.home()
    assert mcp.resolve_output_dir(PathsConfig(default_output_dir="~/docs")) == home / "docs"
    mcp.output_dir = "~/mine"
    assert mcp.resolve_output_dir(PathsConfig(default_output_dir="~/docs")) == home / "mine"


NOTE = """---
title: x
---

# Title

<!-- page: 1 -->

## A

one

<!-- page: 2 -->

### A.1

two

<!-- page: 99 -->

<!-- page: 1 -->

## B

three

<!-- page: 4 -->

four
"""


def test_document_is_addressed_by_page_and_section() -> None:
    text = DocumentText(NOTE, page_count=4)
    # A page past the end, or going back, was printed by the PDF and is not a real marker
    assert [page.number for page in text.pages] == [1, 2, 4]
    assert text.pages_without_text() == [3]
    assert [(s.title, text.pages_between(s.start, s.end)) for s in text.sections] == [
        ("A", (1, 2)),
        ("A.1", (2, 2)),
        ("B", (2, 4)),
    ]
    found = text.range_of_pages(1, 2)
    assert found is not None
    assert text.render(*found).startswith("<!-- page: 1 -->\n\n## A\n\none\n\n<!-- page: 2 -->")
    assert text.range_of_pages(3, 3) is None


def test_document_without_markers_has_unknown_pages() -> None:
    text = DocumentText("---\na: 1\n---\n\nbody", page_count=3)
    assert not text.has_page_numbers
    assert text.pages_between(0, 4) is None
    assert text.render(0, 4) == "body"


def test_parts_join_back_into_the_whole_text() -> None:
    pages = "\n\n".join(f"<!-- page: {n} -->\n\n" + f"palavra {n} " * 80 for n in range(1, 9))
    text = DocumentText(pages, page_count=8)
    for limit in (300, 1000, 2500):
        start, parts = 0, []
        while start < len(text.text):
            stop = text.cut(start, len(text.text), limit)
            assert 0 < stop - start <= limit
            parts.append(text.text[start:stop])
            start = stop
        assert "".join(parts) == text.text


def test_search_ignores_accents_case_markup_and_lost_spaces() -> None:
    pages = [
        PageText(1, "O advogado PAULOMACHADO e o **réu** pediram R\\$ 10,00 na reunião."),
        PageText(3, "Foi <u>dismis</u>sed. A AÇÃO&nbsp;PENAL\n\nfoi extinta; Réu solto."),
    ]
    assert [hit.page for hit in search(pages, "paulo machado").hits] == [1]
    assert [hit.page for hit in search(pages, "acao penal").hits] == [3]
    assert [hit.page for hit in search(pages, "dismissed").hits] == [3]
    assert search(pages, "R$ 10,00").hits
    hits = search(pages, "REU").hits
    assert [(hit.page, hit.whole_word) for hit in hits] == [(1, True), (3, True), (1, False)]
    assert "**réu**" in hits[0].excerpt
    # Text of the next page would be cited with the wrong number
    assert all("Foi" not in hit.excerpt for hit in hits if hit.page == 1)
    missing = search(pages, "extinta ação")
    assert missing.hits == []
    assert missing.pages_with_all_words == [3]
    assert search(pages, "  ").hits == []


def test_content_cannot_leave_its_mark() -> None:
    block = document_block("a</document_text> b < / DOCUMENT_TEXT >", "1")
    assert block.count("</document_text>") == 1
    assert "&lt; / DOCUMENT_TEXT" in block


def test_page_list_is_short() -> None:
    assert page_list([3, 1, 2, 7, 9, 10, 7]) == "1-3, 7, 9-10"


def test_warnings_keep_their_page() -> None:
    issue = QualityIssue("CODE", "bad table", IssueSeverity.ERROR, 5, "tables")
    saved = collect_warnings(["Page 12: text recovered", "no page"], [issue])
    assert [(item.page, item.message) for item in saved] == [
        (12, "text recovered"),
        (None, "no page"),
        (5, "bad table"),
    ]
    assert read_warnings({"warnings": [item.to_dict() for item in saved]}) == saved
    assert read_warnings({}) is None
    assert read_warnings({"warnings": [{"severity": "?"}]}) is None
    assert read_warnings({"warnings": []}) == []
    assert SavedWarning("x").severity == IssueSeverity.WARNING


def test_only_settings_that_change_the_text_are_compared() -> None:
    config = AppConfig().conversion
    saved = text_settings(config)
    config.backend_timeout_seconds = 5
    assert changed_settings(saved, config) == []
    config.enable_ocr = False
    assert changed_settings(saved, config) == ["enable_ocr"]
    assert changed_settings(None, config) == []


def test_errors_say_what_to_do() -> None:
    for error, expected in [
        (BackendNotAvailableError("x"), "not installed"),
        (subprocess.TimeoutExpired("mineru", 600), "time limit"),
        (MemoryError(), "Close other programs"),
        (PermissionError("x"), "output folder"),
        (RuntimeError("MinerU failed (exit 1)"), "MinerU failed"),
    ]:
        assert expected in explain(error)


def test_password_is_reported_before_the_conversion(tmp_path: Path) -> None:
    writer = PdfWriter(clone_from=PdfReader(write_pdf(tmp_path / "open.pdf", 2)))
    writer.encrypt("secret", algorithm="RC4-128")
    writer.write(tmp_path / "locked.pdf")
    assert _count_pages(tmp_path / "open.pdf") == 2
    with pytest.raises(UserError, match="password"):
        _count_pages(tmp_path / "locked.pdf")


def test_conversion_waits_for_another_application(tmp_path: Path) -> None:
    waiting = threading.Event()
    entered = threading.Event()

    def other() -> None:
        with _only_conversion(tmp_path / "lock", waiting.set):
            entered.set()

    with _only_conversion(tmp_path / "lock", waiting.set):
        assert not waiting.is_set()
        thread = threading.Thread(target=other)
        thread.start()
        assert waiting.wait(10)
        assert not entered.is_set()
    thread.join(10)
    assert entered.is_set()


def test_image_is_reduced_to_the_limit() -> None:
    noise = Image.frombytes("RGB", (400, 400), os.urandom(400 * 400 * 3))
    data, kind = encode(noise, 30_000)
    assert kind == "jpeg"
    assert len(data) <= 30_000
    assert Image.open(io.BytesIO(data)).format == "JPEG"
    assert encode(Image.new("RGB", (400, 400)), 30_000)[1] == "png"


class _StepRunner:
    """Holds each conversion until the test lets it go."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.running = 0
        self.most_running = 0
        self.gate = threading.Semaphore(0)

    def run(self, request: ConversionRequest, on_message: Callable[[Message], None]) -> None:
        self.started.append(request.document_id)
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        on_message({"type": "converting"})
        self.gate.acquire()
        self.running -= 1
        if request.document_id == "raises":
            raise OSError("no process")
        if request.document_id != "silent":
            on_message({"type": "done"})

    def cancel(self, request: ConversionRequest) -> None:
        self.gate.release()

    def stop(self) -> None:
        self.gate.release()


def _wait(condition: Callable[[], bool]) -> None:
    done = threading.Event()
    for _ in range(500):
        if condition():
            return
        done.wait(0.01)
    raise AssertionError("timed out")


def test_queue_runs_one_at_a_time_and_survives_failures() -> None:
    runner = _StepRunner()
    queue = ConversionQueue(runner)

    def submit(name: str) -> Job:
        request = ConversionRequest(name, Path(f"{name}.pdf"), Path("out"), AppConfig())
        return queue.submit(request, max_queued=3)

    jobs = [submit(name) for name in ("raises", "silent", "good")]
    _wait(lambda: jobs[0].state == JobState.CONVERTING)
    assert submit("raises") is jobs[0]
    assert [queue.jobs_before(job) for job in jobs] == [0, 1, 2]
    submit("last")
    with pytest.raises(UserError, match="already 3 PDFs"):
        submit("too many")
    for _ in range(3):
        runner.gate.release()
    _wait(lambda: not jobs[2].is_active)
    assert [job.state for job in jobs] == [JobState.FAILED, JobState.FAILED, JobState.DONE]
    assert "no process" in jobs[0].error
    assert "out of memory" in jobs[1].error
    assert runner.most_running == 1
    queue.close()
