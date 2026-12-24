"""Score converter outputs against the official arXiv HTML of each paper.

Usage: uv run --with beautifulsoup4 --with tiktoken python benchmarks/score.py [work_dir]

Metrics (0-100, higher is better, except tokens and seconds; summaries pool all papers):
- text: share of 40-letter chunks of the reference paragraphs found in the output
- order: share of found paragraphs that appear in the reference order
- headings: share of section titles that became Markdown headings
- rows: share of numeric table rows whose numbers appear, in order, in one output table row
- math: share of display equations matched by LaTeX in the output with similarity >= 0.8
"""

from __future__ import annotations

import bisect
import difflib
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

import tiktoken
from bs4 import BeautifulSoup, Tag

ROOT = Path(__file__).resolve().parents[1]
CHUNK = 40
TAG = re.compile(r"<!--.*?-->|</?[A-Za-z][^<>]*>")
DATA_URI = re.compile(r"data:image/[^)\"']+")
NUMBER = re.compile(r"\d+(?:\.\d+)?")
MATH_BLOCK = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]|\$([^$\n]+)\$", re.DOTALL)


def letters(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalpha())


def latex(text: str) -> str:
    text = re.sub(r"\\tag\{.*?\}|\\(?:label|ref)\{.*?\}|%\n", "", text)
    text = re.sub(r"\\begin\s*\{\s*array\s*\}\s*\{[^}]*\}", "", text)
    text = re.sub(
        r"\\(?:displaystyle|textstyle|left|right|big+[lr]?|mathrm|mathsf|mathit|text|operatorname\*?|mathbf"
        r"|bm|boldsymbol|quad|qquad|begin\{\w+\*?\}|end\{\w+\*?\}|[,;:! ])",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(r"[\s{}&]|\\\\", "", text).rstrip(".,")


def reference(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    equations = [
        latex(" ".join(m.get("alttext", "") for m in eq.find_all("math")))
        for eq in soup.select(".ltx_equation")
    ]
    rows = []
    for tr in soup.select("table.ltx_tabular tr"):
        if tr.find("table"):
            continue
        for m in tr.find_all("math"):
            m.replace_with(m.get("alttext", ""))
        numbers = NUMBER.findall(tr.get_text(" ").replace(",", ""))
        if len(numbers) >= 2:
            rows.append(numbers)
    headings = []
    for h in soup.select(".ltx_title_section, .ltx_title_subsection"):
        for number in h.select(".ltx_tag"):
            number.decompose()
        headings.append(letters(h.get_text()))
    for junk in soup.select("figure, table, .ltx_note, .ltx_bibliography, cite, .ltx_equation"):
        junk.replace_with("\x00")
    paragraphs = []
    for p in soup.select("p.ltx_p"):
        if not isinstance(p, Tag):
            continue
        for m in p.find_all(["math", "a"]):
            m.replace_with("\x00")
        chunks = []
        for segment in p.get_text().split("\x00"):
            s = letters(segment)
            chunks += [s[i : i + CHUNK] for i in range(0, len(s) - CHUNK + 1, CHUNK)]
        if chunks:
            paragraphs.append(chunks)
    return {
        "equations": list(dict.fromkeys(e for e in equations if len(e) >= 8)),
        "rows": rows,
        "headings": [h for h in headings if h],
        "paragraphs": paragraphs,
    }


def output_rows(markdown: str) -> list[list[str]]:
    rows = [ln for ln in markdown.splitlines() if ln.strip().startswith("|")]
    rows += re.findall(r"<tr.*?</tr>", markdown, re.DOTALL | re.IGNORECASE)
    clean = [TAG.sub(" ", r).replace(",", "") for r in rows]
    return [NUMBER.findall(r) for r in clean]


def is_subsequence(needle: list[str], hay: list[str]) -> bool:
    it = iter(hay)
    return all(item in it for item in needle)


def longest_increasing(values: list[int]) -> int:
    tails: list[int] = []
    for v in values:
        i = bisect.bisect_left(tails, v)
        tails[i : i + 1] = [v]
    return len(tails)


def pct(counts: tuple[int, int]) -> str:
    hits, total = counts
    return f"{100 * hits / total:.1f}" if total else "-"


def score(ref: dict[str, Any], markdown: str) -> dict[str, tuple[int, int]]:
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", markdown)
    body = TAG.sub(" ", re.sub(r"\]\([^)]*\)", " ", body))
    text = letters(body)
    found = total = 0
    positions = []
    for chunks in ref["paragraphs"]:
        hits = [text.find(c) for c in chunks]
        found += sum(h >= 0 for h in hits)
        total += len(chunks)
        first = next((h for h in hits if h >= 0), None)
        if first is not None:
            positions.append(first)
    headings = [letters(ln) for ln in markdown.splitlines() if ln.startswith("#")]
    rows = output_rows(markdown)
    blocks = set()
    for groups in MATH_BLOCK.findall(markdown):
        source = "".join(groups)
        # Aligned equations are split by line in the reference, so try both forms
        blocks |= {latex(source), *(latex(line) for line in source.split(r"\\"))}
    math_hits = sum(
        any(
            difflib.SequenceMatcher(None, eq, b, autojunk=False).ratio() >= 0.8
            for b in blocks
            if b and 0.5 < len(b) / len(eq) < 2
        )
        for eq in ref["equations"]
    )
    heading_hits = sum(any(r in h for h in headings) for r in ref["headings"])
    row_hits = sum(any(is_subsequence(r, o) for o in rows) for r in ref["rows"])
    return {
        "text": (found, total),
        "order": (longest_increasing(positions), len(positions)),
        "headings": (heading_hits, len(ref["headings"])),
        "rows": (row_hits, len(ref["rows"])),
        "math": (math_hits, len(ref["equations"])),
    }


def main() -> None:
    work = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "benchmark-results").resolve()
    sources = tomllib.loads((ROOT / "benchmarks" / "sources.toml").read_text("utf-8"))
    timings = json.loads((work / "timings.json").read_text())
    encoder = tiktoken.get_encoding("o200k_base")
    refs = {p["id"]: p["id"] for p in sources["paper"]}
    refs |= {f"{s['of']}-scan": s["of"] for s in sources["scan"]}
    results: dict[str, Any] = {}
    for name, ref_id in refs.items():
        ref = reference((work / "papers" / f"{ref_id}.html").read_text("utf-8"))
        sizes = {k: len(v) for k, v in ref.items()}
        print(f"\n{name}  reference: {sizes}")
        for tool_dir in sorted((work / "outputs" / name).iterdir()):
            files = [f for f in tool_dir.rglob("*.md") if f.name != "conversion-report.md"]
            if not files:
                print(f"  {tool_dir.name:12} no output")
                continue
            markdown = max(files, key=lambda f: f.stat().st_size).read_text("utf-8")
            timing = timings[f"{name}/{tool_dir.name}"]
            metrics = score(ref, markdown)
            # MinerU embeds images as base64 by default; count only what a model would read as text
            text_only = DATA_URI.sub("", markdown)
            row = {
                "tokens": len(encoder.encode(text_only, disallowed_special=())),
                "tokens_raw": len(encoder.encode(markdown, disallowed_special=())),
                "seconds": timing["seconds"],
                "pages": timing["pages"],
                "hangs": timing.get("hangs", 0),
            }
            results[f"{name}/{tool_dir.name}"] = {**metrics, **row}
            shown = {k: pct(v) for k, v in metrics.items()} | row
            print(f"  {tool_dir.name:12}", " ".join(f"{k}={v}" for k, v in shown.items()))
    (work / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    for scanned in (False, True):
        print_summary({k: v for k, v in results.items() if ("-scan/" in k) == scanned}, scanned)


def print_summary(results: dict[str, Any], scanned: bool) -> None:
    """Print a Markdown table with counts pooled over all papers."""
    print(f"\n{'Scanned' if scanned else 'Digital'} PDFs\n")
    print("| Tool | Text | Order | Headings | Table rows | Equations | Tokens | s/page |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for tool in sorted({k.split("/")[1] for k in results}):
        rows = [v for k, v in results.items() if k.endswith(f"/{tool}")]
        cells = [
            pct((sum(r[m][0] for r in rows), sum(r[m][1] for r in rows)))
            for m in ("text", "order", "headings", "rows", "math")
        ]
        tokens = sum(r["tokens"] for r in rows)
        speed = sum(r["seconds"] for r in rows) / sum(r["pages"] for r in rows)
        print(f"| {tool} | {' | '.join(cells)} | {tokens:,} | {speed:.1f} |")


if __name__ == "__main__":
    main()
