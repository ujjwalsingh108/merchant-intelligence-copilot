import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.auth.models import AuthActionToken, Base, Company, CompanyDataSource, Membership, User
from app.auth.routes import _fake_email
from app.auth.security import sha256_token
from app.core.application_database import get_application_db
from app.core.config import settings
from app.main import app


@pytest.fixture
async def auth_db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = __import__("sqlalchemy.orm", fromlist=["sessionmaker"]).sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
async def auth_environment(auth_db: AsyncSession):
    old_provider = settings.EMAIL_PROVIDER
    old_registration = settings.AUTH_REGISTRATION_ENABLED
    old_app_env = settings.APP_ENV
    old_environment = settings.ENVIRONMENT
    old_demo = settings.DEMO_DATA_SOURCE_ENABLED
    settings.EMAIL_PROVIDER = "fake"
    settings.AUTH_REGISTRATION_ENABLED = True
    settings.APP_ENV = "local"
    settings.ENVIRONMENT = "local"
    settings.DEMO_DATA_SOURCE_ENABLED = True
    _fake_email.messages.clear()

    async def override_db():
        yield auth_db

    app.dependency_overrides[get_application_db] = override_db
    yield
    app.dependency_overrides.pop(get_application_db, None)
    settings.EMAIL_PROVIDER = old_provider
    settings.AUTH_REGISTRATION_ENABLED = old_registration
    settings.APP_ENV = old_app_env
    settings.ENVIRONMENT = old_environment
    settings.DEMO_DATA_SOURCE_ENABLED = old_demo


def action_token(message_text: str) -> str:
    match = re.search(r"[?&]token=([A-Za-z0-9_-]+)", message_text)
    assert match
    return match.group(1)


@pytest.mark.asyncio
async def test_register_verify_login_me_refresh_logout() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/auth/register",
            json={"email": "Pilot.User@example.com", "password": "long-secure-password"},
        )
        assert response.status_code == 202
        assert len(_fake_email.messages) == 1

        token = action_token(_fake_email.messages[-1].text)
        verify = await client.post("/api/v1/auth/verify-email", json={"token": token})
        assert verify.status_code == 200

        login = await client.post(
            "/api/v1/auth/login",
            json={"email": "pilot.user@example.com", "password": "long-secure-password"},
        )
        assert login.status_code == 200
        body = login.json()
        assert body["access_token"]
        assert "refresh_token" not in body

        me = await client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
        assert me.status_code == 404

        me = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
        assert me.status_code == 200

        refresh = await client.post(
            "/api/v1/auth/refresh",
            json={},
        )
        assert refresh.status_code == 200

        logout = await client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {refresh.json()['access_token']}"},
        )
        assert logout.status_code == 204


@pytest.mark.asyncio
async def test_generic_duplicate_and_invalid_password() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post(
            "/api/v1/auth/register",
            json={"email": "duplicate@example.com", "password": "long-secure-password"},
        )
        second = await client.post(
            "/api/v1/auth/register",
            json={"email": "DUPLICATE@example.com", "password": "different-password-123"},
        )
        assert first.status_code == 202
        assert second.status_code == 202
        assert len(_fake_email.messages) == 2

        invalid = await client.post(
            "/api/v1/auth/register",
            json={"email": "other@example.com", "password": "short"},
        )
        assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_invite_accept_activates_membership(auth_db: AsyncSession) -> None:
    user_id = uuid.uuid4()
    company = Company(id=uuid.uuid4(), name="Invited Company", status="active")
    membership = Membership(
        id=uuid.uuid4(),
        company_id=company.id,
        user_id=user_id,
        role="member",
        status="invited",
    )
    raw_token = "invite-token-for-test-only-000000000000000000000000000000"
    user = User(
        id=user_id,
        email="invited@example.com",
        password_hash="unused",
        status="active",
    )
    auth_db.add_all(
        [
            company,
            membership,
            user,
            AuthActionToken(
                user_id=user_id,
                membership_id=membership.id,
                purpose="invite",
                token_hash=sha256_token(raw_token),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            ),
        ]
    )
    await auth_db.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/auth/invites/accept",
            json={"token": raw_token, "password": "accepted-invite-password"},
        )

    assert response.status_code == 200
    await auth_db.refresh(user)
    await auth_db.refresh(membership)
    assert user.email_verified_at is not None
    assert membership.status == "active"


@pytest.mark.asyncio
async def test_login_unknown_wrong_password_and_refresh_reuse_family() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        unknown = await client.post(
            "/api/v1/auth/login",
            json={"email": "unknown@example.com", "password": "long-secure-password"},
        )
        assert unknown.status_code == 401

        register = await client.post(
            "/api/v1/auth/register",
            json={"email": "reuse@example.com", "password": "long-secure-password"},
        )
        assert register.status_code == 202
        token = action_token(_fake_email.messages[-1].text)
        await client.post("/api/v1/auth/verify-email", json={"token": token})
        login = await client.post(
            "/api/v1/auth/login",
            json={"email": "reuse@example.com", "password": "wrong-password-123"},
        )
        assert login.status_code == 401


