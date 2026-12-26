"""Camada de acesso ao PostgreSQL com queries 100% parametrizadas e contrato de repositório."""

from __future__ import annotations

from typing import Any, Protocol
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from corp_mcp_hub.security import TicketCreateInput, TicketSearchInput


class OperationsRepository(Protocol):
    """Contrato abstrato (Repository Pattern) para facilitar testes e troca de backend."""

    def search_tickets(self, params: TicketSearchInput) -> list[dict[str, Any]]: ...
    def get_sla_metrics_by_tier(self) -> list[dict[str, Any]]: ...
    def create_ticket(self, payload: TicketCreateInput, actor: str) -> dict[str, Any]: ...


class PostgresOperationsRepository:
    """Implementação de produção em PostgreSQL usando psycopg3 + ConnectionPool."""

    def __init__(self, database_url: str) -> None:
        self._pool = ConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=5,
            kwargs={"row_factory": dict_row},
            open=True,
        )

    def close(self) -> None:
        self._pool.close()

    def search_tickets(self, params: TicketSearchInput) -> list[dict[str, Any]]:
        """
        Busca chamados com JOIN em customers usando parâmetros bind (%s).
        Nenhuma entrada do usuário é interpolada na string SQL (imune a SQL Injection).
        """
        conditions: list[str] = ["1 = 1"]
        values: list[Any] = []

        if params.status is not None:
            conditions.append("t.status = %s")
            values.append(params.status)

        if params.priority is not None:
            conditions.append("t.priority = %s")
            values.append(params.priority)

        if params.customer_tier is not None:
            conditions.append("c.tier = %s")
            values.append(params.customer_tier)

        where_clause = " AND ".join(conditions)
        values.append(params.limit)

        query = f"""
            SELECT
                t.id AS ticket_id,
                c.customer_code,
                c.company_name,
                c.tier AS customer_tier,
                c.contact_email,
                t.title,
                t.status,
                t.priority,
                t.sla_breached,
                t.resolution_minutes,
                t.created_at
            FROM tickets t
            INNER JOIN customers c ON c.id = t.customer_id
            WHERE {where_clause}
            ORDER BY
                CASE t.priority
                    WHEN 'critical' THEN 1
                    WHEN 'high' THEN 2
                    WHEN 'medium' THEN 3
                    ELSE 4
                END,
                t.created_at DESC
            LIMIT %s;
        """

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(query, values)
                return list(cur.fetchall())

    def get_sla_metrics_by_tier(self) -> list[dict[str, Any]]:
        """Agregação analítica (GROUP BY + FILTER + AVG) de SLA por segmento B2B."""
        query = """
            SELECT
                c.tier AS customer_tier,
                COUNT(t.id) AS total_tickets,
                COUNT(t.id) FILTER (WHERE t.status IN ('open', 'in_progress')) AS active_tickets,
                COUNT(t.id) FILTER (WHERE t.sla_breached IS TRUE) AS sla_breached_count,
                ROUND(AVG(t.resolution_minutes)::numeric, 1) AS avg_resolution_minutes
            FROM customers c
            LEFT JOIN tickets t ON t.customer_id = c.id
            GROUP BY c.tier
            ORDER BY total_tickets DESC;
        """

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(query)
                return list(cur.fetchall())

    def create_ticket(self, payload: TicketCreateInput, actor: str) -> dict[str, Any]:
        """Criação transacional de chamado + registro de evento de auditoria."""
        with self._pool.connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT id, company_name FROM customers WHERE customer_code = %s;",
                        (payload.customer_code,),
                    )
                    customer = cur.fetchone()
                    if not customer:
                        raise LookupError(f"Cliente '{payload.customer_code}' não encontrado.")

                    cur.execute(
                        """
                        INSERT INTO tickets (customer_id, title, description, status, priority)
                        VALUES (%s, %s, %s, 'open', %s)
                        RETURNING id, title, status, priority, created_at;
                        """,
                        (customer["id"], payload.title, payload.description, payload.priority),
                    )
                    created = dict(cur.fetchone())

                    cur.execute(
                        """
                        INSERT INTO ticket_events (ticket_id, event_type, actor, payload)
                        VALUES (%s, 'ticket_created', %s, %s::jsonb);
                        """,
                        (
                            created["id"],
                            actor,
                            f'{{"customer_code": "{payload.customer_code}", "priority": "{payload.priority}"}}',
                        ),
                    )

                    created["customer_code"] = payload.customer_code
                    created["company_name"] = customer["company_name"]
                    return created


