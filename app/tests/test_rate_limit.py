import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from redis.exceptions import RedisError
from starlette.responses import Response

from app.auth.routes import get_auth_service
from app.core.config import settings
from app.core.http_middleware import BodySizeLimitMiddleware, resolve_client_ip
from app.main import app, create_app


@pytest.mark.asyncio
async def test_login_lockout_activates_after_five_invalid_credentials() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(5):
            response = await client.post(
                "/api/v1/auth/login",
                json={"email": "lockout@example.com", "password": "wrong-password-123"},
            )
            assert response.status_code == 401

        locked = await client.post(
            "/api/v1/auth/login",
            json={"email": "lockout@example.com", "password": "wrong-password-123"},
        )

    assert locked.status_code == 429
    assert locked.json() == {"detail": {"code": "rate_limited"}}
    assert locked.headers["Retry-After"] == "60"
    assert locked.headers["RateLimit-Limit"] == "5"
    assert locked.headers["RateLimit-Remaining"] == "0"
    assert locked.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_authentication_rate_limit_is_generic_and_emits_safe_headers() -> None:
    service = SimpleNamespace(forgot_password=AsyncMock())
    app.dependency_overrides[get_auth_service] = lambda: service
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            responses = [
                await client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": "rate-limited@example.com"},
                )
                for _ in range(4)
            ]
    finally:
        app.dependency_overrides.pop(get_auth_service, None)

    assert [response.status_code for response in responses] == [202, 202, 202, 429]
    assert responses[-1].json() == {"detail": {"code": "rate_limited"}}
    assert responses[0].headers["X-Request-ID"]
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,128}", responses[0].headers["X-Request-ID"])
    assert responses[0].headers["RateLimit-Limit"] == "3"
    assert responses[0].headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_untrusted_request_id_is_replaced() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/health/live",
            headers={"X-Request-ID": "not a valid request id"},
        )

    assert response.status_code == 200
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,128}", response.headers["X-Request-ID"])
    assert response.headers["X-Request-ID"] != "not a valid request id"
    assert response.headers["X-Frame-Options"] == "DENY"


@pytest.mark.asyncio
async def test_cors_only_allows_configured_origins() -> None:
    allowed_origin = settings.cors_allowed_origins[0]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        allowed = await client.get("/health/live", headers={"Origin": allowed_origin})
        denied = await client.get(
            "/health/live",
            headers={"Origin": "https://not-allowed.invalid"},
        )

    assert allowed.headers["Access-Control-Allow-Origin"] == allowed_origin
    assert allowed.headers["Access-Control-Allow-Credentials"] == "true"
    assert "origin" in allowed.headers["Vary"].lower()
    assert "Access-Control-Allow-Origin" not in denied.headers


@pytest.mark.asyncio
async def test_cors_preflight_allows_only_configured_origin_method_and_headers() -> None:
    allowed_origin = settings.cors_allowed_origins[0]
    headers = {
        "Origin": allowed_origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-csrf-token",
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        allowed = await client.options("/api/v1/auth/login", headers=headers)
        denied_origin = await client.options(
            "/api/v1/auth/login",
            headers={**headers, "Origin": "https://not-allowed.invalid"},
        )
        denied_method = await client.options(
            "/api/v1/auth/login",
            headers={**headers, "Access-Control-Request-Method": "PUT"},
        )

    assert allowed.status_code == 200
    assert allowed.headers["Access-Control-Allow-Origin"] == allowed_origin
    assert denied_origin.status_code == 400
    assert "Access-Control-Allow-Origin" not in denied_origin.headers
    assert denied_method.status_code == 400
    assert denied_method.headers["Access-Control-Allow-Origin"] == allowed_origin
    assert "PUT" not in denied_method.headers["Access-Control-Allow-Methods"]
    assert allowed.headers["X-Content-Type-Options"] == "nosniff"
    assert denied_origin.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_invalid_host_is_rejected_with_security_headers() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        allowed = await client.get("/health/live")
        denied = await client.get("/health/live", headers={"Host": "not-allowed.invalid"})

    assert allowed.status_code == 200
    assert denied.status_code == 400
    assert denied.headers["X-Content-Type-Options"] == "nosniff"
    assert denied.headers["X-Request-ID"]


def test_forwarded_client_ip_is_used_only_through_trusted_proxies(monkeypatch) -> None:
    monkeypatch.setattr(settings, "TRUSTED_PROXY_CIDRS", "10.0.0.0/8")

    assert resolve_client_ip("10.0.0.2", "198.51.100.8, 10.0.0.1") == "198.51.100.8"
    assert resolve_client_ip("203.0.113.7", "198.51.100.8") == "203.0.113.7"


@pytest.mark.asyncio
async def test_request_body_over_configured_limit_is_rejected() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/health/live", content=b"x" * 1_048_577)

    assert response.status_code == 413
    assert response.json() == {"detail": {"code": "request_body_too_large"}}
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Request-ID"]


@pytest.mark.asyncio
async def test_chunked_and_underreported_body_lengths_cannot_bypass_limit() -> None:
    class ChunkedBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(5):
                yield b"x" * 262_144

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        streamed = await client.post("/health/live", content=ChunkedBody())
        underreported = await client.post(
            "/health/live",
            content=ChunkedBody(),
            headers={"Content-Length": "1"},
        )

    assert streamed.status_code == 413
    assert underreported.status_code == 413
    assert streamed.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_body_limit_replays_accepted_body_to_route() -> None:
    body = b"small-body"
    received: list[bytes] = []

    async def endpoint(scope, receive, send) -> None:
        message = await receive()
        received.append(message.get("body", b""))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 80),
    }
    messages = iter(
        [
            {"type": "http.request", "body": body, "more_body": False},
            {"type": "http.disconnect"},
        ]
    )
    responses: list[dict] = []

    async def receive():
        return next(messages)

    async def send(message):
        responses.append(message)

    await BodySizeLimitMiddleware(endpoint, 1024)(scope, receive, send)

    assert received == [body]
    assert responses[0]["status"] == 200


@pytest.mark.asyncio
async def test_rate_limit_backend_failure_is_fail_closed() -> None:
    class UnavailableLimiter:
        async def consume(self, rules):
            raise RedisError("unavailable")

    app.state.rate_limiter = UnavailableLimiter()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/auth/me")

    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "rate_limit_unavailable"}}


@pytest.mark.asyncio
async def test_unhandled_internal_error_keeps_security_headers(monkeypatch) -> None:
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    test_app = create_app()

    async def fail() -> Response:
        raise RuntimeError("sensitive test detail")

    test_app.add_api_route("/internal-error", fail, methods=["GET"])
    try:
        async with AsyncClient(
            transport=ASGITransport(app=test_app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client:
            response = await client.get("/internal-error")
    finally:
        await test_app.state.rate_limiter.close()

    assert response.status_code == 500
    assert response.json() == {"detail": {"code": "internal_error"}}
    assert "sensitive test detail" not in response.text
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Request-ID"]


@pytest.mark.asyncio
async def test_readiness_reports_redis_failure_without_failing_health_route() -> None:
    class UnavailableLimiter:
        async def ping(self) -> bool:
            raise RedisError("unavailable")

    app.state.rate_limiter = UnavailableLimiter()
    with patch("app.api.routes.check_db_health", new=AsyncMock(return_value=True)):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "degraded"}
