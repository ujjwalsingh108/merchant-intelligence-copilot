from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_health_endpoint_ok() -> None:
    with patch("app.api.routes.check_db_health", new=AsyncMock(return_value=True)):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"


@pytest.mark.asyncio
async def test_health_endpoint_degraded() -> None:
    with patch("app.api.routes.check_db_health", new=AsyncMock(return_value=False)):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "unreachable"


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

    with patch("app.api.routes.run_copilot", new=AsyncMock(return_value=mock_state)):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/api/v1/query",
                json={"question": "Top states by revenue", "needs_chart": True},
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
        response = await client.post("/api/v1/query", json={"question": "hi"})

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
            )

    assert response.status_code == 500