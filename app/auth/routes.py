import secrets
import uuid
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    AuthPrincipal,
    clear_auth_cookies,
    get_verified_principal,
    set_auth_cookies,
    validate_csrf,
)
from app.auth.email import ConsoleEmailProvider, FakeEmailProvider, ResendEmailProvider
from app.auth.models import AuthSession
from app.auth.schemas import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    GenericAcceptedResponse,
    InviteAcceptRequest,
    LoginRequest,
    LoginResponse,
    MembershipResponse,
    RefreshRequest,
    RefreshResponse,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    SessionResponse,
    SwitchCompanyRequest,
    TokenRequest,
    UserResponse,
)
from app.auth.security import decode_access_token, sha256_token
from app.auth.service import AuthError, AuthService
from app.core.application_database import get_application_db
from app.core.config import settings
from app.core.rate_limit import (
    check_login_lockout,
    clear_login_failures,
    enforce_rate_limits,
    record_login_failure,
    scope_rule,
)

router = APIRouter(prefix="/api/v1/auth", tags=["Auth"])
_fake_email = FakeEmailProvider()


async def set_auth_lookup(db: AsyncSession, enabled: bool) -> None:
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT set_config('app.auth_lookup', :enabled, true)"),
            {"enabled": "true" if enabled else "false"},
        )


def get_email_provider():
    provider = settings.EMAIL_PROVIDER.lower()
    if provider == "fake":
        return _fake_email
    if provider == "resend":
        if not settings.RESEND_API_KEY:
            raise RuntimeError("RESEND_API_KEY is required for the resend email provider")
        if not settings.EMAIL_FROM:
            raise RuntimeError("EMAIL_FROM is required for the resend email provider")
        return ResendEmailProvider(
            settings.RESEND_API_KEY,
            timeout_seconds=settings.RESEND_TIMEOUT_SECONDS,
            from_email=settings.EMAIL_FROM,
            from_name=settings.EMAIL_FROM_NAME,
            reply_to=settings.EMAIL_REPLY_TO,
        )
    if provider == "console":
        return ConsoleEmailProvider()
    raise RuntimeError("Unsupported EMAIL_PROVIDER; use console, fake, or resend")


def get_auth_service(
    db: Annotated[AsyncSession, Depends(get_application_db)],
):
    return AuthService(db, get_email_provider())


def get_request_metadata(request: Request) -> tuple[str | None, str | None, str | None]:
    client_ip = getattr(request.state, "client_ip", None)
    if client_ip is None:
        client_ip = request.client.host if request.client else None
    return (
        client_ip,
        request.headers.get("User-Agent"),
        getattr(request.state, "request_id", request.headers.get("X-Request-ID")),
    )


def csrf_cookie_token() -> str:
    return secrets.token_urlsafe(32)


def user_response(principal: AuthPrincipal) -> UserResponse:
    user = principal.user
    memberships = [
        MembershipResponse(
            id=membership.id,
            company_id=membership.company_id,
            role=membership.role,
            status=membership.status,
        )
        for membership in principal.memberships
    ]
    return UserResponse(
        id=user.id,
        email=user.email,
        email_verified=user.email_verified_at is not None,
        status=user.status,
        memberships=memberships,
    )


def raise_auth_error(exc: AuthError) -> None:
    detail: str | dict[str, str] = exc.code
    if exc.code in {"disabled", "email_unverified"}:
        detail = {"code": exc.code}
    raise HTTPException(status_code=exc.status_code, detail=detail)


@router.post("/register", status_code=status.HTTP_202_ACCEPTED)
async def register(
    payload: RegisterRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    if settings.AUTH_REGISTRATION_ENABLED is False:
        raise HTTPException(status_code=403, detail={"code": "registration_disabled"})
    ip, agent, request_id = get_request_metadata(request)
    email = str(payload.email).strip().lower()
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-register-ip", ip or "unknown", 10, 900),
            scope_rule("auth-register-account", email, 3, 3600),
        ],
    )
    try:
        await service.register(
            email,
            payload.password,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        raise_auth_error(exc)
    return GenericAcceptedResponse()


@router.post("/verify-email")
async def verify_email(
    payload: TokenRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    ip, agent, request_id = get_request_metadata(request)
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-verify-ip", ip or "unknown", 20, 900),
            scope_rule("auth-verify-token", payload.token, 5, 900),
        ],
    )
    try:
        await service.verify_email(
            payload.token,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        raise_auth_error(exc)
    return {"status": "verified"}


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED)
async def resend_verification(
    payload: ResendVerificationRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    ip, agent, request_id = get_request_metadata(request)
    email = str(payload.email).strip().lower()
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-resend-ip", ip or "unknown", 3, 900),
            scope_rule("auth-resend-account", email, 3, 3600),
        ],
    )
    await service.resend_verification(
        email,
        ip_address=ip,
        user_agent=agent,
        request_id=request_id,
    )
    return GenericAcceptedResponse()


