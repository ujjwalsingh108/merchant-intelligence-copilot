from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.tools.semantic_cache import SemanticCache


@pytest.mark.asyncio
async def test_semantic_cache_lookup_hit() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.return_value = True
    mock_client.query_points.return_value = SimpleNamespace(
        points=[
            SimpleNamespace(
                score=0.97,
                payload={
                    "sql_query": "SELECT COUNT(*) FROM orders",
                    "final_answer": "99,441 orders.",
                    "chart_base64": "fake_png",
                },
            )
        ]
    )

    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    hit = await cache.lookup("How many orders?", needs_chart=True)

    assert hit is not None
    assert hit["final_answer"] == "99,441 orders."


@pytest.mark.asyncio
async def test_semantic_cache_skips_hit_when_chart_missing() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.return_value = True
    mock_client.query_points.return_value = SimpleNamespace(
        points=[
            SimpleNamespace(
                score=0.98,
                payload={
                    "sql_query": "SELECT COUNT(*) FROM orders",
                    "final_answer": "99,441 orders.",
                    "chart_base64": None,
                },
            )
        ]
    )

    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    hit = await cache.lookup("How many orders?", needs_chart=True)

    assert hit is None


@pytest.mark.asyncio
async def test_semantic_cache_lookup_fails_open_on_error() -> None:
    mock_client = AsyncMock()
    mock_client.collection_exists.side_effect = ConnectionError("Qdrant down")

    cache = SemanticCache(
        client=mock_client,
        embed_fn=lambda _q: [0.1, 0.2, 0.3],
    )
    hit = await cache.lookup("Top categories")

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
        state={
            "sql_query": "SELECT 1",
            "row_count": 1,
            "final_answer": "Done",
        },
    )

    mock_client.create_collection.assert_awaited_once()
    mock_client.upsert.assert_awaited_once()