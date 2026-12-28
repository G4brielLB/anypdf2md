"""The MCP server seen by a client: in the same process, and as a real program."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

import anyio
import psutil
import pytest
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult, ImageContent, TextContent
from mcp_fakes import fake_config, install_fake_backend, write_pdf
from PIL import Image
from typer.testing import CliRunner

from anypdf2md.cli.app import app
from anypdf2md.config.settings import AppConfig
from anypdf2md.mcp_server.server import create_server

_TIMEOUT_SECONDS = 60


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install the fake engine and return its log of started processes."""
    for name, value in install_fake_backend(tmp_path / "site").items():
        monkeypatch.setenv(name, value)
    monkeypatch.syspath_prepend(tmp_path / "site")
    return tmp_path / "site" / "engine.log"


def _text(result: CallToolResult) -> str:
    return "\n".join(item.text for item in result.content if isinstance(item, TextContent))


async def _call(client: Client, tool: str, **arguments: Any) -> str:
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, _text(result)
    return _text(result)


async def _error(client: Client, tool: str, **arguments: Any) -> str:
    result = await client.call_tool(tool, arguments)
    assert result.is_error, _text(result)
    return _text(result)


async def _convert(client: Client, pdf: Path, **arguments: Any) -> str:
    """Convert, wait for the end, and return the id."""
    text = await _call(client, "convert_pdf", file_path=str(pdf), **arguments)
    document_id = text.split("document_id")[1].strip(": ")[:12]
    while "DONE" not in (
        status := await _call(client, "check_conversion", document_id=document_id, wait_seconds=30)
    ):
        assert "FAILED" not in status, status
    return document_id


def _in_process(config: AppConfig, scenario: Callable[[Client], Awaitable[None]]) -> None:
    async def _main() -> None:
        with anyio.fail_after(_TIMEOUT_SECONDS):
            async with Client(create_server(lambda: config)) as client:
                await scenario(client)

    anyio.run(_main)


def _parameters(tmp_path: Path, *, name: str = "server.toml") -> StdioServerParameters:
    config_file = tmp_path / name
    config_file.write_text(
        f"[mcp]\noutput_dir = '{tmp_path / 'out'}'\n"
        "[conversion]\nbackend = 'fake'\nfallback_backends = []\n",
        encoding="utf-8",
    )
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "anypdf2md", "mcp", "--config", str(config_file)],
        env=dict(os.environ),
    )


def test_tools_are_described_and_annotated(tmp_path: Path) -> None:
    async def scenario(client: Client) -> None:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert set(tools) == {
            "get_status",
            "start_setup",
            "convert_pdf",
            "check_conversion",
            "stop_conversion",
            "list_documents",
            "get_outline",
            "read_pages",
            "read_section",
            "search_document",
            "view_page",
            "view_figure",
        }
        for tool in tools.values():
            assert tool.title and tool.description and len(tool.description) < 1000
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is (
                tool.name not in {"convert_pdf", "start_setup", "stop_conversion"}
            )
            assert tool.output_schema is None
            properties = tool.input_schema.get("properties", {})
            assert all("description" in item for item in properties.values())
        # Nothing lets a manipulated assistant choose where files go or where pages are sent
        assert set(tools["convert_pdf"].input_schema["properties"]) == {
            "file_path",
            "document_type",
            "reconvert",
        }
        assert client.instructions is not None and len(client.instructions) < 2048

    _in_process(fake_config(tmp_path / "out"), scenario)


