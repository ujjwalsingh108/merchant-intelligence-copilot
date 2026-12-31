import json
from typing import cast
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from pydantic import SecretStr

from app.auth.email import EmailMessage, ResendEmailProvider
from app.auth.routes import get_email_provider
from app.core.config import settings


@pytest.mark.asyncio
async def test_resend_request_contract() -> None:
    seen: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers["Authorization"]
        seen["content_type"] = request.headers["Content-Type"]
        seen["idempotency"] = request.headers["Idempotency-Key"]
        seen["json"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "provider-message-1"})

    provider = ResendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(handler),
        from_email="sender@example.com",
        from_name="Test Sender",
        reply_to="reply@example.com",
    )
    result = await provider.send(
        EmailMessage(
            to="user@example.com",
            subject="Verify",
            html="<p>Verify</p>",
            text="Verify",
            idempotency_key="delivery-1:email_verification",
        )
    )
    payload = cast(dict[str, object], seen["json"])
    assert seen["url"] == "https://api.resend.com/emails"
    assert seen["authorization"] == "Bearer test-provider-key"
    assert seen["content_type"] == "application/json"
    assert seen["idempotency"] == "delivery-1:email_verification"
    assert payload["from"] == "Test Sender <sender@example.com>"
    assert payload["to"] == ["user@example.com"]
    assert payload["subject"] == "Verify"
    assert payload["html"] == "<p>Verify</p>"
    assert payload["text"] == "Verify"
    assert payload["reply_to"] == "reply@example.com"
    assert result.provider_message_id == "provider-message-1"


@pytest.mark.asyncio
async def test_resend_request_contract_without_optional_name_and_reply_to() -> None:
    seen: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["json"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "provider-message-2"})

    provider = ResendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(handler),
        from_email="sender@example.com",
        from_name="",
    )
    await provider.send(
        EmailMessage(
            to="user@example.com",
            subject="Verify",
            html="<p>Verify</p>",
            text="Verify",
            idempotency_key="delivery-2:email_verification",
        )
    )
    payload = cast(dict[str, object], seen["json"])
    assert payload["from"] == "sender@example.com"
    assert "reply_to" not in payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "body", "category"),
    [
        (401, {"name": "missing_api_key", "message": "bad"}, "authentication_error"),
        (422, {"name": "validation_error", "message": "bad"}, "validation_error"),
        (403, {"name": "restricted_api_key", "message": "bad"}, "authentication_error"),
        (400, {"name": "domain_not_found", "message": "bad"}, "sender_or_domain_error"),
        (429, {"name": "daily_quota_exceeded", "message": "bad"}, "quota_exceeded"),
        (429, {"name": "monthly_quota_exceeded", "message": "bad"}, "quota_exceeded"),
    ],
)
async def test_resend_non_retryable_errors(
    status_code: int,
    body: dict[str, str],
    category: str,
) -> None:
    attempts = {"count": 0}

    async def handler(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(status_code, json=body)

    provider = ResendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(handler),
        from_email="sender@example.com",
        from_name="Test Sender",
    )
    result = await provider.send(
        EmailMessage(
            to="user@example.com",
            subject="Verify",
            html="<p>Verify</p>",
            text="Verify",
            idempotency_key="delivery-error",
        )
    )
    assert attempts["count"] == 1
    assert result.error_category == category


@pytest.mark.asyncio
async def test_resend_timeout_is_retried_and_reuses_request() -> None:
    attempts: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        raise httpx.TimeoutException("timeout")

    provider = ResendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(handler),
        from_email="sender@example.com",
        from_name="Test Sender",
    )
    with patch("app.auth.email.asyncio.sleep", new=AsyncMock()):
        result = await provider.send(
            EmailMessage(
                to="user@example.com",
                subject="Verify",
                html="<p>Verify</p>",
                text="Verify",
                idempotency_key="delivery-retry",
            )
        )
    assert len(attempts) == 3
    assert all(request.headers["Idempotency-Key"] == "delivery-retry" for request in attempts)
    assert all(request.content == attempts[0].content for request in attempts)
    assert result.error_category == "timeout"


@pytest.mark.asyncio
async def test_resend_network_error_is_retried() -> None:
    attempts = {"count": 0}

    async def handler(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        raise httpx.ConnectError("network down")

    provider = ResendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(handler),
        from_email="sender@example.com",
        from_name="Test Sender",
    )
    with patch("app.auth.email.asyncio.sleep", new=AsyncMock()):
        result = await provider.send(
            EmailMessage(
                to="user@example.com",
                subject="Verify",
                html="<p>Verify</p>",
                text="Verify",
                idempotency_key="delivery-network",
            )
        )
    assert attempts["count"] == 3
    assert result.error_category == "network_error"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "body", "category"),
    [
        (429, {"name": "rate_limit_exceeded", "message": "slow down"}, "rate_limited"),
        (500, {"name": "provider_error", "message": "bad"}, "provider_unavailable"),
    ],
)
async def test_resend_retryable_http_errors(
    status_code: int,
    body: dict[str, str],
    category: str,
) -> None:
    attempts = {"count": 0}

    async def handler(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(status_code, json=body)

    provider = ResendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(handler),
        from_email="sender@example.com",
        from_name="Test Sender",
    )
    with patch("app.auth.email.asyncio.sleep", new=AsyncMock()):
        result = await provider.send(
            EmailMessage(
                to="user@example.com",
                subject="Verify",
                html="<p>Verify</p>",
                text="Verify",
                idempotency_key="delivery-http-retry",
            )
        )
    assert attempts["count"] == 3
    assert result.error_category == category


