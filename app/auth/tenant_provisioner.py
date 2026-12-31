import re
import uuid

from sqlalchemy import text
from sqlalchemy.engine import Engine

IDENTIFIER_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_$]{0,63}")


def validate_identifier(value: str, label: str) -> str:
    if not IDENTIFIER_PATTERN.fullmatch(value):
        raise ValueError(f"Invalid {label}; use letters, digits, underscores, or $.")
    return value


def quote_identifier(value: str) -> str:
    validate_identifier(value, "identifier")
    return '"' + value.replace('"', '""') + '"'


def provision_demo_reader(
    engine: Engine,
    *,
    role_name: str = "olist_demo_reader",
    runtime_role_name: str | None = None,
) -> None:
    role_name = validate_identifier(role_name, "demo analytics role name")
    role_sql = quote_identifier(role_name)
    runtime_role_sql = (
        quote_identifier(validate_identifier(runtime_role_name, "analytics runtime role name"))
        if runtime_role_name
        else None
    )
    with engine.begin() as conn:
        role_exists = conn.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :role_name"),
            {"role_name": role_name},
        ).first()
        if role_exists is None:
            conn.exec_driver_sql(
                f"CREATE ROLE {role_sql} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"
            )
        conn.exec_driver_sql(f"REVOKE ALL ON SCHEMA public FROM {role_sql}")
        conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {role_sql}")
        conn.exec_driver_sql(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {role_sql}")
        conn.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {role_sql}"
        )
        if runtime_role_sql:
            conn.exec_driver_sql(f"GRANT {role_sql} TO {runtime_role_sql}")


def provision_tenant(
    analytics_engine: Engine,
    *,
    application_engine: Engine | None = None,
    company_id: uuid.UUID,
    name: str,
    schema_name: str,
    role_name: str,
    runtime_role_name: str | None = None,
) -> uuid.UUID:
    schema_name = validate_identifier(schema_name, "tenant schema name")
    role_name = validate_identifier(role_name, "tenant role name")
    source_id = uuid.uuid4()
    schema_sql = quote_identifier(schema_name)
    role_sql = quote_identifier(role_name)
    runtime_role_sql = (
        quote_identifier(validate_identifier(runtime_role_name, "analytics runtime role name"))
        if runtime_role_name
        else None
    )

    with analytics_engine.begin() as conn:
        role_exists = conn.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :role_name"),
            {"role_name": role_name},
        ).first()
        if role_exists is None:
            conn.exec_driver_sql(
                f"CREATE ROLE {role_sql} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"
            )

        conn.exec_driver_sql(f"CREATE SCHEMA IF NOT EXISTS {schema_sql}")
        conn.exec_driver_sql(f"REVOKE ALL ON SCHEMA {schema_sql} FROM PUBLIC")
        conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA {schema_sql} TO {role_sql}")
        conn.exec_driver_sql(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema_sql} TO {role_sql}")
        conn.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema_sql} GRANT SELECT ON TABLES TO {role_sql}"
        )
        if runtime_role_sql:
            conn.exec_driver_sql(f"GRANT {role_sql} TO {runtime_role_sql}")

    registry_engine = application_engine or analytics_engine
    with registry_engine.begin() as conn:
        conn.execute(
            text("SELECT set_config('app.company_id', :company_id, true)"),
            {"company_id": str(company_id)},
        )
        existing = conn.execute(
            text(
                "SELECT id FROM company_data_sources "
                "WHERE company_id = :company_id "
                "AND kind = 'tenant_schema' "
                "AND schema_name = :schema_name "
                "AND database_role_name = :role_name "
            ),
            {
                "company_id": str(company_id),
                "schema_name": schema_name,
                "role_name": role_name,
            },
        ).first()
        if existing:
            source_id = uuid.UUID(str(existing[0]))
            conn.execute(
                text(
                    "UPDATE company_data_sources "
                    "SET name = :name, status = 'active', is_default = true, "
                    "schema_version = schema_version, updated_at = now() "
                    "WHERE id = :source_id"
                ),
                {"name": name, "source_id": str(source_id)},
            )
        else:
            conn.execute(
                text(
                    "UPDATE company_data_sources "
                    "SET is_default = false "
                    "WHERE company_id = :company_id AND is_default = true"
                ),
                {"company_id": str(company_id)},
            )
            conn.execute(
                text(
                    "INSERT INTO company_data_sources "
                    "(id, company_id, name, kind, schema_name, database_role_name, "
                    "status, is_default, schema_version, created_at, updated_at) "
                    "VALUES (:id, :company_id, :name, 'tenant_schema', "
                    ":schema_name, :role_name, 'active', true, '1', now(), now())"
                ),
                {
                    "id": str(source_id),
                    "company_id": str(company_id),
                    "name": name,
                    "schema_name": schema_name,
                    "role_name": role_name,
                },
            )
    return source_id