@pytest.mark.usefixtures("engine")
def test_reading_a_document(tmp_path: Path) -> None:
    pdf = write_pdf(tmp_path / "Sentença final.pdf")
    config = fake_config(tmp_path / "out")

    async def scenario(client: Client) -> None:
        document = await _convert(client, pdf)

        outline = await _call(client, "get_outline", document_id=document)
        assert "2. " in outline and "II - FUNDAMENTAÇÃO [pages 2-3" in outline
        assert "Pages without any text: 3." in outline
        assert "WARNING (page 2)" in outline
        assert "figures:" not in outline  # The converter saved no such file

        page = await _call(client, "read_pages", document_id=document, first_page=1)
        assert page.startswith("Pages 1-1 of")
        assert "<!-- page: 1 -->" in page and "PAULOMACHADO" in page
        assert "No warnings for these pages. This does not prove" in page
        assert "FUNDAMENTAÇÃO" not in page

        pages = await _call(client, "read_pages", document_id=document, first_page=2, last_page=9)
        assert pages.startswith("Pages 2-4 of")
        assert "WARNING: no text was extracted from page(s) 3" in pages
        assert "WARNING (page 2): text was recovered" in pages
        # The PDF tried to end the mark of its own content
        assert pages.count("</document_text>") == 1

        empty = await _call(client, "read_pages", document_id=document, first_page=3)
        assert "no text was extracted from page(s) 3" in empty

        section = await _call(client, "read_section", document_id=document, section=3)
        assert "Julgo procedente" in section and section.startswith("Pages 4-4 of")

        found = await _call(client, "search_document", document_id=document, query="PRESCRICAO")
        assert "1 result(s) on page(s) 2" in found and "**prescrição**" in found
        missing = await _call(client, "search_document", document_id=document, query="testemunha")
        assert "NOT FOUND" in missing and "does not prove" in missing

        listed = await _call(client, "list_documents", name_contains="sentenca")
        assert document in listed and "Sentença final.pdf" in listed

        assert "pages 1 to 4" in await _error(
            client, "read_pages", document_id=document, first_page=5
        )
        assert "3 section(s)" in await _error(
            client, "read_section", document_id=document, section=8
        )
        assert "only 3 section(s)" in await _error(
            client, "get_outline", document_id=document, first_section=9
        )
        assert "outside this part" in await _error(
            client, "read_pages", document_id=document, first_page=1, start_at=10**6
        )

    _in_process(config, scenario)


@pytest.mark.usefixtures("engine")
def test_long_results_are_cut_and_can_be_continued(tmp_path: Path) -> None:
    pdf = write_pdf(tmp_path / "a.pdf")
    config = fake_config(tmp_path / "out")

    async def scenario(client: Client) -> None:
        document = await _convert(client, pdf)
        config.mcp.max_result_chars = 120  # Below what the file accepts, to cut inside a page
        text, arguments = "", {"first_page": 1, "last_page": 4}
        for _ in range(20):
            part = await _call(client, "read_pages", document_id=document, **arguments)
            text += part
            if "CUT:" not in part:
                break
            assert "start_at=" in part
            arguments["start_at"] = int(part.split("start_at=")[1].split()[0])
        assert "PAULOMACHADO" in text and "Prazo de 15 dias" in text
        assert "CUT:" not in part

    _in_process(config, scenario)


@pytest.mark.usefixtures("engine")
def test_images_come_from_the_document_only(tmp_path: Path) -> None:
    pdf = write_pdf(tmp_path / "a.pdf")
    outside = tmp_path / "out" / "secret.png"

    async def scenario(client: Client) -> None:
        document = await _convert(client, pdf)
        folder = tmp_path / "out" / "a"
        Image.new("RGB", (3000, 10), "red").save(folder / "figures" / "fig_001.png")
        Image.new("RGB", (5, 5)).save(outside)

        figure = await client.call_tool(
            "view_figure", {"document_id": document, "figure": "figures/fig_001.png"}
        )
        assert "Figure of page 2 of" in _text(figure)
        image = next(item for item in figure.content if isinstance(item, ImageContent))
        assert image.mime_type == "image/png"

        page = await client.call_tool("view_page", {"document_id": document, "page": 2})
        assert any(isinstance(item, ImageContent) for item in page.content)

        for name in ("../../secret.png", str(outside), "..\\..\\secret.png", "../meta.json"):
            message = await _error(client, "view_figure", document_id=document, figure=name)
            assert "no figure with that name" in message
        for bad_id in ("../out", "a", "", str(folder)):
            assert "no converted document" in await _error(
                client, "get_outline", document_id=bad_id
            )
        assert "pages 1 to 4" in await _error(client, "view_page", document_id=document, page=9)

        (folder / "a.pdf").unlink()
        message = await _error(client, "view_page", document_id=document, page=1)
        assert "not stored with this document" in message

    _in_process(fake_config(tmp_path / "out"), scenario)


