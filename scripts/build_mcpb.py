"""Build `anypdf2md-<version>.mcpb`, the bundle that installs the MCP server in Claude Desktop.

The bundle has no Python packages: Claude Desktop downloads them, with the versions and hashes of
its `uv.lock`. That file is made here from the versions of the project's own lock, so the bundle
always runs what the tests ran.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
import tomllib
import zipfile
from pathlib import Path
from typing import Any

from anypdf2md import __version__

_ROOT = Path(__file__).resolve().parents[1]
_SOURCE = _ROOT / "packaging" / "mcpb"
_PYTHON = "3.12"
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)
_FILE_MODE = 0o100644
_PLAIN_VERSIONS = ("--no-emit-project", "--no-hashes", "--no-annotate", "--no-header")


def build(output_dir: Path, *, local_wheel: bool) -> Path:
    """Return the path of the new bundle, which has its SHA-256 in a file next to it."""
    with tempfile.TemporaryDirectory(prefix="anypdf2md_mcpb_") as tmp_dir:
        folder = Path(tmp_dir) / "bundle"
        wheel = _build_wheel(folder / "wheels") if local_wheel else None
        write_sources(folder, locked_versions(), wheel_name=wheel.name if wheel else None)
        # A version published minutes ago is not in the package list that uv keeps in its cache
        refresh = ["--refresh-package", "anypdf2md"]
        _run(["uv", "lock", "--no-config", *refresh, "--directory", str(folder)])
        _check_lock(folder / "uv.lock")
        output_dir.mkdir(parents=True, exist_ok=True)
        # A bundle for tests must not be mistaken for the published one
        suffix = "-local" if local_wheel else ""
        bundle = output_dir / f"anypdf2md-{__version__}{suffix}.mcpb"
        _zip(folder, bundle)
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    checksum = bundle.with_name(f"{bundle.name}.sha256")
    checksum.write_text(f"{digest}  {bundle.name}\n", encoding="utf-8", newline="\n")
    return bundle


def write_sources(folder: Path, versions: list[str], *, wheel_name: str | None) -> None:
    """Write every file of the bundle except its lock and its wheel."""
    shutil.copytree(
        _SOURCE, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", ".*")
    )
    shutil.copy(_ROOT / "LICENSE", folder / "LICENSE")
    manifest: dict[str, Any] = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["version"] = __version__
    _write(folder / "manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    _write(folder / ".python-version", f"{_PYTHON}\n")
    _write(folder / "pyproject.toml", _pyproject(versions, wheel_name))


def locked_versions() -> list[str]:
    """Return the versions of the project's lock that the server needs."""
    exported = _run(
        ["uv", "export", "--frozen", "--project", str(_ROOT), "--extra", "mcp", *_PLAIN_VERSIONS]
    )
    return exported.splitlines()


def _pyproject(versions: list[str], wheel_name: str | None) -> str:
    # A list of strings in JSON is also valid TOML
    lines = [
        "[project]",
        'name = "anypdf2md-bundle"',
        f'version = "{__version__}"',
        f'requires-python = "=={_PYTHON}.*"',
        f'dependencies = ["anypdf2md[mcp]=={__version__}"]',
        "",
        "[tool.uv]",
        "package = false",
        "environments = [\"sys_platform == 'win32'\", \"sys_platform == 'darwin'\"]",
        f"constraint-dependencies = {json.dumps(versions, indent=4)}",
    ]
    if wheel_name:
        lines += ["", "[tool.uv.sources]", f'anypdf2md = {{ path = "wheels/{wheel_name}" }}']
    return "\n".join(lines) + "\n"


def _check_lock(lock: Path) -> None:
    """uv only warns when the chosen version has no MCP server, and the bundle would not start."""
    packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    if "mcp" not in {package["name"] for package in packages}:
        raise SystemExit(
            f"anypdf2md {__version__} on PyPI has no MCP server. Use --local-wheel to test."
        )


def _build_wheel(folder: Path) -> Path:
    _run(["uv", "build", "--wheel", "--no-create-gitignore", "--out-dir", str(folder), str(_ROOT)])
    return next(folder.glob("*.whl"))


def _zip(folder: Path, bundle: Path) -> None:
    """Fixed dates and order, so the same sources always give the same SHA-256."""
    with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(item for item in folder.rglob("*") if item.is_file()):
            entry = zipfile.ZipInfo(path.relative_to(folder).as_posix(), _ZIP_DATE)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.create_system = 3
            entry.external_attr = _FILE_MODE << 16
            archive.writestr(entry, path.read_bytes())


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def _run(command: list[str]) -> str:
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--output", type=Path, default=_ROOT / "dist", help="default: dist/")
    parser.add_argument(
        "--local-wheel",
        action="store_true",
        help="put this code in the bundle, to test it before the version is on PyPI",
    )
    arguments = parser.parse_args()
    print(build(arguments.output, local_wheel=arguments.local_wheel))


if __name__ == "__main__":
    main()
