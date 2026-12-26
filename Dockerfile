FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# Instala dependências antes de copiar o código para otimizar cache de camadas Docker
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY tests/ ./tests/

# Executa como usuário sem privilégios de root (hardening básico em containers Linux)
RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

CMD ["uvicorn", "corp_mcp_hub.webhook_api:app", "--host", "0.0.0.0", "--port", "8000"]