@router.post("/login")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    ip, agent, request_id = get_request_metadata(request)
    email = str(payload.email).strip().lower()
    await check_login_lockout(request, email)
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-login-ip", ip or "unknown", 15, 900),
            scope_rule("auth-login-account", email, 30, 3600),
        ],
    )
    try:
        user, session, access, refresh, ttl = await service.login(
            email,
            payload.password,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        if exc.code == "invalid_credentials":
            await record_login_failure(request, email)
        raise_auth_error(exc)
    await clear_login_failures(request, email)
    memberships = await service.memberships_for(user.id)
    principal = AuthPrincipal(user=user, session=session, memberships=memberships)
    csrf = csrf_cookie_token()
    set_auth_cookies(
        response,
        access,
        refresh,
        csrf,
        ttl,
        settings.AUTH_REFRESH_TOKEN_TTL_DAYS,
    )
    return LoginResponse(
        user=user_response(principal),
        access_token=access,
        expires_in=ttl,
    )


@router.post("/refresh")
async def refresh(
    payload: RefreshRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    ip, agent, request_id = get_request_metadata(request)
    raw = request.cookies.get(REFRESH_COOKIE) or payload.refresh_token
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-refresh-ip", ip or "unknown", 60, 60),
            scope_rule("auth-refresh-token", raw or "missing", 30, 60),
        ],
    )
    if not raw:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="invalid_refresh")
    try:
        user, session, access, refresh_token, ttl = await service.refresh(
            raw,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        clear_auth_cookies(response)
        raise_auth_error(exc)
    memberships = await service.memberships_for(user.id)
    principal = AuthPrincipal(user=user, session=session, memberships=memberships)
    set_auth_cookies(
        response,
        access,
        refresh_token,
        csrf_cookie_token(),
        ttl,
        settings.AUTH_REFRESH_TOKEN_TTL_DAYS,
    )
    return RefreshResponse(
        user=user_response(principal),
        access_token=access,
        expires_in=ttl,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
    db: Annotated[AsyncSession, Depends(get_application_db)],
):
    ip, agent, request_id = get_request_metadata(request)
    session = None
    refresh_token = request.cookies.get(REFRESH_COOKIE)
    authorization = request.headers.get("Authorization", "")
    raw_access = (
        authorization.partition(" ")[2] if authorization.lower().startswith("bearer ") else ""
    )
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-logout-ip", ip or "unknown", 60, 60),
            scope_rule("auth-logout-token", refresh_token or raw_access or "missing", 60, 60),
        ],
    )
    validate_csrf(request)
    if refresh_token:
        await set_auth_lookup(db, True)
        result = await db.execute(
            select(AuthSession).where(AuthSession.refresh_token_hash == sha256_token(refresh_token))
        )
        await set_auth_lookup(db, False)
        session = result.scalar_one_or_none()
    if session is None:
        access_token = raw_access or request.cookies.get(ACCESS_COOKIE)
        if access_token:
            try:
                payload = decode_access_token(
                    access_token,
                    secret=settings.AUTH_JWT_SECRET,
                    issuer=settings.AUTH_JWT_ISSUER,
                    audience=settings.AUTH_JWT_AUDIENCE,
                )
                session_id = uuid.UUID(payload["sid"])
                await set_auth_lookup(db, True)
                result = await db.execute(select(AuthSession).where(AuthSession.id == session_id))
                await set_auth_lookup(db, False)
                session = result.scalar_one_or_none()
            except (jwt.PyJWTError, KeyError, ValueError, TypeError):
                session = None
    if session is None:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="authentication_required")
    await service.logout(session, ip_address=ip, user_agent=agent, request_id=request_id)
    clear_auth_cookies(response)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(
    request: Request,
    response: Response,
    principal: Annotated[AuthPrincipal, Depends(get_verified_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    validate_csrf(request)
    ip, agent, request_id = get_request_metadata(request)
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-logout-all-user", str(principal.user.id), 10, 60),
        ],
    )
    await service.logout_all(principal.user, ip_address=ip, user_agent=agent, request_id=request_id)
    clear_auth_cookies(response)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me")
async def me(principal: Annotated[AuthPrincipal, Depends(get_verified_principal)]) -> UserResponse:
    return user_response(principal)


@router.post("/switch-company")
async def switch_company(
    payload: SwitchCompanyRequest,
    request: Request,
    response: Response,
    principal: Annotated[AuthPrincipal, Depends(get_verified_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    validate_csrf(request)
    ip, agent, request_id = get_request_metadata(request)
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-company-switch-user", str(principal.user.id), 30, 60),
            scope_rule("auth-company-switch-target", str(payload.company_id), 20, 60),
        ],
    )
    try:
        _session, refresh, access, ttl = await service.switch_company(
            principal.user,
            principal.session,
            payload.company_id,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        raise_auth_error(exc)
    set_auth_cookies(
        response,
        access,
        refresh,
        csrf_cookie_token(),
        ttl,
        settings.AUTH_REFRESH_TOKEN_TTL_DAYS,
    )
    return {"status": "company_switched"}


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    ip, agent, request_id = get_request_metadata(request)
    email = str(payload.email).strip().lower()
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-forgot-ip", ip or "unknown", 5, 900),
            scope_rule("auth-forgot-account", email, 3, 3600),
        ],
    )
    await service.forgot_password(
        email,
        ip_address=ip,
        user_agent=agent,
        request_id=request_id,
    )
    return GenericAcceptedResponse()


@router.post("/reset-password")
async def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    ip, agent, request_id = get_request_metadata(request)
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-reset-ip", ip or "unknown", 10, 900),
            scope_rule("auth-reset-token", payload.token, 5, 900),
        ],
    )
    try:
        await service.reset_password(
            payload.token,
            payload.new_password,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        raise_auth_error(exc)
    return {"status": "password_reset"}


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    principal: Annotated[AuthPrincipal, Depends(get_verified_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    validate_csrf(request)
    ip, agent, request_id = get_request_metadata(request)
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-change-password-user", str(principal.user.id), 5, 900),
        ],
    )
    try:
        _session, refresh, access, ttl = await service.change_password(
            principal.user,
            principal.session,
            payload.current_password,
            payload.new_password,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        raise_auth_error(exc)
    set_auth_cookies(
        response,
        access,
        refresh,
        csrf_cookie_token(),
        ttl,
        settings.AUTH_REFRESH_TOKEN_TTL_DAYS,
    )
    return {"status": "password_changed"}


@router.get("/sessions")
async def sessions(
    principal: Annotated[AuthPrincipal, Depends(get_verified_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> list[SessionResponse]:
    items = await service.list_sessions(principal.user, principal.session.id)
    return [
        SessionResponse(
            id=item.id,
            family_id=item.family_id,
            created_at=item.created_at,
            last_used_at=item.last_used_at,
            expires_at=item.absolute_expires_at,
            current=current,
            revoked=item.revoked_at is not None,
        )
        for item, current in items
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID,
    request: Request,
    response: Response,
    principal: Annotated[AuthPrincipal, Depends(get_verified_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    await enforce_rate_limits(
        request,
        [scope_rule("auth-session-revoke-target", str(session_id), 10, 900)],
    )
    validate_csrf(request)
    ip, agent, request_id = get_request_metadata(request)
    try:
        await service.revoke_session(
            principal.user,
            session_id,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        raise_auth_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invites/accept")
async def accept_invite(
    payload: InviteAcceptRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
):
    ip, agent, request_id = get_request_metadata(request)
    await enforce_rate_limits(
        request,
        [
            scope_rule("auth-invite-ip", ip or "unknown", 10, 900),
            scope_rule("auth-invite-token", payload.token, 5, 900),
        ],
    )
    try:
        await service.accept_invite(
            payload.token,
            payload.password,
            ip_address=ip,
            user_agent=agent,
            request_id=request_id,
        )
    except AuthError as exc:
        raise_auth_error(exc)
    return {"status": "invite_accepted"}