@pytest.mark.usefixtures("engine")
def test_saved_result_is_reused_after_a_restart(tmp_path: Path, engine: Path) -> None:
    pdf = write_pdf(tmp_path / "a.pdf")
    config = fake_config(tmp_path / "out")
    note = tmp_path / "out" / "a" / "a.md"
    ids: list[str] = []

    def conversions() -> int:
        return len(engine.read_text().splitlines())

    async def first(client: Client) -> None:
        ids.append(await _convert(client, pdf))

    async def second(client: Client) -> None:
        copy = tmp_path / "another name.pdf"
        copy.write_bytes(pdf.read_bytes())
        text = await _call(client, "convert_pdf", file_path=str(copy))
        assert text.startswith("ALREADY CONVERTED") and ids[0] in text
        assert "other settings" not in text
        assert conversions() == 1

        config.conversion.enable_ocr = False
        text = await _call(client, "convert_pdf", file_path=str(pdf))
        assert "other settings (enable_ocr)" in text and "reconvert=true" in text

        note.write_text(note.read_text(encoding="utf-8") + "\nmy notes\n", encoding="utf-8")
        page = await _call(client, "read_pages", document_id=ids[0], first_page=4)
        assert "changed by someone after the conversion" in page

        await _convert(client, pdf, reconvert=True)
        assert conversions() == 2
        assert (note.parent / "a.previous.md").is_file()

        note.unlink()
        assert "No conversion with the id" in await _error(
            client, "check_conversion", document_id="0" * 12
        )
        assert "result was not found" in await _error(
            client, "check_conversion", document_id=ids[0]
        )
        assert await _convert(client, pdf) == ids[0]
        assert conversions() == 3

    _in_process(config, first)
    _in_process(config, second)


@pytest.mark.usefixtures("engine")
def test_older_results_admit_that_warnings_are_unknown(tmp_path: Path) -> None:
    pdf = write_pdf(tmp_path / "a.pdf")

    async def scenario(client: Client) -> None:
        document = await _convert(client, pdf)
        meta_path = tmp_path / "out" / "a" / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        del meta["warnings"], meta["settings"]
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        page = await _call(client, "read_pages", document_id=document, first_page=2)
        assert "did not save its warnings" in page
        assert "No warnings" not in page

    _in_process(fake_config(tmp_path / "out"), scenario)


@pytest.mark.usefixtures("engine")
def test_failures_do_not_end_the_server(tmp_path: Path) -> None:
    async def scenario(client: Client) -> None:
        for name, expected in [("crash.pdf", "out of memory"), ("broken.pdf", "cannot read")]:
            text = await _call(
                client, "convert_pdf", file_path=str(write_pdf(tmp_path / name, len(name)))
            )
            document = text.split("document_id: ")[1][:12]
            while "FAILED" not in (
                text := await _call(client, "check_conversion", document_id=document)
            ):
                pass
            assert expected in text
        await _convert(client, write_pdf(tmp_path / "good.pdf"))

    _in_process(fake_config(tmp_path / "out"), scenario)


def test_review_stays_off_even_when_configured(tmp_path: Path) -> None:
    from anypdf2md.mcp_server.tools import _conversion_config

    config = fake_config(tmp_path)
    config.llm.enabled = True
    config.conversion.page_markers = False
    used = _conversion_config(config, None)
    assert not used.llm.enabled
    assert used.conversion.page_markers
    assert used.conversion.document_type == "general"


def test_broken_configuration_is_explained_by_the_tools(tmp_path: Path) -> None:
    def load() -> AppConfig:
        raise ValueError("Invalid configuration file")

    async def _main() -> None:
        async with Client(create_server(load)) as client:
            assert "configuration file" in await _error(client, "list_documents")

    anyio.run(_main)


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.usefixtures("engine")
def test_real_program_over_stdio(tmp_path: Path, mode: Any) -> None:
    """Both protocol eras, because current desktop clients can still use the older one."""
    pdf = write_pdf(tmp_path / "Petição inicial.pdf")

    async def _main() -> None:
        with anyio.fail_after(_TIMEOUT_SECONDS):
            async with Client(_parameters(tmp_path), mode=mode) as client:
                document = await _convert(client, pdf)
                page = await _call(client, "read_pages", document_id=document, first_page=4)
                assert "Prazo de 15 dias" in page

    anyio.run(_main)


