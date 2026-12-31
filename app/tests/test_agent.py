from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.agent.graph import run_copilot
from app.agent.nodes import generate_chart_node
from app.core.config import settings
from app.tools.chart_generator import ChartResult
from app.tools.db_retriever import QueryResult


@pytest.mark.asyncio
async def test_agent_happy_path_with_chart() -> None:
    mock_query_result = QueryResult(
        columns=["state", "revenue"],
        rows=[{"state": "SP", "revenue": 12000.0}],
        row_count=1,
        truncated=False,
    )
    mock_chart_result = ChartResult(
        code="plt.bar(df['state'], df['revenue'])\nplt.show()",
        image_base64="fake_png_b64",
        stdout="",
        error=None,
    )
    with (
        patch(
            "app.agent.nodes.generate_sql",
            new=AsyncMock(return_value="SELECT state, revenue FROM orders"),
        ),
        patch(
            "app.agent.nodes.execute_read_only_query",
            new=AsyncMock(return_value=mock_query_result),
        ),
        patch(
            "app.agent.nodes.generate_chart_code",
            new=AsyncMock(return_value="plt.bar(df['state'], df['revenue'])\nplt.show()"),
        ),
        patch(
            "app.agent.nodes.execute_chart_in_sandbox",
            new=AsyncMock(return_value=mock_chart_result),
        ),
        patch(
            "app.agent.nodes.invoke_llm",
            new=AsyncMock(return_value=SimpleNamespace(content="SP led revenue at $12,000.")),
        ),
    ):
        result = await run_copilot("Top states by revenue", needs_chart=True)

    assert result["sql_error"] is None
    assert result["chart_base64"] == "fake_png_b64"
    assert result["final_answer"] == "SP led revenue at $12,000."


@pytest.mark.asyncio
async def test_disabled_chart_mode_skips_provider_call(monkeypatch) -> None:
    monkeypatch.setattr(settings, "CHART_GENERATION_MODE", "disabled")
    generate_chart = AsyncMock(side_effect=AssertionError("chart generation must be skipped"))
    with patch("app.agent.nodes.generate_chart_code", new=generate_chart):
        result = await generate_chart_node({"question": "Revenue by state"})

    assert result["chart_error"] == "chart_unavailable"
    assert generate_chart.await_count == 0


@pytest.mark.asyncio
async def test_agent_self_heals_sql_error() -> None:
    mock_query_result = QueryResult(
        columns=["total"],
        rows=[{"total": 99441}],
        row_count=1,
        truncated=False,
    )
    mock_generate_sql = AsyncMock(
        side_effect=[
            "SELECT COUNT(*) FROM wrong_table",
            "SELECT COUNT(*) FROM orders",
        ]
    )
    mock_execute_sql = AsyncMock(
        side_effect=[
            RuntimeError('relation "wrong_table" does not exist'),
            mock_query_result,
        ]
    )
    with (
        patch("app.agent.nodes.generate_sql", new=mock_generate_sql),
        patch("app.agent.nodes.execute_read_only_query", new=mock_execute_sql),
        patch(
            "app.agent.nodes.invoke_llm",
            new=AsyncMock(return_value=SimpleNamespace(content="There are 99,441 total orders.")),
        ),
    ):
        result = await run_copilot("How many orders?", needs_chart=False, max_retries=3)

    assert mock_generate_sql.await_count == 2
    assert result["sql_retries"] == 1
    assert result["sql_error"] is None
    assert result["final_answer"] == "There are 99,441 total orders."


@pytest.mark.asyncio
async def test_agent_stops_after_max_retries() -> None:
    mock_generate_sql = AsyncMock(return_value="SELECT * FROM missing_table")
    mock_execute_sql = AsyncMock(side_effect=RuntimeError("relation does not exist"))

    with (
        patch("app.agent.nodes.generate_sql", new=mock_generate_sql),
        patch("app.agent.nodes.execute_read_only_query", new=mock_execute_sql),
    ):
        result = await run_copilot("Bad query", needs_chart=False, max_retries=2)

    assert mock_execute_sql.await_count == 2
    assert result["sql_retries"] == 2
    assert "could not complete this query" in result["final_answer"].lower()
