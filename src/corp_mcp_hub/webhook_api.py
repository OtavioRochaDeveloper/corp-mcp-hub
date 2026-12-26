"""Gateway HTTP FastAPI para integração com n8n, Microsoft Teams e catálogo JSON Schema."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from corp_mcp_hub.clients.rest_client import ExternalRestClient
from corp_mcp_hub.config import get_settings
from corp_mcp_hub.db import (
    InMemoryOperationsRepository,
    OperationsRepository,
    PostgresOperationsRepository,
)
from corp_mcp_hub.security import TicketCreateInput, TicketSearchInput, sanitize_payload_for_llm


class WebhookTriageRequest(BaseModel):
    """Payload padronizado recebido de fluxos n8n ou bot do Microsoft Teams."""

    source: str = Field(default="n8n", description="Origem do evento (n8n, teams, librechat).")
    customer_code: str = Field(..., min_length=4, max_length=32)
    title: str = Field(..., min_length=5, max_length=180)
    priority: str = Field(default="high")
    description: str = Field(..., min_length=10, max_length=2000)
    service_name: str = Field(default="billing-gateway")


def create_webhook_app(
    repo: OperationsRepository | None = None,
    rest_client: ExternalRestClient | None = None,
) -> FastAPI:
    settings = get_settings()
    active_repo = repo or _init_repo_or_fallback(settings.database_url)
    active_client = rest_client or ExternalRestClient(
        base_url=settings.external_api_base_url,
        timeout_seconds=settings.http_timeout_seconds,
        max_retries=settings.http_max_retries,
    )

    app = FastAPI(
        title="Corporate MCP Hub - Webhook & Schema Gateway",
        version="1.0.0",
        description="Integração operacional entre agentes MCP, n8n, Microsoft Teams e PostgreSQL.",
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "corp-mcp-hub"}

    @app.get("/tools/schemas")
    def list_tool_schemas() -> dict[str, Any]:
        """Expõe os JSON Schemas oficiais das entradas das ferramentas MCP para documentação e Evals."""
        return {
            "tools": {
                "search_tickets": TicketSearchInput.model_json_schema(),
                "create_support_ticket": TicketCreateInput.model_json_schema(),
            }
        }

    @app.post("/webhook/n8n/triage")
    async def triage_webhook(
        payload: WebhookTriageRequest,
        x_webhook_secret: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """
        Recebe um evento de automação (n8n / Microsoft Teams), valida o segredo via comparação
        em tempo constante, consulta o status do serviço externo e registra o chamado no PostgreSQL.
        """
        if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, settings.webhook_secret):
            raise HTTPException(status_code=401, detail="Assinatura X-Webhook-Secret inválida.")

        ticket_input = TicketCreateInput(
            customer_code=payload.customer_code,
            title=payload.title,
            priority=payload.priority,
            description=payload.description,
        )

        try:
            created = active_repo.create_ticket(ticket_input, actor=f"webhook:{payload.source}")
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        service_status = await active_client.fetch_service_health(payload.service_name)
        return {
            "ok": True,
            "ticket": sanitize_payload_for_llm(created, max_chars=settings.max_response_chars)["data"],
            "external_service": service_status,
        }

    return app


def _init_repo_or_fallback(database_url: str) -> OperationsRepository:
    try:
        return PostgresOperationsRepository(database_url)
    except (OSError, RuntimeError, ValueError):
        return InMemoryOperationsRepository()


app = create_webhook_app()