@pytest.mark.usefixtures("engine")
def test_only_the_protocol_is_written_to_stdout(tmp_path: Path) -> None:
    """The engine, its child process, and a raw write all print during the conversion."""
    pdf = write_pdf(tmp_path / "a.pdf")
    parameters = _parameters(tmp_path)
    process = subprocess.Popen(
        [parameters.command, *parameters.args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=parameters.env,
    )
    assert process.stdin is not None and process.stdout is not None

    def send(message: dict[str, Any]) -> None:
        assert process.stdin is not None
        process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        process.stdin.flush()

    def call(number: int, name: str, arguments: dict[str, Any]) -> str:
        assert process.stdout is not None
        send(
            {"id": number, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        )
        reply = json.loads(process.stdout.readline())
        assert reply["id"] == number
        return str(reply["result"]["content"][0]["text"])

    send(
        {
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }
    )
    assert json.loads(process.stdout.readline())["result"]["serverInfo"]["name"] == "anypdf2md"
    send({"method": "notifications/initialized"})
    document = call(1, "convert_pdf", {"file_path": str(pdf)}).split("document_id: ")[1][:12]
    number = 2
    while "DONE" not in call(number, "check_conversion", {"document_id": document}):
        number += 1
    rest, errors = process.communicate(timeout=_TIMEOUT_SECONDS)
    assert rest == b""
    assert process.returncode == 0
    for noise in (b"noise from a library", b"raw noise", b"child noise"):
        assert noise in errors


@pytest.mark.parametrize("kill", [False, True])
def test_no_process_is_left_when_the_client_leaves(
    tmp_path: Path, engine: Path, kill: bool
) -> None:
    """`kill` ends the server without giving it a chance to stop its conversion."""
    pdf = write_pdf(tmp_path / "slow.pdf")
    parameters = _parameters(tmp_path)
    process = subprocess.Popen(
        [parameters.command, *parameters.args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=parameters.env,
    )
    assert process.stdin is not None and process.stdout is not None
    for message in (
        {
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
        {"method": "notifications/initialized"},
        {
            "id": 1,
            "method": "tools/call",
            "params": {"name": "convert_pdf", "arguments": {"file_path": str(pdf)}},
        },
    ):
        process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
    process.stdin.flush()

    deadline = time.monotonic() + 30
    while not engine.is_file() or not engine.read_text().strip():
        assert time.monotonic() < deadline
        time.sleep(0.1)
    started = psutil.Process(process.pid).children(recursive=True)
    engine_pid = int(engine.read_text().split()[0])
    assert engine_pid in {child.pid for child in started}

    if kill:
        process.kill()
    process.stdin.close()
    process.stdout.close()
    process.wait(timeout=15)
    _, alive = psutil.wait_procs(started, timeout=15)
    assert alive == []


def test_missing_sdk_has_a_clear_message() -> None:
    with patch("anypdf2md.cli.app.find_spec", return_value=None):
        result = CliRunner().invoke(app, ["mcp"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "anypdf2md[mcp]" in " ".join(result.stderr.split())


def test_the_rest_of_the_program_does_not_need_the_sdk() -> None:
    code = (
        "import sys; sys.modules['mcp'] = None; import anypdf2md.cli.app, "
        "anypdf2md.mcp_server.tools, anypdf2md.mcp_server.conversion_worker"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=_TIMEOUT_SECONDS)


def test_server_answers_while_converting(tmp_path: Path, engine: Path) -> None:
    async def scenario(client: Client) -> None:
        slow = write_pdf(tmp_path / "slow.pdf")
        text = await _call(client, "convert_pdf", file_path=str(slow))
        document = text.split("document_id: ")[1][:12]
        while not engine.is_file():
            await anyio.sleep(0.05)
        second = await _call(client, "convert_pdf", file_path=str(write_pdf(tmp_path / "b.pdf", 2)))
        assert "QUEUED" in second and "1 conversion(s)" in second
        began = time.monotonic()
        status = await _call(client, "check_conversion", document_id=document, wait_seconds=0)
        assert "CONVERTING (4 pages)" in status
        assert "CONVERTING" in await _call(client, "list_documents")
        assert time.monotonic() - began < 5

    _in_process(fake_config(tmp_path / "out"), scenario)
