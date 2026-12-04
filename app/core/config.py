from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Application
    app_name: str
    api_version: str
    app_description: str

    # Database
    mongodb_uri: str
    mongodb_database: str

    # AI Configuration
    ai_provider: Literal["openai", "gemini"]
    ai_model: str
    ai_prompt_path: str

    # API Keys
    openai_api_key: str | None = None
    gemini_api_key: str | None = None

    # iFood Review integration
    ifood_enabled: bool = False
    ifood_base_url: str = "https://merchant-api.ifood.com.br"
    ifood_client_id: str | None = None
    ifood_client_secret: str | None = None
    ifood_request_timeout_seconds: float = 15.0
    ifood_token_refresh_margin_seconds: int = 300
    ifood_token_encryption_key: str | None = None
    ifood_default_merchant_id: str = "16252627-2e04-4696-babb-23179a25b222"
    ifood_default_timezone: str = "America/Sao_Paulo"

    # Demonstration dataset
    demo_enabled: bool = True
    demo_tenant_id: str = "nuvem-roxa-001"
    api_default_tenant_id: str = "default"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()