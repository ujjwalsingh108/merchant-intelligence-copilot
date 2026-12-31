from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    PROJECT_NAME: str = "Merchant Intelligence Copilot"
    ENVIRONMENT: str = "local"
    APP_ENV: str = "local"
    LOG_LEVEL: str = "INFO"

    APPLICATION_DATABASE_URL: str | None = None
    APPLICATION_ADMIN_DATABASE_URL: str | None = None
    APPLICATION_RUNTIME_DATABASE_URL: str | None = None
    ANALYTICS_DATABASE_URL: str | None = None
    ANALYTICS_DATABASE_ADMIN_URL: str | None = None
    ANALYTICS_RUNTIME_DATABASE_ROLE: str | None = None
    GROQ_API_KEY: SecretStr
    GROQ_MODEL: str = "openai/gpt-oss-20b"
    E2B_API_KEY: SecretStr
    QDRANT_URL: str = "http://localhost:6333"

    DB_POOL_SIZE: int = Field(default=10, gt=0)
    DB_MAX_OVERFLOW: int = Field(default=20, ge=0)

    AUTH_REGISTRATION_ENABLED: bool | None = None
    AUTH_REQUIRE_EMAIL_VERIFICATION: bool = True
    AUTH_ACCESS_TOKEN_TTL_MINUTES: int = Field(default=15, gt=0)
    AUTH_REFRESH_TOKEN_TTL_DAYS: int = Field(default=30, gt=0)
    AUTH_SESSION_ABSOLUTE_TTL_DAYS: int = Field(default=30, gt=0)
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
    RESEND_API_KEY: str | None = None
    RESEND_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)
    DEMO_DATA_SOURCE_ENABLED: bool = True
    DEMO_ANALYTICS_ROLE: str = "olist_demo_reader"
    APPLICATION_RUNTIME_DATABASE_ROLE: str | None = None
    SEMANTIC_CACHE_TTL_HOURS: int = Field(default=24, gt=0)
    TENANT_QUERY_TIMEOUT_MS: int = Field(default=10_000, gt=0)
    TENANT_QUERY_MAX_ROWS: int = Field(default=500, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    @property
    def application_async_database_url(self) -> str:
        url = self.APPLICATION_RUNTIME_DATABASE_URL or self.APPLICATION_DATABASE_URL
        if not url:
            raise RuntimeError(
                "APPLICATION_RUNTIME_DATABASE_URL or APPLICATION_DATABASE_URL is required"
            )
        return _async_postgres_url(_runtime_database_host(url, self.ENVIRONMENT))

    @property
    def analytics_async_database_url(self) -> str:
        if not self.ANALYTICS_DATABASE_URL:
            raise RuntimeError("ANALYTICS_DATABASE_URL is required")
        url = self.ANALYTICS_DATABASE_URL
        return _async_postgres_url(_runtime_database_host(url, self.ENVIRONMENT))

    @property
    def application_admin_sync_database_url(self) -> str:
        if not self.APPLICATION_ADMIN_DATABASE_URL:
            raise RuntimeError("APPLICATION_ADMIN_DATABASE_URL is required for admin operations")
        return _sync_postgres_url(self.APPLICATION_ADMIN_DATABASE_URL)

    @property
    def analytics_admin_sync_database_url(self) -> str:
        if not self.ANALYTICS_DATABASE_ADMIN_URL:
            raise RuntimeError("ANALYTICS_DATABASE_ADMIN_URL is required for admin operations")
        return _sync_postgres_url(self.ANALYTICS_DATABASE_ADMIN_URL)


def _async_postgres_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    if url.startswith("postgresql+psycopg://"):
        return url.replace("postgresql+psycopg://", "postgresql+asyncpg://", 1)
    return url


def _runtime_database_host(url: str, environment: str) -> str:
    if environment.lower() == "docker":
        return url
    parsed = make_url(url)
    if parsed.host == "host.docker.internal":
        return parsed.set(host="127.0.0.1").render_as_string(hide_password=False)
    return url


def _sync_postgres_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg2://", 1)
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
    if url.startswith("postgresql+psycopg://"):
        return url.replace("postgresql+psycopg://", "postgresql+psycopg2://", 1)
    return url


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


settings: Settings = get_settings()
