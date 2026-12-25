# AGENTS.md

Diretrizes obrigatórias para qualquer agente de IA trabalhando neste repositório (`anypdf2md`).

## Regras de Git e Commits
- **NUNCA se adicione como coautor** em commits, pull requests ou mensagens de merge.
- **PROIBIDO** incluir `Co-Authored-By:` (ou qualquer trailer equivalente atribuindo autoria a agentes/LLMs) em mensagens de commit.
- Use mensagens de commit claras, concisas e no formato Conventional Commits (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`).
- Nunca commite arquivos PDF de `tests/samples/`, arquivos de configuração pessoal (`config.local.toml`) ou saídas geradas localmente.

## Privacidade e Segurança (Requisito Inegociável)
- **Por padrão, nenhum conteúdo de PDF (texto, imagens, páginas ou trechos) pode sair da máquina.** A única exceção é o `--review` com uma API externa autorizada explicitamente pelo usuário.
- Chamadas a LLM são locais por padrão (ex.: LM Studio ou Ollama em `localhost` / `127.0.0.1`), com validação explícita do host. API externa só com `allow_remote_host = true` e modelo explícito, chave apenas em variável de ambiente e enviada só por HTTPS, com registro do host no relatório.
- Fora essa exceção, a única comunicação externa permitida em runtime é a consulta opcional de metadados bibliográficos via DOI (enviando **apenas** o identificador DOI, jamais conteúdo do documento), sempre fail-safe (nunca interrompe a conversão se offline ou indisponível).

## Princípios de Engenharia (SOLID & Clean Code)
- **Single Responsibility (SRP)**: cada módulo/classe tem uma única razão para mudar (backends de PDF, pós-processadores, extratores de metadados, gerador de citekey, compressor de PDF, verificadores de qualidade, renderizador de notas, escritor em disco, cliente LLM).
- **Open/Closed (OCP)**: extensível por plugins/registros (novos backends, novos `PostProcessor`s, novos `QualityChecker`s) sem modificar o orquestrador `ConversionPipeline`.
- **Liskov Substitution (LSP)**: todo `PdfBackend` deve honrar integralmente o contrato `domain.protocols.PdfBackend` e retornar um `Document` consistente.
- **Interface Segregation (ISP)**: prefira protocolos pequenos e coesos (`typing.Protocol`) em `src/anypdf2md/domain/protocols.py`.
- **Dependency Inversion (DIP)**: serviços de alto nível (`ConversionPipeline`) dependem apenas de abstrações (`Protocol`), recebendo implementações por injeção de dependência.
- **Zero valores hardcoded**: caminhos de vault, modelos de LLM, endpoints, formato de citekey, template de nota e campos de frontmatter devem vir exclusivamente do arquivo de configuração (`config.toml`).
- **Soluções simples e robustas**: não introduza dependências pesadas no pacote core sem justificativa; backends pesados (`docling`, `mineru`, `marker`) devem ser extras opcionais no `pyproject.toml`.

## Ambiente e Ferramentas
- Gerencie ambiente e dependências exclusivamente com `uv` (Python 3.12).
- Em um clone novo, rode antes `uv sync --extra dev`; sem isso, `uv run pytest` falha com "program not found".
- Comandos padrão de verificação antes de concluir qualquer entrega:
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run mypy src tests`
  - `uv run pytest`
- Todo novo comportamento deve vir acompanhado de testes automatizados (use fixtures sintéticas para testes unitários rápidos e independentes dos PDFs em `tests/samples/`).

## Fluxo de Trabalho por Fases
- Implemente **uma fase por vez** e aguarde a validação do usuário antes de iniciar a próxima.
- Mantenha `README.md` (inglês), `README.pt-BR.md` e `config.example.toml` sempre sincronizados com o estado atual do código.
