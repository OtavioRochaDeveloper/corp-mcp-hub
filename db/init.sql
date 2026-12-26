-- Schema corporativo de operações B2B e chamados para demonstração de MCP + SQL
CREATE TABLE IF NOT EXISTS customers (
    id SERIAL PRIMARY KEY,
    customer_code VARCHAR(32) UNIQUE NOT NULL,
    company_name VARCHAR(120) NOT NULL,
    tier VARCHAR(20) NOT NULL CHECK (tier IN ('enterprise', 'mid_market', 'smb')),
    contact_email VARCHAR(120) NOT NULL,
    tax_id VARCHAR(32) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tickets (
    id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    title VARCHAR(180) NOT NULL,
    description TEXT NOT NULL,
    status VARCHAR(24) NOT NULL CHECK (status IN ('open', 'in_progress', 'resolved', 'closed')),
    priority VARCHAR(16) NOT NULL CHECK (priority IN ('low', 'medium', 'high', 'critical')),
    sla_breached BOOLEAN NOT NULL DEFAULT FALSE,
    resolution_minutes INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ticket_events (
    id SERIAL PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    event_type VARCHAR(40) NOT NULL,
    actor VARCHAR(80) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tickets_status_priority ON tickets (status, priority);
CREATE INDEX IF NOT EXISTS idx_tickets_customer_id ON tickets (customer_id);

-- Seed realista para consultas imediatas via MCP
INSERT INTO customers (customer_code, company_name, tier, contact_email, tax_id)
VALUES
    ('CLI-001', 'LogiFrota Transportes LTDA', 'enterprise', 'ops@logifrota.com.br', '12.345.678/0001-90'),
    ('CLI-002', 'NorteSul Distribuidora SA', 'enterprise', 'ti@nortesul.com.br', '98.765.432/0001-10'),
    ('CLI-003', 'VeloCargo Express', 'mid_market', 'gestao@velocargo.com.br', '45.678.901/0001-22'),
    ('CLI-004', 'Alfa Serviços Urbanos', 'smb', 'contato@alfaurbanos.com.br', '33.222.111/0001-44')
ON CONFLICT (customer_code) DO NOTHING;

INSERT INTO tickets (customer_id, title, description, status, priority, sla_breached, resolution_minutes)
VALUES
    (1, 'Falha na leitura de tag em pórtico Free Flow', 'Veículos da frota pesada não registraram passagem automática no lote 14.', 'open', 'critical', TRUE, NULL),
    (1, 'Migração de faturamento para Pix Automático', 'Solicitação de habilitação de Pix Automático para 45 veículos ativos.', 'in_progress', 'high', FALSE, NULL),
    (2, 'Contestação de estadia em duplicidade', 'Cobrança duplicada registrada na fatura fechada de dezembro.', 'resolved', 'medium', FALSE, 95),
    (3, 'Desbloqueio operacional de frota pós-pagamento', 'Comprovante liquidado; cliente aguarda liberação em até 3 horas.', 'open', 'high', FALSE, NULL),
    (4, 'Dúvida sobre reajuste contratual IPCA', 'Solicitação de detalhamento do cálculo na última fatura.', 'closed', 'low', FALSE, 42);
