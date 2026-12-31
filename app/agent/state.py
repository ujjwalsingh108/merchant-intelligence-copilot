from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    question: str
    needs_chart: bool
    sql_query: str | None
    sql_error: str | None
    sql_retries: int
    max_retries: int
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    chart_code: str | None
    chart_base64: str | None
    chart_error: str | None
    final_answer: str
    tenant: dict[str, Any] | None
    request_id: str | None
    deadline: float
    quota: Any
