"""Finds the MinerU that converts the PDFs, and tells whether it is ready to be used.

There can be two: one that the user installed, which is never changed, and one that `start_setup`
installs in a folder of its own.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import psutil
from pydantic import BaseModel, ValidationError

from anypdf2md.backends.child_env import converter_env

# The backend refuses older versions, so they do not count as installed
from anypdf2md.backends.mineru import MINIMUM_VERSION
from anypdf2md.backends.registry import create_default_registry
from anypdf2md.config.settings import AppConfig, SetupConfig
from anypdf2md.mcp_server.child_process import kill_descendants, window_flags
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.mcp_server.file_lock import is_locked

_VERSION_RE = re.compile(r"MinerU version:\s*(\d+)\.(\d+)\.(\d+)")
CONVERSION_CHECK_SECONDS = 300.0
_REPLACE_ATTEMPTS = 50
_REPLACE_INTERVAL_SECONDS = 0.1
_BACKEND = "mineru"
# MinerU and Docling then fail when a model is missing, instead of downloading it
_NO_DOWNLOADS = {
    "MINERU_MODEL_SOURCE": "local",
    "HF_HUB_OFFLINE": "1",
    "MINERU_TELEMETRY_DISABLED": "1",
}


class Tier(StrEnum):
    """Sets of models. The `flash` tier of MinerU also needs the basic ones for some pages."""

    BASIC = "basic"
    STANDARD = "standard"


class SetupState(BaseModel):
    """What the setup wrote about itself, so that every server and every restart can see it."""

    tier: Tier = Tier.BASIC
    step: str = ""
    finished: bool = False
    error: str = ""
    installed_package: str = ""
    # Models that were downloaded and verified
    ready_tiers: list[Tier] = []
    # Size of their files, to notice later that some were deleted
    models_bytes: int = 0


@dataclass(frozen=True, slots=True)
class Engine:
    """A MinerU that is ready for a tier."""

    command: str
    # Empty leaves the choice to the backend: `standard` with a GPU, `basic` without one
    tier_argument: str
    environment: dict[str, str] = field(repr=False)
    is_own: bool = False

    @property
    def tier(self) -> str:
        """The best tier whose models are installed."""
        return self.tier_argument or Tier.STANDARD

    def apply_to(self, config: AppConfig) -> None:
        config.conversion.mineru_cmd = self.command
        config.conversion.mineru_tier = self.tier_argument


class OwnEngine:
    """The MinerU of the folder in `setup.folder`."""

    def __init__(self, config: SetupConfig) -> None:
        self._config = config
        self.folder = config.resolve_folder()

    @property
    def command(self) -> Path:
        return self.folder / "bin" / ("mineru-kit.exe" if sys.platform == "win32" else "mineru-kit")

    @property
    def models_folder(self) -> Path:
        return self.folder / "mineru" / "models"

    @property
    def cache_folder(self) -> Path:
        return self.folder / "cache"

    @property
    def lock_path(self) -> Path:
        return self.folder / "setup.lock"

    @property
    def log_path(self) -> Path:
        return self.folder / "setup.log"

    @property
    def _state_path(self) -> Path:
        return self.folder / "setup.json"

    def environment(self) -> dict[str, str]:
        """Return an environment in which uv and MinerU only see this folder.

        Claude Desktop runs the server with its own UV_* folders, which must not be used, and
        MINERU_* variables belong to the MinerU of the user.
        """
        kept = {
            name: value
            for name, value in converter_env().items()
            if not name.upper().startswith(("UV", "MINERU_"))
        }
        return {
            **kept,
            **_NO_DOWNLOADS,
            "MINERU_HOME": str(self.folder / "mineru"),
            # Neither needs PyTorch, which is several times larger
            "MINERU_MODEL_SMALL_BACKEND": "onnx",
            "MINERU_MODEL_VLM_ENGINE": "llama-cpp",
            "UV_TOOL_DIR": str(self.folder / "tools"),
            "UV_TOOL_BIN_DIR": str(self.folder / "bin"),
            "UV_PYTHON_INSTALL_DIR": str(self.folder / "python"),
            "UV_CACHE_DIR": str(self.cache_folder),
            # Offices often inspect the traffic with a certificate that only the system knows
            "UV_SYSTEM_CERTS": "1",
            "UV_NATIVE_TLS": "1",
        }

    def load_state(self) -> SetupState | None:
        try:
            return SetupState.model_validate(json.loads(self._state_path.read_text("utf-8")))
        except (OSError, ValueError, ValidationError):
            return None

    def save_state(self, state: SetupState) -> None:
        text = state.model_dump_json(indent=2)
        temporary = self._state_path.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        for _ in range(_REPLACE_ATTEMPTS):
            try:
                temporary.replace(self._state_path)
                return
            except PermissionError:  # Windows refuses while another program reads it
                time.sleep(_REPLACE_INTERVAL_SECONDS)
        # An antivirus can hold it for long. Writing in place is often still allowed
        self._state_path.write_text(text, encoding="utf-8")

    def is_being_set_up(self) -> bool:
        return is_locked(self.lock_path)

    def models_bytes(self) -> int:
        """Include the partial files of a download in progress."""
        total = 0
        for path in self.models_folder.rglob("*"):
            try:
                total += path.stat().st_size if path.is_file() else 0
            except OSError:
                continue  # It was renamed when its download ended
        return total

    def is_installed(self, checks: Checks) -> bool:
        """Tell whether the configured package is installed and starts."""
        state = self.load_state()
        return (
            state is not None
            and state.installed_package == self._config.mineru_package
            and checks.is_supported(str(self.command), self.environment())
        )

    def has_models(self, tier: Tier) -> bool:
        """Answer fast, from the size of the files that the setup verified."""
        state = self.load_state()
        return (
            state is not None
            and tier in state.ready_tiers
            and self.command.is_file()
            and 0 < state.models_bytes <= self.models_bytes()
        )

    def is_ready(self, tier: Tier, checks: Checks, *, thorough: bool) -> bool:
        """`thorough` reads every model file again, which takes seconds."""
        return (
            self.has_models(tier)
            and checks.is_supported(str(self.command), self.environment())
            and (not thorough or checks.is_verified(str(self.command), tier, self.environment()))
        )


class CheckTimeoutError(UserError):
    """The computer was too slow to tell whether MinerU is ready."""


class Checks:
    """Runs MinerU to ask about itself, with one time limit for all the questions together."""

    def __init__(self, seconds: float) -> None:
        self._seconds = seconds
        self._deadline = time.monotonic() + seconds
        self._answers: dict[tuple[str, ...], str | None] = {}

    def is_supported(self, command: str, environment: Mapping[str, str]) -> bool:
        match = _VERSION_RE.search(self._ask([command, "--version"], environment) or "")
        if match is None:
            return False
        return (int(match[1]), int(match[2]), int(match[3])) >= MINIMUM_VERSION

    def is_verified(self, command: str, tier: Tier, environment: Mapping[str, str]) -> bool:
        question = [command, "models", "verify", "--tier", tier]
        return self._ask(question, environment) is not None

    def _ask(self, command: list[str], environment: Mapping[str, str]) -> str | None:
        key = tuple(command)
        if key not in self._answers:
            self._answers[key] = self._run(command, environment)
        return self._answers[key]

    def _run(self, command: list[str], environment: Mapping[str, str]) -> str | None:
        """Return the output, or nothing when the command failed."""
        # A file, because a program that survives its parent keeps a pipe open
        with tempfile.TemporaryFile() as output:
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    env=dict(environment),
                    creationflags=window_flags(),
                )
            except OSError:
                return None
            try:
                process.wait(timeout=max(self._deadline - time.monotonic(), 0))
            except subprocess.TimeoutExpired:
                with suppress(psutil.Error):
                    kill_descendants(psutil.Process(process.pid))
                process.kill()
                process.wait()
                raise CheckTimeoutError(
                    f"MinerU did not answer in {self._seconds:.0f} seconds, so it is not known "
                    "whether it is ready. The first answer after turning the computer on is the "
                    "slowest: try again in a minute."
                ) from None
            if process.returncode != 0:
                return None
            output.seek(0)
            return output.read().decode("utf-8", errors="replace")


def uses_mineru(config: AppConfig) -> bool:
    return _is_mineru(config.conversion.backend)


def _is_mineru(backend: str) -> bool:
    return backend.strip().lower() == _BACKEND


def find_engine(config: AppConfig, checks: Checks, *, thorough: bool = False) -> Engine | None:
    """Return a MinerU with verified models: the one of the user when it is good, or ours."""
    own = OwnEngine(config.setup)
    command = user_command(config)
    if command == str(own.command):
        command = None
    environment = {**converter_env(), **_NO_DOWNLOADS}
    if command is not None and not checks.is_supported(command, environment):
        command = None
    configured = config.conversion.mineru_tier.strip()
    for tier in tiers_for(config):
        if command is not None and checks.is_verified(command, tier, environment):
            argument = configured or ("" if tier == Tier.STANDARD else tier.value)
            return Engine(command, argument, environment)
        if own.is_ready(tier, checks, thorough=thorough):
            return Engine(str(own.command), configured or tier.value, own.environment(), True)
    return None


def tiers_for(config: AppConfig) -> list[Tier]:
    """Return the sets of models that are good for the configuration, the best one first."""
    match config.conversion.mineru_tier.strip():
        case "":
            return [Tier.STANDARD, Tier.BASIC]
        case "flash" | Tier.BASIC:
            return [Tier.BASIC]
        case _:
            return [Tier.STANDARD]


def user_command(config: AppConfig) -> str | None:
    """Return the MinerU that the user installed, which can still lack its models."""
    command = config.conversion.mineru_cmd.strip() or "mineru-kit"
    found = shutil.which(command)
    if found:
        return found
    path = Path(command).expanduser()
    return str(path) if path.is_absolute() and path.is_file() else None


def is_present(config: AppConfig, backend: str) -> bool:
    """Answer fast, without running anything: only the conversion checks the user's models."""
    if not _is_mineru(backend):
        registry = create_default_registry()
        return backend.lower() in registry.list_names() and registry.is_available(
            backend, config.conversion
        )
    own = OwnEngine(config.setup)
    return user_command(config) is not None or any(map(own.has_models, tiers_for(config)))


