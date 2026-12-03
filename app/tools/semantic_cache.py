import hashlib
import uuid
from collections.abc import Callable
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

DEFAULT_COLLECTION = "merchant_query_cache"
DEFAULT_VECTOR_SIZE = 384  # BAAI/bge-small-en-v1.5 dimension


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
        needs_chart: bool = True,
    ) -> dict[str, Any] | None:
        try:
            await self.ensure_collection()
            vector = self._embed_fn(question)
            response = await self._client.query_points(
                collection_name=self.collection_name,
                query=vector,
                limit=1,
                score_threshold=self.score_threshold,
            )
            if not response.points:
                return None

            payload = response.points[0].payload or {}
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

    async def store(self, question: str, state: dict[str, Any]) -> None:
        if state.get("sql_error"):
            return
        try:
            await self.ensure_collection()
            vector = self._embed_fn(question)
            point_id = str(
                uuid.UUID(hashlib.md5(question.strip().lower().encode()).hexdigest())  # noqa: S324
            )
            payload = {
                "question": question,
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


semantic_cache = SemanticCache()