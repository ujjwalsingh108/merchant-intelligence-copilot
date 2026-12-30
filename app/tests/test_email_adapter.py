from typing import cast

import httpx
import pytest

from app.auth.email import EmailMessage, UseSendEmailProvider


@pytest.mark.asyncio
async def test_usesend_success_contract() -> None:
    seen: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers["Authorization"]
        seen["idempotency"] = request.headers["Idempotency-Key"]
        seen["json"] = request.content
        return httpx.Response(200, json={"emailId": "provider-message-1"})

    provider = UseSendEmailProvider(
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
    assert seen["url"] == "https://app.usesend.com/api/v1/emails"
    assert seen["authorization"] == "Bearer test-provider-key"
    assert seen["idempotency"] == "delivery-1:email_verification"
    assert b'"replyTo"' in cast(bytes, seen["json"])
    assert result.provider_message_id == "provider-message-1"


@pytest.mark.asyncio
async def test_usesend_retries_429_and_not_400() -> None:
    attempts = {"count": 0}

    async def handler(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(429)

    provider = UseSendEmailProvider(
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
            idempotency_key="delivery-2:email_verification",
        )
    )
    assert attempts["count"] == 3
    assert result.error_category == "rate_limited"

    attempts["count"] = 0

    async def bad_request(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(400)

    provider = UseSendEmailProvider(
        "test-provider-key",
        transport=httpx.MockTransport(bad_request),
        from_email="sender@example.com",
        from_name="Test Sender",
    )
    result = await provider.send(
        EmailMessage(
            to="user@example.com",
            subject="Verify",
            html="<p>Verify</p>",
            text="Verify",
            idempotency_key="delivery-3:email_verification",
        )
    )
    assert attempts["count"] == 1
    assert result.error_category == "provider_rejected"
