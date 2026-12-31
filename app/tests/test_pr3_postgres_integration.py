import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import psycopg2
import pytest
from psycopg2 import sql as psycopg_sql
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.auth.models import Company
from app.auth.tenant_provisioner import provision_demo_reader, provision_tenant


@pytest.mark.integration
def test_disposable_application_migration_upgrade_downgrade_upgrade() -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker is unavailable")
    db_name = f"pr3_migration_{uuid.uuid4().hex[:10]}"
    migration_role = f"pr3_migration_role_{uuid.uuid4().hex[:8]}"
    migration_password = uuid.uuid4().hex
    runtime_role = f"pr3_runtime_{uuid.uuid4().hex[:8]}"
    provisioned_role: str | None = None
    provisioned_schema: str | None = None
    demo_role = f"pr3_demo_reader_{uuid.uuid4().hex[:8]}"
    demo_role_created = (
        docker_exec_psql(f"SELECT count(*) FROM pg_roles WHERE rolname='{demo_role}'").strip()
        == "0"
    )
    try:
        create_disposable_login_role(migration_role, migration_password)
        docker_exec_psql(f'CREATE DATABASE "{db_name}" OWNER "{migration_role}"')
        env = os.environ.copy()
        env["APPLICATION_ADMIN_DATABASE_URL"] = (
            f"postgresql://{migration_role}:{migration_password}@localhost:5432/{db_name}"
        )
        alembic = shutil.which("alembic") or str(
            os.path.join(os.getcwd(), ".venv", "Scripts", "alembic.exe")
        )
        for command in (
            [alembic, "upgrade", "head"],
            [alembic, "downgrade", "-1"],
            [alembic, "upgrade", "head"],
        ):
            result = subprocess.run(
                command,
                cwd=os.getcwd(),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode != 0:
                raise RuntimeError("Disposable Alembic integration command failed")
        tables = docker_exec_psql_db(
            db_name,
            "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename",
        )
        assert "companies" in tables
        assert "company_data_sources" in tables
        assert "auth_sessions" in tables

        engine_url = (
            f"postgresql+psycopg2://{migration_role}:{migration_password}@localhost:5432/{db_name}"
        )
        engine = create_engine(engine_url)
        try:
            company_id = uuid.uuid4()
            with engine.begin() as conn:
                conn.exec_driver_sql(f"SELECT set_config('app.company_id', '{company_id}', true)")
                conn.exec_driver_sql(
                    "INSERT INTO companies "
                    "(id,name,status,created_at,updated_at) "
                    f"VALUES ('{company_id}','Provisioned','active',now(),now())"
                )
            with Session(engine) as session:
                session.execute(
                    text("SELECT set_config('app.company_id', :company_id, true)"),
                    {"company_id": str(company_id)},
                )
                provisioned_company = session.scalar(
                    select(Company).where(Company.id == company_id)
                )
                assert provisioned_company is not None
                assert provisioned_company.id == company_id
            provisioned_schema = f"tenant_{uuid.uuid4().hex[:8]}"
            provisioned_role = f"reader_{uuid.uuid4().hex[:8]}"
            source_id = provision_tenant(
                engine,
                company_id=company_id,
                name="Disposable Tenant",
                schema_name=provisioned_schema,
                role_name=provisioned_role,
            )
            assert source_id is not None
            source_count = docker_exec_psql_db(
                db_name,
                f"SELECT count(*) FROM company_data_sources WHERE company_id='{company_id}'",
            )
            assert source_count.strip() == "1"
            provision_demo_reader(engine, role_name=demo_role)
            demo_role_exists = docker_exec_psql_db(
                db_name,
                f"SELECT count(*) FROM pg_roles WHERE rolname='{demo_role}'",
            )
            assert demo_role_exists.strip() == "1"
        finally:
            engine.dispose()

        docker_exec_psql_db(
            db_name,
            f'CREATE ROLE "{runtime_role}" NOLOGIN; '
            'GRANT USAGE ON SCHEMA public TO "'
            f'{runtime_role}"; '
            f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{runtime_role}"; '
            "INSERT INTO companies(id,name,status,created_at,updated_at) "
            "VALUES ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','A','active',now(),now()),"
            "('bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','B','active',now(),now()); "
            "INSERT INTO users(id,email,password_hash,status,created_at,updated_at) "
            "VALUES "
            "('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','a@example.test','hash-a','active',now(),now()),"
            "('bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','b@example.test','hash-b','active',now(),now()); "
            "INSERT INTO memberships(id,company_id,user_id,role,status,created_at,updated_at) "
            "VALUES "
            "('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',"
            "'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','owner','active',now(),now()),"
            "('bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',"
            "'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','owner','active',now(),now()); "
            "INSERT INTO auth_sessions "
            "(id,user_id,family_id,refresh_token_hash,refresh_expires_at,absolute_expires_at,"
            "created_at,last_used_at) VALUES "
            "('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',"
            "'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','a','2099-01-01','2099-01-01',now(),now()),"
            "('bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',"
            "'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','b','2099-01-01','2099-01-01',now(),now())",
        )
        rls_a = docker_exec_psql_db(
            db_name,
            f'SET ROLE "{runtime_role}"; '
            "SELECT set_config('app.company_id','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',true); "
            "SELECT count(*) FROM companies",
        )
        rls_none = docker_exec_psql_db(
            db_name,
            f'SET ROLE "{runtime_role}"; SELECT count(*) FROM companies',
        )
        rls_auth_lookup = docker_exec_psql_db(
            db_name,
            f'SET ROLE "{runtime_role}"; '
            "SELECT set_config('app.auth_lookup','true',true); "
            "SELECT count(*) FROM users",
        )
        rls_user_a = docker_exec_psql_db(
            db_name,
            f'SET ROLE "{runtime_role}"; '
            "SELECT set_config('app.auth_lookup','false',true); "
            "SELECT set_config('app.user_id','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',true); "
            "SELECT count(*) FROM users; "
            "SELECT count(*) FROM auth_sessions",
        )
        rls_cross_update = docker_exec_psql_db(
            db_name,
            f'SET ROLE "{runtime_role}"; '
            "SELECT set_config('app.company_id','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',true); "
            "UPDATE companies SET name='X' "
            "WHERE id='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'; "
            "SELECT count(*) FROM companies "
            "WHERE name='X'",
        )
        rls_cross_insert = subprocess.run(
            [
                "docker",
                "exec",
                "olist_db_container",
                "psql",
                "-U",
                local_postgres_credentials()[0],
                "-d",
                db_name,
                "-v",
                "ON_ERROR_STOP=1",
                "-tAc",
                (
                    f'SET ROLE "{runtime_role}"; '
                    "SELECT set_config('app.company_id','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',true); "
                    "INSERT INTO companies(id,name,status,created_at,updated_at) "
                    "VALUES ('cccccccc-cccc-cccc-cccc-cccccccccccc','C','active',now(),now())"
                ),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert rls_a.strip().splitlines()[-1] == "1"
        assert rls_none.strip().splitlines()[-1] == "0"
        assert rls_auth_lookup.strip().splitlines()[-1] == "2"
        assert rls_user_a.strip().splitlines()[-2:] == ["1", "1"]
        assert rls_cross_update.strip().splitlines()[-1] == "0"
        assert rls_cross_insert.returncode != 0
    finally:
        docker_exec_psql(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{db_name}'"
        )
        if provisioned_schema:
            docker_exec_psql_db(
                db_name,
                f'DROP SCHEMA IF EXISTS "{provisioned_schema}" CASCADE',
            )
        docker_exec_psql(f'DROP DATABASE IF EXISTS "{db_name}"')
        if provisioned_role:
            docker_exec_psql(f'DROP ROLE IF EXISTS "{provisioned_role}"')
        if provisioned_schema:
            docker_exec_psql(f'DROP SCHEMA IF EXISTS "{provisioned_schema}" CASCADE')
        docker_exec_psql(f'DROP ROLE IF EXISTS "{runtime_role}"')
        docker_exec_psql(f'DROP ROLE IF EXISTS "{migration_role}"')
        if demo_role_created:
            docker_exec_psql(f'DROP ROLE IF EXISTS "{demo_role}"')


def docker_exec_psql(sql: str) -> str:
    result = subprocess.run(
        [
            "docker",
            "exec",
            "olist_db_container",
            "psql",
            "-U",
            local_postgres_credentials()[0],
            "-d",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-tAc",
            sql,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("Disposable PostgreSQL integration command failed")
    return result.stdout.strip()


def create_disposable_login_role(role_name: str, password: str) -> None:
    admin_user, admin_password = local_postgres_credentials()
    connection = psycopg2.connect(
        host="127.0.0.1",
        port=5432,
        dbname="postgres",
        user=admin_user,
        password=admin_password,
        options="-c log_statement=none -c log_min_error_statement=panic",
    )
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute(
                psycopg_sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} CREATEROLE NOSUPERUSER NOCREATEDB NOBYPASSRLS"
                ).format(
                    psycopg_sql.Identifier(role_name),
                    psycopg_sql.Literal(password),
                )
            )
    finally:
        connection.close()


def docker_exec_psql_db(database: str, sql: str) -> str:
    result = subprocess.run(
        [
            "docker",
            "exec",
            "olist_db_container",
            "psql",
            "-U",
            local_postgres_credentials()[0],
            "-d",
            database,
            "-v",
            "ON_ERROR_STOP=1",
            "-tAc",
            sql,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("Disposable PostgreSQL integration command failed")
    return result.stdout.strip()


def local_postgres_credentials() -> tuple[str, str]:
    values: dict[str, str] = {}
    pattern = re.compile(
        r"^\s*(?:export\s+)?(POSTGRES_USER|POSTGRES_PASSWORD)\s*=\s*(.*?)\s*$"
    )
    for line in Path(".env").read_text(encoding="utf-8-sig").splitlines():
        match = pattern.match(line)
        if match is None:
            continue
        value = match.group(2)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[match.group(1)] = value
    user = values.get("POSTGRES_USER")
    password = values.get("POSTGRES_PASSWORD")
    if not user or not password:
        raise RuntimeError("Local PostgreSQL admin configuration is unavailable")
    return user, password


@pytest.mark.integration
def test_disposable_tenant_roles_and_schemas() -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker is unavailable")

    suffix = uuid.uuid4().hex[:10]
    db_name = f"pr3_{suffix}"
    role_a = f"pr3_role_a_{suffix}"
    role_b = f"pr3_role_b_{suffix}"
    schema_a = f"tenant_a_{suffix}"
    schema_b = f"tenant_b_{suffix}"

    try:
        docker_exec_psql(f'CREATE DATABASE "{db_name}"')
        docker_exec_psql(f'CREATE ROLE "{role_a}" NOLOGIN; CREATE ROLE "{role_b}" NOLOGIN')
        for role, schema, sentinel in (
            (role_a, schema_a, "company-a-sentinel"),
            (role_b, schema_b, "company-b-sentinel"),
        ):
            docker_exec_psql_db(
                db_name,
                f'DROP SCHEMA IF EXISTS "{schema}" CASCADE; '
                f'CREATE SCHEMA "{schema}" AUTHORIZATION "{role}"; '
                f'CREATE TABLE "{schema}".metrics (sentinel text); '
                f"INSERT INTO \"{schema}\".metrics VALUES ('{sentinel}'); "
                f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"; '
                f'GRANT SELECT ON "{schema}".metrics TO "{role}"; '
                f'REVOKE ALL ON SCHEMA public FROM "{role}"',
            )

        query_a = docker_exec_psql_db(
            db_name,
            f'SET ROLE "{role_a}"; '
            f'SET search_path TO "{schema_a}", pg_catalog; '
            f'SELECT sentinel FROM "{schema_a}".metrics',
        )
        assert "company-a-sentinel" in query_a
        assert "company-b-sentinel" not in query_a

        query_b = docker_exec_psql_db(
            db_name,
            f'SET ROLE "{role_b}"; '
            f'SET search_path TO "{schema_b}", pg_catalog; '
            f'SELECT sentinel FROM "{schema_b}".metrics',
        )
        assert "company-b-sentinel" in query_b
        assert "company-a-sentinel" not in query_b

        blocked = subprocess.run(
            [
                "docker",
                "exec",
                "olist_db_container",
                "psql",
                "-U",
                local_postgres_credentials()[0],
                "-d",
                db_name,
                "-v",
                "ON_ERROR_STOP=1",
                "-tAc",
                (
                    f'SET ROLE "{role_a}"; '
                    f'SET search_path TO "{schema_a}", pg_catalog; '
                    f'SELECT sentinel FROM "{schema_b}".metrics'
                ),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert blocked.returncode != 0
        assert "company-b-sentinel" not in (blocked.stdout or "")

        write_blocked = subprocess.run(
            [
                "docker",
                "exec",
                "olist_db_container",
                "psql",
                "-U",
                "admin",
                "-d",
                db_name,
                "-v",
                "ON_ERROR_STOP=1",
                "-tAc",
                (
                    f'SET ROLE "{role_a}"; '
                    f'SET search_path TO "{schema_a}", pg_catalog; '
                    f"INSERT INTO \"{schema_a}\".metrics VALUES ('blocked')"
                ),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert write_blocked.returncode != 0
    finally:
        docker_exec_psql(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{db_name}'"
        )
        docker_exec_psql(f'DROP DATABASE IF EXISTS "{db_name}"')
        docker_exec_psql(f'DROP ROLE IF EXISTS "{role_a}"')
        docker_exec_psql(f'DROP ROLE IF EXISTS "{role_b}"')
