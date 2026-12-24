# Contributing

Bug reports, conversion samples you are allowed to share, and pull requests are welcome in English or Portuguese.

## Setup

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev                    # enough for the test suite
uv sync --extra dev --extra docling    # also installs the Docling backend
```

The tests need no backend and no real PDF. Small pull requests do not need an issue first. Good places to start: translating the web interface to English, and testing on Windows or Linux with a graphics card.

## Before opening a pull request

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest
```

- Add tests for new behavior, using synthetic data.
- Never commit copyrighted or confidential PDFs, personal paths, or API keys.
- Keep document content local by default. See [SECURITY.md](SECURITY.md).
- Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`...).
- See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for how the code is organized and how to write a plugin (backend, post-processor, metadata extractor, or quality checker).

Contributions are licensed under the [AGPL-3.0-or-later](LICENSE).
