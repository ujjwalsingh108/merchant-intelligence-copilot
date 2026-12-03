from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.tools.db_retriever import (
    SQLGuardrailError,
    execute_read_only_query,
    mask_pii_rows,
    validate_read_only_sql,
)
from app.tools.sql_generator import extract_sql_from_response, generate_sql


@pytest.mark.parametrize(
    "valid_sql",
    [
        "SELECT COUNT(*) FROM orders;",
        "  select order_id, order_status from orders limit 10 ",
        "WITH top_orders AS (SELECT order_id FROM orders) SELECT * FROM top_orders",
    ],
)
def test_validate_read_only_sql_allows_safe_queries(valid_sql: str) -> None:
    result = validate_read_only_sql(valid_sql)
    assert not result.endswith(";")


@pytest.mark.parametrize(
    "unsafe_sql",
    [
        "",
        "DROP TABLE orders;",
        "DELETE FROM orders WHERE order_id = '1'",
        "UPDATE orders SET order_status = 'canceled'",
        "INSERT INTO customers VALUES ('1', '2', '3', 'city', 'SP')",
        "SELECT * FROM orders; DROP TABLE orders;",
    ],
)
def test_validate_read_only_sql_blocks_unsafe_queries(unsafe_sql: str) -> None:
    with pytest.raises(SQLGuardrailError):
        validate_read_only_sql(unsafe_sql)


def test_mask_pii_rows_masks_customer_unique_id() -> None:
    rows = [{"order_id": "o1", "customer_unique_id": "abcdef123456"}]
    masked = mask_pii_rows(rows)
    assert masked[0]["order_id"] == "o1"
    assert masked[0]["customer_unique_id"] == "***3456"


@pytest.mark.asyncio
async def test_execute_read_only_query_enforces_read_only_and_truncates() -> None:
    mock_result = MagicMock()
    mock_result.keys.return_value = ["order_id", "customer_unique_id"]
    mock_result.fetchmany.return_value = [
        ("o1", "unique_1111"),
        ("o2", "unique_2222"),
        ("o3", "unique_3333"),
    ]

    mock_conn = AsyncMock()
    mock_conn.execute.side_effect = [None, None, mock_result]

    mock_ctx = AsyncMock()
    mock_ctx.__aenter__.return_value = mock_conn

    mock_engine = MagicMock()
    mock_engine.begin.return_value = mock_ctx

    query_res = await execute_read_only_query(
        "SELECT order_id, customer_unique_id FROM orders",
        db_engine=mock_engine,
        max_rows=2,
        timeout_ms=5000,
    )

    assert query_res.row_count == 2
    assert query_res.truncated is True
    assert query_res.rows[0]["customer_unique_id"] == "***1111"
    assert mock_conn.execute.await_count == 3


def test_extract_sql_from_response_strips_markdown_fences() -> None:
    raw = "```sql\nSELECT COUNT(*) FROM orders;\n```"
    assert extract_sql_from_response(raw) == "SELECT COUNT(*) FROM orders;"


@pytest.mark.asyncio
async def test_generate_sql_returns_validated_query() -> None:
    mock_llm = AsyncMock()
    mock_llm.ainvoke.return_value = SimpleNamespace(
        content="```sql\nSELECT order_status, COUNT(*) FROM orders GROUP BY order_status;\n```"
    )

    sql = await generate_sql(
        question="Count orders by status",
        schema_context="Table: orders (order_id, order_status)",
        llm=mock_llm,
    )
    assert sql == "SELECT order_status, COUNT(*) FROM orders GROUP BY order_status"
    mock_llm.ainvoke.assert_awaited_once()