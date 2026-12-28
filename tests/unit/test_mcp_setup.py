"""Installation of MinerU by the MCP server. Every program here is fake: nothing is downloaded."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
from mcp_fakes import write_pdf

from anypdf2md.config.settings import AppConfig, DocumentType, McpConfig, PathsConfig, SetupConfig
from anypdf2md.mcp_server import setup_tools
from anypdf2md.mcp_server.conversions import ConversionQueue, ConversionRequest
from anypdf2md.mcp_server.engine import (
    Checks,
    OwnEngine,
    SetupState,
    Tier,
    find_engine,
    prepare_conversion,
)
from anypdf2md.mcp_server.environment import apply_environment, given, is_in_onedrive
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.mcp_server.file_lock import lock_or_nothing
from anypdf2md.mcp_server.setup_worker import _explain, find_uv, run_setup
from anypdf2md.mcp_server.tools import DocumentTools, _differences

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="The fake programs are scripts")

# The first lines also work when the path of Python has spaces.
# It keeps its models in MINERU_HOME, and `download` is the only command that adds one
_MINERU = """#!/bin/sh
'''exec' "{python}" "$0" "$@"
' '''
import json, os, sys, time
from pathlib import Path
log = Path({log!r})
names = ("UV", "MINERU", "HF_HUB")
seen = {{k: v for k, v in os.environ.items() if k.startswith(names)}}
with log.open("a") as file:
    file.write(json.dumps({{"program": {name!r}, "args": sys.argv[1:], "env": seen}}) + "\\n")
home = Path(os.environ.get("MINERU_HOME", {home!r})) / "models"
if sys.argv[1:] == ["--version"]:
    print("MinerU version: {version}")
elif sys.argv[1:3] == ["models", "verify"]:
    sys.exit(0 if (home / sys.argv[4]).is_file() else 1)
elif sys.argv[1:3] == ["models", "download"]:
    mode = Path({mode!r}).read_text()
    if mode == "offline":
        sys.exit("ConnectionError: no network")
    home.mkdir(parents=True, exist_ok=True)
    (home / "partial").write_bytes(b"x" * 5_000_000)
    if mode == "slow":
        time.sleep(120)
    (home / sys.argv[4]).write_text("model")
"""

_UV = """#!/bin/sh
'''exec' "{python}" "$0" "$@"
' '''
import json, os, sys
from pathlib import Path
seen = {{k: v for k, v in os.environ.items() if k.startswith("UV")}}
with Path({log!r}).open("a") as file:
    file.write(json.dumps({{"program": "uv", "args": sys.argv[1:], "env": seen}}) + "\\n")
target = Path(os.environ["UV_TOOL_BIN_DIR"]) / "mineru-kit"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(Path({template!r}).read_text())
target.chmod(0o755)
Path(os.environ["UV_CACHE_DIR"]).mkdir()
"""


class Computer:
    """A computer with a fake uv, and with a fake MinerU of the user when it is added."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.log = folder / "log.jsonl"
        self._mode = folder / "mode"
        self.set_download("works")
        template = folder / "template"
        template.write_text(self._mineru("own", folder / "never-used", "4.5.5"))
        uv = folder / "uv"
        uv.write_text(_UV.format(python=sys.executable, log=str(self.log), template=str(template)))
        uv.chmod(0o755)
        self.config = AppConfig()
        self.config.conversion.fallback_backends = []
        self.config.conversion.mineru_cmd = str(folder / "user" / "mineru-kit")
        self.config.mcp.output_dir = str(folder / "out")
        self.config.setup.folder = str(folder / "engine ção")
        self.config.setup.uv_cmd = str(uv)
        self.engine = OwnEngine(self.config.setup)

    def set_download(self, mode: str) -> None:
        self._mode.write_text(mode)

    def add_user_mineru(self, *tiers: str, version: str = "4.5.2") -> None:
        home = self.folder / "user-home"
        (home / "models").mkdir(parents=True)
        for tier in tiers:
            (home / "models" / tier).write_text("model")
        command = self.folder / "user" / "mineru-kit"
        command.parent.mkdir()
        command.write_text(self._mineru("user", home, version))
        command.chmod(0o755)

    def calls(self, program: str) -> list[dict[str, object]]:
        if not self.log.is_file():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [row for row in rows if row["program"] == program]

    def downloads(self, program: str = "own") -> list[dict[str, object]]:
        return [row for row in self.calls(program) if "download" in str(row["args"])]

    def _mineru(self, name: str, home: Path, version: str) -> str:
        return _MINERU.format(
            python=sys.executable,
            log=str(self.log),
            name=name,
            home=str(home),
            version=version,
            mode=str(self._mode),
        )


