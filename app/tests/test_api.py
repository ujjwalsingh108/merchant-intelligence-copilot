import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.dependencies import (
    AuthPrincipal,
    get_tenant_context,
    get_verified_principal,
)
from app.auth.models import AuthSession, User
from app.auth.tenant import TenantContext
from app.core.application_database import get_application_db
from app.main import app
from app.tools.semantic_cache import CacheIntegrationError


@pytest.fixture(autouse=True)
def verified_principal_override():
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="verified@example.com",
        password_hash="unused",
        email_verified_at=now,
        status="active",
    )
    session = AuthSession(
        id=uuid.uuid4(),
        user_id=user.id,
        family_id=uuid.uuid4(),
        refresh_token_hash="unused",
        refresh_expires_at=now,
        absolute_expires_at=now,
    )
    app.dependency_overrides[get_verified_principal] = lambda: AuthPrincipal(
        user=user,
        session=session,
        memberships=[],
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        user_id=user.id,
        company_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role="owner",
        permissions=frozenset(
            {
                "query.execute",
                "company.read",
                "company.members.read",
                "company.data_sources.read",
                "company.cache.invalidate",
                "company.audit.read",
            }
        ),
        data_source_id=uuid.uuid4(),
        data_source_kind="demo_olist",
        data_source_schema=None,
        data_source_role=None,
        schema_version="1",
        is_demo_data_source=True,
    )
    db = AsyncMock()
    db.add = lambda _item: None

    async def override_db():
        yield db

    app.dependency_overrides[get_application_db] = override_db
    yield
    app.dependency_overrides.pop(get_verified_principal, None)
    app.dependency_overrides.pop(get_tenant_context, None)
    app.dependency_overrides.pop(get_application_db, None)


@pytest.mark.asyncio
async def test_health_endpoint_ok() -> None:
    with patch("app.api.routes.check_db_health", new=AsyncMock(return_value=True)):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body == {"status": "ok"}


@pytest.mark.asyncio
async def test_health_endpoint_degraded() -> None:
    with patch("app.api.routes.check_db_health", new=AsyncMock(return_value=False)):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body == {"status": "degraded"}


@pytest.mark.asyncio
async def test_query_endpoint_success() -> None:
    mock_state = {
        "question": "Top states by revenue",
        "sql_query": "SELECT customer_state, SUM(price) AS revenue FROM orders LIMIT 5",
        "row_count": 1,
        "truncated": False,
        "columns": ["customer_state", "revenue"],
        "rows": [{"customer_state": "SP", "revenue": 12000.0}],
        "chart_base64": "fake_png_b64",
        "chart_error": None,
        "final_answer": "SP led revenue at $12,000.",
    }

    with (
        patch("app.api.routes.run_copilot", new=AsyncMock(return_value=mock_state)),
        patch(
            "app.api.routes.semantic_cache.lookup",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "app.api.routes.semantic_cache.store",
            new=AsyncMock(),
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/api/v1/query",
                json={"question": "Top states by revenue", "needs_chart": True},
                headers={"Authorization": "Bearer test-token"},
            )

    assert response.status_code == 200
    body = response.json()
    assert body["row_count"] == 1
    assert body["chart_base64"] == "fake_png_b64"
    assert body["final_answer"] == "SP led revenue at $12,000."


@pytest.mark.asyncio
async def test_query_endpoint_validates_short_question() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/v1/query",
            json={"question": "hi"},
            headers={"Authorization": "Bearer test-token"},
        )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_query_endpoint_handles_internal_error() -> None:
    with patch(
        "app.api.routes.run_copilot",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/api/v1/query",
                json={"question": "Total orders by status"},
                headers={"Authorization": "Bearer test-token"},
            )

    assert response.status_code == 500


@pytest.mark.asyncio
async def test_query_endpoint_maps_cache_lookup_failure_to_503() -> None:
    with patch(
        "app.api.routes.semantic_cache.lookup",
        new=AsyncMock(side_effect=CacheIntegrationError("cache_unavailable")),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/api/v1/query",
                json={"question": "Total orders by status"},
                headers={"Authorization": "Bearer test-token"},
            )

    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "cache_unavailable"}}


@pytest.mark.asyncio
async def test_query_endpoint_maps_cache_store_failure_to_503() -> None:
    state = {
        "sql_query": "SELECT COUNT(*) FROM orders",
        "row_count": 1,
        "columns": ["count"],
        "rows": [{"count": 1}],
        "final_answer": "One order.",
    }
    with (
        patch("app.api.routes.run_copilot", new=AsyncMock(return_value=state)),
        patch("app.api.routes.semantic_cache.lookup", new=AsyncMock(return_value=None)),
        patch(
            "app.api.routes.semantic_cache.store",
            new=AsyncMock(side_effect=CacheIntegrationError("cache_unavailable")),
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/api/v1/query",
                json={"question": "Total orders by status"},
                headers={"Authorization": "Bearer test-token"},
            )

    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "cache_unavailable"}}