class InMemoryOperationsRepository:
    """Repositório determinístico em memória para testes unitários e Eval Harness sem Postgres."""

    def __init__(self) -> None:
        self.customers = {
            "CLI-001": {
                "customer_code": "CLI-001",
                "company_name": "LogiFrota Transportes LTDA",
                "tier": "enterprise",
                "contact_email": "ops@logifrota.com.br",
            },
            "CLI-003": {
                "customer_code": "CLI-003",
                "company_name": "VeloCargo Express",
                "tier": "mid_market",
                "contact_email": "gestao@velocargo.com.br",
            },
        }
        self.tickets: list[dict[str, Any]] = [
            {
                "ticket_id": 1,
                "customer_code": "CLI-001",
                "company_name": "LogiFrota Transportes LTDA",
                "customer_tier": "enterprise",
                "contact_email": "ops@logifrota.com.br",
                "title": "Falha na leitura de tag em pórtico Free Flow",
                "status": "open",
                "priority": "critical",
                "sla_breached": True,
                "resolution_minutes": None,
            },
            {
                "ticket_id": 2,
                "customer_code": "CLI-003",
                "company_name": "VeloCargo Express",
                "customer_tier": "mid_market",
                "contact_email": "gestao@velocargo.com.br",
                "title": "Desbloqueio operacional de frota pós-pagamento",
                "status": "resolved",
                "priority": "high",
                "sla_breached": False,
                "resolution_minutes": 60,
            },
        ]

    def search_tickets(self, params: TicketSearchInput) -> list[dict[str, Any]]:
        results = self.tickets
        if params.status:
            results = [t for t in results if t["status"] == params.status]
        if params.priority:
            results = [t for t in results if t["priority"] == params.priority]
        if params.customer_tier:
            results = [t for t in results if t["customer_tier"] == params.customer_tier]
        return results[: params.limit]

    def get_sla_metrics_by_tier(self) -> list[dict[str, Any]]:
        buckets: dict[str, list[dict[str, Any]]] = {}
        for ticket in self.tickets:
            buckets.setdefault(ticket["customer_tier"], []).append(ticket)

        metrics: list[dict[str, Any]] = []
        for tier, items in buckets.items():
            resolved_times = [t["resolution_minutes"] for t in items if t["resolution_minutes"] is not None]
            metrics.append(
                {
                    "customer_tier": tier,
                    "total_tickets": len(items),
                    "active_tickets": sum(1 for t in items if t["status"] in ("open", "in_progress")),
                    "sla_breached_count": sum(1 for t in items if t["sla_breached"]),
                    "avg_resolution_minutes": round(sum(resolved_times) / len(resolved_times), 1)
                    if resolved_times
                    else None,
                }
            )
        return metrics

    def create_ticket(self, payload: TicketCreateInput, actor: str) -> dict[str, Any]:
        customer = self.customers.get(payload.customer_code)
        if not customer:
            raise LookupError(f"Cliente '{payload.customer_code}' não encontrado.")

        new_id = len(self.tickets) + 1
        record = {
            "ticket_id": new_id,
            "customer_code": payload.customer_code,
            "company_name": customer["company_name"],
            "customer_tier": customer["tier"],
            "contact_email": customer["contact_email"],
            "title": payload.title,
            "status": "open",
            "priority": payload.priority,
            "sla_breached": False,
            "resolution_minutes": None,
            "created_by": actor,
        }
        self.tickets.append(record)
        return record
