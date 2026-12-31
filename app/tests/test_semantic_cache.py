from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.tools.semantic_cache import SemanticCache

TENANT_A = {
    "company_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    "data_source_id": "11111111-1111-1111-1111-111111111111",
    "schema_version": "1",
}


@pytest.mark.asyncio
async def test_semantic_cache_lookup_hit() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.return_value = True
    mock_client.query_points.return_value = SimpleNamespace(
        points=[
            SimpleNamespace(
                score=0.97,
                payload={
                    "company_id": TENANT_A["company_id"],
                    "data_source_id": TENANT_A["data_source_id"],
                    "schema_version": TENANT_A["schema_version"],
                    "sql_query": "SELECT COUNT(*) FROM orders",
                    "final_answer": "99,441 orders.",
                    "chart_base64": "fake_png",
                    "rows": [],
                },
            )
        ]
    )

    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    hit = await cache.lookup("How many orders?", tenant=TENANT_A, needs_chart=True)

    assert hit is not None
    assert hit["final_answer"] == "99,441 orders."
    conditions = mock_client.query_points.await_args.kwargs["query_filter"].must
    chart_filter = next(condition for condition in conditions if condition.key == "needs_chart")
    assert chart_filter.match.value is True


@pytest.mark.asyncio
async def test_semantic_cache_skips_hit_when_chart_missing() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.return_value = True
    mock_client.query_points.return_value = SimpleNamespace(
        points=[
            SimpleNamespace(
                score=0.98,
                payload={
                    "company_id": TENANT_A["company_id"],
                    "data_source_id": TENANT_A["data_source_id"],
                    "schema_version": TENANT_A["schema_version"],
                    "sql_query": "SELECT COUNT(*) FROM orders",
                    "final_answer": "99,441 orders.",
                    "chart_base64": None,
                    "rows": [],
                },
            )
        ]
    )

    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    hit = await cache.lookup("How many orders?", tenant=TENANT_A, needs_chart=True)

    assert hit is None


@pytest.mark.asyncio
async def test_semantic_cache_lookup_fails_open_on_error() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.side_effect = ConnectionError("Qdrant down")

    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    hit = await cache.lookup("Top categories", tenant=TENANT_A)

    assert hit is None


@pytest.mark.asyncio
async def test_semantic_cache_store_upserts_valid_state() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.return_value = False

    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    await cache.store(
        question="Top categories",
        tenant=TENANT_A,
        state={
            "sql_query": "SELECT 1",
            "row_count": 1,
            "final_answer": "Done",
        },
    )

    mock_client.create_collection.assert_awaited_once()
    mock_client.upsert.assert_awaited_once()


@pytest.mark.asyncio
async def test_semantic_cache_uses_separate_tenant_point_identity() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.return_value = True

    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    tenant_a = {**TENANT_A}
    tenant_b = {
        "company_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        "data_source_id": "22222222-2222-2222-2222-222222222222",
        "schema_version": "1",
    }
    await cache.store(
        "Identical question",
        tenant_a,
        {"sql_query": "SELECT 'A'", "row_count": 1, "final_answer": "A"},
    )
    await cache.store(
        "Identical question",
        tenant_b,
        {"sql_query": "SELECT 'B'", "row_count": 1, "final_answer": "B"},
    )

    calls = mock_client.upsert.await_args_list
    assert calls[0].kwargs["points"][0].id != calls[1].kwargs["points"][0].id


@pytest.mark.asyncio
async def test_chart_payload_is_tenant_scoped() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.return_value = True
    mock_client.query_points.return_value = SimpleNamespace(
        points=[
            SimpleNamespace(
                score=0.99,
                payload={
                    "company_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "data_source_id": "11111111-1111-1111-1111-111111111111",
                    "schema_version": "1",
                    "final_answer": "Chart data",
                    "rows": [],
                    "chart_base64": "company-a-chart",
                },
            )
        ]
    )
    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    hit = await cache.lookup(
        "Chart revenue",
        tenant=TENANT_A,
        needs_chart=True,
    )
    assert hit is not None
    assert hit["chart_base64"] == "company-a-chart"


@pytest.mark.asyncio
async def test_semantic_cache_requires_tenant_filter_context() -> None:
    cache = SemanticCache(client=AsyncMock(), embed_fn=lambda _q: [0.1])
    with pytest.raises(ValueError, match="complete tenant context"):
        await cache.lookup("Top categories", tenant={"company_id": TENANT_A["company_id"]})


@pytest.mark.asyncio
async def test_semantic_cache_rejects_cross_company_payload() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.return_value = True
    mock_client.query_points.return_value = SimpleNamespace(
        points=[
            SimpleNamespace(
                score=0.99,
                payload={
                    "company_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "data_source_id": TENANT_A["data_source_id"],
                    "schema_version": "1",
                    "final_answer": "another company",
                    "rows": [],
                },
            )
        ]
    )
    cache = SemanticCache(client=mock_client, embed_fn=lambda _q: [0.1])
    assert await cache.lookup("Top categories", tenant=TENANT_A) is None
