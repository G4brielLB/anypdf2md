"""The Claude Desktop bundle must describe the server that it starts."""

from __future__ import annotations

import importlib.util
import json
import re
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import anyio
import pytest
from mcp import Client
from PIL import Image

from anypdf2md import __version__
from anypdf2md.config.settings import AppConfig, DocumentType
from anypdf2md.mcp_server import environment
from anypdf2md.mcp_server.server import create_server

_ROOT = Path(__file__).resolve().parents[2]
_VERSIONS = ["mcp==2.4.1", "pywin32==312 ; sys_platform == 'win32'"]
_MIN_ICON_SIDE = 256


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, _ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    folder = tmp_path / "bundle"
    _script("build_mcpb").write_sources(folder, _VERSIONS, wheel_name=None)
    return folder


def _manifest(bundle: Path) -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    return manifest


def test_manifest_has_the_tools_of_the_server(bundle: Path) -> None:
    async def names() -> list[str]:
        async with Client(create_server(AppConfig)) as client:
            return [tool.name for tool in (await client.list_tools()).tools]

    assert [tool["name"] for tool in _manifest(bundle)["tools"]] == anyio.run(names)


def test_every_version_comes_from_the_package(bundle: Path) -> None:
    project = tomllib.loads((bundle / "pyproject.toml").read_text(encoding="utf-8"))

    assert _manifest(bundle)["version"] == __version__
    assert project["project"]["version"] == __version__
    assert project["project"]["dependencies"] == [f"anypdf2md[mcp]=={__version__}"]
    assert project["tool"]["uv"]["constraint-dependencies"] == _VERSIONS
    assert "sources" not in project["tool"]["uv"]


def test_local_wheel_replaces_the_published_package(tmp_path: Path) -> None:
    _script("build_mcpb").write_sources(tmp_path, _VERSIONS, wheel_name="anypdf2md-1.whl")

    project = tomllib.loads((tmp_path / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["tool"]["uv"]["sources"] == {"anypdf2md": {"path": "wheels/anypdf2md-1.whl"}}


def test_every_setting_reaches_a_variable_of_the_server(bundle: Path) -> None:
    manifest = _manifest(bundle)
    variables = manifest["server"]["mcp_config"]["env"]
    known = {
        environment.OUTPUT_DIR,
        environment.ENGINE_DIR,
        environment.GENERAL_DOCUMENTS,
        environment.FETCH_DOI,
    }

    assert set(variables) == known | {"PYTHONUTF8"}
    used = re.findall(r"\$\{user_config\.(\w+)\}", json.dumps(variables))
    assert sorted(used) == sorted(manifest["user_config"])


def test_untouched_settings_keep_the_defaults_of_the_server(bundle: Path, tmp_path: Path) -> None:
    """Folders left empty arrive as placeholders, and switches with the default of the manifest."""
    parameters = _script("check_mcpb").server_parameters(
        _manifest(bundle), bundle, tmp_path, Path("uv")
    )
    config = AppConfig()

    environment.apply_environment(config, parameters.env or {})

    assert config == AppConfig()
    assert config.mcp.document_type == DocumentType.GENERAL
    assert str(bundle) in parameters.args


def test_files_named_in_the_manifest_exist(bundle: Path) -> None:
    manifest = _manifest(bundle)

    assert (bundle / manifest["server"]["entry_point"]).is_file()
    assert manifest["server"]["entry_point"] in manifest["server"]["mcp_config"]["args"]
    assert (bundle / "LICENSE").read_text(encoding="utf-8").lstrip().startswith("GNU AFFERO")
    with Image.open(bundle / manifest["icon"]) as icon:
        assert icon.width == icon.height >= _MIN_ICON_SIDE


def test_same_sources_give_the_same_bundle(bundle: Path, tmp_path: Path) -> None:
    build = _script("build_mcpb")

    build._zip(bundle, tmp_path / "first.mcpb")
    build._zip(bundle, tmp_path / "second.mcpb")

    assert (tmp_path / "first.mcpb").read_bytes() == (tmp_path / "second.mcpb").read_bytes()