@pytest.mark.asyncio
async def test_resend_429_without_error_name_is_retried() -> None:
    attempts = {"count": 0}

    async def handler(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(429, json={"message": "slow down"})

    provider = ResendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(handler),
        from_email="sender@example.com",
        from_name="Test Sender",
    )
    with patch("app.auth.email.asyncio.sleep", new=AsyncMock()):
        await provider.send(
            EmailMessage(
                to="user@example.com",
                subject="Verify",
                html="<p>Verify</p>",
                text="Verify",
                idempotency_key="delivery-429",
            )
        )
    assert attempts["count"] == 3


@pytest.mark.asyncio
async def test_resend_malformed_success_response_is_provider_error() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    provider = ResendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(handler),
        from_email="sender@example.com",
        from_name="Test Sender",
    )
    result = await provider.send(
        EmailMessage(
            to="user@example.com",
            subject="Verify",
            html="<p>Verify</p>",
            text="Verify",
            idempotency_key="delivery-malformed",
        )
    )
    assert result.error_category == "malformed_provider_response"


def test_email_provider_configuration() -> None:
    old_provider = settings.EMAIL_PROVIDER
    old_key = settings.RESEND_API_KEY
    old_from = settings.EMAIL_FROM
    try:
        settings.EMAIL_PROVIDER = "console"
        assert get_email_provider().__class__.__name__ == "ConsoleEmailProvider"

        settings.EMAIL_PROVIDER = "resend"
        settings.RESEND_API_KEY = None
        settings.EMAIL_FROM = "sender@example.com"
        with pytest.raises(RuntimeError, match="RESEND_API_KEY"):
            get_email_provider()

        settings.RESEND_API_KEY = "test-key"
        settings.EMAIL_FROM = ""
        with pytest.raises(RuntimeError, match="EMAIL_FROM"):
            get_email_provider()

        settings.EMAIL_PROVIDER = "use" + "send"
        with pytest.raises(RuntimeError, match="Unsupported EMAIL_PROVIDER"):
            get_email_provider()
    finally:
        settings.EMAIL_PROVIDER = old_provider
        settings.RESEND_API_KEY = old_key
        settings.EMAIL_FROM = old_from


