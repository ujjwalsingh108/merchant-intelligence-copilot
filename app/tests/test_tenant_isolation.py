import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.auth.tenant import PERMISSIONS, TenantContext
from app.tools.db_retriever import SQLGuardrailError, validate_read_only_sql
from app.tools.sql_generator import generate_sql


def tenant_context(role: str = "viewer", company: str = "company-a") -> TenantContext:
    return TenantContext(
        user_id=uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),
        company_id=uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"),
        membership_id=uuid.uuid4(),
        role=role,
        permissions=frozenset(PERMISSIONS[role]),
        data_source_id=uuid.uuid4(),
        data_source_kind="tenant_schema",
        data_source_schema=f"tenant_{company}",
        data_source_role=f"role_{company}",
        schema_version="1",
        is_demo_data_source=False,
    )


@pytest.mark.parametrize(
    ("role", "permission", "allowed"),
    [
        ("viewer", "query.execute", True),
        ("viewer", "company.members.read", False),
        ("member", "company.cache.invalidate", False),
        ("admin", "company.cache.invalidate", True),
        ("owner", "company.settings.manage", True),
    ],
)
def test_role_permission_matrix(role: str, permission: str, allowed: bool) -> None:
    context = tenant_context(role)
    assert (permission in context.permissions) is allowed


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders",
        "WITH totals AS (SELECT * FROM orders) SELECT * FROM totals",
    ],
)
def test_valid_read_only_sql(sql: str) -> None:
    assert validate_read_only_sql(sql) == sql


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO orders VALUES (1)",
        "UPDATE orders SET status='x'",
        "DELETE FROM orders",
        "DROP TABLE orders",
        "TRUNCATE TABLE orders",
        "CREATE TABLE orders (id int)",
        "COPY orders TO STDOUT",
        "SELECT * FROM public.orders",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM pg_catalog.pg_tables",
        "SELECT set_config('app.company_id', 'other', true)",
        "SELECT * FROM orders; SELECT * FROM sellers",
        "SELECT * FROM company_b.orders",
        "/* comment */ DELETE FROM orders",
    ],
)
def test_forbidden_tenant_sql(sql: str) -> None:
    with pytest.raises(SQLGuardrailError):
        validate_read_only_sql(sql)


@pytest.mark.asyncio
async def test_prompt_schema_is_tenant_scoped() -> None:
    llm = AsyncMock()
    llm.ainvoke.return_value = SimpleNamespace(content="SELECT sentinel FROM metrics")

    await generate_sql(
        "What is the sentinel?",
        tenant={
            "kind": "tenant_schema",
            "schema": "TABLE company_a_sentinel(id)",
        },
        llm=llm,
    )
    prompt_text = str(llm.ainvoke.await_args.args[0][0].content)
    assert "company_a_sentinel" in prompt_text

    await generate_sql(
        "What is the sentinel?",
        tenant={
            "kind": "tenant_schema",
            "schema": "TABLE company_b_sentinel(id)",
        },
        llm=llm,
    )
    prompt_text = str(llm.ainvoke.await_args.args[0][0].content)
    assert "company_b_sentinel" in prompt_text
    assert "company_a_sentinel" not in prompt_text
