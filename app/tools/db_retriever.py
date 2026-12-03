import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.database import engine as default_engine
from app.core.logging import get_logger

logger = get_logger(__name__)

FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|EXECUTE|CALL)\b",
    re.IGNORECASE,
)
PII_COLUMNS: frozenset[str] = frozenset({"customer_unique_id"})


class SQLGuardrailError(ValueError):
    """Raised when a generated SQL query violates read-only safety rules."""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool


def validate_read_only_sql(sql: str) -> str:
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        msg = "SQL query cannot be empty."
        raise SQLGuardrailError(msg)

    # Block stacked queries (multiple statements separated by semicolons)
    if ";" in cleaned:
        msg = "Multiple SQL statements are not permitted."
        raise SQLGuardrailError(msg)

    upper_sql = cleaned.upper()
    if not (upper_sql.startswith("SELECT") or upper_sql.startswith("WITH")):
        msg = "Only SELECT or WITH (CTE) queries are permitted."
        raise SQLGuardrailError(msg)

    match = FORBIDDEN_SQL_PATTERN.search(cleaned)
    if match:
        msg = f"Forbidden SQL keyword detected: {match.group(1).upper()}"
        raise SQLGuardrailError(msg)

    return cleaned


def mask_pii_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    masked: list[dict[str, Any]] = []
    for row in rows:
        new_row = dict(row)
        for col in PII_COLUMNS:
            if col in new_row and new_row[col] is not None:
                val = str(new_row[col])
                new_row[col] = f"***{val[-4:]}" if len(val) > 4 else "****"
        masked.append(new_row)
    return masked


async def execute_read_only_query(
    sql: str,
    db_engine: AsyncEngine | None = None,
    max_rows: int = 500,
    timeout_ms: int = 10_000,
) -> QueryResult:
    safe_sql = validate_read_only_sql(sql)
    target_engine = db_engine or default_engine

    async with target_engine.begin() as conn:
        await conn.execute(text("SET TRANSACTION READ ONLY"))
        await conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))

        result = await conn.execute(text(safe_sql))
        columns = list(result.keys())
        fetched = result.fetchmany(max_rows + 1)

    truncated = len(fetched) > max_rows
    sliced = fetched[:max_rows]
    raw_rows = [dict(zip(columns, row, strict=False)) for row in sliced]
    safe_rows = mask_pii_rows(raw_rows)

    logger.info(
        "Executed read-only query (rows=%d, truncated=%s)",
        len(safe_rows),
        truncated,
    )
    return QueryResult(
        columns=columns,
        rows=safe_rows,
        row_count=len(safe_rows),
        truncated=truncated,
    )