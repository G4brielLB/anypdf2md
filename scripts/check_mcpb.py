"""Start a bundle like Claude Desktop does, list its tools, and call `get_status`.

It uses the uv version that Claude Desktop downloads, a user folder with spaces and accents, and an
environment where the Python and the uv of this computer are not visible.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import anyio
from mcp import Client, StdioServerParameters
from mcp.types import TextContent

# Version and hashes in the code of Claude Desktop 20.3155.1
_UV_VERSION = "0.9.7"
_UV_FILES = {
    ("win32", "amd64"): (
        "uv-x86_64-pc-windows-msvc.zip",
        "5d250c32d3604e28dbe18dc65c668ff628c53e00dde2c642576e831e4a60da64",
    ),
    ("win32", "arm64"): (
        "uv-aarch64-pc-windows-msvc.zip",
        "4482ad2544544e1966b6d933d38e27368ce0307739d293322c10459f698a1629",
    ),
    ("darwin", "arm64"): (
        "uv-aarch64-apple-darwin.tar.gz",
        "35572b9619fc14d67fc1cd72582c3cfc5c9c66d97f310192e04f26fb3fe96005",
    ),
    ("darwin", "x86_64"): (
        "uv-x86_64-apple-darwin.tar.gz",
        "41946d87e1576c297d6d3cca88b089b6942b8777a5a25e70de1ef8c57b94b9cf",
    ),
}
_INHERITED = ("SYSTEMROOT", "SYSTEMDRIVE", "PROGRAMFILES", "PROCESSOR_ARCHITECTURE")
_START_LIMIT_SECONDS = 600


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("bundle", type=Path)
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="anypdf2md_", ignore_cleanup_errors=True) as tmp_dir:
        home = Path(tmp_dir).resolve() / "João da Conceição"
        extension = home / "Claude Extensions" / "local.mcpb.anypdf2md"
        extension.mkdir(parents=True)
        with zipfile.ZipFile(arguments.bundle) as archive:
            archive.extractall(extension)
        manifest = json.loads((extension / "manifest.json").read_text(encoding="utf-8"))
        parameters = server_parameters(manifest, extension, home, _download_uv(home / "uv"))
        anyio.run(_check, parameters, manifest, home)


def server_parameters(
    manifest: Mapping[str, Any], extension: Path, home: Path, uv: Path
) -> StdioServerParameters:
    """Fill the placeholders like Claude Desktop, when the user did not change any setting."""
    values = {"__dirname": str(extension)}
    for name, option in manifest["user_config"].items():
        if "default" in option:
            default = option["default"]
            text = str(default).lower() if isinstance(default, bool) else str(default)
            values[f"user_config.{name}"] = text

    def fill(text: str) -> str:
        for name, value in values.items():
            text = text.replace(f"${{{name}}}", value)
        return text

    config = manifest["server"]["mcp_config"]
    return StdioServerParameters(
        command=str(uv),
        args=[fill(item) for item in config["args"]],
        env={
            **_bare_environment(home),
            "UV_CACHE_DIR": str(home / "uv-runtime" / "cache"),
            "UV_PYTHON_INSTALL_DIR": str(home / "uv-runtime" / "python"),
            "UV_PYTHON_PREFERENCE": "only-managed",
            "UV_LINK_MODE": "copy",
            **{name: fill(value) for name, value in config["env"].items()},
        },
        cwd=str(extension),
    )


def _bare_environment(home: Path) -> dict[str, str]:
    temporary = home / "Temp"
    temporary.mkdir(parents=True, exist_ok=True)
    environment = {name: os.environ[name] for name in _INHERITED if name in os.environ}
    if sys.platform == "win32":
        environment |= {
            "PATH": str(Path(os.environ["SYSTEMROOT"]) / "System32"),
            "USERPROFILE": str(home),
            "APPDATA": str(home / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "TEMP": str(temporary),
            "TMP": str(temporary),
        }
    else:
        environment |= {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(temporary)}
    return environment


def _download_uv(folder: Path) -> Path:
    name, expected = _UV_FILES[sys.platform, platform.machine().lower()]
    url = f"https://github.com/astral-sh/uv/releases/download/{_UV_VERSION}/{name}"
    with urllib.request.urlopen(url, timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise SystemExit(f"Wrong SHA-256: {url}")
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(folder)
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            archive.extractall(folder, filter="data")
    return next(path for path in folder.rglob("uv*") if path.name in {"uv", "uv.exe"})


async def _check(
    parameters: StdioServerParameters, manifest: Mapping[str, Any], home: Path
) -> None:
    started = time.monotonic()
    with anyio.fail_after(_START_LIMIT_SECONDS):
        async with Client(parameters) as client:
            tools = [tool.name for tool in (await client.list_tools()).tools]
            print(f"Started in {time.monotonic() - started:.1f} seconds. Tools: {', '.join(tools)}")
            result = await client.call_tool("get_status", {})
    status = "\n".join(item.text for item in result.content if isinstance(item, TextContent))
    print(status)
    expected = {
        "the tools of the manifest": tools == [tool["name"] for tool in manifest["tools"]],
        "a status without errors": not result.is_error,
        "the version of the manifest": f"anypdf2md {manifest['version']}" in status,
        "a folder inside the user folder": str(home / "anypdf2md") in status,
    }
    missing = [name for name, found in expected.items() if not found]
    if missing:
        raise SystemExit(f"The bundle did not give {', '.join(missing)}.")


if __name__ == "__main__":
    main()