class _NoConversions:
    def run(self, request: ConversionRequest, on_message: Callable[..., None]) -> None:
        on_message({"type": "done"})

    def cancel(self, request: ConversionRequest) -> None: ...

    def stop(self) -> None: ...


@pytest.fixture
def computer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Computer:
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(total=16 * 1024**3))
    return Computer(tmp_path)


@pytest.fixture
def tools(computer: Computer) -> Iterator[DocumentTools]:
    result = DocumentTools(lambda: computer.config, ConversionQueue(_NoConversions()))
    yield result
    result.close()


def _wait(tools: DocumentTools) -> str:
    deadline = time.monotonic() + 40
    while tools.is_setting_up():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return tools.get_status()


_PROGRAMS = {
    "win32": lambda: setup_tools._PROGRAM,
    "darwin": lambda: setup_tools._PROGRAM_ON_MAC,
}


@pytest.mark.parametrize(("system", "size"), [("win32", "623 MB"), ("darwin", "743 MB")])
def test_nothing_is_installed_without_permission(
    computer: Computer,
    tools: DocumentTools,
    monkeypatch: pytest.MonkeyPatch,
    system: str,
    size: str,
) -> None:
    monkeypatch.setattr("anypdf2md.mcp_server.setup_tools._program", _PROGRAMS[system])
    text = tools.start_setup()
    assert text.startswith("PERMISSION NEEDED")
    assert size in text and "user_agreed=true" in text
    assert not tools.is_setting_up()
    assert computer.calls("uv") == [] and computer.downloads() == []
    assert not computer.engine.folder.exists()


