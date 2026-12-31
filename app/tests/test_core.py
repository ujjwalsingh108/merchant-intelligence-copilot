import json
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Response
from pydantic import SecretStr

from app.api.dependencies import set_auth_cookies
from app.core.config import Settings, settings
from app.core.database import check_db_health
from app.core.logging import JsonFormatter


def test_settings_url_conversion_and_secret_masking() -> None:
    cfg = Settings(
        ANALYTICS_DATABASE_ADMIN_URL="postgresql://admin:secret@localhost:5432/olist_db",
        GROQ_API_KEY=SecretStr("gsk_test_key"),
        E2B_API_KEY=SecretStr("e2b_test_key"),
    )
    assert cfg.analytics_admin_sync_database_url.startswith("postgresql+psycopg2://")
    assert "gsk_test_key" not in repr(cfg.GROQ_API_KEY)
    assert cfg.GROQ_MODEL == "openai/gpt-oss-20b"


def test_settings_select_separate_runtime_and_admin_databases() -> None:
    cfg = Settings(
        APPLICATION_RUNTIME_DATABASE_URL="postgresql://app_runtime:secret@localhost:5432/app_db",
        APPLICATION_ADMIN_DATABASE_URL="postgresql://app_admin:secret@localhost:5432/app_db",
        ANALYTICS_DATABASE_URL="postgresql://analytics_runtime:secret@localhost:5432/olist_db",
        ANALYTICS_DATABASE_ADMIN_URL="postgresql://analytics_admin:secret@localhost:5432/olist_db",
        GROQ_API_KEY=SecretStr("gsk_test_key"),
        E2B_API_KEY=SecretStr("e2b_test_key"),
    )

    assert cfg.application_async_database_url.startswith("postgresql+asyncpg://app_runtime:")
    assert cfg.analytics_async_database_url.startswith("postgresql+asyncpg://analytics_runtime:")
    assert cfg.application_admin_sync_database_url.startswith("postgresql+psycopg2://app_admin:")
    assert cfg.analytics_admin_sync_database_url.startswith(
        "postgresql+psycopg2://analytics_admin:"
    )


def test_settings_allow_separate_runtime_urls_without_generic_database_url() -> None:
    cfg = Settings(
        APPLICATION_RUNTIME_DATABASE_URL=("postgresql://app_runtime:secret@localhost:5432/app_db"),
        ANALYTICS_DATABASE_URL=("postgresql://analytics_runtime:secret@localhost:5432/olist_db"),
        GROQ_API_KEY=SecretStr("gsk_test_key"),
        E2B_API_KEY=SecretStr("e2b_test_key"),
    )

    assert cfg.application_async_database_url.startswith("postgresql+asyncpg://app_runtime:")
    assert cfg.analytics_async_database_url.startswith("postgresql+asyncpg://analytics_runtime:")


def test_settings_ignore_empty_application_runtime_url_environment_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APPLICATION_RUNTIME_DATABASE_URL", "")
    cfg = Settings(
        _env_file=None,
        GROQ_API_KEY=SecretStr("gsk_test_key"),
        E2B_API_KEY=SecretStr("e2b_test_key"),
    )

    assert cfg.APPLICATION_RUNTIME_DATABASE_URL is None


def test_settings_reject_cors_origins_with_paths() -> None:
    with pytest.raises(ValueError, match="AUTH_CORS_ALLOWED_ORIGINS"):
        Settings(
            _env_file=None,
            AUTH_CORS_ALLOWED_ORIGINS="https://app.example.com/",
            GROQ_API_KEY=SecretStr("gsk_test_key"),
            E2B_API_KEY=SecretStr("e2b_test_key"),
        )


@pytest.mark.parametrize(
    "origin",
    [
        "https://app.example.com:invalid",
        "https://*.example.com",
    ],
)
def test_settings_reject_invalid_cors_origins(origin: str) -> None:
    with pytest.raises(ValueError, match="AUTH_CORS_ALLOWED_ORIGINS"):
        Settings(
            AUTH_CORS_ALLOWED_ORIGINS=origin,
            GROQ_API_KEY=SecretStr("gsk_test_key"),
            E2B_API_KEY=SecretStr("e2b_test_key"),
        )


