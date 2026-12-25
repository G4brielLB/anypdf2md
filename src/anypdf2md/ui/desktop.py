"""Integration with the user's desktop: folder picker, file manager, and tool lookup."""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path


def is_macos() -> bool:
    return platform.system() == "Darwin"


def pick_folder(initial_dir: str = "") -> str:
    """Open native macOS Finder folder chooser dialog via AppleScript."""
    if not is_macos():
        return ""
    prompt = "Escolha a pasta de saída para os artigos convertidos"
    chooser = f'choose folder with prompt "{prompt}"'
    arguments: list[str] = []
    if initial_dir and Path(initial_dir).expanduser().is_dir():
        # Passed as argv, never interpolated into the script source
        arguments = [str(Path(initial_dir).expanduser().resolve())]
        chooser += " default location (POSIX file (item 1 of argv))"
    script = f"on run argv\nreturn POSIX path of ({chooser})\nend run"
    proc = subprocess.run(
        ["osascript", "-e", script, *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip().rstrip("/")


def open_path(target: str, *, reveal: bool) -> bool:
    """Open a file, or show it in the file manager. Returns False when it could not start."""
    command: str | list[str]
    if is_macos():
        command = ["open", "-R", target] if reveal else ["open", target]
    elif platform.system() == "Windows":
        # Explorer needs the quotes only around the path, which cannot contain quotes itself
        path = str(Path(target)).replace('"', "")
        command = f'explorer /select,"{path}"' if reveal else ["explorer", path]
    else:
        command = ["xdg-open", str(Path(target).parent) if reveal else target]
    try:
        subprocess.Popen(command)
    except OSError:
        return False
    return True


def add_local_tools_to_path() -> None:
    """Make tools such as mineru-kit visible when launched from an .app, which has a bare PATH."""
    current_path = os.environ.get("PATH", "")
    candidates = [str(Path.home() / ".local" / "bin")]
    if is_macos():
        candidates.append("/opt/homebrew/bin")
    extras = [path for path in candidates if path not in current_path.split(os.pathsep)]
    if extras:
        os.environ["PATH"] = os.pathsep.join([*extras, current_path])
