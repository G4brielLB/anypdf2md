"""Tests for converting long PDFs in parts according to the memory of the computer."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pypdf
import pytest

from anypdf2md.backends.memory_plan import MemoryProfile, memory_notices, plan_page_ranges
from anypdf2md.backends.mineru import MinerUBackend
from anypdf2md.config.settings import AppConfig, ConversionConfig
from anypdf2md.page_markers import join_page_ranges
from anypdf2md.services.factory import build_pipeline
from anypdf2md.services.outcome import ConversionOutcome

GB = 1024**3
PROFILE = MemoryProfile(base_gb=4.0, per_page_gb=0.1)


@pytest.fixture
def memory(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    fake = SimpleNamespace(total=32 * GB, available=32 * GB)
    monkeypatch.setattr("anypdf2md.backends.memory_plan.psutil.virtual_memory", lambda: fake)
    return fake


@pytest.fixture
def long_pdf(tmp_path: Path) -> Path:
    writer = pypdf.PdfWriter()
    for _ in range(20):
        writer.add_blank_page(200, 200)
    path = tmp_path / "long.pdf"
    writer.write(path)
    return path


def test_ranges_depend_on_total_memory_and_cover_every_page(memory: SimpleNamespace) -> None:
    config = ConversionConfig()
    assert plan_page_ranges(100, PROFILE, config) == [(1, 100)]
    memory.total = 16 * GB  # 9.6 GB for the conversion: 56 pages
    assert plan_page_ranges(100, PROFILE, config) == [(1, 50), (51, 100)]
    memory.available = 0
    assert plan_page_ranges(100, PROFILE, config) == [(1, 50), (51, 100)]
    memory.total = 2 * GB
    ranges = plan_page_ranges(17, PROFILE, config)
    assert ranges == [(1, 5), (6, 11), (12, 17)]


def test_page_limit_can_be_fixed_or_turned_off(memory: SimpleNamespace) -> None:
    memory.total = 4 * GB
    assert plan_page_ranges(20, PROFILE, ConversionConfig(pages_per_chunk=0)) == [(1, 20)]
    assert plan_page_ranges(20, PROFILE, ConversionConfig(pages_per_chunk=10)) == [
        (1, 10),
        (11, 20),
    ]


def test_notices_only_appear_when_there_is_something_to_say(memory: SimpleNamespace) -> None:
    assert memory_notices([(1, 10)], PROFILE, "MinerU") == []
    memory.available = 2 * GB
    divided, low_memory = memory_notices([(1, 10), (11, 20)], PROFILE, "MinerU")
    assert divided == "Converting 20 pages in 2 parts of up to 10 pages to save memory."
    assert "about 5 GB and 2.0 GB is free" in low_memory


def _fake_mineru(commands: list[list[str]], *, probe_works: bool = True) -> object:
    def _run(cmd: list[str], **_kwargs: object) -> SimpleNamespace:
        commands.append(cmd)
        pages = cmd[cmd.index("--pages") + 1]
        probe = "flash" in cmd
        if probe and not probe_works:
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")
        first = 1 if pages == "all" else int(pages.split("-")[0])
        text = f"Text of part {first}"
        content = {
            "pages": [{"page_idx": first - 1, "blocks": [{"content": text}]}],
            "extensions": {"mineru": {"parse_mode": "txt"}},
        }
        output_dir = Path(cmd[cmd.index("--output") + 1])
        output_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_dir / "x.zip", "w") as bundle:
            bundle.writestr("markdown.md", f"{text}\n\n![](images/page_{first}.webp)")
            bundle.writestr(f"images/page_{first}.webp", str(first))
            bundle.writestr("structured_content.json", json.dumps(content))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    return _run


@pytest.mark.parametrize(("probe_works", "ocr_mode"), [(True, "txt"), (False, "auto")])
def test_mineru_converts_parts_with_one_ocr_decision(
    long_pdf: Path, memory: SimpleNamespace, probe_works: bool, ocr_mode: str
) -> None:
    backend = MinerUBackend(ConversionConfig(pages_per_chunk=10))
    commands: list[list[str]] = []
    with (
        patch.object(backend, "_resolve_executable", return_value="mineru-kit"),
        patch(
            "anypdf2md.backends.cli_backend.subprocess.run",
            side_effect=_fake_mineru(commands, probe_works=probe_works),
        ),
    ):
        doc = backend.convert(long_pdf)
    assert "flash" in commands[0]
    assert [cmd[cmd.index("--pages") + 1] for cmd in commands] == ["all", "1-10", "11-20"]
    assert {cmd[cmd.index("--ocr-mode") + 1] for cmd in commands[1:]} == {ocr_mode}
    assert doc.markdown.index("<!-- page: 1 -->") < doc.markdown.index("<!-- page: 11 -->")
    assert [figure.image_bytes for figure in doc.figures] == [b"1", b"11"]


def test_flash_tier_is_never_divided(long_pdf: Path, memory: SimpleNamespace) -> None:
    memory.total = memory.available = 1 * GB
    assert MinerUBackend(ConversionConfig(mineru_tier="flash")).preflight(long_pdf) == []


def test_notices_reach_the_user_and_the_json_result(
    long_pdf: Path, tmp_path: Path, memory: SimpleNamespace
) -> None:
    config = AppConfig()
    config.conversion.pages_per_chunk = 10
    config.metadata.fetch_doi = False
    shown: list[str] = []
    with (
        patch.object(MinerUBackend, "_resolve_executable", return_value="mineru-kit"),
        patch("anypdf2md.backends.cli_backend.subprocess.run", side_effect=_fake_mineru([])),
    ):
        pipeline = build_pipeline(config, on_progress=shown.append)
        outcome = ConversionOutcome(filename="long.pdf")
        outcome.record(lambda: pipeline.run(long_pdf, output_root=tmp_path / "out"))
    assert outcome.error_message == ""
    assert outcome.to_dict()["notices"] == shown
    assert "2 parts" in shown[0]


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        (["It ends.", "next"], "It ends.\n\nnext"),
        (["Stops at the", "Next one"], "Stops at the\n\nNext one"),
        (["# Heading", "text"], "# Heading\n\ntext"),
        (["- item", "text"], "- item\n\ntext"),
        (["Stops at the", "", "end."], "Stops at the end."),
        (
            ["Stops at the", "<!-- page: 2 -->\n\nend.\n\nNew"],
            "Stops at the end.\n\n<!-- page: 2 -->\n\nNew",
        ),
        (
            ["Stops at the\n\n![](a.png)\n\nFigure 1: A", "| a |\n\nTable 2: B\n\nend."],
            "Stops at the end.\n\n![](a.png)\n\nFigure 1: A\n\n| a |\n\nTable 2: B",
        ),
    ],
)
def test_divided_paragraphs_are_joined_only_when_clear(parts: list[str], expected: str) -> None:
    assert join_page_ranges(parts) == expected
