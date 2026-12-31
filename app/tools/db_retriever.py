import re
from dataclasses import dataclass
from typing import Any

import sqlparse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import settings
from app.core.database import engine as default_engine
from app.core.logging import get_logger

logger = get_logger(__name__)

FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|EXECUTE|CALL|SET\s+ROLE|RESET\s+ROLE|SET\s+SESSION|SET\s+LOCAL|INFORMATION_SCHEMA|PG_CATALOG|SET_CONFIG|DBLINK|PG_SLEEP|LO_IMPORT|LO_EXPORT)\b",
    re.IGNORECASE,
)
DANGEROUS_FUNCTION_PATTERN = re.compile(
    r"\b(PG_SLEEP|PG_ADVISORY_LOCK|DBLINK|LO_IMPORT|LO_EXPORT|"
    r"SET_CONFIG|CURRENT_SETTING|PG_READ_FILE|PG_READ_BINARY_FILE|"
    r"PG_LS_DIR|COPY|FORMAT|QUERY_TO_XML)\s*\(",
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

    statements = sqlparse.parse(cleaned)
    if len(statements) != 1:
        raise SQLGuardrailError("Multiple SQL statements are not permitted.")
    statement = statements[0]
    no_comments = sqlparse.format(cleaned, strip_comments=True)
    if statement.get_type() not in {"SELECT", "UNKNOWN"} or (
        statement.get_type() == "UNKNOWN" and not no_comments.lstrip().upper().startswith("WITH")
    ):
        raise SQLGuardrailError("Only SELECT or WITH (CTE) queries are permitted.")

    upper_sql = no_comments.upper()
    if not upper_sql.startswith(("SELECT", "WITH")):
        msg = "Only SELECT or WITH (CTE) queries are permitted."
        raise SQLGuardrailError(msg)

    match = FORBIDDEN_SQL_PATTERN.search(no_comments)
    if match:
        msg = f"Forbidden SQL keyword detected: {match.group(1).upper()}"
        raise SQLGuardrailError(msg)

    if DANGEROUS_FUNCTION_PATTERN.search(no_comments):
        raise SQLGuardrailError("Dangerous function or metadata function is not permitted.")

    if re.search(r"\b[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*\b", no_comments):
        raise SQLGuardrailError("Schema-qualified table access is not permitted.")
    if '"' in no_comments or "`" in no_comments:
        raise SQLGuardrailError("Quoted or schema-qualified identifiers are not permitted.")
    if re.search(r"\b(INFORMATION_SCHEMA|PG_CATALOG)\b", no_comments, re.IGNORECASE):
        raise SQLGuardrailError("Catalog access is not permitted.")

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
    max_rows: int | None = None,
    timeout_ms: int | None = None,
    tenant: dict[str, Any] | None = None,
) -> QueryResult:
    safe_sql = validate_read_only_sql(sql)
    max_rows = max_rows if max_rows is not None else settings.TENANT_QUERY_MAX_ROWS
    timeout_ms = timeout_ms if timeout_ms is not None else settings.TENANT_QUERY_TIMEOUT_MS
    target_engine = db_engine or default_engine
    async with target_engine.begin() as conn:
        await conn.execute(text("SET TRANSACTION READ ONLY"))
        await conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
        if tenant:
            company_id = str(tenant.get("company_id", "")).replace("'", "''")
            await conn.execute(
                text("SELECT set_config('app.company_id', :company_id, true)").bindparams(
                    company_id=company_id
                )
            )
            if tenant.get("kind") == "tenant_schema":
                schema = str(tenant.get("schema") or "").replace('"', '""')
                role = str(tenant.get("role") or "").replace('"', '""')
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,63}", schema):
                    raise SQLGuardrailError("Invalid tenant schema name.")
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,63}", role):
                    raise SQLGuardrailError("Invalid tenant role name.")
                if not schema or not role:
                    raise SQLGuardrailError(
                        "Tenant analytics data source is missing schema or role configuration."
                    )
                await conn.execute(text(f'SET LOCAL ROLE "{role}"'))
                await conn.execute(text(f'SET LOCAL search_path TO "{schema}", pg_catalog'))
            elif tenant.get("kind") == "demo_olist":
                role = settings.DEMO_ANALYTICS_ROLE
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,63}", role):
                    raise SQLGuardrailError("Invalid demo analytics role name.")
                await conn.execute(text(f'SET LOCAL ROLE "{role}"'))
                await conn.execute(text("SET LOCAL search_path TO public, pg_catalog"))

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
