import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.email import EmailMessage, EmailProvider, build_action_message
from app.auth.models import (
    AuditEvent,
    AuthActionToken,
    AuthSession,
    Company,
    CompanyDataSource,
    EmailDelivery,
    Membership,
    User,
)
from app.auth.security import (
    create_access_token,
    hash_password,
    needs_password_rehash,
    normalize_email,
    random_secret,
    sha256_token,
    validate_password,
    verify_password,
    verify_password_or_dummy,
)
from app.core.config import settings


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class AuthError(Exception):
    def __init__(self, code: str, status_code: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class AuthService:
    def __init__(self, db: AsyncSession, email_provider: EmailProvider) -> None:
        self.db = db
        self.email = email_provider

    async def set_rls_context(
        self,
        *,
        user_id: uuid.UUID | None = None,
        company_id: uuid.UUID | None = None,
        auth_lookup: bool | None = None,
    ) -> None:
        if self.db.bind is None or self.db.bind.dialect.name != "postgresql":
            return
        if user_id is not None:
            await self.db.execute(
                text("SELECT set_config('app.user_id', :user_id, true)"),
                {"user_id": str(user_id)},
            )
        if company_id is not None:
            await self.db.execute(
                text("SELECT set_config('app.company_id', :company_id, true)"),
                {"company_id": str(company_id)},
            )
        if auth_lookup is not None:
            await self.db.execute(
                text("SELECT set_config('app.auth_lookup', :enabled, true)"),
                {"enabled": "true" if auth_lookup else "false"},
            )

    async def audit(
        self,
        event_type: str,
        outcome: str,
        *,
        actor_user_id: uuid.UUID | None = None,
        target_user_id: uuid.UUID | None = None,
        company_id: uuid.UUID | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        request_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        await self.set_rls_context(
            user_id=actor_user_id or target_user_id,
            company_id=company_id,
            auth_lookup=actor_user_id is None and target_user_id is None and company_id is None,
        )
        self.db.add(
            AuditEvent(
                actor_user_id=actor_user_id,
                target_user_id=target_user_id,
                company_id=company_id,
                event_type=event_type,
                outcome=outcome,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                metadata_=metadata or {},
            )
        )

    async def get_user_by_email(self, email: str) -> User | None:
        await self.set_rls_context(auth_lookup=True)
        result = await self.db.execute(select(User).where(User.email == normalize_email(email)))
        await self.set_rls_context(auth_lookup=False)
        return result.scalar_one_or_none()

    async def get_user(self, user_id: uuid.UUID) -> User | None:
        await self.set_rls_context(user_id=user_id, auth_lookup=False)
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def send_action_email(
        self,
        user: User,
        template: str,
        action_token_id: uuid.UUID,
        raw_token: str,
        expiry_description: str,
    ) -> None:
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        action_url = f"{settings.AUTH_ACTION_BASE_URL.rstrip('/')}/{template.replace('_', '-')}?token={raw_token}"
        subject, html_body, text_body = build_action_message(
            template=template,
            to_email=user.email,
            action_url=action_url,
            expiry_description=expiry_description,
        )
        delivery = EmailDelivery(
            user_id=user.id,
            template=template,
            provider=settings.EMAIL_PROVIDER,
            idempotency_key=f"{action_token_id}:{template}",
            status="queued",
        )
        self.db.add(delivery)
        await self.db.flush()
        message = EmailMessage(
            to=user.email,
            subject=subject,
            html=html_body,
            text=text_body,
            idempotency_key=delivery.idempotency_key,
        )
        result = await self.email.send(message)
        delivery.status = "sent" if result.provider_message_id else "failed"
        delivery.provider_message_id = result.provider_message_id
        delivery.error_category = result.error_category

    async def create_action_token(
        self,
        user: User,
        purpose: str,
        ttl: timedelta,
        *,
        membership_id: uuid.UUID | None = None,
        requested_ip: str | None = None,
    ) -> tuple[AuthActionToken, str]:
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        now = utcnow()
        await self.db.execute(
            update(AuthActionToken)
            .where(
                AuthActionToken.user_id == user.id,
                AuthActionToken.purpose == purpose,
                AuthActionToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        raw = random_secret(48)
        token = AuthActionToken(
            user_id=user.id,
            membership_id=membership_id,
            purpose=purpose,
            token_hash=sha256_token(raw),
            expires_at=now + ttl,
            requested_ip=requested_ip,
        )
        self.db.add(token)
        await self.db.flush()
        return token, raw

    async def register(
        self,
        email: str,
        password: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        normalized = normalize_email(email)
        if not validate_password(password):
            raise AuthError("invalid_password", 400)
        existing = await self.get_user_by_email(normalized)
        if existing is None:
            user = User(
                id=uuid.uuid4(),
                email=normalized,
                password_hash=hash_password(password),
                status="active",
            )
            await self.set_rls_context(user_id=user.id, auth_lookup=False)
            self.db.add(user)
            await self.db.flush()
            company = Company(id=uuid.uuid4(), name=f"{normalized} Company", status="active")
            await self.set_rls_context(user_id=user.id, company_id=company.id)
            self.db.add(company)
            await self.db.flush()
            membership = Membership(
                company_id=company.id,
                user_id=user.id,
                role="owner",
                status="active",
            )
            self.db.add(membership)
            demo_allowed = (
                settings.APP_ENV.lower() == "local"
                and settings.ENVIRONMENT.lower() in {"local", "docker"}
                and settings.DEMO_DATA_SOURCE_ENABLED
            )
            if demo_allowed:
                demo_source = CompanyDataSource(
                    company_id=company.id,
                    name="Olist Demo",
                    kind="demo_olist",
                    status="active",
                    is_default=True,
                    schema_version="1",
                )
                self.db.add(demo_source)
            token, raw = await self.create_action_token(
                user,
                "email_verification",
                timedelta(hours=24),
                requested_ip=ip_address,
            )
            await self.audit(
                "registration_requested",
                "success",
                target_user_id=user.id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.send_action_email(user, "email_verification", token.id, raw, "24 hours")
            await self.audit(
                "email_verification_sent",
                "success",
                target_user_id=user.id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
        elif existing.email_verified_at is None:
            membership_result = await self.db.execute(
                select(Membership).where(Membership.user_id == existing.id)
            )
            memberships = list(membership_result.scalars().all())
            if not memberships:
                company = Company(
                    id=uuid.uuid4(), name=f"{existing.email} Company", status="active"
                )
                await self.set_rls_context(user_id=existing.id, company_id=company.id)
                self.db.add(company)
                await self.db.flush()
                self.db.add(
                    Membership(
                        company_id=company.id,
                        user_id=existing.id,
                        role="owner",
                        status="active",
                    )
                )
                if (
                    settings.APP_ENV.lower() == "local"
                    and settings.ENVIRONMENT.lower() in {"local", "docker"}
                    and settings.DEMO_DATA_SOURCE_ENABLED
                ):
                    self.db.add(
                        CompanyDataSource(
                            company_id=company.id,
                            name="Olist Demo",
                            kind="demo_olist",
                            status="active",
                            is_default=True,
                            schema_version="1",
                        )
                    )
            token, raw = await self.create_action_token(
                existing,
                "email_verification",
                timedelta(hours=24),
                requested_ip=ip_address,
            )
            await self.send_action_email(existing, "email_verification", token.id, raw, "24 hours")
        await self.db.commit()

    async def resend_verification(
        self,
        email: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        user = await self.get_user_by_email(email)
        await self.audit(
            "verification_resend_requested",
            "success",
            target_user_id=user.id if user else None,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            metadata={"account_exists": bool(user)},
        )
        if user and user.email_verified_at is None:
            token, raw = await self.create_action_token(
                user,
                "email_verification",
                timedelta(hours=24),
                requested_ip=ip_address,
            )
            await self.send_action_email(user, "email_verification", token.id, raw, "24 hours")
        await self.db.commit()

    async def consume_action_token(self, raw_token: str, purpose: str) -> AuthActionToken:
        digest = sha256_token(raw_token)
        await self.set_rls_context(auth_lookup=True)
        result = await self.db.execute(
            select(AuthActionToken).where(
                AuthActionToken.token_hash == digest,
                AuthActionToken.purpose == purpose,
                AuthActionToken.used_at.is_(None),
                AuthActionToken.expires_at > utcnow(),
            )
        )
        await self.set_rls_context(auth_lookup=False)
        token = result.scalar_one_or_none()
        if token is None:
            raise AuthError("invalid_or_expired_token", 400)
        await self.set_rls_context(user_id=token.user_id)
        token.used_at = utcnow()
        await self.db.flush()
        return token

    async def verify_email(
        self,
        raw_token: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        try:
            token = await self.consume_action_token(raw_token, "email_verification")
            user = await self.get_user(token.user_id)
            if user is None:
                raise AuthError("invalid_or_expired_token", 400)
            user.email_verified_at = utcnow()
            await self.audit(
                "email_verification_succeeded",
                "success",
                target_user_id=user.id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.db.commit()
        except AuthError:
            await self.audit(
                "email_verification_failed",
                "failure",
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.db.commit()
            raise

    async def memberships_for(self, user_id: uuid.UUID) -> list[Membership]:
        await self.set_rls_context(user_id=user_id, auth_lookup=False)
        result = await self.db.execute(select(Membership).where(Membership.user_id == user_id))
        return list(result.scalars().all())

    async def create_session(
        self,
        user: User,
        *,
        ip_address: str | None,
        user_agent: str | None,
        family_id: uuid.UUID | None = None,
        active_company_id: uuid.UUID | None = None,
    ) -> tuple[AuthSession, str]:
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        now = utcnow()
        family = family_id or uuid.uuid4()
        raw_refresh = random_secret(48)
        refresh_expires = now + timedelta(days=settings.AUTH_REFRESH_TOKEN_TTL_DAYS)
        absolute_expires = now + timedelta(days=settings.AUTH_SESSION_ABSOLUTE_TTL_DAYS)
        absolute_expires = min(absolute_expires, refresh_expires)
        session = AuthSession(
            user_id=user.id,
            family_id=family,
            active_company_id=active_company_id,
            refresh_token_hash=sha256_token(raw_refresh),
            refresh_expires_at=refresh_expires,
            absolute_expires_at=absolute_expires,
            created_ip=ip_address,
            user_agent=user_agent,
        )
        self.db.add(session)
        await self.db.flush()
        return session, raw_refresh

    async def issue_access(self, user: User, session: AuthSession) -> tuple[str, int]:
        return create_access_token(
            secret=settings.AUTH_JWT_SECRET,
            issuer=settings.AUTH_JWT_ISSUER,
            audience=settings.AUTH_JWT_AUDIENCE,
            user_id=user.id,
            session_id=session.id,
            family_id=session.family_id,
            ttl_minutes=settings.AUTH_ACCESS_TOKEN_TTL_MINUTES,
        )

    async def login(
        self,
        email: str,
        password: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> tuple[User, AuthSession, str, str, int]:
        user = await self.get_user_by_email(email)
        valid = verify_password_or_dummy(password, user.password_hash if user else None)
        if not valid or user is None:
            await self.audit(
                "login_failed",
                "failure",
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.db.commit()
            raise AuthError("invalid_credentials", 401)
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        if user.status != "active":
            await self.audit(
                "login_failed",
                "failure",
                target_user_id=user.id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                metadata={"reason": "disabled"},
            )
            await self.db.commit()
            raise AuthError("disabled", 403)
        if settings.AUTH_REQUIRE_EMAIL_VERIFICATION and user.email_verified_at is None:
            await self.audit(
                "login_failed",
                "failure",
                target_user_id=user.id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
                metadata={"reason": "unverified"},
            )
            await self.db.commit()
            raise AuthError("email_unverified", 403)
        if needs_password_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        user.last_login_at = utcnow()
        membership_result = await self.db.execute(
            select(Membership).where(
                Membership.user_id == user.id,
                Membership.status == "active",
            )
        )
        memberships = list(membership_result.scalars().all())
        active_company_id = memberships[0].company_id if len(memberships) == 1 else None
        session, refresh = await self.create_session(
            user,
            ip_address=ip_address,
            user_agent=user_agent,
            active_company_id=active_company_id,
        )
        access, ttl = await self.issue_access(user, session)
        await self.audit(
            "login_succeeded",
            "success",
            actor_user_id=user.id,
            target_user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        await self.db.commit()
        return user, session, access, refresh, ttl

    async def refresh(
        self,
        raw_refresh: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> tuple[User, AuthSession, str, str, int]:
        digest = sha256_token(raw_refresh)
        await self.set_rls_context(auth_lookup=True)
        result = await self.db.execute(
            select(AuthSession).where(AuthSession.refresh_token_hash == digest)
        )
        await self.set_rls_context(auth_lookup=False)
        old = result.scalar_one_or_none()
        if old is None:
            await self.audit(
                "refresh_failed",
                "failure",
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.db.commit()
            raise AuthError("invalid_refresh", 401)
        await self.set_rls_context(user_id=old.user_id)
        now = utcnow()
        if old.revoked_at is not None or old.rotated_at is not None:
            rotated_at = as_utc(old.rotated_at) if old.rotated_at is not None else None
            if rotated_at is not None and now - rotated_at > timedelta(seconds=10):
                await self.revoke_family(old.family_id, "refresh_reuse")
                await self.audit(
                    "refresh_token_reuse_detected",
                    "failure",
                    actor_user_id=old.user_id,
                    target_user_id=old.user_id,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    request_id=request_id,
                )
                await self.db.commit()
            raise AuthError("invalid_refresh", 401)
        if as_utc(old.refresh_expires_at) < now or as_utc(old.absolute_expires_at) < now:
            old.revoked_at = now
            old.revoke_reason = "expired"
            await self.audit(
                "refresh_failed",
                "failure",
                actor_user_id=old.user_id,
                target_user_id=old.user_id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.db.commit()
            raise AuthError("invalid_refresh", 401)
        user = await self.get_user(old.user_id)
        if (
            user is None
            or user.status != "active"
            or (settings.AUTH_REQUIRE_EMAIL_VERIFICATION and user.email_verified_at is None)
        ):
            await self.revoke_family(old.family_id, "user_ineligible")
            await self.db.commit()
            raise AuthError("invalid_refresh", 401)
        old.rotated_at = now
        new_session, refresh = await self.create_session(
            user,
            ip_address=ip_address,
            user_agent=user_agent,
            family_id=old.family_id,
            active_company_id=old.active_company_id,
        )
        access, ttl = await self.issue_access(user, new_session)
        new_session.last_used_at = now
        await self.audit(
            "refresh_succeeded",
            "success",
            actor_user_id=user.id,
            target_user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        await self.db.commit()
        return user, new_session, access, refresh, ttl

    async def revoke_family(self, family_id: uuid.UUID, reason: str) -> None:
        now = utcnow()
        await self.db.execute(
            update(AuthSession)
            .where(
                AuthSession.family_id == family_id,
                AuthSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoke_reason=reason)
        )

    async def revoke_user_sessions(self, user_id: uuid.UUID, reason: str) -> None:
        await self.set_rls_context(user_id=user_id, auth_lookup=False)
        now = utcnow()
        await self.db.execute(
            update(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoke_reason=reason)
        )

    async def logout(
        self,
        session: AuthSession,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        await self.set_rls_context(user_id=session.user_id, auth_lookup=False)
        await self.revoke_family(session.family_id, "logout")
        await self.audit(
            "logout",
            "success",
            actor_user_id=session.user_id,
            target_user_id=session.user_id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        await self.db.commit()

    async def logout_all(
        self,
        user: User,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        await self.revoke_user_sessions(user.id, "logout_all")
        await self.audit(
            "logout_all",
            "success",
            actor_user_id=user.id,
            target_user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        await self.db.commit()

    async def forgot_password(
        self,
        email: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        user = await self.get_user_by_email(email)
        await self.audit(
            "password_reset_requested",
            "success",
            target_user_id=user.id if user else None,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            metadata={"account_exists": bool(user)},
        )
        if user and user.status == "active":
            token, raw = await self.create_action_token(
                user,
                "password_reset",
                timedelta(minutes=60),
                requested_ip=ip_address,
            )
            await self.send_action_email(user, "password_reset", token.id, raw, "60 minutes")
        await self.db.commit()

    async def reset_password(
        self,
        raw_token: str,
        new_password: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        if not validate_password(new_password):
            raise AuthError("invalid_password", 400)
        try:
            token = await self.consume_action_token(raw_token, "password_reset")
            user = await self.get_user(token.user_id)
            if user is None or user.status != "active":
                raise AuthError("invalid_or_expired_token", 400)
            user.password_hash = hash_password(new_password)
            user.password_changed_at = utcnow()
            await self.revoke_user_sessions(user.id, "password_reset")
            await self.audit(
                "password_reset_succeeded",
                "success",
                target_user_id=user.id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.db.commit()
        except AuthError:
            await self.audit(
                "password_reset_failed",
                "failure",
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.db.commit()
            raise

    async def change_password(
        self,
        user: User,
        session: AuthSession,
        current_password: str,
        new_password: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> tuple[AuthSession, str, str, int]:
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        if not verify_password(current_password, user.password_hash):
            raise AuthError("invalid_current_password", 403)
        if not validate_password(new_password):
            raise AuthError("invalid_password", 400)
        user.password_hash = hash_password(new_password)
        user.password_changed_at = utcnow()
        now = utcnow()
        await self.db.execute(
            update(AuthSession)
            .where(
                AuthSession.user_id == user.id,
                AuthSession.id != session.id,
                AuthSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoke_reason="password_change")
        )
        new_session, refresh = await self.create_session(
            user,
            ip_address=ip_address,
            user_agent=user_agent,
            family_id=session.family_id,
            active_company_id=session.active_company_id,
        )
        session.revoked_at = now
        session.revoke_reason = "password_change_rotated"
        access, ttl = await self.issue_access(user, new_session)
        await self.audit(
            "password_changed",
            "success",
            actor_user_id=user.id,
            target_user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        await self.db.commit()
        return new_session, refresh, access, ttl

    async def list_sessions(
        self, user: User, current_session_id: uuid.UUID
    ) -> list[tuple[AuthSession, bool]]:
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        result = await self.db.execute(
            select(AuthSession)
            .where(AuthSession.user_id == user.id)
            .order_by(AuthSession.created_at.desc())
        )
        sessions = list(result.scalars().all())
        return [(item, item.id == current_session_id) for item in sessions]

    async def revoke_session(
        self,
        user: User,
        session_id: uuid.UUID,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        result = await self.db.execute(
            select(AuthSession).where(
                AuthSession.id == session_id,
                AuthSession.user_id == user.id,
            )
        )
        session = result.scalar_one_or_none()
        if session is None:
            raise AuthError("session_not_found", 404)
        session.revoked_at = utcnow()
        session.revoke_reason = "revoked"
        await self.audit(
            "session_revoked",
            "success",
            actor_user_id=user.id,
            target_user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            metadata={"session_id": str(session.id)},
        )
        await self.db.commit()

    async def switch_company(
        self,
        user: User,
        session: AuthSession,
        company_id: uuid.UUID,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> tuple[AuthSession, str, str, int]:
        await self.set_rls_context(user_id=user.id, auth_lookup=False)
        membership_result = await self.db.execute(
            select(Membership).where(
                Membership.user_id == user.id,
                Membership.company_id == company_id,
                Membership.status == "active",
            )
        )
        membership = membership_result.scalar_one_or_none()
        company_result = await self.db.execute(
            select(Company).where(
                Company.id == company_id,
                Company.status == "active",
            )
        )
        company = company_result.scalar_one_or_none()
        if membership is None or company is None:
            await self.audit(
                "company_switch_failed",
                "failure",
                actor_user_id=user.id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            await self.db.commit()
            raise AuthError("company_not_available", 404)

        now = utcnow()
        session.active_company_id = company.id
        session.last_used_at = now
        new_session, refresh = await self.create_session(
            user,
            ip_address=ip_address,
            user_agent=user_agent,
            family_id=session.family_id,
            active_company_id=company.id,
        )
        session.revoked_at = now
        session.revoke_reason = "company_switch"
        access, ttl = await self.issue_access(user, new_session)
        await self.audit(
            "company_switch_succeeded",
            "success",
            actor_user_id=user.id,
            company_id=company.id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        await self.db.commit()
        return new_session, refresh, access, ttl

    async def accept_invite(
        self,
        raw_token: str,
        password: str | None,
        *,
        ip_address: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> None:
        token = await self.consume_action_token(raw_token, "invite")
        user = await self.get_user(token.user_id)
        if user is None or token.membership_id is None:
            raise AuthError("invalid_or_expired_token", 400)
        result = await self.db.execute(
            select(Membership).where(
                Membership.id == token.membership_id,
                Membership.user_id == user.id,
            )
        )
        membership = result.scalar_one_or_none()
        if membership is None:
            raise AuthError("invalid_or_expired_token", 400)
        await self.set_rls_context(
            user_id=user.id,
            company_id=membership.company_id,
            auth_lookup=False,
        )
        user.email_verified_at = utcnow()
        if password is not None:
            if not validate_password(password):
                raise AuthError("invalid_password", 400)
            user.password_hash = hash_password(password)
            user.password_changed_at = utcnow()
        membership.status = "active"
        await self.audit(
            "invite_accepted",
            "success",
            actor_user_id=user.id,
            target_user_id=user.id,
            company_id=membership.company_id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        await self.db.commit()
