# Documentação Técnica e Guia de Decisões Arquiteturais — `corp-mcp-hub`

Este documento explica **cada arquivo escrito**, **por que cada escolha técnica foi feita** e **como defender essa arquitetura em entrevistas técnicas** para vagas de Engenharia de IA / MCP / Automação.

---

## 1. Mapa de Arquivos e Responsabilidades

| Arquivo | Responsabilidade Principal |
| :--- | :--- |
| `db/init.sql` | Modelagem relacional PostgreSQL (`customers`, `tickets`, `ticket_events`), constraints `CHECK`, índices e seed de dados B2B. |
| `src/corp_mcp_hub/config.py` | Carregamento tipado de variáveis de ambiente com `pydantic-settings` (padrão *12-Factor App*). |
| `src/corp_mcp_hub/security.py` | Camada de **guardrails**: validação estrita de entrada (Pydantic), mascaramento LGPD (e-mail/CPF/CNPJ) e orçamento de tokens/caracteres. |
| `src/corp_mcp_hub/db.py` | **Repository Pattern** com `PostgresOperationsRepository` (SQL 100% parametrizado + pool `psycopg3`) e `InMemoryOperationsRepository` (testes/evals). |
| `src/corp_mcp_hub/clients/rest_client.py` | Cliente HTTP assíncrono (`httpx.AsyncClient`) com timeout explícito, retry com backoff exponencial e retorno JSON seguro. |
| `src/corp_mcp_hub/mcp_server.py` | Servidor **FastMCP** registrando 4 Tools, 1 Resource e 1 Prompt com docstrings otimizadas para *Function Calling*. |
| `src/corp_mcp_hub/webhook_api.py` | Gateway **FastAPI** para receber webhooks do **n8n / Microsoft Teams** com autenticação `X-Webhook-Secret` e expor JSON Schemas. |
| `tests/test_tools_and_evals.py` | Testes unitários + **Eval Harness** validando registro de tools, *function calling*, bloqueio de SQL Injection, LGPD e limite de tokens. |
| `Dockerfile` e `docker-compose.yml` | Empacotamento Linux (`python:3.12-slim`) com usuário não-root, rede interna isolada e `depends_on` com `healthcheck` do PostgreSQL. |

---

## 2. Walkthrough das Tomadas de Decisão (Por que fizemos assim?)

### Decisão 1: `FastMCP` com Injeção de Dependência (`build_mcp_server`)
- **O que está no código:** Em `mcp_server.py`, o servidor não instancia o banco direto no topo do arquivo. Ele é criado pela factory `build_mcp_server(repo, rest_client)`.
- **Por que isso importa:** Em produção, injetamos `PostgresOperationsRepository`. Nos testes e no Eval Harness, injetamos `InMemoryOperationsRepository` e `FakeRestClient`. Isso permite rodar Evals determinísticos em milissegundos no CI sem subir banco nem gastar créditos de API.
- **Detalhe de Engenharia de Prompt nas docstrings:** No MCP, a **docstring** e os **tipos Python** de cada função decorada com `@mcp.tool()` viram o **JSON Schema** que o LLM lê para decidir *qual ferramenta chamar* e *quais argumentos passar*. Por isso, cada docstring lista explicitamente os valores permitidos (`open | in_progress | resolved | closed`) e quando usar a ferramenta.

### Decisão 2: SQL 100% Parametrizado + Transação Atômica (`db.py`)
- **O que está no código:** Todas as queries usam placeholders `%s` do `psycopg3` (`cur.execute(query, values)`), nunca f-strings interpolando valores vindos do LLM. Na criação de chamado (`create_ticket`), o `INSERT` em `tickets` e o log de auditoria em `ticket_events` rodam dentro de `with conn.transaction():`.
- **Por que isso importa:** LLMs são vulneráveis a *Prompt Injection* — um usuário mal-intencionado pode tentar convencer o agente a enviar `open' OR '1'='1` no argumento `status`. Aqui temos **dupla barreira**:
  1. O Pydantic (`Literal[...]`) rejeita qualquer valor fora da enumeração antes mesmo de chegar ao banco.
  2. O driver PostgreSQL separa o plano SQL dos parâmetros (`%s`), eliminando SQL Injection na raiz.
- **Agregação analítica real (`get_sla_metrics_by_tier`):** Usa `LEFT JOIN`, `GROUP BY`, `COUNT(...) FILTER (WHERE ...)` e `ROUND(AVG(...)::numeric, 1)` — entregando ao LLM números já calculados pelo banco, evitando que o modelo "faça conta de cabeça" e alucine métricas.

