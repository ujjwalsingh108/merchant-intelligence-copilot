import ipaddress
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    PROJECT_NAME: str = "Merchant Intelligence Copilot"
    ENVIRONMENT: str = "local"
    APP_ENV: str = "local"
    LOG_LEVEL: str = "INFO"

    APPLICATION_DATABASE_URL: str | None = None
    APPLICATION_ADMIN_DATABASE_URL: str | None = None
    APPLICATION_RESTORE_DATABASE_URL: str | None = None
    APPLICATION_RUNTIME_DATABASE_URL: str | None = None
    ANALYTICS_DATABASE_URL: str | None = None
    ANALYTICS_DATABASE_ADMIN_URL: str | None = None
    ANALYTICS_RESTORE_DATABASE_URL: str | None = None
    ANALYTICS_RUNTIME_DATABASE_ROLE: str | None = None
    MIGRATION_TIMEOUT_SECONDS: int = Field(default=600, gt=0, le=3600)
    SEED_PROFILE: str = "disabled"
    ALLOW_DESTRUCTIVE_SEED_RESET: bool = False
    BACKUP_DIR: Path = Path.home() / ".merchant-intelligence-copilot" / "backups"
    GROQ_API_KEY: SecretStr | None = None
    GROQ_MODEL: str = "openai/gpt-oss-20b"
    LLM_PROVIDER: str = "groq"
    LLM_FALLBACK_ENABLED: bool = False
    LLM_FALLBACK_PROVIDER: str | None = None
    LLM_FALLBACK_ALLOW_REAL_COMPANY: bool = False
    BEDROCK_ENABLED: bool = False
    BEDROCK_MODEL_ID: str | None = None
    AWS_REGION: str | None = None
    QUERY_DEADLINE_SECONDS: float = Field(default=60.0, gt=0, le=300)
    LLM_REQUEST_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0, le=120)
    LLM_MAX_RETRIES: int = Field(default=2, ge=0, le=3)
    LLM_MAX_INPUT_TOKENS: int = Field(default=8192, gt=0, le=32768)
    LLM_MAX_OUTPUT_TOKENS: int = Field(default=2048, gt=0, le=8192)
    LLM_COMPANY_RPM_LIMIT: int = Field(default=60, gt=0, le=10000)
    LLM_COMPANY_TPM_LIMIT: int = Field(default=30000, gt=0, le=10000000)
    LLM_COMPANY_DAILY_TOKEN_LIMIT: int = Field(default=200000, gt=0, le=100000000)
    LLM_COMPANY_MONTHLY_COST_LIMIT_USD: float = Field(default=0, ge=0, le=1000000)
    LLM_COMPANY_CONCURRENCY_LIMIT: int = Field(default=2, gt=0, le=100)
    LLM_GROQ_INPUT_USD_PER_MILLION: float = Field(default=0, ge=0, le=10000)
    LLM_GROQ_OUTPUT_USD_PER_MILLION: float = Field(default=0, ge=0, le=10000)
    LLM_BEDROCK_INPUT_USD_PER_MILLION: float = Field(default=0, ge=0, le=10000)
    LLM_BEDROCK_OUTPUT_USD_PER_MILLION: float = Field(default=0, ge=0, le=10000)
    LLM_LEDGER_FAIL_CLOSED: bool = True
    E2B_API_KEY: SecretStr | None = None
    E2B_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0, le=120)
    E2B_TERMINATION_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=30)
    CHART_GENERATION_MODE: str = "e2b"
    QDRANT_URL: str = "http://localhost:6333"
    QDRANT_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0, le=30)
    EMBEDDING_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0, le=60)
    CACHE_LOOKUP_FAIL_OPEN: bool = True
    CACHE_STORE_FAIL_OPEN: bool = True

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
    ALLOWED_HOSTS: str = "localhost,127.0.0.1,testserver,test"
    TRUSTED_PROXY_CIDRS: str = ""
    MAX_REQUEST_BODY_BYTES: int = Field(default=1_048_576, ge=1_024, le=10_485_760)
    API_DOCS_ENABLED: bool | None = None
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_FAIL_CLOSED: bool = True
    RATE_LIMIT_REDIS_URL: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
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

    @field_validator("AUTH_CORS_ALLOWED_ORIGINS")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        if value.strip() == "[]":
            return value
        for origin in _comma_separated(value):
            parsed = urlsplit(origin)
            try:
                port = parsed.port
            except ValueError:
                raise ValueError("AUTH_CORS_ALLOWED_ORIGINS must contain HTTP(S) origins") from None
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.path != ""
                or parsed.query
                or parsed.fragment
                or "*" in origin
                or (port is not None and not 1 <= port <= 65535)
            ):
                raise ValueError("AUTH_CORS_ALLOWED_ORIGINS must contain HTTP(S) origins")
        return value

    @field_validator("ALLOWED_HOSTS")
    @classmethod
    def validate_allowed_hosts(cls, value: str) -> str:
        for host in _comma_separated(value):
            if host == "*" or "/" in host or "://" in host:
                raise ValueError("ALLOWED_HOSTS must contain explicit hostnames or IP addresses")
            try:
                ipaddress.ip_address(host)
            except ValueError:
                labels = host.rstrip(".").split(".")
                if len(host) > 253 or any(
                    not label
                    or len(label) > 63
                    or label[0] == "-"
                    or label[-1] == "-"
                    or not all(char.isalnum() or char == "-" for char in label)
                    for label in labels
                ):
                    raise ValueError(
                        "ALLOWED_HOSTS must contain explicit hostnames or IP addresses"
                    ) from None
        return value

    @field_validator("TRUSTED_PROXY_CIDRS")
    @classmethod
    def validate_trusted_proxy_cidrs(cls, value: str) -> str:
        for cidr in _comma_separated(value):
            try:
                network = ipaddress.ip_network(cidr, strict=False)
            except ValueError:
                raise ValueError("TRUSTED_PROXY_CIDRS must contain valid CIDR ranges") from None
            if network.prefixlen == 0:
                raise ValueError("TRUSTED_PROXY_CIDRS cannot trust an entire address family")
        return value

    @field_validator("RATE_LIMIT_REDIS_URL")
    @classmethod
    def validate_rate_limit_redis_url(cls, value: SecretStr) -> SecretStr:
        parsed = urlsplit(value.get_secret_value())
        try:
            port = parsed.port
        except ValueError:
            raise ValueError("RATE_LIMIT_REDIS_URL must use a valid port") from None
        if (
            parsed.scheme not in {"redis", "rediss"}
            or not parsed.hostname
            or not re.fullmatch(r"/\d+", parsed.path)
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError("RATE_LIMIT_REDIS_URL must be a Redis URL with a database number")
        return value

    @field_validator("LLM_PROVIDER", "LLM_FALLBACK_PROVIDER")
    @classmethod
    def validate_llm_provider(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if normalized not in {"groq", "bedrock"}:
            raise ValueError("LLM provider must be 'groq' or 'bedrock'")
        return normalized

    @field_validator("CHART_GENERATION_MODE")
    @classmethod
    def validate_chart_generation_mode(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"e2b", "disabled"}:
            raise ValueError("CHART_GENERATION_MODE must be 'e2b' or 'disabled'")
        return normalized

    @field_validator("SEED_PROFILE")
    @classmethod
    def validate_seed_profile(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"disabled", "demo", "test"}:
            raise ValueError("SEED_PROFILE must be 'disabled', 'demo', or 'test'")
        return normalized

    @field_validator("GROQ_MODEL", "BEDROCK_MODEL_ID")
    @classmethod
    def validate_model_id(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or len(value) > 256):
            raise ValueError("Model IDs must be non-empty and at most 256 characters")
        return value

    @property
    def cors_allowed_origins(self) -> list[str]:
        if self.AUTH_CORS_ALLOWED_ORIGINS.strip() == "[]":
            return []
        return _comma_separated(self.AUTH_CORS_ALLOWED_ORIGINS)

    @property
    def allowed_hosts(self) -> list[str]:
        return _comma_separated(self.ALLOWED_HOSTS)

    @property
    def trusted_proxy_networks(self) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        return tuple(
            ipaddress.ip_network(cidr, strict=False)
            for cidr in _comma_separated(self.TRUSTED_PROXY_CIDRS)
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


def _comma_separated(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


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
