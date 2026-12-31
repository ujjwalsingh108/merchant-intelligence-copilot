import asyncio
from typing import Any

from langgraph.graph import END, START, StateGraph

from app.agent.nodes import (
    execute_sql_node,
    generate_chart_node,
    generate_sql_node,
    route_after_sql_execution,
    synthesize_answer_node,
)
from app.agent.state import AgentState
from app.core.config import settings
from app.core.llm import LLMCallError
from app.core.llm_quota import CompanyLLMQuota


def build_agent_graph() -> Any:
    workflow = StateGraph(AgentState)

    workflow.add_node("generate_sql", generate_sql_node)
    workflow.add_node("execute_sql", execute_sql_node)
    workflow.add_node("generate_chart", generate_chart_node)
    workflow.add_node("synthesize", synthesize_answer_node)

    workflow.add_edge(START, "generate_sql")
    workflow.add_edge("generate_sql", "execute_sql")
    workflow.add_conditional_edges(
        "execute_sql",
        route_after_sql_execution,
        {
            "generate_sql": "generate_sql",
            "generate_chart": "generate_chart",
            "synthesize": "synthesize",
        },
    )
    workflow.add_edge("generate_chart", "synthesize")
    workflow.add_edge("synthesize", END)

    return workflow.compile()


copilot_graph = build_agent_graph()


async def run_copilot(
    question: str,
    needs_chart: bool = True,
    max_retries: int = 3,
    tenant: dict[str, Any] | None = None,
    request_id: str | None = None,
    quota: CompanyLLMQuota | None = None,
) -> AgentState:
    deadline = asyncio.get_running_loop().time() + settings.QUERY_DEADLINE_SECONDS
    initial_state: AgentState = {
        "question": question,
        "needs_chart": needs_chart,
        "sql_retries": 0,
        "max_retries": max_retries,
        "tenant": tenant,
        "request_id": request_id,
        "deadline": deadline,
        "quota": quota,
    }
    try:
        result: AgentState = await asyncio.wait_for(
            copilot_graph.ainvoke(initial_state),
            timeout=settings.QUERY_DEADLINE_SECONDS,
        )
        return result
    except TimeoutError:
        raise LLMCallError("deadline_exceeded", status_code=504) from None
