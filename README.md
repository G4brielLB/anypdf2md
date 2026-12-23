# anypdf2md

Conversor **100% local** de artigos científicos em PDF para Markdown de alta qualidade (e opcionalmente HTML5 semântico), pronto para o seu vault do Obsidian — compatível com **Dataview** e **Better BibTeX / Zotero**.

> **Privacidade como requisito**: nenhum conteúdo de PDF (texto, imagens ou páginas) sai da máquina. A revisão opcional com visão (`--review`) roda exclusivamente em servidor local (LM Studio, com guarda explícita contra hosts remotos), e o enriquecimento opcional por DOI envia **apenas** o identificador DOI de forma fail-safe.

---

## Status do Projeto

- [x] **Fase 1**: Fundação do repositório, governança (`AGENTS.md`, `CLAUDE.md`), arquitetura SOLID, `config.toml`, CLI `anypdf2md`, compressão segura de PDF (`pypdf`) e template Obsidian.
- [x] **Fase 2**: Backends acadêmicos plugáveis (`mineru` padrão, `docling` fallback, `marker` opcional) e benchmark validado visualmente nos PDFs de amostra.
- [x] **Fase 3**: Pós-processamento acadêmico (ruído/marcas d'água, hierarquia de seções, LaTeX, figuras ↔ legendas), extração de metadados locais + DOI fail-safe via CrossRef, e exportação opcional para HTML (`--html`).
- [x] **Fase 4**: Verificadores automáticos de qualidade (`ReadingOrder`, `TableQuality`, `FigureCaption`, `References`, `Frontmatter`), alinhamento por página e `conversion-report.md` detalhado com páginas sinalizadas para `--review`.
- [x] **Fase 5**: Revisão opcional seletiva com LLM local via LM Studio (`--review`, autodetecção do VLM carregado via `/api/v0/models`, edições cirúrgicas auditáveis e guarda de privacidade local-only).
- [x] **Fase 6**: Polimento, testes E2E, documentação de arquitetura ([docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)), licença MIT ([LICENSE](LICENSE)) e empacotamento wheel com templates embarcados.

---

## Instalação (com `uv`)

```bash
# Instalação do anypdf2md (core + Docling fallback + ferramentas de dev)
uv sync --extra dev

# Recomendado: instalar o backend padrão MinerU em ambiente isolado (sem conflito de dependências)
uv tool install --python 3.12 mineru
mineru-kit models download --tier standard --source huggingface

# Opcional: instalar o Marker em ambiente isolado
uv tool install --python 3.12 marker-pdf
```

---

## Configuração

Copie `config.example.toml` para `config.local.toml` (ignorado pelo Git) e ajuste seus caminhos:

```bash
cp config.example.toml config.local.toml
```

Exemplo para um vault no iCloud Drive do macOS:

```toml
[paths]
vault_path = "~/Library/Mobile Documents/iCloud~md~obsidian/Documents/MyVault"
articles_subdir = "Leituras/Artigos"

[conversion]
backend = "mineru"
fallback_backends = ["docling"]
pdf_action = "copy"
compress_pdf = true
export_html = false

[llm]
base_url = "http://localhost:1234/v1"
model = "" # vazio = autodetecta o VLM carregado em RAM no LM Studio (ex.: qwen/qwen3.5-9b)
reasoning_effort = "none"
```

---

## Uso da CLI

```bash
# Converter como artigo limpo de fundamentação teórica (padrão: sem seções de leitura)
uv run anypdf2md convert artigo.pdf --output ~/Documentos/Pesquisa/Referencias

# Converter como Leitura completa direto para o Obsidian (MyVault/Leituras/Artigos/<citekey>/)
uv run anypdf2md convert artigo.pdf --leitura

# Exportar também HTML5 semântico offline (<citekey>.html)
uv run anypdf2md convert artigo.pdf --html

# Rodar revisão seletiva com LLM local (LM Studio) só nas páginas com tabelas/figuras/issues
uv run anypdf2md convert artigo.pdf --leitura --review --html

# Abrir a interface gráfica local (drag-and-drop de PDFs + seletor de pasta + todas as flags)
uv run anypdf2md ui

# Gerar ícone clicável nativo do macOS (AnyPDF2MD.app — sem abrir terminal)
uv run python scripts/create_macos_app.py --dest .

# Escolher backend, desativar lookup de DOI e definir pasta de saída
uv run anypdf2md convert artigo.pdf --backend docling --no-fetch-doi --output ./output

# Testar conexão local com LM Studio e ver qual modelo será autodetectado
uv run anypdf2md llm check

# Listar backends disponíveis
uv run anypdf2md backends

# Comparar backends lado a lado em múltiplos PDFs
uv run anypdf2md compare tests/samples/artigo1.pdf --backends mineru,docling,marker

# Inspecionar a configuração ativa
uv run anypdf2md config show
```

### Estrutura gerada por artigo

```text
Leituras/Artigos/<citekey>/
  <citekey>.md            # Nota Obsidian com frontmatter Dataview + blocos preservados
  <citekey>.html          # Opcional (--html ou export_html = true): HTML5 semântico offline
  figures/                # Figuras extraídas e ligadas às legendas
  <citekey>.pdf           # Cópia comprimida (ou symlink / omitido, configurável)
  meta.json               # Metadados estruturados e métricas da conversão
  conversion-report.md    # Avisos por página, páginas sinalizadas e log auditável de --review
```

---

## Arquitetura e Extensibilidade

Consulte [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) para o diagrama completo do pipeline, princípios SOLID e os pontos de extensão já preparados para as próximas fases (Zotero com cores de destaque, sync não-destrutivo de Leituras, pasta monitorada/lote e MCP/plugin Obsidian).

```text
src/anypdf2md/
├── domain/        # Entidades puras (Document, Page, Table, Figure, Metadata) e Protocols (ISP/DIP)
├── config/        # Settings tipados via Pydantic + tomllib (zero valores hardcoded)
├── backends/      # Adaptadores plugáveis (BackendRegistry, MinerUBackend, DoclingBackend, MarkerBackend)
├── postprocess/   # Pós-processadores SRP (ruído/marcas d'água, hierarquia/LaTeX, figuras/tabelas, paginação)
├── metadata/      # Extratores locais + enriquecimento DOI fail-safe via CrossRef
├── quality/       # Verificadores SRP (ordem de leitura, tabelas MD/HTML, figuras↔legendas, referências, YAML)
├── llm/           # Cliente OpenAI-compatible local-only, renderizador de página PNG e revisor cirúrgico (--review)
├── services/      # Serviços SRP (Citekey, PypdfCompressor, JinjaNoteRenderer, JinjaHtmlRenderer, Writer, Pipeline, Factory)
├── ui/            # Web UI local em 127.0.0.1 com drag-and-drop (stdlib puro, zero dependências extras)
└── cli/           # CLI Typer + Rich
```

---

## Desenvolvimento, Testes e Empacotamento

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest --cov=anypdf2md --cov-report=term-missing
uv build
```

Consulte [AGENTS.md](AGENTS.md) e [CLAUDE.md](CLAUDE.md) para as diretrizes de contribuição do repositório. Licenciado sob [MIT](LICENSE).
