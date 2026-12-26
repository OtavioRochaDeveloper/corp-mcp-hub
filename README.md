# corp-mcp-hub — Servidor MCP Corporativo em Python

Servidor **Model Context Protocol (MCP)** corporativo construído em **Python 3.12** com **FastMCP**, **FastAPI**, **PostgreSQL**, **httpx**, **Pydantic** e **Docker Compose**, projetado para conectar modelos de linguagem (LibreChat, Claude Desktop, n8n e Microsoft Teams) a sistemas internos com **guardrails de segurança (LGPD, anti-SQL Injection, controle de tokens)** e **Eval Harness** automatizado.

---

## Arquitetura do Sistema

```mermaid
flowchart LR
    LLM["LLM / Chat Corporativo (LibreChat / Teams / Claude)"] -->|JSON-RPC 2.0 / MCP Tools| MCP["FastMCP Server (mcp_server.py)"]
    N8N["Automação (n8n / Webhook Teams)"] -->|HTTP POST + X-Webhook-Secret| API["FastAPI Gateway (webhook_api.py)"]

    MCP --> Guard["Guardrails (security.py: Pydantic + PII Mask + Token Cap)"]
    API --> Guard

    Guard --> Repo["OperationsRepository (db.py: psycopg3 Pool)"]
    Guard --> Rest["ExternalRestClient (httpx Async + Retry)"]

    Repo -->|Parameterized SQL| PG[("PostgreSQL 16 (customers, tickets, ticket_events)")]
    Rest -->|HTTPS JSON| EXT["APIs REST Corporativas"]
```

---

## Ferramentas MCP Expostas

| Tool / Recurso | Tipo | Função |
| :--- | :--- | :--- |
| `search_tickets` | MCP Tool | Consulta SQL com `INNER JOIN` (`tickets` + `customers`), filtros parametrizados (`status`, `priority`, `customer_tier`, `limit`) e mascaramento LGPD. |
| `get_sla_metrics_by_tier` | MCP Tool | Agregação SQL (`GROUP BY`, `COUNT FILTER`, `AVG`) de SLA violado e tempo médio de resolução por segmento B2B. |
| `create_support_ticket` | MCP Tool | Abertura transacional de chamado no PostgreSQL + evento de auditoria em `ticket_events`. |
| `fetch_external_status` | MCP Tool | Consulta HTTP assíncrona via `httpx` com timeout e retry exponencial para verificar saúde de APIs REST externas. |
| `corp://schema/tickets` | MCP Resource | Exposição controlada do dicionário de dados para o contexto do LLM. |
| `triage_incident` | MCP Prompt | Persona + instruções de sistema com guardrails anti-alucinação para triagem B2B. |

---

## Endpoints HTTP (Integração n8n / Microsoft Teams)

- `GET /health` — healthcheck do container.
- `GET /tools/schemas` — catálogo JSON Schema das entradas das ferramentas MCP.
- `POST /webhook/n8n/triage` — recebe eventos de automação com autenticação via header `X-Webhook-Secret` (comparação em tempo constante com `hmac.compare_digest`).

---

## Como Executar

### 1. Via Docker Compose (Linux / Produção Local)

```bash
docker compose up --build
```

Para acompanhar os logs em tempo real:

```bash
docker compose logs -f corp-mcp-hub
```

### 2. Localmente com Python 3.11+ (MCP via `stdio` + Testes/Evals)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# Rodar bateria de testes unitários e Eval Harness
$env:PYTHONPATH="src"; pytest -v

# Subir servidor MCP em modo stdio
$env:PYTHONPATH="src"; python -m corp_mcp_hub.mcp_server
```

---

## Documentação Técnica Detalhada

Leia [docs/ARQUITETURA-E-DECISOES.md](docs/ARQUITETURA-E-DECISOES.md) para o walkthrough linha a linha de cada módulo, justificativa de todas as tomadas de decisão arquiteturais e roteiro de defesa técnica.
