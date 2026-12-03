from typing import Any

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    database: str
    environment: str


class QueryRequest(BaseModel):
    question: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Natural language business intelligence question.",
    )
    needs_chart: bool = Field(
        default=True,
        description="Whether to generate a visualization in the E2B sandbox.",
    )
    max_retries: int = Field(
        default=3,
        ge=1,
        le=5,
        description="Maximum SQL self-healing attempts.",
    )


class QueryResponse(BaseModel):
    question: str
    sql_query: str | None = None
    row_count: int = 0
    truncated: bool = False
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    chart_base64: str | None = None
    chart_error: str | None = None
    final_answer: str
    cache_hit: bool = False