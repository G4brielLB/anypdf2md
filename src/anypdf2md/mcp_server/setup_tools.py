"""What the tools for the installation do: `start_setup` and `get_status`."""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import psutil

from anypdf2md import __version__
from anypdf2md.config.settings import AppConfig, SetupConfig
from anypdf2md.mcp_server.child_process import ChildProcess
from anypdf2md.mcp_server.engine import (
    Checks,
    CheckTimeoutError,
    OwnEngine,
    SetupState,
    Tier,
    candidate_backends,
    fallback_backend,
    find_engine,
    is_present,
    not_ready_message,
    tiers_for,
    user_command,
    uses_mineru,
)
from anypdf2md.mcp_server.environment import is_in_onedrive
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.mcp_server.setup_worker import STEP_INSTALL, STEP_MODELS

# A client can end a call after 60 seconds, and the wait before the checks counts too
_CHECK_SECONDS = 25.0
_START_CHECK_SECONDS = 50.0
_WORKER_MODULE = "anypdf2md.mcp_server.setup_worker"
_GB = 1024**3
_MB = 10**6
_SPARE_DISK_GB = 1.0
# A computer sold with 8 GB reports a little less
_MEMORY_TOLERANCE = 0.9


@dataclass(frozen=True, slots=True)
class _Part:
    """Sizes in MB."""

    download_mb: int
    disk_mb: int


# MinerU 4.5.5 with its Python. On a Mac it needs PyTorch, which is most of the difference.
_PROGRAM = _Part(download_mb=190, disk_mb=560)
_PROGRAM_ON_MAC = _Part(download_mb=310, disk_mb=1180)
_MODELS = {Tier.BASIC: _Part(433, 433), Tier.STANDARD: _Part(1241, 1241)}


@dataclass(frozen=True, slots=True)
class _Memory:
    minimum_gb: float
    advised_gb: float


# `basic` used up to 3.8 GB in tests; MinerU advises 16 GB for more than that
_MEMORY = {Tier.BASIC: _Memory(4, 8), Tier.STANDARD: _Memory(8, 16)}


