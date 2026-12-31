import uuid
from dataclasses import dataclass

PERMISSIONS = {
    "viewer": {
        "query.execute",
        "company.read",
    },
    "member": {
        "query.execute",
        "company.read",
    },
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
}


@dataclass(frozen=True)
class TenantContext:
    user_id: uuid.UUID
    company_id: uuid.UUID
    membership_id: uuid.UUID
    role: str
    permissions: frozenset[str]
    data_source_id: uuid.UUID | None
    data_source_kind: str | None
    data_source_schema: str | None
    data_source_role: str | None
    schema_version: str | None
    is_demo_data_source: bool