@pytest.mark.parametrize("size", [1023, 10_485_761])
def test_settings_reject_body_limits_outside_bounds(size: int) -> None:
    with pytest.raises(ValueError):
        Settings(
            MAX_REQUEST_BODY_BYTES=size,
            GROQ_API_KEY=SecretStr("gsk_test_key"),
            E2B_API_KEY=SecretStr("e2b_test_key"),
        )


@pytest.mark.parametrize("cidr", ["not-a-cidr", "0.0.0.0/0", "::/0"])
def test_settings_reject_invalid_or_unbounded_proxy_networks(cidr: str) -> None:
    with pytest.raises(ValueError, match="TRUSTED_PROXY_CIDRS"):
        Settings(
            TRUSTED_PROXY_CIDRS=cidr,
            GROQ_API_KEY=SecretStr("gsk_test_key"),
            E2B_API_KEY=SecretStr("e2b_test_key"),
        )


@pytest.mark.parametrize(
    "redis_url",
    [
        "https://redis.example.com/0",
        "redis://redis.example.com:70000/0",
        "redis://redis.example.com/",
        "rediss://redis.example.com/0#fragment",
    ],
)
def test_settings_reject_invalid_redis_urls(redis_url: str) -> None:
    with pytest.raises(ValueError, match="RATE_LIMIT_REDIS_URL"):
        Settings(
            RATE_LIMIT_REDIS_URL=SecretStr(redis_url),
            GROQ_API_KEY=SecretStr("gsk_test_key"),
            E2B_API_KEY=SecretStr("e2b_test_key"),
        )


def test_auth_cookies_are_secure_for_production_deployment_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "local")
    monkeypatch.setattr(settings, "ENVIRONMENT", "staging")
    monkeypatch.setattr(settings, "AUTH_COOKIE_SECURE", None)
    response = Response()

    set_auth_cookies(response, "access", "refresh", "csrf", 900, 30)

    cookies = [
        value.decode("latin-1") for name, value in response.raw_headers if name == b"set-cookie"
    ]
    assert len(cookies) == 3
    assert all("; secure" in cookie.lower() for cookie in cookies)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("DB_POOL_SIZE", 0),
        ("DB_MAX_OVERFLOW", -1),
        ("AUTH_ACCESS_TOKEN_TTL_MINUTES", 0),
        ("AUTH_REFRESH_TOKEN_TTL_DAYS", 0),
        ("AUTH_SESSION_ABSOLUTE_TTL_DAYS", 0),
        ("RESEND_TIMEOUT_SECONDS", 0),
        ("SEMANTIC_CACHE_TTL_HOURS", 0),
        ("TENANT_QUERY_TIMEOUT_MS", 0),
        ("TENANT_QUERY_MAX_ROWS", 0),
    ],
)
def test_settings_reject_non_positive_limits(field: str, value: int) -> None:
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            GROQ_API_KEY=SecretStr("gsk_test_key"),
            E2B_API_KEY=SecretStr("e2b_test_key"),
            **{field: value},
        )


