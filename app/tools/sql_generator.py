# Text-to-SQL logic and schema injection
import re
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import Runnable

from app.core.llm import LLMQuota, invoke_llm
from app.tools.db_retriever import validate_read_only_sql

SCHEMA_DICT_PATH = Path("app/data/schema_dictionary.md")

SQL_SYSTEM_PROMPT = """You are a Senior PostgreSQL Data Analyst for an e-commerce platform.
Generate a single, valid, read-only PostgreSQL SELECT query to answer the user's question.

Rules:
- Use ONLY the tables and columns defined in the schema below.
- Never use INSERT, UPDATE, DELETE, DROP, ALTER, or TRUNCATE.
- Prefer explicit JOINs and clear column aliases.
- Return ONLY the raw SQL query with no explanations or markdown formatting.

Database Schema:
{schema_context}
"""


def load_schema_context(schema_path: Path = SCHEMA_DICT_PATH) -> str:
    if not schema_path.exists():
        msg = f"Schema dictionary not found at {schema_path}. Run export_schema.py first."
        raise FileNotFoundError(msg)
    return schema_path.read_text(encoding="utf-8")


def extract_sql_from_response(raw_text: str) -> str:
    fenced = re.search(r"```(?:sql)?\s*(.*?)```", raw_text, re.IGNORECASE | re.DOTALL)
    candidate = fenced.group(1) if fenced else raw_text
    return candidate.strip()


async def generate_sql(
    question: str,
    schema_context: str | None = None,
    error_feedback: str | None = None,
    llm: Runnable[Any, Any] | None = None,
    tenant: dict[str, Any] | None = None,
    request_id: str | None = None,
    deadline: float | None = None,
    quota: LLMQuota | None = None,
) -> str:
    context = schema_context
    if context is None and tenant:
        if tenant.get("kind") == "demo_olist":
            context = load_schema_context()
        elif tenant.get("schema"):
            context = str(tenant["schema"])
    if context is None:
        context = load_schema_context()
    user_prompt = f"Question: {question}"
    if error_feedback:
        user_prompt += (
            f"\n\nYour previous SQL attempt failed with this PostgreSQL error:\n"
            f"{error_feedback}\nFix the query and return only the corrected SQL."
        )

    system_prompt = SQL_SYSTEM_PROMPT.format(schema_context=context)
    if llm is None:
        response = await invoke_llm(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            operation="sql_generation",
            template_id="sql_generation",
            template_version="1",
            tenant=tenant,
            request_id=request_id,
            temperature=0.0,
            max_output_tokens=1024,
            deadline=deadline,
            quota=quota,
        )
        raw_content = response.content
    else:
        response = await llm.ainvoke(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt),
            ]
        )
        raw_content = str(response.content)
    sql = extract_sql_from_response(raw_content)
    return validate_read_only_sql(sql)
