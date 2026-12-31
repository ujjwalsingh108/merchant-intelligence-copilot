import uuid

import pytest
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_disposable_qdrant_tenant_filter_and_cleanup() -> None:
    client = AsyncQdrantClient(url="http://localhost:6333")
    collection = f"pr3_{uuid.uuid4().hex[:10]}"
    try:
        try:
            await client.create_collection(
                collection_name=collection,
                vectors_config=VectorParams(size=3, distance=Distance.COSINE),
            )
        except Exception:  # noqa: BLE001
            pytest.skip("Qdrant is not reachable")

        await client.upsert(
            collection_name=collection,
            points=[
                PointStruct(
                    id=str(uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")),
                    vector=[1.0, 0.0, 0.0],
                    payload={
                        "company_id": "company-a",
                        "data_source_id": "source-a",
                        "answer": "A",
                    },
                ),
                PointStruct(
                    id=str(uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")),
                    vector=[1.0, 0.0, 0.0],
                    payload={
                        "company_id": "company-b",
                        "data_source_id": "source-b",
                        "answer": "B",
                    },
                ),
            ],
        )
        result = await client.query_points(
            collection_name=collection,
            query=[1.0, 0.0, 0.0],
            limit=1,
            query_filter=Filter(
                must=[
                    FieldCondition(
                        key="company_id",
                        match=MatchValue(value="company-a"),
                    ),
                    FieldCondition(
                        key="data_source_id",
                        match=MatchValue(value="source-a"),
                    ),
                ]
            ),
        )
        assert len(result.points) == 1
        payload = result.points[0].payload or {}
        assert payload["company_id"] == "company-a"
        assert payload["answer"] == "A"
    finally:
        await client.delete_collection(collection_name=collection)