def test_staging_fallback_requires_configured_provider_prices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import validate_llm_provider_configuration

    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "GROQ_API_KEY", SecretStr("test-key"))
    monkeypatch.setattr(settings, "LLM_COMPANY_MONTHLY_COST_LIMIT_USD", 10)
    monkeypatch.setattr(settings, "LLM_GROQ_INPUT_USD_PER_MILLION", 1)
    monkeypatch.setattr(settings, "LLM_GROQ_OUTPUT_USD_PER_MILLION", 1)
    monkeypatch.setattr(settings, "LLM_FALLBACK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "bedrock")
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", True)
    monkeypatch.setattr(settings, "AWS_REGION", "test-region-1")
    monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", "test-model")
    monkeypatch.setattr(settings, "LLM_BEDROCK_INPUT_USD_PER_MILLION", 0)
    monkeypatch.setattr(settings, "LLM_BEDROCK_OUTPUT_USD_PER_MILLION", 0)
    monkeypatch.setattr(settings, "CHART_GENERATION_MODE", "disabled")
    monkeypatch.setattr(settings, "LLM_LEDGER_FAIL_CLOSED", True)

    with pytest.raises(RuntimeError, match="Fallback provider input/output pricing"):
        validate_llm_provider_configuration()


def test_groq_configuration_does_not_require_bedrock_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import validate_llm_provider_configuration

    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "GROQ_API_KEY", SecretStr("test-key"))
    monkeypatch.setattr(settings, "LLM_COMPANY_MONTHLY_COST_LIMIT_USD", 10)
    monkeypatch.setattr(settings, "LLM_GROQ_INPUT_USD_PER_MILLION", 1)
    monkeypatch.setattr(settings, "LLM_GROQ_OUTPUT_USD_PER_MILLION", 1)
    monkeypatch.setattr(settings, "LLM_FALLBACK_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "bedrock")
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", False)
    monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", None)
    monkeypatch.setattr(settings, "AWS_REGION", None)
    monkeypatch.setattr(settings, "CHART_GENERATION_MODE", "disabled")
    monkeypatch.setattr(settings, "LLM_LEDGER_FAIL_CLOSED", True)

    validate_llm_provider_configuration()


def test_docker_runtime_database_urls_keep_container_host_alias() -> None:
    cfg = Settings(
        ENVIRONMENT="docker",
        APPLICATION_RUNTIME_DATABASE_URL=(
            "postgresql://app_runtime:secret@host.docker.internal:5432/app_db"
        ),
        ANALYTICS_DATABASE_URL=(
            "postgresql://analytics_runtime:secret@host.docker.internal:5432/olist_db"
        ),
        GROQ_API_KEY=SecretStr("gsk_test_key"),
        E2B_API_KEY=SecretStr("e2b_test_key"),
    )
    assert "host.docker.internal" in cfg.application_async_database_url
    assert "host.docker.internal" in cfg.analytics_async_database_url


def test_json_formatter_outputs_valid_json() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="test.logger",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="hello %s",
        args=("world",),
        exc_info=None,
    )
    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "test.logger"
    assert parsed["message"] == "hello world"
    assert "timestamp" in parsed


@pytest.mark.asyncio
async def test_check_db_health_success() -> None:
    mock_conn = AsyncMock()
    mock_ctx = AsyncMock()
    mock_ctx.__aenter__.return_value = mock_conn

    mock_engine = MagicMock()
    mock_engine.connect.return_value = mock_ctx

    assert await check_db_health(mock_engine) is True
    mock_conn.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_db_health_failure() -> None:
    mock_engine = MagicMock()
    mock_engine.connect.side_effect = RuntimeError("connection refused")

    assert await check_db_health(mock_engine) is False


@pytest.mark.parametrize("provider", ["groq", "bedrock"])
def test_settings_accept_supported_llm_providers(provider: str) -> None:
    cfg = Settings(_env_file=None, LLM_PROVIDER=provider)
    assert cfg.LLM_PROVIDER == provider


@pytest.mark.parametrize("provider", ["unknown", ""])
def test_settings_reject_unsupported_llm_providers(provider: str) -> None:
    with pytest.raises(ValueError, match="LLM provider"):
        Settings(_env_file=None, LLM_PROVIDER=provider)


def test_settings_bound_llm_timeout_and_token_caps() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, LLM_REQUEST_TIMEOUT_SECONDS=0)
    with pytest.raises(ValueError):
        Settings(_env_file=None, QUERY_DEADLINE_SECONDS=301)
    with pytest.raises(ValueError):
        Settings(_env_file=None, LLM_MAX_OUTPUT_TOKENS=8193)
