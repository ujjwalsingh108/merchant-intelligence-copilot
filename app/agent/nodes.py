import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import Runnable

from app.agent.state import AgentState
from app.core.config import settings
from app.core.llm import LLMCallError, invoke_llm
from app.core.logging import get_logger
from app.tools.chart_generator import execute_chart_in_sandbox, generate_chart_code
from app.tools.db_retriever import execute_read_only_query
from app.tools.sql_generator import generate_sql

logger = get_logger(__name__)

SYNTHESIS_SYSTEM_PROMPT = """You are a Senior E-Commerce Business Intelligence Analyst.
Answer the merchant's question clearly and concisely using ONLY the provided SQL query results.

Rules:
- Highlight key metrics, trends, and actionable takeaways.
- Never fabricate numbers not present in the data.
- If the result set was truncated, mention that the summary reflects the returned sample.
- If a chart was generated, briefly reference what the visual shows.
"""


async def generate_sql_node(state: AgentState) -> dict[str, Any]:
    question = state.get("question", "")
    error_feedback = state.get("sql_error")
    try:
        sql = await generate_sql(
            question=question,
            error_feedback=error_feedback,
            tenant=state.get("tenant"),
            request_id=state.get("request_id"),
            deadline=state.get("deadline"),
            quota=state.get("quota"),
        )
        return {"sql_query": sql, "sql_error": None}
    except LLMCallError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("SQL generation failed (error_type=%s)", type(exc).__name__)
        return {
            "sql_query": None,
            "sql_error": "sql_generation_failed",
            "sql_retries": state.get("sql_retries", 0) + 1,
        }


async def execute_sql_node(state: AgentState) -> dict[str, Any]:
    sql = state.get("sql_query")
    if not sql:
        return {"sql_error": state.get("sql_error") or "No SQL query was generated."}

    try:
        result = await execute_read_only_query(sql, tenant=state.get("tenant"))
        return {
            "columns": result.columns,
            "rows": result.rows,
            "row_count": result.row_count,
            "truncated": result.truncated,
            "sql_error": None,
        }
    except Exception as exc:  # noqa: BLE001
        retries = state.get("sql_retries", 0) + 1
        logger.warning(
            "SQL execution failed (attempt=%d, error_type=%s)",
            retries,
            type(exc).__name__,
        )
        return {
            "sql_error": "sql_execution_failed",
            "sql_retries": retries,
        }


def route_after_sql_execution(state: AgentState) -> str:
    sql_error = state.get("sql_error")
    retries = state.get("sql_retries", 0)
    max_retries = state.get("max_retries", 3)

    if sql_error:
        if retries < max_retries:
            return "generate_sql"
        return "synthesize"

    if state.get("needs_chart", True) and state.get("rows"):
        return "generate_chart"

    return "synthesize"


async def generate_chart_node(state: AgentState) -> dict[str, Any]:
    if settings.CHART_GENERATION_MODE == "disabled":
        return {
            "chart_code": None,
            "chart_base64": None,
            "chart_error": "chart_unavailable",
        }

    question = state.get("question", "")
    columns = state.get("columns", [])
    rows = state.get("rows", [])

    try:
        code = await generate_chart_code(
            question=question,
            columns=columns,
            sample_rows=rows[:5],
            tenant=state.get("tenant"),
            request_id=state.get("request_id"),
            deadline=state.get("deadline"),
            quota=state.get("quota"),
        )
        chart_result = await execute_chart_in_sandbox(code=code, rows=rows)
        return {
            "chart_code": chart_result.code,
            "chart_base64": chart_result.image_base64,
            "chart_error": chart_result.error,
        }
    except Exception as exc:
        if isinstance(exc, LLMCallError):
            raise
        logger.warning("Chart generation failed (error_type=%s)", type(exc).__name__)
        return {
            "chart_code": None,
            "chart_base64": None,
            "chart_error": "chart_failed",
        }


async def synthesize_answer_node(
    state: AgentState,
    llm: Runnable[Any, Any] | None = None,
) -> dict[str, Any]:
    if state.get("sql_error"):
        return {"final_answer": "I could not complete this query after multiple attempts."}

    rows = state.get("rows", [])
    preview = json.dumps(rows[:25], default=str, indent=2)

    user_prompt = (
        f"Question: {state.get('question', '')}\n"
        f"SQL Executed: {state.get('sql_query')}\n"
        f"Row Count: {state.get('row_count', 0)} (Truncated: {state.get('truncated', False)})\n"
        f"Chart Generated: {bool(state.get('chart_base64'))}\n"
        f"Data Preview (up to 25 rows):\n{preview}"
    )

    if llm is None:
        response = await invoke_llm(
            system_prompt=SYNTHESIS_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            operation="synthesis",
            template_id="answer_synthesis",
            template_version="1",
            tenant=state.get("tenant"),
            request_id=state.get("request_id"),
            temperature=0.2,
            max_output_tokens=1024,
            deadline=state.get("deadline"),
            quota=state.get("quota"),
        )
        return {"final_answer": response.content.strip()}
    response = await llm.ainvoke(
        [
            SystemMessage(content=SYNTHESIS_SYSTEM_PROMPT),
            HumanMessage(content=user_prompt),
        ]
    )
    return {"final_answer": str(response.content).strip()}
