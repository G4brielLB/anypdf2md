"""Download the benchmark papers and convert them with every tool, one at a time.

Usage: uv run python benchmarks/run.py [work_dir]
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import tomllib
import urllib.request
from pathlib import Path

import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT_SECONDS = 300
MAX_ATTEMPTS = 3
PYMUPDF4LLM = "pymupdf4llm==2.3"
PYMUPDF_CODE = (
    "import sys, pathlib, pymupdf4llm;"
    "pathlib.Path(sys.argv[2], 'out.md').write_text(pymupdf4llm.to_markdown(sys.argv[1]), 'utf-8')"
)
BIN = Path(sys.executable).parent


def commands(pdf: str, out: str) -> dict[str, list[str]]:
    uvx = ["uv", "tool", "run", "--python", "3.12", "--from", PYMUPDF4LLM]
    return {
        "pymupdf4llm": [*uvx, "python", "-c", PYMUPDF_CODE, pdf, out],
        "docling": [
            str(BIN / "docling"), "--to", "md", "--image-export-mode", "placeholder",
            "--output", out, pdf,
        ],
        "marker": ["marker_single", pdf, "--output_dir", out, "--output_format", "markdown"],
        "mineru": [
            "mineru-kit", "parse", pdf, "--output", out, "--pages", "all",
            "--format", "markdown", "--ocr-mode", "auto",
        ],
        "anypdf2md": [
            str(BIN / "anypdf2md"), "convert", pdf, "--backend", "mineru", "--no-fetch-doi",
            "--no-leitura", "--no-review", "--output", out,
        ],
    }  # fmt: skip


def download(url: str, dest: Path) -> None:
    if dest.exists():
        return
    request = urllib.request.Request(url, headers={"User-Agent": "pdf-benchmark/1.0"})
    with urllib.request.urlopen(request, timeout=60) as resp:
        dest.write_bytes(resp.read())
    time.sleep(3)


def rasterize(source: Path, dest: Path, dpi: int) -> None:
    if dest.exists():
        return
    pages = [p.render(scale=dpi / 72).to_pil().convert("L") for p in pdfium.PdfDocument(source)]
    pages[0].save(dest, save_all=True, append_images=pages[1:], resolution=dpi)


def run_tool(command: list[str], log: Path) -> int | None:
    """Run one tool and return its exit code, or None when it had to be killed for hanging."""
    with log.open("w", encoding="utf-8") as stream:
        # Own process group, so workers started by the tool are killed with it.
        proc = subprocess.Popen(
            command, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            return proc.wait(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return None


def main() -> None:
    work = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "benchmark-results").resolve()
    papers = work / "papers"
    papers.mkdir(parents=True, exist_ok=True)
    sources = tomllib.loads((ROOT / "benchmarks" / "sources.toml").read_text("utf-8"))

    names: list[str] = []
    for paper in sources["paper"]:
        download(f"https://arxiv.org/pdf/{paper['id']}", papers / f"{paper['id']}.pdf")
        download(f"https://arxiv.org/html/{paper['id']}", papers / f"{paper['id']}.html")
        names.append(paper["id"])
    for scan in sources["scan"]:
        name = f"{scan['of']}-scan"
        rasterize(papers / f"{scan['of']}.pdf", papers / f"{name}.pdf", scan["dpi"])
        names.append(name)

    timings_path = work / "timings.json"
    timings = json.loads(timings_path.read_text()) if timings_path.exists() else {}
    for name in names:
        pdf = papers / f"{name}.pdf"
        for tool in commands("", ""):
            key = f"{name}/{tool}"
            if key in timings:
                continue
            out = work / "outputs" / name / tool
            hangs = 0
            while True:
                shutil.rmtree(out, ignore_errors=True)
                out.mkdir(parents=True)
                start = time.perf_counter()
                code = run_tool(commands(str(pdf), str(out))[tool], out / "log.txt")
                elapsed = time.perf_counter() - start
                if code is not None:
                    break
                hangs += 1
                print(key, f"hung for {TIMEOUT_SECONDS} s (attempt {hangs})", flush=True)
                if hangs == MAX_ATTEMPTS:
                    break
            timings[key] = {
                "seconds": round(elapsed, 1),
                "ok": code == 0,
                "pages": len(pdfium.PdfDocument(pdf)),
                "hangs": hangs,
            }
            timings_path.write_text(json.dumps(timings, indent=2))
            print(key, timings[key], flush=True)


if __name__ == "__main__":
    main()