### Decisão 3: Guardrails de LGPD e Orçamento de Tokens (`security.py`)
- **O que está no código:** Toda saída de ferramenta passa por `sanitize_payload_for_llm()`.
  - `mask_pii_text()` mascara e-mails (`op***@logifrota.com.br`), CNPJs e CPFs com regex antes do JSON entrar na janela de contexto do LLM.
  - `max_chars` + `estimated_tokens` impede que uma consulta acidental despeje 50.000 tokens no prompt (evitando custo explosivo e degradação de atenção do modelo).
- **Por que isso importa:** Empresas corporativas bloqueiam projetos de IA por dois motivos principais: **vazamento de dados sensíveis (LGPD)** e **conta de tokens fora de controle**. Resolver ambos na camada de código (e não só no prompt) mostra maturidade de produção.

### Decisão 4: `httpx.AsyncClient` com Retry Seletivo (`rest_client.py`)
- **O que está no código:** Usamos `httpx` assíncrono com `timeout=8.0s` e retry com backoff exponencial (`0.3s`, `0.6s`) **apenas** para falhas de rede/timeout ou erros `5xx`. Erros `4xx` param imediatamente.
- **Tratamento amigável para LLM:** Em vez de explodir uma exceção Python (stack trace gigante que confunde o agente), a função sempre devolve um JSON limpo (`{"status": "degraded", "error": "..."}`), permitindo ao agente explicar o incidente ao usuário de forma controlada.

### Decisão 5: Gateway `FastAPI` + Segurança de Webhook (`webhook_api.py`)
- **O que está no código:** Expõe `/webhook/n8n/triage` validando o header `X-Webhook-Secret` com `hmac.compare_digest()` (evita *timing attacks*) e `/tools/schemas` expondo automaticamente os JSON Schemas do Pydantic.
- **Por que isso importa:** Na prática corporativa, agentes não vivem só no chat — eles são disparados por eventos do **n8n** ou **Microsoft Teams**. Ter a mesma camada de validação e repositório servindo tanto o MCP quanto o webhook evita duplicação de regras de negócio.

### Decisão 6: Container Linux Seguro + `healthcheck` (`Dockerfile` e `docker-compose.yml`)
- **O que está no código:**
  - `python:3.12-slim` reduz tamanho e superfície de ataque da imagem.
  - `COPY requirements.txt` antes de `COPY src/` aproveita o cache de camadas do Docker (rebuilds rápidos).
  - `USER appuser` garante que o processo nunca rode como `root` dentro do container.
  - `depends_on: postgres: condition: service_healthy` garante que a aplicação só suba depois que o PostgreSQL estiver aceitando conexões (`pg_isready`), evitando falhas clássicas de corrida no boot.

### Decisão 7: Testes + Eval Harness (`tests/test_tools_and_evals.py`)
- **O que valida:**
  1. `test_pii_masking_protects_lgpd_fields`: prova que e-mail/CPF/CNPJ são mascarados.
  2. `test_sql_injection_blocked_by_pydantic_schema`: prova que injeção SQL é barrada na borda.
  3. `test_token_budget_guardrail_truncates_oversized_response`: prova o teto de consumo de tokens.
  4. `test_mcp_tool_catalog_and_function_calling_eval`: invoca `mcp.list_tools()` e `mcp.call_tool()` validando todo o ciclo MCP ponta a ponta.
  5. `test_webhook_rejects_invalid_secret_and_accepts_valid_event`: valida segurança `401` vs `200` na integração n8n/Teams.

---

## 3. Conceitos-Chave para Dominar na Entrevista

- **System Prompt vs. User Prompt:** O *System Prompt* (como no `@mcp.prompt() triage_incident` e em `FastMCP(instructions=...)`) define persona, regras rígidas e ordem obrigatória de ferramentas; o *User Prompt* traz o sintoma/pedido variável do usuário.
- **Function Calling / Tools no MCP:** O cliente MCP (ex: LibreChat) chama `tools/list` via JSON-RPC 2.0, injeta os JSON Schemas no contexto do LLM, o LLM escolhe a tool + argumentos JSON, o cliente executa `tools/call` no servidor MCP e devolve o resultado estruturado ao modelo.
- **Por que não deixar o LLM gerar SQL livre em produção?** Porque SQL livre abre risco de `DROP/DELETE`, queries pesadas sem `LIMIT` derrubando o banco e vazamento de colunas sensíveis. O padrão seguro é expor **tools semânticas parametrizadas** (`search_tickets`, `get_sla_metrics_by_tier`) com filtros validados por schema.
- **Temperatura e Alucinação:** Para agentes de consulta operacional e *function calling*, usamos **temperatura baixa (`0.0` a `0.2`)** para maximizar determinismo na escolha dos parâmetros JSON e reduzir criatividade indesejada.
