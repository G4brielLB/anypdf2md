# anypdf2md

Conversor **100% local** de artigos científicos em PDF para Markdown de alta qualidade, pronto para o seu vault do Obsidian (compatível com **Dataview** e **Better BibTeX / Zotero**).

> **Privacidade como requisito**: nenhum conteúdo de PDF (texto, imagens ou páginas) sai da máquina. A revisão opcional com LLM (Fase 5) roda exclusivamente em servidor local (LM Studio), e o enriquecimento opcional por DOI envia apenas o DOI e falha silenciosamente caso offline.

---

## Status do Projeto

- [x] **Fase 1**: Fundação do repositório, governança (`AGENTS.md`, `CLAUDE.md`), arquitetura SOLID, `config.toml`, CLI `anypdf2md`, compressão segura de PDF (`pypdf`), template Obsidian e backend `docling`.
- [x] **Fase 2**: Backends acadêmicos plugáveis (`mineru` padrão, `docling` fallback, `marker` opcional) e benchmark validado visualmente nos PDFs de amostra.
- [x] **Fase 3**: Pós-processamento acadêmico (ruído/marcas d'água, hierarquia de seções, LaTeX, figuras ↔ legendas), extração de metadados locais + DOI fail-safe via CrossRef, e exportação opcional para HTML (`--html`).
- [x] **Fase 4**: Verificadores automáticos de qualidade (`ReadingOrder`, `TableQuality`, `FigureCaption`, `References`, `Frontmatter`), mapeamento por página e `conversion-report.md` detalhado com páginas sinalizadas para `--review`.
- [x] **Fase 5**: Revisão opcional seletiva com LLM local via LM Studio (`--review`, autodetecção de modelo, envio de imagem + Markdown só em páginas sinalizadas, edições cirúrgicas auditáveis e guarda de privacidade local-only).
- [ ] **Fase 6**: Polimento, documentação de extensibilidade e empacotamento open source.

---

## Instalação (com `uv`)

```bash
# Instalação do anypdf2md (core + Docling + ferramentas de dev)
uv sync --extra dev

# Opcional: instalar MinerU e/ou Marker em ambientes isolados (sem conflito de dependências)
uv tool install --python 3.12 mineru
mineru-kit models download --tier standard --source huggingface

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
```

---

## Uso da CLI

```bash
# Converter com revisão seletiva de páginas sinalizadas via LM Studio local
uv run anypdf2md convert artigo.pdf --review

# Testar conexão local com LM Studio e ver o modelo autodetectado
uv run anypdf2md llm check

# Escolher backend, desativar lookup de DOI e definir pasta de saída
uv run anypdf2md convert artigo.pdf --backend docling --no-fetch-doi --output ./output

# Listar backends disponíveis
uv run anypdf2md backends

# Comparar backends lado a lado em múltiplos PDFs
uv run anypdf2md compare tests/samples/artigo1.pdf --backends docling,mineru,marker

# Inspecionar a configuração ativa
uv run anypdf2md config show
```

### Estrutura gerada por artigo

```text
Leituras/Artigos/<citekey>/
  <citekey>.md            # Nota Obsidian com frontmatter Dataview + seções preservadas
  <citekey>.html          # Opcional (--html ou export_html = true): HTML5 semântico offline
  figures/                # Figuras extraídas e ligadas às legendas
  <citekey>.pdf           # Cópia comprimida (ou symlink / omitido, configurável)
  meta.json               # Metadados estruturados e métricas da conversão
  conversion-report.md    # Resumo, economia de compressão, avisos e log de revisão
```

---

## Arquitetura (SOLID)

```text
src/anypdf2md/
├── domain/        # Entidades puras (Document, Page, Table, Figure, Metadata) e Protocols (ISP/DIP)
├── config/        # Settings tipados via Pydantic + tomllib (zero valores hardcoded)
├── backends/      # Adaptadores plugáveis (BackendRegistry, MinerUBackend, DoclingBackend, MarkerBackend)
├── postprocess/   # Pós-processadores SRP (ruído/marcas d'água, hierarquia/LaTeX, figuras/tabelas, paginação)
├── metadata/      # Extratores locais + enriquecimento DOI fail-safe via CrossRef
├── quality/       # Verificadores SRP (ordem de leitura, tabelas MD/HTML, figuras↔legendas, referências, YAML)
├── llm/           # Cliente OpenAI-compatible local-only, renderizador de página PNG e revisor cirúrgico (--review)
├── services/      # Serviços SRP (Citekey, PypdfCompressor, JinjaNoteRenderer, JinjaHtmlRenderer, Writer, Pipeline)
└── cli/           # CLI Typer + Rich
```

Blocos HTML delimitados (`<!-- anypdf2md:reading-notes:start/end -->` e `<!-- anypdf2md:zotero:start/end -->`) preservam anotações manuais e futuras sincronizações com o Zotero quando uma nota é regenerada.

---

## Desenvolvimento e Testes

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest
```

Consulte `AGENTS.md` e `CLAUDE.md` para as diretrizes de contribuição do repositório.