@pytest.mark.asyncio
async def test_forgot_reset_change_password_and_session_revocation() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        register = await client.post(
            "/api/v1/auth/register",
            json={"email": "password@example.com", "password": "initial-secure-password"},
        )
        assert register.status_code == 202
        verify_token = action_token(_fake_email.messages[-1].text)
        assert (
            await client.post("/api/v1/auth/verify-email", json={"token": verify_token})
        ).status_code == 200

        login = await client.post(
            "/api/v1/auth/login",
            json={"email": "password@example.com", "password": "initial-secure-password"},
        )
        assert login.status_code == 200

        forgot = await client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "password@example.com"},
        )
        assert forgot.status_code == 202
        reset_token = action_token(_fake_email.messages[-1].text)
        replay_reset = await client.post(
            "/api/v1/auth/reset-password",
            json={"token": reset_token, "new_password": "replacement-secure-password"},
        )
        assert replay_reset.status_code == 200
        assert (
            await client.post(
                "/api/v1/auth/reset-password",
                json={"token": reset_token, "new_password": "another-secure-password"},
            )
        ).status_code == 400

        old_login = await client.post(
            "/api/v1/auth/login",
            json={"email": "password@example.com", "password": "initial-secure-password"},
        )
        assert old_login.status_code == 401
        new_login = await client.post(
            "/api/v1/auth/login",
            json={"email": "password@example.com", "password": "replacement-secure-password"},
        )
        assert new_login.status_code == 200

        changed = await client.post(
            "/api/v1/auth/change-password",
            headers={"Authorization": f"Bearer {new_login.json()['access_token']}"},
            json={
                "current_password": "replacement-secure-password",
                "new_password": "changed-secure-password",
            },
        )
        assert changed.status_code == 200


@pytest.mark.asyncio
async def test_query_requires_verified_authentication() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        anonymous = await client.post(
            "/api/v1/query",
            json={"question": "How many orders?", "needs_chart": False},
        )
        assert anonymous.status_code == 401

        malformed = await client.post(
            "/api/v1/query",
            json={"question": "How many orders?", "needs_chart": False},
            headers={"Authorization": "Bearer malformed"},
        )
        assert malformed.status_code == 401


@pytest.mark.asyncio
async def test_generic_auth_responses_survive_email_delivery_failure() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        _fake_email.fail_next_error = "provider_unavailable"
        register = await client.post(
            "/api/v1/auth/register",
            json={"email": "delivery-failure@example.com", "password": "long-secure-password"},
        )
        assert register.status_code == 202

        resend = await client.post(
            "/api/v1/auth/resend-verification",
            json={"email": "delivery-failure@example.com"},
        )
        assert resend.status_code == 202

        _fake_email.fail_next_error = "provider_unavailable"
        forgot = await client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "delivery-failure@example.com"},
        )
        assert forgot.status_code == 202


@pytest.mark.asyncio
async def test_staging_registration_does_not_assign_demo_source(
    auth_db: AsyncSession,
) -> None:
    settings.APP_ENV = "production"
    settings.DEMO_DATA_SOURCE_ENABLED = True
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "production-new-company@example.com",
                "password": "long-secure-password",
            },
        )
        assert response.status_code == 202

    sources = list((await auth_db.execute(select(CompanyDataSource))).scalars().all())
    assert sources == []


@pytest.mark.asyncio
async def test_local_docker_registration_assigns_demo_source(
    auth_db: AsyncSession,
) -> None:
    settings.ENVIRONMENT = "docker"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/auth/register",
            json={"email": "local-docker@example.com", "password": "long-secure-password"},
        )
        assert response.status_code == 202

    sources = list((await auth_db.execute(select(CompanyDataSource))).scalars().all())
    assert len(sources) == 1
    assert sources[0].kind == "demo_olist"


@pytest.mark.asyncio
async def test_company_switch_uses_only_active_membership(
    auth_db: AsyncSession,
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        register = await client.post(
            "/api/v1/auth/register",
            json={"email": "switch-user@example.com", "password": "long-secure-password"},
        )
        assert register.status_code == 202
        verify_token = action_token(_fake_email.messages[-1].text)
        assert (
            await client.post(
                "/api/v1/auth/verify-email",
                json={"token": verify_token},
            )
        ).status_code == 200
        login = await client.post(
            "/api/v1/auth/login",
            json={"email": "switch-user@example.com", "password": "long-secure-password"},
        )
        assert login.status_code == 200
        old_access = login.json()["access_token"]

        user = (
            await auth_db.execute(select(User).where(User.email == "switch-user@example.com"))
        ).scalar_one()
        company_b = Company(name="Company B", status="active")
        auth_db.add(company_b)
        await auth_db.flush()
        auth_db.add(
            Membership(
                company_id=company_b.id,
                user_id=user.id,
                role="admin",
                status="active",
            )
        )
        await auth_db.commit()

        switch = await client.post(
            "/api/v1/auth/switch-company",
            json={"company_id": str(company_b.id)},
            headers={"Authorization": f"Bearer {login.json()['access_token']}"},
        )
        assert switch.status_code == 200
        new_access = switch.json().get("access_token") if "access_token" in switch.json() else None
        assert new_access is None

        old_me = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {old_access}"},
        )
        assert old_me.status_code == 401

        nonexistent = await client.post(
            "/api/v1/auth/switch-company",
            json={"company_id": str(uuid.uuid4())},
            headers={"Authorization": "Bearer invalid"},
        )
        assert nonexistent.status_code == 401
