import hashlib
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointIdsList,
    PointStruct,
    VectorParams,
)

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

DEFAULT_COLLECTION = "merchant_query_cache"
DEFAULT_VECTOR_SIZE = 384  # BAAI/bge-small-en-v1.5 dimension
DEFAULT_TTL_HOURS = 24
DEFAULT_CACHE_VERSION = "v1"


class LocalEmbedder:
    """Lazy wrapper around FastEmbed so model weights only load when needed."""

    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5") -> None:
        self.model_name = model_name
        self._model: Any = None

    def embed(self, text: str) -> list[float]:
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=self.model_name)
        vectors = list(self._model.embed([text]))
        return [float(x) for x in vectors[0]]


class SemanticCache:
    def __init__(
        self,
        qdrant_url: str | None = None,
        collection_name: str = DEFAULT_COLLECTION,
        vector_size: int = DEFAULT_VECTOR_SIZE,
        score_threshold: float = 0.92,
        client: AsyncQdrantClient | None = None,
        embed_fn: Callable[[str], list[float]] | None = None,
    ) -> None:
        self.collection_name = collection_name
        self.vector_size = vector_size
        self.score_threshold = score_threshold
        self._client = client or AsyncQdrantClient(url=qdrant_url or settings.QDRANT_URL)
        self._embed_fn = embed_fn or LocalEmbedder().embed
        self._initialized = False

    async def ensure_collection(self) -> None:
        if self._initialized:
            return
        exists = await self._client.collection_exists(self.collection_name)
        if not exists:
            await self._client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(
                    size=self.vector_size,
                    distance=Distance.COSINE,
                ),
            )
            logger.info("Created Qdrant collection: %s", self.collection_name)
        self._initialized = True

    async def lookup(
        self,
        question: str,
        tenant: dict[str, Any],
        needs_chart: bool = True,
    ) -> dict[str, Any] | None:
        try:
            company_id = str(tenant["company_id"])
            data_source_id = str(tenant["data_source_id"])
            schema_version = str(tenant.get("schema_version", "1"))
            await self.ensure_collection()
            vector = self._embed_fn(question)
            tenant_filter = Filter(
                must=[
                    FieldCondition(key="company_id", match=MatchValue(value=company_id)),
                    FieldCondition(key="data_source_id", match=MatchValue(value=data_source_id)),
                    FieldCondition(key="schema_version", match=MatchValue(value=schema_version)),
                    FieldCondition(
                        key="cache_version", match=MatchValue(value=DEFAULT_CACHE_VERSION)
                    ),
                    FieldCondition(key="needs_chart", match=MatchValue(value=needs_chart)),
                ]
            )
            response = await self._client.query_points(
                collection_name=self.collection_name,
                query=vector,
                limit=1,
                score_threshold=self.score_threshold,
                query_filter=tenant_filter,
            )
            if not response.points:
                return None

            payload = response.points[0].payload or {}
            expires_at = payload.get("expires_at")
            if expires_at:
                try:
                    expires = datetime.fromisoformat(str(expires_at))
                    if expires.tzinfo is None:
                        expires = expires.replace(tzinfo=UTC)
                    if expires <= datetime.now(UTC):
                        await self._client.delete(
                            collection_name=self.collection_name,
                            points_selector=PointIdsList(points=[response.points[0].id]),
                        )
                        return None
                except ValueError:
                    return None
            # Avoid serving a chart-less cached result when a chart was requested
            if needs_chart and not payload.get("chart_base64"):
                return None

            logger.info(
                "Semantic cache hit (score=%.3f) for question=%r",
                response.points[0].score,
                question,
            )
            return dict(payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Semantic cache lookup skipped (fail-open): %s", exc)
            return None

    async def store(
        self,
        question: str,
        tenant: dict[str, Any],
        state: dict[str, Any],
        needs_chart: bool = True,
    ) -> None:
        if state.get("sql_error"):
            return
        try:
            company_id = str(tenant["company_id"])
            data_source_id = str(tenant["data_source_id"])
            schema_version = str(tenant.get("schema_version", "1"))
            await self.ensure_collection()
            vector = self._embed_fn(question)
            identity = f"{company_id}:{data_source_id}:{schema_version}:{needs_chart}:{question.strip().lower()}"
            point_id = str(uuid.UUID(hashlib.md5(identity.encode()).hexdigest()))
            now = datetime.now(UTC)
            payload = {
                "question": question,
                "company_id": company_id,
                "data_source_id": data_source_id,
                "schema_version": schema_version,
                "cache_version": DEFAULT_CACHE_VERSION,
                "created_at": now.isoformat(),
                "expires_at": (
                    now + timedelta(hours=settings.SEMANTIC_CACHE_TTL_HOURS)
                ).isoformat(),
                "needs_chart": needs_chart,
                "sql_query": state.get("sql_query"),
                "row_count": state.get("row_count", 0),
                "truncated": state.get("truncated", False),
                "columns": state.get("columns", []),
                "rows": state.get("rows", []),
                "chart_base64": state.get("chart_base64"),
                "chart_error": state.get("chart_error"),
                "final_answer": state.get("final_answer", ""),
            }
            await self._client.upsert(
                collection_name=self.collection_name,
                points=[PointStruct(id=point_id, vector=vector, payload=payload)],
            )
            logger.info("Stored query result in semantic cache (id=%s)", point_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Semantic cache store skipped (fail-open): %s", exc)

    async def invalidate(self, tenant: dict[str, Any]) -> None:
        company_id = str(tenant["company_id"])
        data_source_id = str(tenant["data_source_id"])
        tenant_filter = Filter(
            must=[
                FieldCondition(key="company_id", match=MatchValue(value=company_id)),
                FieldCondition(key="data_source_id", match=MatchValue(value=data_source_id)),
            ]
        )
        await self.ensure_collection()
        await self._client.delete(
            collection_name=self.collection_name,
            points_selector=tenant_filter,
        )


semantic_cache = SemanticCache()
