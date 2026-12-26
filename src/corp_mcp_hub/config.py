"""Configuração tipada via variáveis de ambiente (12-Factor App)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql://mcp_user:mcp_secret_dev@localhost:5432/corp_ops"
    external_api_base_url: str = "https://jsonplaceholder.typicode.com"
    http_timeout_seconds: float = 8.0
    http_max_retries: int = 2
    webhook_secret: str = "change-me-in-production"
    max_result_rows: int = 25
    max_response_chars: int = 6000
    log_level: str = "INFO"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
