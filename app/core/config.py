from functools import lru_cache

from pydantic import PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "Merchant Intelligence Copilot"
    ENVIRONMENT: str = "local"
    APP_ENV: str = "local"
    LOG_LEVEL: str = "INFO"

    DATABASE_URL: PostgresDsn
    APPLICATION_DATABASE_URL: str | None = None
    GROQ_API_KEY: SecretStr
    GROQ_MODEL: str = "openai/gpt-oss-20b"
    E2B_API_KEY: SecretStr
    QDRANT_URL: str = "http://localhost:6333"

    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    AUTH_REGISTRATION_ENABLED: bool | None = None
    AUTH_REQUIRE_EMAIL_VERIFICATION: bool = True
    AUTH_ACCESS_TOKEN_TTL_MINUTES: int = 15
    AUTH_REFRESH_TOKEN_TTL_DAYS: int = 30
    AUTH_SESSION_ABSOLUTE_TTL_DAYS: int = 30
    AUTH_JWT_SECRET: str = "local-development-only-change-before-staging"
    AUTH_JWT_ISSUER: str = "merchant-intelligence-copilot"
    AUTH_JWT_AUDIENCE: str = "merchant-intelligence-copilot-api"
    AUTH_COOKIE_SECURE: bool | None = None
    AUTH_COOKIE_SAMESITE: str = "lax"
    AUTH_CORS_ALLOWED_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"
    AUTH_ACTION_BASE_URL: str = "http://localhost:8000/auth/action"
    EMAIL_PROVIDER: str = "console"
    EMAIL_FROM: str = "no-reply@example.local"
    EMAIL_FROM_NAME: str = "Merchant Intelligence Copilot"
    EMAIL_REPLY_TO: str | None = None
    USESEND_API_KEY: str | None = None
    USESEND_BASE_URL: str = "https://app.usesend.com"
    USESEND_TIMEOUT_SECONDS: float = 10.0

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def sync_database_url(self) -> str:
        url = str(self.DATABASE_URL)
        if url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
        if url.startswith("postgresql+psycopg://"):
            return url.replace("postgresql+psycopg://", "postgresql+psycopg2://", 1)
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+psycopg2://", 1)
        return url

    @property
    def async_database_url(self) -> str:
        url = str(self.DATABASE_URL)
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+asyncpg://", 1)
        return url

@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]

settings: Settings = get_settings()