def test_setup_installs_in_its_own_folder(
    computer: Computer, tools: DocumentTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UV_CACHE_DIR", "/folder/of/the/desktop/app")
    monkeypatch.setenv("UV_INDEX_URL", "https://example.invalid")
    monkeypatch.setenv("MINERU_CONFIG", "/config/of/the/user")
    assert "NOT READY" in tools.get_status()
    assert "SETUP STARTED" in tools.start_setup(Tier.BASIC, user_agreed=True)
    status = _wait(tools)
    assert "READY: PDFs can be converted now, with the basic models." in status
    assert "NOT READY" not in status and "Optional: start_setup" in status

    (install,) = computer.calls("uv")
    folder = str(computer.engine.folder)
    assert install["args"] == ["tool", "install", "--force", "--python", "3.12", "mineru==4.5.5"]
    environment = install["env"]
    assert isinstance(environment, dict)
    assert "UV_INDEX_URL" not in environment
    paths = [value for name, value in environment.items() if name.endswith("_DIR")]
    assert len(paths) == 4 and all(path.startswith(folder) for path in paths)

    (download,) = computer.downloads()
    assert download["args"] == ["models", "download", "--tier", "basic", "--source", "huggingface"]
    seen = download["env"]
    assert isinstance(seen, dict)
    assert seen["MINERU_HOME"].startswith(folder)
    assert "MINERU_CONFIG" not in seen and "HF_HUB_OFFLINE" not in seen
    assert not computer.engine.cache_folder.exists()

    assert "ALREADY READY" in tools.start_setup(Tier.BASIC, user_agreed=True)
    more = tools.start_setup(Tier.STANDARD)
    assert "1.2 GB" in more  # Only what is missing
    tools.start_setup(Tier.STANDARD, user_agreed=True)
    assert "with the standard models" in _wait(tools)
    assert len(computer.calls("uv")) == 1


def test_good_mineru_of_the_user_is_used(computer: Computer, tools: DocumentTools) -> None:
    computer.add_user_mineru("basic", "standard")
    assert "READY: PDFs can be converted now, with the standard" in tools.get_status()
    assert "ALREADY READY" in tools.start_setup(Tier.STANDARD, user_agreed=True)
    assert not computer.engine.folder.exists()
    engine = find_engine(computer.config, Checks(60))
    assert engine is not None and not engine.is_own
    assert engine.tier_argument == ""  # As the user has it in the command line


@pytest.mark.parametrize(("tiers", "version"), [((), "4.5.2"), (("standard",), "4.4.6")])
def test_other_mineru_of_the_user_is_left_alone(
    computer: Computer, tools: DocumentTools, tiers: tuple[str, ...], version: str
) -> None:
    computer.add_user_mineru(*tiers, version=version)
    assert "It will not be changed" in tools.get_status()
    tools.start_setup(Tier.BASIC, user_agreed=True)
    _wait(tools)
    engine = find_engine(computer.config, Checks(60))
    assert engine is not None and engine.is_own
    assert computer.downloads("user") == []


def test_failed_setup_is_explained_and_continues(computer: Computer, tools: DocumentTools) -> None:
    computer.set_download("offline")
    tools.start_setup(Tier.BASIC, user_agreed=True)
    status = _wait(tools)
    assert "NOT READY" in status and "SETUP FAILED" in status
    assert "huggingface.co" in status and "no network" in status
    computer.set_download("works")
    assert "433 MB" in tools.start_setup()  # The program is already there
    tools.start_setup(Tier.BASIC, user_agreed=True)
    assert "NOT READY" not in _wait(tools)
    assert len(computer.calls("uv")) == 1


def test_setup_ends_with_the_server_and_can_continue(
    computer: Computer, tools: DocumentTools
) -> None:
    computer.set_download("slow")
    tools.start_setup(Tier.BASIC, user_agreed=True)
    deadline = time.monotonic() + 30
    while "about 5 of 433 MB" not in (status := tools.get_status()):
        assert time.monotonic() < deadline, status
        time.sleep(0.1)
    started = psutil.Process().children(recursive=True)

    # A second server sees the same setup, and does not start another
    other = DocumentTools(lambda: computer.config, ConversionQueue(_NoConversions()))
    assert "SETTING UP: Step 2 of 3" in other.start_setup(Tier.BASIC, user_agreed=True)
    with pytest.raises(UserError, match="still being prepared"):
        other.convert_pdf(str(write_pdf(computer.folder / "a.pdf")))

    tools.close()
    _, alive = psutil.wait_procs(started, timeout=15)
    assert alive == []
    assert "SETUP INTERRUPTED" in other.get_status()
    computer.set_download("works")
    other.start_setup(Tier.BASIC, user_agreed=True)
    assert "NOT READY" not in _wait(other)
    other.close()


def test_only_one_process_installs(computer: Computer) -> None:
    computer.engine.folder.mkdir()
    done = threading.Event()

    def install() -> None:
        run_setup(computer.config.setup, Tier.BASIC)
        done.set()

    with lock_or_nothing(computer.engine.lock_path) as locked:
        assert locked
        threading.Thread(target=install).start()
        assert done.wait(20)
    assert computer.calls("uv") == []


def test_disk_and_memory_are_checked(
    computer: Computer, tools: DocumentTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    def memory(gigabytes: float) -> None:
        total = SimpleNamespace(total=int(gigabytes * 1024**3))
        monkeypatch.setattr(psutil, "virtual_memory", lambda: total)

    memory(7.8)
    assert "NOTE" not in tools.start_setup()
    assert "8 GB of memory. 16 GB" in tools.start_setup(Tier.STANDARD)
    memory(3.8)
    assert "4 GB of memory. 8 GB" in tools.start_setup()
    with pytest.raises(UserError, match="tier='basic'"):
        tools.start_setup(Tier.STANDARD)
    memory(2)
    with pytest.raises(UserError, match="at least 4 GB"):
        tools.start_setup()
    memory(16)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: SimpleNamespace(free=1024**3))
    with pytest.raises(UserError, match="free disk space"):
        tools.start_setup(Tier.BASIC, user_agreed=True)


def test_conversion_never_downloads(computer: Computer, tools: DocumentTools) -> None:
    pdf = str(write_pdf(computer.folder / "a.pdf"))
    with pytest.raises(UserError, match="start_setup"):
        tools.convert_pdf(pdf)

    computer.add_user_mineru()  # Installed, but without models
    environment = {"UV_CACHE_DIR": "/x", "MINERU_CONFIG": "/y", "PATH": os.environ["PATH"]}
    with pytest.raises(UserError, match="Nothing was downloaded"):
        prepare_conversion(computer.config, environment)
    assert environment["MINERU_MODEL_SOURCE"] == "local"

    run_setup(computer.config.setup, Tier.BASIC)
    computer.log.unlink()
    config = computer.config.model_copy(deep=True)
    assert prepare_conversion(config, environment) == []
    assert config.conversion.mineru_cmd == str(computer.engine.command)
    assert config.conversion.mineru_tier == "basic"
    assert environment["MINERU_MODEL_SOURCE"] == "local"
    assert environment["HF_HUB_OFFLINE"] == "1"
    assert environment["MINERU_HOME"] == str(computer.engine.folder / "mineru")
    assert "MINERU_CONFIG" not in environment and environment["UV_CACHE_DIR"] != "/x"
    assert computer.downloads("own") + computer.downloads("user") == []


def test_configured_tier_decides_which_models_are_needed(
    computer: Computer, tools: DocumentTools
) -> None:
    run_setup(computer.config.setup, Tier.BASIC)
    computer.config.conversion.mineru_tier = "flash"
    engine = find_engine(computer.config, Checks(60))
    assert engine is not None and engine.tier_argument == "flash"
    computer.config.conversion.mineru_tier = "advanced"
    assert find_engine(computer.config, Checks(60)) is None
    with pytest.raises(UserError, match="standard"):
        tools.start_setup(Tier.BASIC)


def test_other_backends_need_no_setup(computer: Computer, tools: DocumentTools) -> None:
    computer.config.conversion.backend = "docling"
    assert "with docling, as configured" in tools.get_status()
    with pytest.raises(UserError, match="docling"):
        tools.start_setup()


def test_better_models_are_offered_for_older_results(computer: Computer) -> None:
    def differences(tier: str) -> str:
        settings = computer.config.conversion.model_dump(mode="json") | {"mineru_tier": tier}
        document = SimpleNamespace(meta={"settings": settings}, backend="mineru")
        return " ".join(_differences(document, computer.config))  # type: ignore[arg-type]

    run_setup(computer.config.setup, Tier.BASIC)
    assert differences("basic") == "" and differences("standard") == ""
    run_setup(computer.config.setup, Tier.STANDARD)
    assert "better models" in differences("basic")
    assert differences("standard") == ""


def test_errors_of_the_setup_say_what_to_do() -> None:
    assert "Smart App Control" in _explain(RuntimeError("failed to spawn (os error 4551)"))
    assert "took too long" in _explain(subprocess.TimeoutExpired("uv", 60))
    assert "internet connection" in _explain(RuntimeError("dns error"))


def test_uv_comes_from_its_package() -> None:
    assert Path(find_uv(SetupConfig())).is_file()


def test_damaged_state_counts_as_not_installed(computer: Computer) -> None:
    computer.engine.folder.mkdir()
    (computer.engine.folder / "setup.json").write_text("{")
    assert computer.engine.load_state() is None
    computer.engine.save_state(SetupState(ready_tiers=[Tier.BASIC]))
    assert not computer.engine.is_ready(
        Tier.BASIC, Checks(60), thorough=False
    )  # The program is not there


def test_settings_from_the_environment() -> None:
    config = AppConfig()
    config.mcp.output_dir = "/from/config"
    apply_environment(config, {"ANYPDF2MD_OUTPUT_DIR": "${user_config.output_dir}"})
    assert config.mcp.output_dir == "/from/config"
    apply_environment(
        config,
        {
            "ANYPDF2MD_OUTPUT_DIR": " /from/app ",
            "ANYPDF2MD_ENGINE_DIR": "/engine",
            "ANYPDF2MD_GENERAL_DOCUMENTS": "false",
            "ANYPDF2MD_FETCH_DOI": "False",
        },
    )
    assert config.mcp.output_dir == "/from/app" and config.setup.folder == "/engine"
    assert config.mcp.document_type == DocumentType.PAPER
    assert not config.metadata.fetch_doi
    with pytest.raises(ValueError, match="ANYPDF2MD_FETCH_DOI"):
        apply_environment(config, {"ANYPDF2MD_FETCH_DOI": "maybe"})
    assert given("${user_config.x}") == given(None) == ""


def test_relative_folders_are_refused(computer: Computer, tools: DocumentTools) -> None:
    with pytest.raises(ValueError, match="full path"):
        McpConfig().resolve_output_dir(PathsConfig(default_output_dir="output"))
    computer.config.mcp.output_dir = "documents"
    with pytest.raises(UserError, match="full path"):
        tools.get_status()
    computer.config.mcp.output_dir = ""
    computer.config.setup.folder = "engine"
    with pytest.raises(UserError, match=r"setup\.folder"):
        tools.list_documents()


def test_onedrive_is_reported(computer: Computer, tools: DocumentTools) -> None:
    assert is_in_onedrive(Path("/Users/ana/OneDrive - Firma/Documentos"), {})
    assert is_in_onedrive(Path("/data/work/out"), {"OneDriveCommercial": "/data/work"})
    assert not is_in_onedrive(Path("/data/other"), {"OneDriveCommercial": "/data/work"})
    assert "OneDrive" not in tools.get_status()
    computer.config.mcp.output_dir = str(computer.folder / "OneDrive" / "Documentos")
    assert "WARNING" in tools.get_status()
    computer.add_user_mineru("standard")
    answer = tools.convert_pdf(str(write_pdf(computer.folder / "a.pdf")))
    assert "Microsoft's servers" in answer


def test_unwritable_folder_is_reported_at_once(computer: Computer, tools: DocumentTools) -> None:
    parent = computer.folder / "read-only"
    parent.mkdir()
    parent.chmod(0o555)
    computer.config.setup.folder = str(parent / "engine")
    with pytest.raises(UserError, match="cannot be written"):
        tools.start_setup(Tier.BASIC, user_agreed=True)


def test_error_that_cannot_be_saved_is_still_told(
    computer: Computer, tools: DocumentTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    computer.engine.folder.mkdir()
    (computer.engine.folder / "setup.tmp").mkdir()  # The state cannot be written
    tools.start_setup(Tier.BASIC, user_agreed=True)
    _wait(tools)
    deadline = time.monotonic() + 10
    while "SETUP FAILED" not in tools.get_status():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_state_is_saved_even_when_the_file_is_in_use(
    computer: Computer, tools: DocumentTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(_self: Path, _target: Path) -> Path:
        raise PermissionError(13, "in use")

    monkeypatch.setattr(Path, "replace", denied)
    monkeypatch.setattr("anypdf2md.mcp_server.engine._REPLACE_INTERVAL_SECONDS", 0)
    run_setup(computer.config.setup, Tier.BASIC)
    status = tools.get_status()
    assert "READY: PDFs can be converted now" in status and "INTERRUPTED" not in status


def test_outdated_own_mineru_is_installed_again(computer: Computer, tools: DocumentTools) -> None:
    run_setup(computer.config.setup, Tier.BASIC)
    command = computer.engine.command
    command.write_text(command.read_text().replace("4.5.5", "4.5.1"))
    assert find_engine(computer.config, Checks(60)) is None
    status = tools.get_status()
    assert "NOT READY" in status and "too old or files are missing" in status
    size = f"{setup_tools._program().download_mb} MB"
    assert size in tools.start_setup()  # Its models are still good
    run_setup(computer.config.setup, Tier.BASIC)
    assert find_engine(computer.config, Checks(60)) is not None


def test_deleted_models_lead_to_the_setup(computer: Computer, tools: DocumentTools) -> None:
    run_setup(computer.config.setup, Tier.BASIC)
    shutil.rmtree(computer.engine.models_folder)
    assert "NOT READY" in tools.get_status()
    with pytest.raises(UserError, match="start_setup"):
        tools.convert_pdf(str(write_pdf(computer.folder / "a.pdf")))
    with pytest.raises(UserError, match="start_setup"):
        prepare_conversion(computer.config, {"PATH": os.environ["PATH"]})
    assert "433 MB" in tools.start_setup()


def test_status_has_one_limit_for_all_its_checks(
    computer: Computer, tools: DocumentTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    computer.add_user_mineru("basic")
    command = computer.folder / "user" / "mineru-kit"
    # Its own child keeps the output open, as the launchers of Windows do
    slow = (
        "import subprocess; subprocess.run([sys.executable, '-c', 'import time; time.sleep(60)'])"
    )
    command.write_text(command.read_text().replace("log = Path", f"{slow}\nlog = Path"))
    monkeypatch.setattr("anypdf2md.mcp_server.setup_tools._CHECK_SECONDS", 1)
    began = time.monotonic()
    status = tools.get_status()
    assert time.monotonic() - began < 10
    assert "UNKNOWN: MinerU did not answer" in status and "NOT READY" not in status
    assert psutil.Process().children(recursive=True) == []


def test_drive_that_does_not_exist_is_explained(
    tools: DocumentTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "exists", lambda _self, **_options: False)
    with pytest.raises(UserError, match="not connected"):
        tools.start_setup()
