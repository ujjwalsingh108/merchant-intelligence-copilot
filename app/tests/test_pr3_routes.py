import uuid

import pytest
from fastapi import HTTPException

from app.api.dependencies import require_permission
from app.auth.tenant import TenantContext


@pytest.mark.parametrize(
    ("role", "permission", "allowed"),
    [
        ("viewer", "query.execute", True),
        ("viewer", "company.members.read", False),
        ("viewer", "company.audit.read", False),
        ("member", "company.cache.invalidate", False),
        ("admin", "company.members.read", True),
        ("admin", "company.cache.invalidate", True),
        ("admin", "company.audit.read", True),
        ("owner", "company.settings.manage", True),
    ],
)
@pytest.mark.asyncio
async def test_protected_route_permission_matrix(
    role: str,
    permission: str,
    allowed: bool,
) -> None:
    tenant = TenantContext(
        user_id=uuid.uuid4(),
        company_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        permissions=frozenset(
            {
                "viewer": {"query.execute", "company.read"},
                "member": {"query.execute", "company.read"},
                "admin": {
                    "query.execute",
                    "company.read",
                    "company.members.read",
                    "company.data_sources.read",
                    "company.cache.invalidate",
                    "company.settings.manage",
                    "company.members.manage",
                    "company.audit.read",
                },
                "owner": {
                    "query.execute",
                    "company.read",
                    "company.members.read",
                    "company.data_sources.read",
                    "company.cache.invalidate",
                    "company.settings.manage",
                    "company.members.manage",
                    "company.audit.read",
                },
            }[role]
        ),
        data_source_id=uuid.uuid4(),
        data_source_kind="demo_olist",
        data_source_schema=None,
        data_source_role=None,
        schema_version="1",
        is_demo_data_source=True,
    )
    dependency = require_permission(permission)
    if allowed:
        assert await dependency(tenant) is tenant
    else:
        with pytest.raises(HTTPException) as exc:
            await dependency(tenant)
        assert exc.value.status_code == 403
