#!/usr/bin/env python3
"""Create a clickable macOS `AnyPDF2MD.app` launcher with a custom icon (no terminal needed)."""

from __future__ import annotations

import argparse
import shutil
import stat
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _build_icns(dest_icns: Path) -> bool:
    """Generate a clean vector-style macOS .icns icon natively via Pillow."""
    size = 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded macOS squircle-like background
    pad = 72
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=210,
        fill=(15, 23, 42, 255),
        outline=(56, 189, 248, 255),
        width=18,
    )

    # Stylized document sheet
    doc_left, doc_top, doc_right, doc_bottom = 250, 190, 774, 834
    draw.rounded_rectangle(
        (doc_left, doc_top, doc_right, doc_bottom),
        radius=48,
        fill=(248, 250, 252, 255),
    )

    # Accent header bar inside sheet
    draw.rounded_rectangle(
        (doc_left + 44, doc_top + 48, doc_right - 44, doc_top + 172),
        radius=24,
        fill=(9, 105, 218, 255),
    )

    # Markdown lines motif
    for idx, width in enumerate((420, 360, 400, 260)):
        y = doc_top + 235 + idx * 78
        draw.rounded_rectangle(
            (doc_left + 52, y, doc_left + 52 + width, y + 34),
            radius=14,
            fill=(148, 163, 184, 255),
        )

    # Crisp "MD" badge at bottom-right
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


def create_macos_app(project_dir: Path, destination: Path, port: int = 8765) -> Path:
    """Build a self-contained clickable `AnyPDF2MD.app` bundle."""
    app_dir = destination / "AnyPDF2MD.app" if destination.name != "AnyPDF2MD.app" else destination
    contents = app_dir / "Contents"
    macos_dir = contents / "MacOS"
    resources_dir = contents / "Resources"

    if app_dir.exists():
        shutil.rmtree(app_dir)
    macos_dir.mkdir(parents=True)
    resources_dir.mkdir(parents=True)

    has_icon = _build_icns(resources_dir / "AppIcon.icns")
    icon_xml = "  <key>CFBundleIconFile</key>\n  <string>AppIcon</string>\n" if has_icon else ""

    info_plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>AnyPDF2MD</string>
  <key>CFBundleDisplayName</key>
  <string>AnyPDF2MD</string>
  <key>CFBundleIdentifier</key>
  <string>local.anypdf2md.app</string>
  <key>CFBundleVersion</key>
  <string>0.1.0</string>
  <key>CFBundleShortVersionString</key>
  <string>0.1.0</string>
  <key>CFBundleExecutable</key>
  <string>AnyPDF2MD</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
{icon_xml}  <key>LSUIElement</key>
  <false/>
</dict>
</plist>
"""
    (contents / "Info.plist").write_text(info_plist, encoding="utf-8")

    launcher_script = f"""#!/bin/zsh
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
PROJECT_DIR="{project_dir.resolve()}"
PORT="{port}"
URL="http://127.0.0.1:$PORT"

# Reuse running local server if already up
if curl -fsS "$URL/api/status" >/dev/null 2>&1; then
  open "$URL"
  exit 0
fi

cd "$PROJECT_DIR" || exit 1
nohup "$PROJECT_DIR/.venv/bin/anypdf2md" ui --port "$PORT" --no-browser >/tmp/anypdf2md-ui.log 2>&1 &

for _ in {{1..30}}; do
  if curl -fsS "$URL/api/status" >/dev/null 2>&1; then
    open "$URL"
    exit 0
  fi
  sleep 0.25
done

open "$URL"
"""
    exe_path = macos_dir / "AnyPDF2MD"
    exe_path.write_text(launcher_script, encoding="utf-8")
    exe_path.chmod(exe_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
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
