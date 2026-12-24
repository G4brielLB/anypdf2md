#!/usr/bin/env python3
"""Create a native clickable macOS `AnyPDF2MD.app` bundle (Mach-O applet + custom icon)."""

from __future__ import annotations

import argparse
import plistlib
import shlex
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from anypdf2md import __version__


def _build_icns(dest_icns: Path) -> bool:
    """Generate a clean vector-style macOS .icns icon natively via Pillow."""
    size = 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = 72
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=210,
        fill=(15, 23, 42, 255),
        outline=(56, 189, 248, 255),
        width=18,
    )

    doc_left, doc_top, doc_right, doc_bottom = 250, 190, 774, 834
    draw.rounded_rectangle(
        (doc_left, doc_top, doc_right, doc_bottom),
        radius=48,
        fill=(248, 250, 252, 255),
    )

    draw.rounded_rectangle(
        (doc_left + 44, doc_top + 48, doc_right - 44, doc_top + 172),
        radius=24,
        fill=(9, 105, 218, 255),
    )

    for idx, width in enumerate((420, 360, 400, 260)):
        y = doc_top + 235 + idx * 78
        draw.rounded_rectangle(
            (doc_left + 52, y, doc_left + 52 + width, y + 34),
            radius=14,
            fill=(148, 163, 184, 255),
        )

    badge = (520, 580, 840, 840)
    draw.rounded_rectangle(
        badge,
        radius=64,
        fill=(16, 185, 129, 255),
        outline=(15, 23, 42, 255),
        width=14,
    )

    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    for candidate in (
        "/System/Library/Fonts/SFNS.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ):
        if Path(candidate).is_file():
            try:
                font = ImageFont.truetype(candidate, 132)
                break
            except Exception:
                continue
    else:
        font = ImageFont.load_default()

    draw.text((680, 710), "MD", fill=(255, 255, 255, 255), font=font, anchor="mm")

    img.save(
        dest_icns,
        format="ICNS",
        sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512), (1024, 1024)],
    )
    return dest_icns.is_file() and dest_icns.stat().st_size > 0


def _build_launch_script(project_dir: Path, port: int) -> str:
    """Build the bundled zsh launcher invoked by the AppleScript Mach-O applet."""
    resolved_dir = str(project_dir.resolve())
    return f"""#!/bin/zsh
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
PROJECT_DIR={shlex.quote(resolved_dir)}
PORT="{port}"
URL="http://127.0.0.1:$PORT"
LOG_FILE="$HOME/Library/Logs/anypdf2md-ui.log"
mkdir -p "$HOME/Library/Logs"

# Reuse running local server if already up
if curl -fsS "$URL/api/status" >/dev/null 2>&1; then
  open "$URL"
  exit 0
fi

if [ ! -d "$PROJECT_DIR" ]; then
  echo "Pasta do projeto não encontrada (SSD externo conectado?): $PROJECT_DIR" >&2
  exit 1
fi

cd "$PROJECT_DIR" || {{
  echo "Sem permissão para acessar $PROJECT_DIR." >&2
  echo "Permita Volumes Removíveis em Privacidade e Segurança > Arquivos e Pastas." >&2
  exit 1
}}

PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON_BIN" ]; then
  echo "Ambiente virtual não encontrado em $PYTHON_BIN. Rode 'uv sync --extra docling'." >&2
  exit 1
fi

# Redirect stdin/stdout/stderr (Apple TN2065) so AppleScript returns immediately
# The configuration of the project folder is only used because this app was created from it
ARGS=(ui --port {port} --no-browser)
if [ -f config.local.toml ]; then
  ARGS+=(--config config.local.toml)
fi
nohup "$PYTHON_BIN" -m anypdf2md "${{ARGS[@]}}" </dev/null >"$LOG_FILE" 2>&1 &

for _ in {{1..40}}; do
  if curl -fsS "$URL/api/status" >/dev/null 2>&1; then
    open "$URL"
    exit 0
  fi
  sleep 0.25
done

echo "O servidor local não respondeu na porta $PORT. Últimas linhas de $LOG_FILE:" >&2
tail -n 20 "$LOG_FILE" >&2
exit 1
"""


_APPLESCRIPT_SRC = """on run
    try
        set appPath to POSIX path of (path to me)
        do shell script "/bin/zsh " & quoted form of (appPath & "Contents/Resources/launch.sh")
    on error errMsg
        display alert "AnyPDF2MD não conseguiu iniciar o servidor local" message errMsg as critical
    end try
end run
"""


def create_macos_app(project_dir: Path, destination: Path, port: int = 8765) -> Path:
    """Build a native signed macOS `AnyPDF2MD.app` using `osacompile` so TCC permissions work."""
    osacompile = shutil.which("osacompile")
    if not osacompile:
        raise RuntimeError("osacompile not found (this script must be run on macOS).")

    app_dir = destination / "AnyPDF2MD.app" if destination.name != "AnyPDF2MD.app" else destination
    if app_dir.exists():
        shutil.rmtree(app_dir)
    app_dir.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(
        "w", suffix=".applescript", encoding="utf-8", delete=False
    ) as f:
        f.write(_APPLESCRIPT_SRC)
        script_path = Path(f.name)

    try:
        proc = subprocess.run(
            [osacompile, "-o", str(app_dir), str(script_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"osacompile failed: {proc.stderr or proc.stdout}")
    finally:
        script_path.unlink(missing_ok=True)

    resources_dir = app_dir / "Contents" / "Resources"
    launch_path = resources_dir / "launch.sh"
    launch_path.write_text(_build_launch_script(project_dir, port), encoding="utf-8")
    launch_path.chmod(launch_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    icns_path = resources_dir / "AppIcon.icns"
    has_icon = _build_icns(icns_path)
    default_applet_icns = resources_dir / "applet.icns"
    if has_icon and default_applet_icns.exists():
        shutil.copy2(icns_path, default_applet_icns)

    # Remove AppleScript's default Assets.car so macOS renders our custom AppIcon.icns
    if has_icon:
        (resources_dir / "Assets.car").unlink(missing_ok=True)

    plist_path = app_dir / "Contents" / "Info.plist"
    with plist_path.open("rb") as fh:
        plist_data = plistlib.load(fh)
    plist_data["CFBundleName"] = "AnyPDF2MD"
    plist_data["CFBundleDisplayName"] = "AnyPDF2MD"
    plist_data["CFBundleIdentifier"] = "local.anypdf2md.app"
    plist_data["CFBundleShortVersionString"] = __version__
    plist_data["CFBundleVersion"] = __version__
    if has_icon:
        plist_data["CFBundleIconFile"] = "AppIcon"
        plist_data.pop("CFBundleIconName", None)
    with plist_path.open("wb") as fh:
        plistlib.dump(plist_data, fh)

    codesign = shutil.which("codesign")
    if codesign:
        subprocess.run(
            [codesign, "--force", "--deep", "--sign", "-", str(app_dir)],
            capture_output=True,
            check=False,
        )

    return app_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Create clickable macOS AnyPDF2MD.app launcher.")
    parser.add_argument(
        "--dest",
        type=Path,
        default=Path.cwd(),
        help="Destination folder where AnyPDF2MD.app will be created (default: current directory).",
    )
    parser.add_argument("--port", type=int, default=8765, help="Local UI port (default: 8765).")
    args = parser.parse_args()

    project_dir = Path(__file__).resolve().parents[1]
    app_path = create_macos_app(project_dir, args.dest.expanduser(), port=args.port)
    print(f"Created {app_path}")


if __name__ == "__main__":
    main()
