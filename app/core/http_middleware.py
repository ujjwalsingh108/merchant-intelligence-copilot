import ipaddress
import re
from uuid import uuid4

from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.rate_limit import enforce_rate_limits, scope_rule

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_DOC_PATHS = {"/docs", "/redoc"}
_HEALTH_PATHS = {"/health", "/health/live", "/health/ready"}


def _trusted(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(
        address.version == network.version and address in network
        for network in settings.trusted_proxy_networks
    )


def _parse_ip(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not value:
        return None
    try:
        return ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None


def resolve_client_ip(peer: str | None, forwarded_for: str | None) -> str:
    if not peer:
        return "unknown"
    current = _parse_ip(peer)
    if current is None:
        return peer
    if not forwarded_for or not _trusted(current):
        return str(current)
    try:
        chain = [ipaddress.ip_address(item.strip()) for item in forwarded_for.split(",")]
    except ValueError:
        return str(current)
    if any(item.version != current.version for item in chain):
        return str(current)
    for candidate in reversed(chain):
        if not _trusted(current):
            break
        current = candidate
    return str(current)


def security_header_values(scope: Scope) -> dict[str, str]:
    path = scope.get("path", "")
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Content-Security-Policy": (
            "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data: https://fastapi.tiangolo.com; connect-src 'self'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
            if path in _DOC_PATHS
            else "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        ),
    }
    if path.startswith(("/api/v1/auth", "/api/v1/company", "/api/v1/query")):
        headers["Cache-Control"] = "no-store"
    if scope.get("scheme") == "https" and _is_production():
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    state = scope.get("state", {})
    request_id = state.get("request_id")
    if request_id:
        headers["X-Request-ID"] = request_id
    observations = state.get("rate_limit_observations", [])
    if observations:
        most_restrictive = min(
            observations,
            key=lambda item: item["remaining"] / max(item["limit"], 1),
        )
        headers["RateLimit-Limit"] = str(most_restrictive["limit"])
        headers["RateLimit-Remaining"] = str(most_restrictive["remaining"])
        headers["RateLimit-Reset"] = str(most_restrictive["reset"])
    return headers


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        state = scope.setdefault("state", {})
        client = scope.get("client")
        peer = client[0] if client else None
        state["client_ip"] = resolve_client_ip(
            peer,
            headers.get(b"x-forwarded-for", b"").decode("latin-1") or None,
        )
        supplied_id = headers.get(b"x-request-id", b"").decode("latin-1")
        state["request_id"] = supplied_id if _REQUEST_ID.fullmatch(supplied_id) else str(uuid4())

        peer_ip = _parse_ip(client[0]) if client else None
        if peer_ip is not None and _trusted(peer_ip):
            forwarded_proto = headers.get(b"x-forwarded-proto", b"").decode("latin-1")
            proto = forwarded_proto.split(",")[-1].strip().lower()
            if proto in {"http", "https"}:
                scope["scheme"] = proto
        await self.app(scope, receive, send)


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        content_lengths = [
            value for key, value in scope.get("headers", []) if key.lower() == b"content-length"
        ]
        if len(content_lengths) > 1:
            await JSONResponse(
                {"detail": {"code": "invalid_content_length"}},
                status_code=400,
            )(scope, receive, send)
            return
        if content_lengths:
            try:
                declared_length = int(content_lengths[0])
            except ValueError:
                await JSONResponse(
                    {"detail": {"code": "invalid_content_length"}},
                    status_code=400,
                )(scope, receive, send)
                return
            if declared_length < 0:
                await JSONResponse(
                    {"detail": {"code": "invalid_content_length"}},
                    status_code=400,
                )(scope, receive, send)
                return
            if declared_length > self.max_body_bytes:
                await self._body_too_large(scope, receive, send)
                return

        messages: list[Message] = []
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] == "http.disconnect":
                break
            if message["type"] != "http.request":
                break
            size += len(message.get("body", b""))
            if size > self.max_body_bytes:
                await self._body_too_large(scope, receive, send)
                return
            if not message.get("more_body", False):
                break

        index = 0

        async def replay_receive() -> Message:
            nonlocal index
            if index < len(messages):
                message = messages[index]
                index += 1
                return message
            return await receive()

        await self.app(scope, replay_receive, send)

    async def _body_too_large(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        response = JSONResponse(
            {"detail": {"code": "request_body_too_large"}},
            status_code=413,
        )
        await response(scope, receive, send)


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("path") in _HEALTH_PATHS:
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        try:
            await enforce_rate_limits(
                request,
                [scope_rule("ip-general", request.state.client_ip, 300, 60)],
            )
        except HTTPException as exc:
            response = JSONResponse(
                {"detail": exc.detail},
                status_code=exc.status_code,
                headers=getattr(exc, "headers", None),
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() not in {b"server", b"x-powered-by"}
                ]
                response = Response()
                response.raw_headers = headers
                for name, value in security_header_values(scope).items():
                    if name == "Cache-Control":
                        response.headers[name] = value
                    else:
                        response.headers.setdefault(name, value)
                message = dict(message)
                message["headers"] = response.raw_headers
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


def _is_production() -> bool:
    return any(
        value.strip().lower() in {"staging", "production", "prod"}
        for value in (settings.APP_ENV, settings.ENVIRONMENT)
    )
