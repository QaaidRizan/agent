from functools import lru_cache
from uuid import UUID

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    auth_enabled: bool = True
    agent_chat_enabled: bool = False
    agent_chat_sandbox_writes: bool = False
    agent_chat_sandbox_date_patch: bool = False
    development_user_id: UUID = UUID("00000000-0000-0000-0000-000000000001")
    database_url: str = Field(repr=False)
    direct_url: str | None = Field(default=None, repr=False)
    secret_encryption_key_v1: str | None = Field(default=None, repr=False)
    supabase_url: str | None = None
    supabase_publishable_key: str | None = Field(default=None, repr=False)
    supabase_jwks_url: str | None = None
    supabase_jwt_secret: str | None = Field(default=None, repr=False)
    frontend_origin: str = "http://localhost:3000"
    allow_insecure_local_connections: bool = False
    gemini_api_key: SecretStr | None = Field(default=None, repr=False)
    openai_api_key: SecretStr | None = Field(default=None, repr=False)
    anthropic_api_key: SecretStr | None = Field(default=None, repr=False)
    deepseek_api_key: SecretStr | None = Field(default=None, repr=False)
    groq_api_key: SecretStr | None = Field(default=None, repr=False)
    audit_write_timeout_seconds: int = Field(default=15, ge=1, le=60)
    langfuse_public_key: SecretStr | None = Field(default=None, repr=False)
    langfuse_secret_key: SecretStr | None = Field(default=None, repr=False)
    langfuse_base_url: str | None = None
    langfuse_environment: str = "development"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @field_validator("database_url")
    @classmethod
    def async_database_url(cls, value: str) -> str:
        url = make_url(value).difference_update_query(["pgbouncer"])
        if url.drivername in {"postgres", "postgresql"}:
            url = url.set(drivername="postgresql+asyncpg")
        if url.drivername != "postgresql+asyncpg":
            raise ValueError("DATABASE_URL must be a PostgreSQL URL")
        if url.port == 6543:
            url = url.update_query_dict({"prepared_statement_cache_size": "0"})
        return url.render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()
