# Benchmark

Run it yourself (downloads about 13 MB of papers and takes around 12 minutes on an Apple M6):

```bash
uv sync --extra dev --extra docling
uv run python benchmarks/run.py
uv run --with beautifulsoup4 --with tiktoken python benchmarks/score.py
```

MinerU and Marker must be installed as described in the main README.

## Method

- **Reference:** the official arXiv HTML of the same paper version.
- **Text:** share of 40-letter chunks from the reference paragraphs found in the output. Ignores spaces, digits, and punctuation.
- **Order:** share of paragraphs that appear in the reference order.
- **Headings:** share of section titles that became Markdown headings.
- **Table rows:** share of rows with two or more numbers whose numbers appear, in order, in one output row.
- **Equations:** share of display equations matched by LaTeX in the output with at least 0.8 similarity. Unicode text does not count as an equation.
- **Tokens:** `o200k_base`, ignoring images embedded as base64.
- **Time:** wall clock for one command per PDF, including model loading. Runs are sequential.

## Versions

anypdf2md 0.1.0, MinerU 4.4.6, Marker 2.2.1, Docling 2.159.1, PyMuPDF4LLM 2.3. Measured on 2026-12-24 with default settings.

## Limitations

- Five papers, all about machine learning and all created from LaTeX. Results may differ in other fields and layouts.
- The scan is synthetic: a clean 200 dpi image, without skew or stains.
- One timing run per PDF.
- Marker ran in its default mode, which is `fast` on a Mac. Its `balanced` and `vllm` modes use a larger model and may do better with equations. They were not measured.
- Two runs hung while preparing these results: Docling once on 2401.04088v1, and MinerU once on 2312.00752v2 (called by `anypdf2md`). Both worked when repeated, and the times shown are from the repeated runs. The script now stops a run after 5 minutes, tries up to 3 times, and records the hangs in `results.json`. A later MinerU hang was traced to a deadlock in `safetensors` 0.8.0 while `transformers` loads models in several threads. `anypdf2md` now turns off that parallel loading. The Docling hang may have the same cause, but this was not confirmed.
- Peak memory was measured only on this computer (Apple M6, 32 GB): MinerU took 3.9 GB for 9 pages and 6.4 GB for 36, Docling 3.9 and 3.8 GB, and Marker 1.5 GB for 9 pages.
- The scoring script was written by the author of `anypdf2md`. Corrections are welcome.

## Results by paper

Each cell shows text / table rows / equations, as percentages, then seconds. `-` means the paper has none.

| Paper | pymupdf4llm | docling | marker | mineru | anypdf2md |
|---|---|---|---|---|---|
| 2310.06825v1 | 100 / 100 / -, 4s | 100 / 100 / -, 9s | 100 / 100 / -, 6s | 100 / 94 / -, 11s | 100 / 94 / -, 12s |
| 2501.17887v1 | 100 / 100 / -, 1s | 100 / 100 / -, 6s | 100 / 100 / -, 4s | 100 / 100 / -, 8s | 100 / 100 / -, 9s |
| 2401.04088v1 | 99 / 100 / 0, 3s | 100 / 100 / 0, 13s | 99 / 100 / 67, 8s | 100 / 100 / 100, 26s | 100 / 100 / 100, 22s |
| 2305.14314v1 | 97 / 93 / 0, 4s | 100 / 99 / 0, 19s | 99 / 98 / 67, 15s | 100 / 100 / 100, 36s | 100 / 100 / 100, 34s |
| 2312.00752v2 | 100 / 91 / 0, 5s | 100 / 92 / 0, 20s | 100 / 96 / 29, 22s | 100 / 98 / 100, 66s | 100 / 98 / 100, 62s |
| 2310.06825v1-scan | 0 / 0 / -, 1s | 98 / 100 / -, 15s | 100 / 100 / -, 6s | 100 / 100 / -, 69s | 100 / 100 / -, 69s |

## Papers

All licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). They are downloaded from arXiv and not redistributed here.

- [Mistral 7B](https://arxiv.org/abs/2310.06825v1), Jiang et al., 2023
- [Docling: An Efficient Open-Source Toolkit for AI-driven Document Conversion](https://arxiv.org/abs/2501.17887v1), Livathinos et al., 2025
- [Mixtral of Experts](https://arxiv.org/abs/2401.04088v1), Jiang et al., 2024
- [QLoRA: Efficient Finetuning of Quantized LLMs](https://arxiv.org/abs/2305.14314v1), Dettmers et al., 2023
- [Mamba: Linear-Time Sequence Modeling with Selective State Spaces](https://arxiv.org/abs/2312.00752v2), Gu and Dao, 2024
