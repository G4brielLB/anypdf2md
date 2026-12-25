# CLAUDE.md

Este projeto segue integralmente as diretrizes definidas em `AGENTS.md`. Leia e obedeça a todas elas.

## Regras Críticas (Resumo)
1. **Commits**: **NUNCA** se coloque como coautor de commits. É estritamente proibido adicionar `Co-Authored-By:` ou qualquer assinatura de IA nas mensagens de commit.
2. **Privacidade**: Por padrão, nenhum conteúdo de PDF sai da máquina. Revisão por LLM é local por padrão (LM Studio, Ollama ou compatível com OpenAI); API externa só com autorização explícita (`allow_remote_host = true`); busca por DOI envia apenas o DOI e deve ser fail-safe.
3. **Arquitetura**: Siga os princípios SOLID, tipagem estrita (`mypy`), `Protocol`s em `src/anypdf2md/domain/protocols.py` e zero valores hardcoded (tudo via `config.toml`).
4. **Ambiente**: Use `uv` para todas as execuções (`uv run pytest`, `uv run ruff check .`, `uv run mypy src tests`). Em um clone novo, rode antes `uv sync --extra dev`.
5. **Escopo**: Trabalhe uma fase por vez e aguarde validação antes de avançar. Nunca commite PDFs de `tests/samples/` nem `config.local.toml`.