class SetupTools:
    """The installation runs in a child process, and its state is in the folder of the engine."""

    def __init__(self, load_config: Callable[[], AppConfig]) -> None:
        self._load_config = load_config
        self._lock = threading.Lock()
        self._child: ChildProcess | None = None
        self._error = ""
        self._closed = False

    def start_setup(self, tier: Tier = Tier.BASIC, user_agreed: bool = False) -> str:
        config = self._load_config()
        if not uses_mineru(config):
            raise UserError(
                f"The configuration uses {config.conversion.backend} instead of MinerU, and this "
                "tool only installs MinerU. Follow the instructions of that program."
            )
        needed = tiers_for(config)
        if tier not in needed and Tier.STANDARD in needed:
            raise UserError(
                f"The configuration asks for the '{config.conversion.mineru_tier}' mode, which "
                "needs tier='standard'."
            )
        engine = OwnEngine(config.setup)
        if self.is_running(engine):
            return self._describe_setup(engine)
        checks = Checks(_START_CHECK_SECONDS)
        ready = find_engine(config, checks, thorough=True)
        if ready is not None and (tier == Tier.BASIC or ready.tier != Tier.BASIC):
            return f"ALREADY READY: the {ready.tier} models are installed. Nothing to download."

        parts = _missing_parts(engine, tier, checks)
        _check_disk(engine.folder, sum(part.disk_mb for part in parts))
        notes = _check_memory(tier)
        if tier == Tier.STANDARD:
            notes.append(
                "Without a GPU, these models can take many times longer than 'basic'. There, "
                "they are only worth it for poor scans and formulas."
            )
        sizes = (
            f"It downloads about {_size(sum(part.download_mb for part in parts))} and uses about "
            f"{_size(sum(part.disk_mb for part in parts))} in {engine.folder}."
        )
        if not user_agreed:
            return "\n".join(
                [
                    "PERMISSION NEEDED: nothing was downloaded yet.",
                    f"This installs MinerU, the open source program that reads the PDFs, with its "
                    f"{tier} AI models. {sizes} An interrupted download continues later.",
                    "It comes from pypi.org, github.com, and huggingface.co. PDFs are not sent "
                    "anywhere.",
                    *notes,
                    "Tell the user these sizes and ask whether to continue. Only after a yes, call "
                    f"start_setup with tier='{tier}' and user_agreed=true.",
                ]
            )
        _check_writable(engine.folder)
        self._start(config.setup, tier)
        return "\n".join(
            [
                f"SETUP STARTED. {sizes}",
                *notes,
                "It continues in the background while the application is open. Tell the user not "
                "to close it, and call get_status to follow the progress.",
            ]
        )

    def is_running(self, engine: OwnEngine | None = None) -> bool:
        """Include a setup started by another application."""
        with self._lock:
            if self._child is not None and self._child.is_running():
                return True
        engine = engine or OwnEngine(self._load_config().setup)
        return engine.is_being_set_up()

    def get_status(self) -> str:
        config = self._load_config()
        output_dir = config.mcp.resolve_output_dir(config.paths)
        lines = [
            *self._readiness(config),
            f"Converted documents are saved in {output_dir}.",
            *onedrive_warning(output_dir),
            "Lookup of paper data by DOI: "
            + ("on, and only the DOI is sent." if config.metadata.fetch_doi else "off."),
            f"anypdf2md {__version__}",
        ]
        return "\n".join(lines)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            child = self._child
        if child is not None:
            child.stop()

    def _start(self, config: SetupConfig, tier: Tier) -> None:
        with self._lock:
            if self._closed or (self._child is not None and self._child.is_running()):
                return
            self._error = ""
            self._child = child = ChildProcess(
                _WORKER_MODULE, {"config": config.model_dump(mode="json"), "tier": tier}
            )
            threading.Thread(target=self._follow, args=(child,), daemon=True).start()

    def _follow(self, child: ChildProcess) -> None:
        """Keep an error that the setup could not write in its folder."""
        for message in child.messages():
            if message.get("type") == "failed":
                self._error = str(message["message"])
        child.wait()

    def _readiness(self, config: AppConfig) -> list[str]:
        if not uses_mineru(config):
            return _describe_other_backend(config)
        engine = OwnEngine(config.setup)
        lines = [self._describe_setup(engine)] if self.is_running(engine) else []
        try:
            ready = find_engine(config, Checks(_CHECK_SECONDS))
        except CheckTimeoutError as exc:
            return [*lines, f"UNKNOWN: {exc}"]
        if ready is not None:
            lines.append(f"READY: PDFs can be converted now, with the {ready.tier} models.")
            if not ready.tier_argument:
                lines.append("Without a GPU, it uses the basic ones, which are much faster there.")
            if ready.tier == Tier.BASIC and Tier.STANDARD in tiers_for(config) and len(lines) == 1:
                lines.append(
                    "Optional: start_setup with tier='standard' adds models that are better with "
                    "complex pages, and slower."
                )
        if self.is_running(engine):
            return lines
        failure = _describe_end(engine.load_state(), self._error)
        if ready is not None:
            return [*lines, *failure]
        other = fallback_backend(config)
        if other is not None:
            lines.append(
                f"NOT CHECKED: MinerU is not ready, so PDFs are converted with {other}, which is "
                "installed. If its AI models are missing, the conversion will fail."
            )
        else:
            lines.append("NOT READY: PDFs cannot be converted yet.")
        if failure:
            return [*lines, *failure]
        problem = (
            "MinerU was found, but it is too old or its AI models are missing. It will not be "
            "changed: start_setup installs a separate copy."
            if user_command(config) is not None
            else "MinerU was installed here before, but it is too old or files are missing."
            if engine.command.is_file()
            else "MinerU, the program that reads the PDFs, and its AI models are not installed."
        )
        return [*lines, f"{problem} Call start_setup to see the sizes and ask the user."]

    def _describe_setup(self, engine: OwnEngine) -> str:
        state = engine.load_state()
        step = state.step if state is not None and not state.finished and not state.error else ""
        if state is None or step in {"", STEP_INSTALL}:
            doing = "Step 1 of 3: installing MinerU."
        elif step == STEP_MODELS:
            total = sum(_MODELS[tier].download_mb for tier in _tiers_up_to(state.tier))
            done = min(engine.models_bytes() // _MB, total)
            doing = f"Step 2 of 3: downloading the AI models, about {done} of {total} MB."
        else:
            doing = "Step 3 of 3: checking the files."
        return (
            f"SETTING UP: {doing} It can take from a few minutes to more than an hour, depending "
            "on the internet connection. Call get_status again later."
        )


def onedrive_warning(folder: Path) -> list[str]:
    if not is_in_onedrive(folder):
        return []
    return [
        f"WARNING: {folder} seems to be inside OneDrive, which sends the converted documents to "
        "Microsoft's servers. Tell the user. To keep them only on this computer, choose another "
        "output folder in the settings."
    ]


def _describe_end(state: SetupState | None, unsaved_error: str) -> list[str]:
    """Explain a setup that ended without finishing."""
    if unsaved_error:
        return [f"SETUP FAILED: {unsaved_error}"]
    if state is None or state.finished:
        return []
    again = f"start_setup with tier='{state.tier}'"
    if state.error:
        return [f"SETUP FAILED: {state.error}"]
    return [
        f"SETUP INTERRUPTED: the application was closed before the end. Call {again} to continue "
        "from what was downloaded."
    ]


def _tiers_up_to(tier: Tier) -> list[Tier]:
    return [Tier.BASIC] if tier == Tier.BASIC else [Tier.BASIC, Tier.STANDARD]


def _missing_parts(engine: OwnEngine, tier: Tier, checks: Checks) -> list[_Part]:
    parts = [] if engine.is_installed(checks) else [_program()]
    # An outdated program does not make its models useless
    missing = [item for item in _tiers_up_to(tier) if not engine.has_models(item)]
    return parts + [_MODELS[item] for item in missing]


def _describe_other_backend(config: AppConfig) -> list[str]:
    name = config.conversion.backend
    if is_present(config, name):
        return [
            f"NOT CHECKED: PDFs are converted with {name}, as configured. It is installed, but "
            "whether its AI models are here is only known when a PDF is converted."
        ]
    other = next((item for item in candidate_backends(config) if is_present(config, item)), None)
    if other is None:
        return [f"NOT READY: {not_ready_message(config)}"]
    return [f"NOT CHECKED: {name} is configured but not installed, so {other} is used instead."]


def _check_writable(folder: Path) -> None:
    """Find out now, because the background process could not even save its error there."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError as exc:
        raise UserError(
            f"The folder {folder} cannot be written, so nothing was installed. Check its "
            f"permissions, or choose another one in setup.folder. Technical detail: {exc}"
        ) from exc


def _program() -> _Part:
    return _PROGRAM_ON_MAC if sys.platform == "darwin" else _PROGRAM


def _check_disk(folder: Path, needed_mb: int) -> None:
    existing = next((path for path in (folder, *folder.parents) if path.exists()), None)
    if existing is None:
        raise UserError(
            f"The drive of {folder} does not exist or is not connected. Connect it, or choose "
            "another folder in setup.folder."
        )
    free_gb = shutil.disk_usage(existing).free / _GB
    needed_gb = needed_mb * _MB / _GB + _SPARE_DISK_GB
    if free_gb < needed_gb:
        raise UserError(
            f"There is not enough free disk space: {free_gb:.1f} GB are free and about "
            f"{needed_gb:.1f} GB are needed. Ask the user to free some space, then try again."
        )


def _check_memory(tier: Tier) -> list[str]:
    total_gb = psutil.virtual_memory().total / _GB
    memory = _MEMORY[tier]
    if total_gb < memory.minimum_gb * _MEMORY_TOLERANCE:
        smaller = " Use tier='basic' instead." if tier == Tier.STANDARD else ""
        raise UserError(
            f"This computer has {total_gb:.0f} GB of memory, and the {tier} models need at least "
            f"{memory.minimum_gb:.0f} GB.{smaller}"
        )
    if total_gb < memory.advised_gb * _MEMORY_TOLERANCE:
        return [
            f"NOTE: this computer has {total_gb:.0f} GB of memory. {memory.advised_gb:.0f} GB or "
            "more are advised, so conversions can be slow and other programs should be closed."
        ]
    return []


def _size(megabytes: int) -> str:
    return f"{megabytes} MB" if megabytes < 1000 else f"{megabytes / 1000:.1f} GB"
