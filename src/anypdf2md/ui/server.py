"""Creates and runs the local-only server of the drag-and-drop Web UI."""

from __future__ import annotations

import threading
import webbrowser
from pathlib import Path

from anypdf2md.llm import PrivacyViolationError
from anypdf2md.ui.desktop import add_local_tools_to_path
from anypdf2md.ui.handler import UiServer
from anypdf2md.ui.jobs import JobManager


def create_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    config_path: Path | None = None,
) -> UiServer:
    """Create a server bound strictly to localhost."""
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise PrivacyViolationError(
            f"Refusing to bind anypdf2md UI to non-local interface '{host}'."
        )
    html_page = (Path(__file__).resolve().parent / "index.html").read_bytes()
    return UiServer((host, port), JobManager(config_path), html_page)


def run_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    config_path: Path | None = None,
    open_browser: bool = True,
) -> None:
    """Start the local Web UI server and open it in the default browser."""
    add_local_tools_to_path()
    server = create_ui_server(host=host, port=port, config_path=config_path)
    url = f"http://{host}:{server.server_port}"
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
