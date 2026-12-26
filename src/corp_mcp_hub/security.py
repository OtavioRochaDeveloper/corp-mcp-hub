"""Guardrails de segurança para ferramentas MCP: LGPD, validação de borda e orçamento de tokens."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

EMAIL_RE = re.compile(r"([a-zA-Z0-9._%+-]{2})[a-zA-Z0-9._%+-]*(@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")
CNPJ_RE = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
CPF_RE = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")


class TicketSearchInput(BaseModel):
    """Contrato estrito de entrada para busca de chamados (previne inputs fora do domínio)."""

    status: Literal["open", "in_progress", "resolved", "closed"] | None = Field(
        default=None,
        description="Status do chamado para filtro exato.",
    )
    priority: Literal["low", "medium", "high", "critical"] | None = Field(
        default=None,
        description="Prioridade do chamado.",
    )
    customer_tier: Literal["enterprise", "mid_market", "smb"] | None = Field(
        default=None,
        description="Segmento B2B do cliente.",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=25,
        description="Limite máximo de registros retornados (protege a janela de contexto do LLM).",
    )


class TicketCreateInput(BaseModel):
    """Contrato estrito para criação de chamado corporativo via LLM/Agente."""

    customer_code: str = Field(
        ...,
        min_length=4,
        max_length=32,
        description="Código único do cliente B2B (ex: CLI-001).",
    )
    title: str = Field(..., min_length=5, max_length=180)
    priority: Literal["low", "medium", "high", "critical"] = Field(default="medium")
    description: str = Field(..., min_length=10, max_length=2000)

    @field_validator("customer_code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]{4,32}", normalized):
            raise ValueError("customer_code deve conter apenas letras, números, '-' ou '_'.")
        return normalized


def mask_pii_text(text: str) -> str:
    """Mascara e-mails, CPFs e CNPJs antes de expor dados ao contexto do LLM (LGPD)."""
    masked = EMAIL_RE.sub(r"\1***\2", text)
    masked = CNPJ_RE.sub("**.***.***/****-**", masked)
    masked = CPF_RE.sub("***.***.***-**", masked)
    return masked


def sanitize_payload_for_llm(payload: Any, max_chars: int = 6000) -> dict[str, Any]:
    """
    Aplica mascaramento PII recursivo e controla o tamanho do payload retornado
    para evitar estouro de janela de contexto e desperdício de tokens.
    """
    def _walk(obj: Any) -> Any:
        if isinstance(obj, str):
            return mask_pii_text(obj)
        if isinstance(obj, list):
            return [_walk(item) for item in obj]
        if isinstance(obj, dict):
            return {k: _walk(v) for k, v in obj.items()}
        return obj

    sanitized = _walk(payload)
    serialized = json.dumps(sanitized, ensure_ascii=False, default=str)

    if len(serialized) <= max_chars:
        return {
            "truncated": False,
            "estimated_tokens": max(1, len(serialized) // 4),
            "data": sanitized,
        }

    # Trunca de forma controlada preservando envelope JSON válido
    return {
        "truncated": True,
        "estimated_tokens": max(1, max_chars // 4),
        "warning": f"Resposta excedeu {max_chars} caracteres; refine os filtros (status, priority, limit).",
        "preview": serialized[:max_chars],
    }