def candidate_backends(config: AppConfig) -> list[str]:
    """Return the configured backend, and then those that can replace it."""
    names = [config.conversion.backend, *config.conversion.fallback_backends]
    return list(dict.fromkeys(name.strip().lower() for name in names))


def may_be_ready(config: AppConfig) -> bool:
    return any(is_present(config, backend) for backend in candidate_backends(config))


def prepare_conversion(config: AppConfig, environment: dict[str, str] | None = None) -> list[str]:
    """Choose the backend of a conversion that never downloads, and return notes about it.

    It changes the environment of this process, which the converters inherit.
    """
    target = os.environ if environment is None else environment
    target.update(_NO_DOWNLOADS)
    configured = config.conversion.backend.strip().lower()
    for backend in candidate_backends(config):
        if _is_mineru(backend):
            engine = find_engine(config, Checks(CONVERSION_CHECK_SECONDS))
            if engine is None:
                continue
            if engine.is_own:
                # What was removed from this environment must not come back with `os.environ`
                for name in set(target) - set(engine.environment):
                    del target[name]
            target.update(engine.environment)
            engine.apply_to(config)
        elif not is_present(config, backend):
            continue
        notes = [] if backend == configured else [f"{configured} is not ready: {backend} was used."]
        if backend == "marker":
            notes.append("Marker can download its own AI models the first time that it runs.")
        config.conversion.backend = backend
        config.conversion.fallback_backends = []
        return notes
    raise UserError(not_ready_message(config))


