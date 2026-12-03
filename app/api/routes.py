from fastapi import APIRouter, HTTPException, status

from app.agent.graph import run_copilot
from app.api.schemas import HealthResponse, QueryRequest, QueryResponse
from app.core.config import settings
from app.core.database import check_db_health
from app.core.logging import get_logger
from app.tools.semantic_cache import semantic_cache

logger = get_logger(__name__)

router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["System"])
async def health_check() -> HealthResponse:
    db_ok = await check_db_health()
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        database="connected" if db_ok else "unreachable",
        environment=settings.ENVIRONMENT,
    )


@router.post("/api/v1/query", response_model=QueryResponse, tags=["Copilot"])
async def query_copilot(payload: QueryRequest) -> QueryResponse:
    cached = await semantic_cache.lookup(
        question=payload.question,
        needs_chart=payload.needs_chart,
    )
    if cached is not None:
        return QueryResponse(
            question=payload.question,
            sql_query=cached.get("sql_query"),
            row_count=cached.get("row_count", 0),
            truncated=cached.get("truncated", False),
            columns=cached.get("columns", []),
            rows=cached.get("rows", []),
            chart_base64=cached.get("chart_base64"),
            chart_error=cached.get("chart_error"),
            final_answer=cached.get("final_answer", ""),
            cache_hit=True,
        )

    try:
        state = await run_copilot(
            question=payload.question,
            needs_chart=payload.needs_chart,
            max_retries=payload.max_retries,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unhandled error while running copilot workflow")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process merchant intelligence query.",
        ) from exc

    await semantic_cache.store(question=payload.question, state=dict(state))

    return QueryResponse(
        question=payload.question,
        sql_query=state.get("sql_query"),
        row_count=state.get("row_count", 0),
        truncated=state.get("truncated", False),
        columns=state.get("columns", []),
        rows=state.get("rows", []),
        chart_base64=state.get("chart_base64"),
        chart_error=state.get("chart_error"),
        final_answer=state.get("final_answer", ""),
        cache_hit=False,
    )