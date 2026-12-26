"""Servidor MCP Corporativo em Python (FastMCP) conectando LLMs ao PostgreSQL e APIs REST."""

from __future__ import annotations

import logging
from typing import Any

from mcp.server.mcpserver import MCPServer
from pydantic import ValidationError

from corp_mcp_hub.clients.rest_client import ExternalRestClient
from corp_mcp_hub.config import get_settings
from corp_mcp_hub.db import OperationsRepository, PostgresOperationsRepository
from corp_mcp_hub.security import (
    TicketCreateInput,
    TicketSearchInput,
    sanitize_payload_for_llm,
)

logger = logging.getLogger("corp_mcp_hub")


def build_mcp_server(
    repo: OperationsRepository,
    rest_client: ExternalRestClient,
    max_response_chars: int = 6000,
) -> MCPServer:
    """
    Factory do servidor MCP (SDK v2) com injeção de dependência.
    Permite rodar com PostgresOperationsRepository em produção e InMemoryOperationsRepository nos testes/evals.
    """
    mcp = MCPServer(
        name="corp-mcp-hub",
        instructions=(
            "Você é um assistente de operações corporativas B2B. "
            "Use sempre as ferramentas MCP disponíveis para consultar dados reais no PostgreSQL "
            "antes de responder. Nunca invente IDs de chamados, valores de SLA ou status de serviços."
        ),
    )

    @mcp.tool()
    def search_tickets(
        status: str | None = None,
        priority: str | None = None,
        customer_tier: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """
        Consulta chamados corporativos no PostgreSQL com filtros seguros (JOIN tickets + customers).
        Use quando o usuário pedir chamados abertos, críticos, por segmento B2B ou histórico operacional.
        Valores aceitos:
        - status: open | in_progress | resolved | closed
        - priority: low | medium | high | critical
        - customer_tier: enterprise | mid_market | smb
        - limit: 1 a 25
        """
        try:
            validated = TicketSearchInput(
                status=status,
                priority=priority,
                customer_tier=customer_tier,
                limit=limit,
            )
        except ValidationError as exc:
            return {
                "ok": False,
                "error_type": "validation_error",
                "details": exc.errors(include_url=False),
            }

        rows = repo.search_tickets(validated)
        envelope = sanitize_payload_for_llm(rows, max_chars=max_response_chars)
        return {
            "ok": True,
            "count": len(rows),
            **envelope,
        }

    @mcp.tool()
    def get_sla_metrics_by_tier() -> dict[str, Any]:
        """
        Retorna métricas agregadas de SLA (total de chamados, ativos, violações de SLA e tempo médio
        de resolução em minutos) agrupadas por segmento de cliente B2B (enterprise, mid_market, smb).
        """
        metrics = repo.get_sla_metrics_by_tier()
        envelope = sanitize_payload_for_llm(metrics, max_chars=max_response_chars)
        return {"ok": True, **envelope}

    @mcp.tool()
    def create_support_ticket(
        customer_code: str,
        title: str,
        priority: str = "medium",
        description: str = "",
    ) -> dict[str, Any]:
        """
        Cria um novo chamado corporativo no PostgreSQL de forma transacional e registra evento de auditoria.
        Sempre valide o customer_code (ex: CLI-001) antes de confirmar a abertura ao usuário.
        """
        try:
            validated = TicketCreateInput(
                customer_code=customer_code,
                title=title,
                priority=priority,
                description=description,
            )
        except ValidationError as exc:
            return {
                "ok": False,
                "error_type": "validation_error",
                "details": exc.errors(include_url=False),
            }

        try:
            created = repo.create_ticket(validated, actor="mcp-agent")
        except LookupError as exc:
            return {"ok": False, "error_type": "not_found", "message": str(exc)}

        envelope = sanitize_payload_for_llm(created, max_chars=max_response_chars)
        return {"ok": True, **envelope}

    @mcp.tool()
    async def fetch_external_status(service_name: str) -> dict[str, Any]:
        """
        Consulta uma API REST externa de forma assíncrona (httpx) para verificar a saúde operacional
        de um serviço corporativo (ex: billing-gateway, tag-reader, pix-automatico).
        """
        if not service_name or len(service_name.strip()) < 2:
            return {
                "ok": False,
                "error_type": "validation_error",
                "message": "Informe o nome do serviço corporativo (mínimo 2 caracteres).",
            }

        result = await rest_client.fetch_service_health(service_name)
        envelope = sanitize_payload_for_llm(result, max_chars=max_response_chars)
        return {"ok": True, **envelope}

    @mcp.resource("corp://schema/tickets")
    def get_tickets_schema_doc() -> str:
        """Documentação estruturada do modelo de dados de chamados para contexto do LLM."""
        return (
            "Tabelas disponíveis via ferramentas MCP:\n"
            "- customers(customer_code, company_name, tier[enterprise|mid_market|smb])\n"
            "- tickets(id, customer_id, title, status[open|in_progress|resolved|closed], "
            "priority[low|medium|high|critical], sla_breached, resolution_minutes)\n"
            "Regra LGPD: e-mails, CPFs e CNPJs são mascarados automaticamente antes do retorno."
        )

    @mcp.prompt()
    def triage_incident(customer_code: str, symptom: str) -> str:
        """Template de prompt estruturado com persona e guardrails para triagem de incidentes B2B."""
        return (
            "Você é o Agente de Triagem Operacional B2B.\n"
            f"Cliente informado: {customer_code}\n"
            f"Sintoma relatado: {symptom}\n\n"
            "Procedimento obrigatório:\n"
            "1. Execute search_tickets para verificar se já existe chamado aberto para evitar duplicidade.\n"
            "2. Execute fetch_external_status no serviço impactado para confirmar se há degradação externa.\n"
            "3. Só acione create_support_ticket se não houver incidente ativo equivalente.\n"
            "4. Nunca invente números de protocolo, datas ou dados financeiros não retornados pelas ferramentas."
        )

    return mcp


def create_production_mcp() -> MCPServer:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    repo = PostgresOperationsRepository(settings.database_url)
    rest_client = ExternalRestClient(
        base_url=settings.external_api_base_url,
        timeout_seconds=settings.http_timeout_seconds,
        max_retries=settings.http_max_retries,
    )
    return build_mcp_server(
        repo=repo,
        rest_client=rest_client,
        max_response_chars=settings.max_response_chars,
    )


if __name__ == "__main__":
    server = create_production_mcp()
    server.run(transport="stdio")
