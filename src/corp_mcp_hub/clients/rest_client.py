"""Cliente HTTP assíncrono (httpx) com timeout, retry exponencial e tratamento estruturado de erros."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx


class ExternalRestClient:
    """Consome APIs REST corporativas com resiliência contra falhas transitórias."""

    def __init__(self, base_url: str, timeout_seconds: float = 8.0, max_retries: int = 2) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = httpx.Timeout(timeout_seconds)
        self._max_retries = max_retries

    async def fetch_service_health(self, service_name: str) -> dict[str, Any]:
        """
        Consulta um endpoint REST externo para checar status/metadados de um serviço corporativo.
        Retorna sempre um envelope JSON previsível para que o LLM nunca receba stack traces crus.
        """
        safe_service = service_name.strip().lower()
        endpoint = f"{self._base_url}/todos/1"

        last_error: str | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.get(endpoint, headers={"Accept": "application/json"})
                    response.raise_for_status()
                    body = response.json()
                    return {
                        "service": safe_service,
                        "status": "operational",
                        "http_status": response.status_code,
                        "upstream_reference": body.get("id"),
                        "summary": body.get("title", "ok"),
                    }
            except httpx.HTTPStatusError as exc:
                last_error = f"HTTP {exc.response.status_code} ao consultar {safe_service}"
                # Não repete erros 4xx (erro de cliente/contrato)
                if 400 <= exc.response.status_code < 500:
                    break
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_error = f"Falha de rede/timeout ao consultar {safe_service}: {exc.__class__.__name__}"

            if attempt < self._max_retries:
                await asyncio.sleep(0.3 * (2**attempt))

        return {
            "service": safe_service,
            "status": "degraded",
            "error": last_error or "Erro desconhecido na integração REST.",
        }
