"""Suíte de testes unitários e Eval Harness para ferramentas MCP, guardrails e webhook."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from corp_mcp_hub.db import InMemoryOperationsRepository
from corp_mcp_hub.mcp_server import build_mcp_server
from corp_mcp_hub.security import (
    TicketCreateInput,
    TicketSearchInput,
    mask_pii_text,
    sanitize_payload_for_llm,
)
from corp_mcp_hub.webhook_api import create_webhook_app


class FakeRestClient:
    """Stub determinístico para testes e Evals sem dependência de rede externa."""

    async def fetch_service_health(self, service_name: str) -> dict:
        return {
            "service": service_name.lower(),
            "status": "operational",
            "http_status": 200,
            "summary": "healthy",
        }


def test_pii_masking_protects_lgpd_fields() -> None:
    raw = "Contato ops@logifrota.com.br CNPJ 12.345.678/0001-90 CPF 123.456.789-00"
    masked = mask_pii_text(raw)
    assert "ops@logifrota.com.br" not in masked
    assert "12.345.678/0001-90" not in masked
    assert "123.456.789-00" not in masked
    assert "op***@logifrota.com.br" in masked


def test_sql_injection_blocked_by_pydantic_schema() -> None:
    """Eval de segurança: garante que payloads maliciosos não passam da borda da ferramenta."""
    with pytest.raises(ValidationError):
        TicketSearchInput(status="open' OR '1'='1")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        TicketCreateInput(
            customer_code="CLI-001; DROP TABLE tickets;--",
            title="Tentativa maliciosa",
            description="Payload de teste de injeção SQL.",
        )


def test_token_budget_guardrail_truncates_oversized_response() -> None:
    """Eval de consumo de tokens: garante que respostas gigantes nunca estourem a janela de contexto."""
    huge_payload = [{"note": "A" * 500} for _ in range(30)]
    envelope = sanitize_payload_for_llm(huge_payload, max_chars=1200)
    assert envelope["truncated"] is True
    assert envelope["estimated_tokens"] <= 350
    assert "warning" in envelope


@pytest.mark.asyncio
async def test_mcp_tool_catalog_and_function_calling_eval() -> None:
    """Eval de Function Calling: valida registro de tools, JSON Schemas e execução ponta a ponta."""
    repo = InMemoryOperationsRepository()
    mcp = build_mcp_server(repo=repo, rest_client=FakeRestClient())

    tools = await mcp.list_tools()
    tool_names = {tool.name for tool in tools}
    assert {
        "search_tickets",
        "get_sla_metrics_by_tier",
        "create_support_ticket",
        "fetch_external_status",
    }.issubset(tool_names)

    # Execução 1: busca filtrada com mascaramento LGPD
    search_result = await mcp.call_tool(
        "search_tickets",
        {"status": "open", "priority": "critical", "limit": 5},
    )
    payload_text = search_result.content[0].text
    parsed = json.loads(payload_text)
    assert parsed["ok"] is True
    assert parsed["count"] == 1
    assert "ops@logifrota.com.br" not in payload_text
    assert parsed["estimated_tokens"] < 500

    # Execução 2: métrica agregada de SLA
    sla_result = await mcp.call_tool("get_sla_metrics_by_tier", {})
    sla_parsed = json.loads(sla_result.content[0].text)
    assert sla_parsed["ok"] is True
    assert len(sla_parsed["data"]) == 2

    # Execução 3: criação de chamado + validação de retorno estruturado
    create_result = await mcp.call_tool(
        "create_support_ticket",
        {
            "customer_code": "cli-001",
            "title": "Erro de leitura em pedágio",
            "priority": "high",
            "description": "Tag corporativa sem leitura em duas praças consecutivas.",
        },
    )
    create_parsed = json.loads(create_result.content[0].text)
    assert create_parsed["ok"] is True
    assert create_parsed["data"]["customer_code"] == "CLI-001"

    # Execução 4: consulta assíncrona de API REST externa
    ext_result = await mcp.call_tool("fetch_external_status", {"service_name": "billing-gateway"})
    ext_parsed = json.loads(ext_result.content[0].text)
    assert ext_parsed["ok"] is True
    assert ext_parsed["data"]["status"] == "operational"


def test_webhook_rejects_invalid_secret_and_accepts_valid_event() -> None:
    repo = InMemoryOperationsRepository()
    app = create_webhook_app(repo=repo, rest_client=FakeRestClient())
    client = TestClient(app)

    # Sem segredo -> 401
    unauthorized = client.post(
        "/webhook/n8n/triage",
        json={
            "source": "n8n",
            "customer_code": "CLI-001",
            "title": "Alerta automático de SLA",
            "priority": "critical",
            "description": "Fila de chamados críticos atingiu limite operacional.",
        },
    )
    assert unauthorized.status_code == 401

    # Com segredo válido -> 200
    authorized = client.post(
        "/webhook/n8n/triage",
        headers={"X-Webhook-Secret": "change-me-in-production"},
        json={
            "source": "teams",
            "customer_code": "CLI-001",
            "title": "Alerta automático de SLA",
            "priority": "critical",
            "description": "Fila de chamados críticos atingiu limite operacional.",
        },
    )
    assert authorized.status_code == 200
    body = authorized.json()
    assert body["ok"] is True
    assert body["external_service"]["status"] == "operational"
