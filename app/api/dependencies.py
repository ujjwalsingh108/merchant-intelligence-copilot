import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

import jwt
from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthSession, Membership, User
from app.auth.security import decode_access_token
from app.core.application_database import get_application_db
from app.core.config import settings

ACCESS_COOKIE = "mic_access"
REFRESH_COOKIE = "mic_refresh"
CSRF_COOKIE = "mic_csrf"


@dataclass(frozen=True)
class AuthPrincipal:
    user: User
    session: AuthSession
    memberships: list[Membership]


def clear_auth_cookies(response) -> None:
    for name, path in (
        (ACCESS_COOKIE, "/"),
        (REFRESH_COOKIE, "/api/v1/auth"),
        (CSRF_COOKIE, "/"),
    ):
        response.delete_cookie(name, path=path)


def set_auth_cookies(
    response,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
    access_expires_in: int,
    refresh_expires_days: int,
) -> None:
    secure = (
        bool(settings.AUTH_COOKIE_SECURE)
        if settings.AUTH_COOKIE_SECURE is not None
        else settings.APP_ENV.lower() != "local"
    )
    samesite = settings.AUTH_COOKIE_SAMESITE.lower()
    response.set_cookie(
        ACCESS_COOKIE,
        access_token,
        httponly=True,
        secure=secure,
        samesite=samesite,
        max_age=access_expires_in,
        path="/",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        httponly=True,
        secure=secure,
        samesite=samesite,
        max_age=refresh_expires_days * 24 * 60 * 60,
        path="/api/v1/auth",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        httponly=False,
        secure=secure,
        samesite=samesite,
        path="/",
    )


async def get_authenticated_principal(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_application_db)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    mic_access: Annotated[str | None, Cookie(alias=ACCESS_COOKIE)] = None,
) -> AuthPrincipal:
    bearer_token: str | None = None
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication_required"
            )
        bearer_token = token
    resolved_token = bearer_token or mic_access
    if not resolved_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication_required"
        )

    try:
        payload = decode_access_token(
            resolved_token,
            secret=settings.AUTH_JWT_SECRET,
            issuer=settings.AUTH_JWT_ISSUER,
            audience=settings.AUTH_JWT_AUDIENCE,
        )
        if payload.get("type") != "access":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_access_token"
            )
        user_id = uuid.UUID(payload["sub"])
        session_id = uuid.UUID(payload["sid"])
    except HTTPException:
        raise
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_access_token")

    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_session")
    if user.status != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "disabled"})

    session_result = await db.execute(
        select(AuthSession).where(AuthSession.id == session_id, AuthSession.user_id == user_id)
    )
    session = session_result.scalar_one_or_none()
    absolute_expires_at = session.absolute_expires_at if session else None
    if absolute_expires_at is not None and absolute_expires_at.tzinfo is None:
        absolute_expires_at = absolute_expires_at.replace(tzinfo=UTC)
    if (
        session is None
        or session.revoked_at is not None
        or absolute_expires_at is None
        or absolute_expires_at < datetime.now(UTC)
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_session")

    memberships_result = await db.execute(select(Membership).where(Membership.user_id == user_id))
    memberships = list(memberships_result.scalars().all())
    return AuthPrincipal(user=user, session=session, memberships=memberships)


async def get_verified_principal(
    principal: Annotated[AuthPrincipal, Depends(get_authenticated_principal)],
) -> AuthPrincipal:
    if principal.user.email_verified_at is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "email_unverified"}
        )
    return principal


def require_roles(*allowed_roles: str):
    async def dependency(
        principal: Annotated[AuthPrincipal, Depends(get_verified_principal)],
    ) -> AuthPrincipal:
        roles = {
            membership.role for membership in principal.memberships if membership.status == "active"
        }
        if not roles.intersection(set(allowed_roles)):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "forbidden"})
        return principal

    return dependency


def validate_csrf(request: Request) -> None:
    authorization = request.headers.get("Authorization")
    if authorization:
        return
    cookie_token = request.cookies.get(CSRF_COOKIE)
    header_token = request.headers.get("X-CSRF-Token")
    if not cookie_token or not header_token or cookie_token != header_token:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "csrf_required"})
