import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import run_copilot
from app.api.dependencies import (
    require_permission,
    validate_csrf,
)
from app.api.schemas import HealthResponse, QueryRequest, QueryResponse
from app.auth.models import AuditEvent, Company, CompanyDataSource, Membership
from app.auth.tenant import TenantContext
from app.core.application_database import application_engine, get_application_db
from app.core.database import check_db_health
from app.core.logging import get_logger
from app.core.rate_limit import enforce_rate_limits, scope_rule
from app.tools.semantic_cache import semantic_cache

logger = get_logger(__name__)

router = APIRouter()


@router.get("/health/live", response_model=HealthResponse, tags=["System"])
async def liveness() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/health", response_model=HealthResponse, tags=["System"])
async def health_check() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/health/ready", response_model=HealthResponse, tags=["System"])
async def readiness(request: Request) -> HealthResponse:
    analytics_ok = await check_db_health()
    application_ok = await check_db_health(application_engine)
    try:
        rate_limit_ok = await request.app.state.rate_limiter.ping()
    except (RedisError, OSError, TimeoutError):
        logger.exception("Rate-limit readiness check failed")
        rate_limit_ok = False
    return HealthResponse(
        status="ok" if analytics_ok and application_ok and rate_limit_ok else "degraded"
    )


@router.get("/api/v1/company/current")
async def current_company(
    tenant: Annotated[TenantContext, Depends(require_permission("company.read"))],
    db: Annotated[AsyncSession, Depends(get_application_db)],
):
    result = await db.execute(select(Company).where(Company.id == tenant.company_id))
    company = result.scalar_one_or_none()
    if company is None:
        raise HTTPException(status_code=404, detail="not_found")
    return {"id": company.id, "name": company.name, "status": company.status}


@router.get("/api/v1/company/members")
async def company_members(
    tenant: Annotated[TenantContext, Depends(require_permission("company.members.read"))],
    db: Annotated[AsyncSession, Depends(get_application_db)],
):
    result = await db.execute(select(Membership).where(Membership.company_id == tenant.company_id))
    return [
        {"id": item.id, "user_id": item.user_id, "role": item.role, "status": item.status}
        for item in result.scalars().all()
    ]


@router.get("/api/v1/company/data-sources")
async def company_data_sources(
    tenant: Annotated[TenantContext, Depends(require_permission("company.data_sources.read"))],
    db: Annotated[AsyncSession, Depends(get_application_db)],
):
    result = await db.execute(
        select(CompanyDataSource).where(CompanyDataSource.company_id == tenant.company_id)
    )
    return [
        {
            "id": item.id,
            "name": item.name,
            "kind": item.kind,
            "status": item.status,
            "is_default": item.is_default,
            "schema_version": item.schema_version,
        }
        for item in result.scalars().all()
    ]


@router.post("/api/v1/company/cache/invalidate", status_code=status.HTTP_204_NO_CONTENT)
async def invalidate_company_cache(
    request: Request,
    tenant: Annotated[TenantContext, Depends(require_permission("company.cache.invalidate"))],
    db: Annotated[AsyncSession, Depends(get_application_db)],
):
    validate_csrf(request)
    await semantic_cache.invalidate(
        {
            "company_id": str(tenant.company_id),
            "data_source_id": str(tenant.data_source_id),
        }
    )
    db.add(
        AuditEvent(
            actor_user_id=tenant.user_id,
            company_id=tenant.company_id,
            event_type="cache_invalidation",
            outcome="success",
            request_id=getattr(request.state, "request_id", None),
            metadata_={"data_source_id": str(tenant.data_source_id)},
        )
    )
    await db.commit()


@router.get("/api/v1/company/audit")
async def company_audit(
    tenant: Annotated[TenantContext, Depends(require_permission("company.audit.read"))],
    db: Annotated[AsyncSession, Depends(get_application_db)],
):
    result = await db.execute(
        select(AuditEvent)
        .where(AuditEvent.company_id == tenant.company_id)
        .order_by(AuditEvent.created_at.desc())
        .limit(100)
    )
    return [
        {
            "id": item.id,
            "event_type": item.event_type,
            "outcome": item.outcome,
            "actor_user_id": item.actor_user_id,
            "target_user_id": item.target_user_id,
            "created_at": item.created_at,
            "metadata": item.metadata_,
        }
        for item in result.scalars().all()
    ]


@router.post("/api/v1/query", response_model=QueryResponse, tags=["Copilot"])
async def query_copilot(
    payload: QueryRequest,
    request: Request,
    tenant: Annotated[TenantContext, Depends(require_permission("query.execute"))],
    db: Annotated[AsyncSession, Depends(get_application_db)],
) -> QueryResponse:
    validate_csrf(request)
    await enforce_rate_limits(
        request,
        [
            scope_rule(
                "query-ip",
                getattr(request.state, "client_ip", "unknown"),
                30,
                60,
            ),
            scope_rule("query-user", str(tenant.user_id), 20, 60),
            scope_rule("query-company", str(tenant.company_id), 60, 60),
        ],
    )
    if tenant.data_source_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "data_source_not_configured"},
        )
    tenant_payload = {
        "company_id": str(tenant.company_id),
        "data_source_id": str(tenant.data_source_id),
        "schema_version": tenant.schema_version,
    }
    cached = await semantic_cache.lookup(
        question=payload.question,
        tenant=tenant_payload,
        needs_chart=payload.needs_chart,
    )
    if cached is not None:
        db.add(
            AuditEvent(
                actor_user_id=tenant.user_id,
                company_id=tenant.company_id,
                event_type="query_execution",
                outcome="success",
                request_id=getattr(request.state, "request_id", None),
                metadata_={
                    "data_source_id": str(tenant.data_source_id),
                    "cache_hit": True,
                    "row_count": cached.get("row_count", 0),
                },
            )
        )
        await db.commit()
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
            tenant={
                "company_id": str(tenant.company_id),
                "data_source_id": str(tenant.data_source_id),
                "kind": tenant.data_source_kind,
                "schema": tenant.data_source_schema,
                "role": tenant.data_source_role,
                "schema_version": tenant.schema_version,
            },
        )
    except Exception as exc:
        logger.exception("Unhandled error while running copilot workflow")
        db.add(
            AuditEvent(
                actor_user_id=tenant.user_id,
                company_id=tenant.company_id,
                event_type="query_execution",
                outcome="failure",
                request_id=getattr(request.state, "request_id", None),
                metadata_={
                    "data_source_id": str(tenant.data_source_id),
                    "cache_hit": False,
                },
            )
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process merchant intelligence query.",
        ) from exc

    await semantic_cache.store(
        question=payload.question,
        tenant=tenant_payload,
        state=dict(state),
        needs_chart=payload.needs_chart,
    )
    sql_hash = hashlib.sha256(str(state.get("sql_query") or "").encode()).hexdigest()
    db.add(
        AuditEvent(
            actor_user_id=tenant.user_id,
            company_id=tenant.company_id,
            event_type="query_execution",
            outcome="success",
            request_id=getattr(request.state, "request_id", None),
            metadata_={
                "data_source_id": str(tenant.data_source_id),
                "cache_hit": False,
                "row_count": state.get("row_count", 0),
                "sql_hash": sql_hash,
            },
        )
    )
    await db.commit()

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
