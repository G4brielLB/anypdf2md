"""Turns the path that a person pasted, or a client sent, into a PDF that can be converted."""

from __future__ import annotations

import difflib
import re
import sys
import unicodedata
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit

from anypdf2md.mcp_server.errors import UserError

_IS_WINDOWS = sys.platform == "win32"
_QUOTES = "\"'`“”\u2018\u2019«»"
_HEADER_SEARCH_BYTES = 1024
_MAX_WINDOWS_PATH = 259
_HOW_TO_COPY = (
    "Ask the user for the full path of the file. On Windows: right-click the file and choose "
    "'Copy as path'. On a Mac: right-click it, hold the Option key, and choose 'Copy as Pathname'. "
    "'~' can be used for the user's home folder, as in ~/Downloads/file.pdf."
)


def resolve_pdf(raw: str, *, allow_network: bool = False) -> Path:
    """Return the real path of an existing PDF, or explain what is wrong with it."""
    text = clean_path(raw)
    if not text:
        raise UserError(f"The file path is empty. {_HOW_TO_COPY}")
    _refuse_network(text, allow_network)
    try:
        path = Path(text).expanduser()
        if not path.is_absolute():
            raise UserError(f"'{text}' is not a full path. {_HOW_TO_COPY}")
        if not path.exists() and "\\ " in text and not _IS_WINDOWS:
            path = Path(re.sub(r"\\(.)", r"\1", text)).expanduser()  # Dragged into a terminal
        visible = "".join(char for char in str(path) if unicodedata.category(char) != "Cf")
        if visible != str(path) and not path.exists():
            _refuse_network(visible, allow_network)
            path = Path(visible)
        resolved = _resolve(path)
        # A link can lead to a file of another type, or to another computer
        _refuse_network(
            str(resolved), allow_network or is_on_mapped_drive(str(path), str(resolved))
        )
        if path.suffix.lower() != ".pdf" or resolved.suffix.lower() != ".pdf":
            raise UserError("Only PDF files can be converted. The file name must end in .pdf.")
        if not resolved.is_file():
            if _IS_WINDOWS and len(str(path)) > _MAX_WINDOWS_PATH:
                raise UserError(
                    f"The path of this file has {len(str(path))} characters, too many for Windows. "
                    "Ask the user to copy it to a folder with a shorter path, such as Documents."
                )
            raise UserError(f"There is no file at '{path}'.{_similar(path)} {_HOW_TO_COPY}")
        with resolved.open("rb") as file:
            header = file.read(_HEADER_SEARCH_BYTES)
    except (OSError, ValueError, RuntimeError) as exc:
        raise UserError(
            f"The file '{text}' could not be opened ({exc}). Check that it is not open in another "
            "program and that it was fully downloaded, or copy it to another folder and try again."
        ) from exc
    if b"%PDF-" not in header:
        raise UserError(
            f"'{resolved.name}' has a PDF name, but its content is not a PDF. It may be damaged or "
            "not fully downloaded. Ask the user to open it in a PDF reader and save a new copy."
        )
    return resolved


def clean_path(raw: str, *, windows: bool = _IS_WINDOWS) -> str:
    """Remove quotes and invisible characters, and decode a `file://` address."""
    # Windows adds an invisible direction mark when a path is copied from the properties window
    # but some names have invisible characters of their own, such as an emoji made of two
    text = "".join(char for char in raw if unicodedata.category(char) != "Cc")
    text = _strip_edges(text)
    if not text.lower().startswith("file:"):
        return text
    parts = urlsplit(text.replace("\\", "/").replace("#", "%23").replace("?", "%3F"))
    path = unquote(parts.path)
    host = "" if parts.netloc.lower() == "localhost" else unquote(parts.netloc)
    if re.fullmatch(r"[A-Za-z]:", host):  # file://C:/folder, with a slash missing
        return f"{host}{path}"
    if host:
        return f"//{host}{path}"
    if windows and re.match(r"/[A-Za-z][:|]", path):
        return f"{path[1]}:{path[3:]}"
    return path


def _strip_edges(text: str) -> str:
    start, end = 0, len(text)
    while start < end and _is_wrapping(text[start]):
        start += 1
    while end > start and _is_wrapping(text[end - 1]):
        end -= 1
    return text[start:end]


def _is_wrapping(char: str) -> bool:
    return char.isspace() or char in _QUOTES or unicodedata.category(char) == "Cf"


def _resolve(path: Path) -> Path:
    return path.resolve()


def is_on_mapped_drive(typed: str, resolved: str) -> bool:
    """Tell whether a file is in the network folder that Windows shows as a drive, such as Z:.

    The user connected that drive, so opening it sends nothing to a new computer.
    """
    drive = PureWindowsPath(typed).drive
    if not re.fullmatch(r"[A-Za-z]:", drive):
        return False
    root = PureWindowsPath(str(_resolve(Path(f"{drive}\\"))))
    return root.drive.startswith("\\\\") and PureWindowsPath(resolved).is_relative_to(root)


def _refuse_network(text: str, allowed: bool) -> None:
    """Opening `\\\\server\\file` sends the Windows password hash of the user to that server."""
    if not allowed and re.match(r"[\\/]{2}", text):
        raise UserError(
            "For safety, files on another computer are not opened by their network address. Ask "
            "the user to copy the PDF to this computer, or to use the drive letter of the network "
            "folder, such as Z:. The setting mcp.allow_network_paths turns this protection off."
        )


def _similar(path: Path) -> str:
    """Suggest PDFs of the same folder, since accents and spaces are often typed differently."""
    try:
        names = {_plain(item.name): item.name for item in path.parent.glob("*.[pP][dD][fF]")}
    except OSError:
        return ""
    close = difflib.get_close_matches(_plain(path.name), names, n=3, cutoff=0.8)
    if not close:
        return ""
    return f" Similar files in that folder: {', '.join(repr(names[key]) for key in close)}."


def _plain(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name).casefold()
    return "".join(char for char in decomposed if char.isalnum() or char == ".")
