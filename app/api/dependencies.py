import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

import jwt
from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthSession, Company, CompanyDataSource, Membership, User
from app.auth.security import decode_access_token
from app.auth.tenant import PERMISSIONS, TenantContext
from app.core.application_database import get_application_db
from app.core.config import settings
from app.core.rate_limit import enforce_rate_limits, scope_rule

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
        else (
            settings.APP_ENV.strip().lower() != "local"
            or settings.ENVIRONMENT.strip().lower() in {"staging", "production", "prod"}
        )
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

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT set_config('app.user_id', :user_id, true)").bindparams(
                user_id=str(user_id)
            )
        )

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

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT set_config('app.user_id', :user_id, true)").bindparams(
                user_id=str(user.id)
            )
        )

    memberships_result = await db.execute(select(Membership).where(Membership.user_id == user_id))
    memberships = list(memberships_result.scalars().all())
    return AuthPrincipal(user=user, session=session, memberships=memberships)


async def get_verified_principal(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_authenticated_principal)],
) -> AuthPrincipal:
    if principal.user.email_verified_at is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "email_unverified"}
        )
    await enforce_rate_limits(
        request,
        [scope_rule("user-general", str(principal.user.id), 120, 60)],
    )
    return principal


async def get_tenant_context(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_verified_principal)],
    db: Annotated[AsyncSession, Depends(get_application_db)],
) -> TenantContext:
    membership_result = await db.execute(
        select(Membership).where(
            Membership.user_id == principal.user.id,
            Membership.status == "active",
        )
    )
    memberships = list(membership_result.scalars().all())
    if not memberships:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "no_membership"})

    active_membership = None
    if principal.session.active_company_id:
        active_membership = next(
            (
                membership
                for membership in memberships
                if membership.company_id == principal.session.active_company_id
            ),
            None,
        )
    if active_membership is None:
        if len(memberships) == 1:
            active_membership = memberships[0]
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "company_selection_required"},
            )

    company_result = await db.execute(
        select(Company).where(Company.id == active_membership.company_id)
    )
    company = company_result.scalar_one_or_none()
    if company is None or company.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "company_unavailable"}
        )

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT set_config('app.company_id', :company_id, true)").bindparams(
                company_id=str(company.id)
            )
        )

    source_result = await db.execute(
        select(CompanyDataSource).where(
            CompanyDataSource.company_id == company.id,
            CompanyDataSource.status == "active",
            CompanyDataSource.is_default.is_(True),
        )
    )
    data_source = source_result.scalar_one_or_none()

    tenant = TenantContext(
        user_id=principal.user.id,
        company_id=company.id,
        membership_id=active_membership.id,
        role=active_membership.role,
        permissions=frozenset(PERMISSIONS.get(active_membership.role, set())),
        data_source_id=data_source.id if data_source else None,
        data_source_kind=data_source.kind if data_source else None,
        data_source_schema=data_source.schema_name if data_source else None,
        data_source_role=data_source.database_role_name if data_source else None,
        schema_version=data_source.schema_version if data_source else None,
        is_demo_data_source=bool(data_source and data_source.kind == "demo_olist"),
    )
    await enforce_rate_limits(
        request,
        [scope_rule("company-general", str(tenant.company_id), 300, 60)],
    )
    return tenant


def require_permission(permission: str):
    async def dependency(
        tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> TenantContext:
        if permission not in tenant.permissions:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "forbidden"})
        return tenant

    return dependency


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