def upgraded_tier(config: AppConfig, saved_settings: object) -> bool:
    """Tell whether a document was made with basic models and the standard ones are here now."""
    tier = saved_settings.get("mineru_tier") if isinstance(saved_settings, dict) else None
    return tier == Tier.BASIC and OwnEngine(config.setup).has_models(Tier.STANDARD)


def fallback_backend(config: AppConfig) -> str | None:
    """Return what replaces MinerU while it is not ready."""
    others = (name for name in candidate_backends(config) if not _is_mineru(name))
    return next((name for name in others if is_present(config, name)), None)


def not_ready_message(config: AppConfig) -> str:
    if not uses_mineru(config):
        return (
            f"The configuration uses {config.conversion.backend}, which is not installed, and "
            "nothing can replace it. Nothing was downloaded. Install it, or remove "
            "conversion.backend from the configuration file to use MinerU."
        )
    own = OwnEngine(config.setup)
    if own.is_being_set_up():
        return (
            "The program that reads the PDFs is still being prepared. get_status shows the "
            "progress. Convert the PDF when it is ready."
        )
    has_some = user_command(config) is not None or own.command.is_file()
    missing = (
        "The program that reads the PDFs (MinerU) is installed, but its AI models are missing or "
        "it is too old."
        if has_some
        else "The program that reads the PDFs (MinerU) and its AI models are not on this computer "
        "yet."
    )
    return (
        f"{missing} Nothing was downloaded. Call start_setup to see what it needs, then ask the "
        "user for permission. It is done only once."
    )