def test_staging_requires_resend_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import validate_auth_startup

    monkeypatch.setattr(settings, "APP_ENV", "staging")
    monkeypatch.setattr(settings, "DEMO_DATA_SOURCE_ENABLED", False)
    monkeypatch.setattr(settings, "AUTH_REGISTRATION_ENABLED", False)
    monkeypatch.setattr(settings, "AUTH_JWT_SECRET", "a" * 32)
    monkeypatch.setattr(settings, "AUTH_COOKIE_SECURE", True)
    monkeypatch.setattr(settings, "AUTH_CORS_ALLOWED_ORIGINS", "https://app.example.com")
    monkeypatch.setattr(settings, "ALLOWED_HOSTS", "app.example.com")
    monkeypatch.setattr(settings, "API_DOCS_ENABLED", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", True)
    monkeypatch.setattr(
        settings,
        "RATE_LIMIT_REDIS_URL",
        SecretStr("rediss://redis.example.com:6379/0"),
    )
    monkeypatch.setattr(settings, "AUTH_ACTION_BASE_URL", "https://app.example.com/auth/action")
    monkeypatch.setattr(
        settings,
        "APPLICATION_RUNTIME_DATABASE_URL",
        "postgresql://app_runtime:test@localhost:5432/app_db",
    )
    monkeypatch.setattr(settings, "APPLICATION_RUNTIME_DATABASE_ROLE", "app_runtime")
    monkeypatch.setattr(settings, "ENVIRONMENT", "local")
    monkeypatch.setattr(
        settings,
        "ANALYTICS_DATABASE_URL",
        "postgresql://analytics_runtime:test@localhost:5432/olist_db",
    )
    monkeypatch.setattr(settings, "ANALYTICS_RUNTIME_DATABASE_ROLE", "analytics_runtime")
    monkeypatch.setattr(settings, "EMAIL_FROM", "sender@example.com")
    monkeypatch.setattr(settings, "RESEND_API_KEY", "test-key")

    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    with pytest.raises(RuntimeError, match="Secure, fail-closed Redis rate limiting"):
        validate_auth_startup()
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)

    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", False)
    with pytest.raises(RuntimeError, match="Secure, fail-closed Redis rate limiting"):
        validate_auth_startup()
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", True)

    monkeypatch.setattr(
        settings,
        "RATE_LIMIT_REDIS_URL",
        SecretStr("redis://redis.example.com:6379/0"),
    )
    with pytest.raises(RuntimeError, match="Secure, fail-closed Redis rate limiting"):
        validate_auth_startup()
    monkeypatch.setattr(
        settings,
        "RATE_LIMIT_REDIS_URL",
        SecretStr("rediss://redis.example.com:6379/0"),
    )
    for local_redis_url in (
        "rediss://localhost:6379/0",
        "rediss://127.0.0.1:6379/0",
        "rediss://0.0.0.0:6379/0",
        "rediss://redis.localhost:6379/0",
    ):
        monkeypatch.setattr(settings, "RATE_LIMIT_REDIS_URL", SecretStr(local_redis_url))
        with pytest.raises(RuntimeError, match="Secure, fail-closed Redis rate limiting"):
            validate_auth_startup()
    monkeypatch.setattr(
        settings,
        "RATE_LIMIT_REDIS_URL",
        SecretStr("rediss://redis.example.com:6379/0"),
    )

    monkeypatch.setattr(settings, "API_DOCS_ENABLED", True)
    with pytest.raises(RuntimeError, match="API_DOCS_ENABLED=false"):
        validate_auth_startup()
    monkeypatch.setattr(settings, "API_DOCS_ENABLED", False)

    monkeypatch.setattr(settings, "AUTH_CORS_ALLOWED_ORIGINS", "https://localhost")
    with pytest.raises(RuntimeError, match="non-local HTTPS"):
        validate_auth_startup()
    monkeypatch.setattr(settings, "AUTH_CORS_ALLOWED_ORIGINS", "https://app.example.com")

    monkeypatch.setattr(settings, "ALLOWED_HOSTS", "localhost")
    with pytest.raises(RuntimeError, match="non-local ALLOWED_HOSTS"):
        validate_auth_startup()
    monkeypatch.setattr(settings, "ALLOWED_HOSTS", "app.example.com")

    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "fake")
    with pytest.raises(RuntimeError, match="EMAIL_PROVIDER=resend"):
        validate_auth_startup()

    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "console")
    with pytest.raises(RuntimeError, match="EMAIL_PROVIDER=resend"):
        validate_auth_startup()

    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "resend")
    monkeypatch.setattr(settings, "RESEND_API_KEY", None)
    with pytest.raises(RuntimeError, match="RESEND_API_KEY"):
        validate_auth_startup()

    monkeypatch.setattr(settings, "RESEND_API_KEY", "test-key")
    monkeypatch.setattr(settings, "EMAIL_FROM", "")
    with pytest.raises(RuntimeError, match="EMAIL_FROM"):
        validate_auth_startup()


def test_deployment_environment_alone_enforces_staging_auth_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import validate_auth_startup

    monkeypatch.setattr(settings, "APP_ENV", "local")
    monkeypatch.setattr(settings, "ENVIRONMENT", "staging")
    monkeypatch.setattr(settings, "DEMO_DATA_SOURCE_ENABLED", False)
    monkeypatch.setattr(settings, "AUTH_REGISTRATION_ENABLED", False)
    monkeypatch.setattr(settings, "AUTH_JWT_SECRET", "a" * 32)
    monkeypatch.setattr(settings, "AUTH_COOKIE_SECURE", True)
    monkeypatch.setattr(settings, "AUTH_CORS_ALLOWED_ORIGINS", "https://app.example.com")
    monkeypatch.setattr(settings, "ALLOWED_HOSTS", "app.example.com")
    monkeypatch.setattr(settings, "API_DOCS_ENABLED", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", True)
    monkeypatch.setattr(
        settings,
        "RATE_LIMIT_REDIS_URL",
        SecretStr("rediss://redis.example.com:6379/0"),
    )
    monkeypatch.setattr(settings, "AUTH_ACTION_BASE_URL", "https://app.example.com/auth/action")
    monkeypatch.setattr(
        settings,
        "APPLICATION_RUNTIME_DATABASE_URL",
        "postgresql://app_runtime:test@localhost:5432/app_db",
    )
    monkeypatch.setattr(settings, "APPLICATION_RUNTIME_DATABASE_ROLE", "app_runtime")
    monkeypatch.setattr(
        settings,
        "ANALYTICS_DATABASE_URL",
        "postgresql://analytics_runtime:test@localhost:5432/olist_db",
    )
    monkeypatch.setattr(settings, "ANALYTICS_RUNTIME_DATABASE_ROLE", "analytics_runtime")
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "console")
    monkeypatch.setattr(settings, "RESEND_API_KEY", "test-key")
    monkeypatch.setattr(settings, "EMAIL_FROM", "sender@example.com")

    with pytest.raises(RuntimeError, match="EMAIL_PROVIDER=resend"):
        validate_auth_startup()
