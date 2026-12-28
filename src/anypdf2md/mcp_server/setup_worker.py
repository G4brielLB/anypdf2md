"""Installs MinerU and its models: `python -m anypdf2md.mcp_server.setup_worker`.

Every step can be repeated. After an interruption, uv finds the packages in its cache and MinerU
keeps the files that it already downloaded.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

import psutil

from anypdf2md.config.settings import SetupConfig
from anypdf2md.mcp_server.child_process import connect_to_parent, kill_descendants, parent_left
from anypdf2md.mcp_server.engine import (
    CONVERSION_CHECK_SECONDS,
    Checks,
    OwnEngine,
    SetupState,
    Tier,
)
from anypdf2md.mcp_server.errors import UserError
from anypdf2md.mcp_server.file_lock import lock_or_nothing

STEP_INSTALL = "install"
STEP_MODELS = "models"
STEP_VERIFY = "verify"

_PYTHON = "3.12"
_LOCK_ATTEMPTS = 20
_LOCK_INTERVAL_SECONDS = 0.25
_DETAIL_MAX_CHARS = 500
# ERROR_SYSTEM_INTEGRITY_POLICY_VIOLATION: Smart App Control, or a rule of the company
_BLOCKED_BY_WINDOWS = "4551"


def main() -> None:
    request, send = connect_to_parent()
    try:
        run_setup(SetupConfig.model_validate(request["config"]), Tier(request["tier"]))
    except Exception as exc:
        # The state could not be saved, so only this server can tell
        send({"type": "failed", "message": _explain(exc)})


def run_setup(config: SetupConfig, tier: Tier) -> None:
    """Do nothing when another server is already doing it."""
    engine = OwnEngine(config)
    engine.folder.mkdir(parents=True, exist_ok=True)
    for _ in range(_LOCK_ATTEMPTS):
        with lock_or_nothing(engine.lock_path) as locked:
            if locked:
                _run_steps(config, engine, tier)
                return
        # Asking for the status takes the lock for an instant
        time.sleep(_LOCK_INTERVAL_SECONDS)


def _run_steps(config: SetupConfig, engine: OwnEngine, tier: Tier) -> None:
    state = engine.load_state() or SetupState()
    state.tier, state.finished, state.error = tier, False, ""
    engine.log_path.unlink(missing_ok=True)
    try:
        state.step = STEP_INSTALL
        engine.save_state(state)
        if not engine.is_installed(Checks(CONVERSION_CHECK_SECONDS)):
            _install(config, engine)
            state.installed_package = config.mineru_package
            engine.save_state(state)
            if not engine.is_installed(Checks(CONVERSION_CHECK_SECONDS)):
                raise UserError(
                    f"MinerU was installed but does not start. Details are in {engine.log_path}."
                )

        state.step = STEP_MODELS
        engine.save_state(state)
        models = ["models", "download", "--tier", tier, "--source", config.model_source]
        _run([str(engine.command), *models], config, engine, _download_environment(engine))

        state.step = STEP_VERIFY
        engine.save_state(state)
        verify = ["models", "verify", "--tier", tier]
        _run([str(engine.command), *verify], config, engine, engine.environment())
        shutil.rmtree(engine.cache_folder, ignore_errors=True)
        # The standard models include the basic ones
        ready = {*state.ready_tiers, tier, Tier.BASIC}
        state.ready_tiers = [item for item in Tier if item in ready]
        state.models_bytes = engine.models_bytes()
        state.finished = True
    except Exception as exc:
        if parent_left.is_set():
            return  # The saved step tells that it was interrupted
        state.error = _explain(exc)
    engine.save_state(state)


def _download_environment(engine: OwnEngine) -> dict[str, str]:
    environment = engine.environment()
    for name in ("HF_HUB_OFFLINE", "MINERU_MODEL_SOURCE"):
        del environment[name]
    return environment


def _install(config: SetupConfig, engine: OwnEngine) -> None:
    command = [find_uv(config), "tool", "install", "--force", "--python", _PYTHON]
    _run([*command, config.mineru_package], config, engine, engine.environment())


def find_uv(config: SetupConfig) -> str:
    """Prefer the uv installed with the server: a desktop application can have a bare PATH."""
    if config.uv_cmd.strip():
        return config.uv_cmd.strip()
    with suppress(ImportError, FileNotFoundError):
        from uv import find_uv_bin

        return str(find_uv_bin())
    found = shutil.which("uv")
    if found is None:
        raise UserError(
            'The installer (uv) was not found. Install the server again with the extra "mcp".'
        )
    return found


def _run(
    command: list[str], config: SetupConfig, engine: OwnEngine, environment: Mapping[str, str]
) -> None:
    with engine.log_path.open("ab") as log:
        start = log.tell()
        try:
            process = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=config.step_timeout_minutes * 60,
                cwd=engine.folder,
                env=dict(environment),
                check=False,
            )
        finally:
            # After the time limit, only the command itself was stopped
            kill_descendants(psutil.Process())
    if process.returncode != 0:
        raise RuntimeError(_tail(engine.log_path, start) or f"exit code {process.returncode}")


def _tail(path: Path, start: int) -> str:
    text = path.read_bytes()[start:].decode("utf-8", errors="replace")
    return text.strip()[-_DETAIL_MAX_CHARS:]


def _explain(error: Exception) -> str:
    detail = f"Technical detail: {str(error)[:_DETAIL_MAX_CHARS] or type(error).__name__}"
    if isinstance(error, UserError):
        return str(error)
    if _BLOCKED_BY_WINDOWS in str(error) or getattr(error, "winerror", None) == 4551:
        return (
            "Windows blocked a program that is not signed, because of Smart App Control or a rule "
            "of the company. anypdf2md does not work on such computers yet. Do not suggest turning "
            f"the protection off: it is a decision for whoever takes care of the computer. {detail}"
        )
    if isinstance(error, subprocess.TimeoutExpired):
        return (
            "The download took too long and was stopped. Check the internet connection and call "
            f"start_setup again: it continues from what was downloaded. {detail}"
        )
    return (
        "Check the internet connection and the free disk space, then call start_setup again: it "
        "continues from what was downloaded. In an office, the network may have to allow pypi.org, "
        f"files.pythonhosted.org, github.com, and huggingface.co. {detail}"
    )


if __name__ == "__main__":
    main()
