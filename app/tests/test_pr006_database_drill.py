import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from app.core.config import settings
from app.scripts.database_backup import backup_database, restore_database
from app.scripts.migrate import MIGRATION_LOCK_ID, ROOT, run_migrations
from app.scripts.seed_db import apply_schema

POSTGRES_IMAGE = "postgres:15-alpine"


def _run(command: list[str], *, timeout: int = 120) -> str:
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("Disposable PostgreSQL operation failed")
    return result.stdout.strip()


def _docker_sql(container: str, user: str, database: str, statement: str) -> str:
    return _run(
        [
            "docker",
            "exec",
            container,
            "psql",
            "-U",
            user,
            "-d",
            database,
            "-v",
            "ON_ERROR_STOP=1",
            "-At",
            "-c",
            statement,
        ]
    )


def _sql_url(user: str, password: str, host: str, port: int, database: str) -> str:
    return URL.create(
        "postgresql+psycopg2",
        username=user,
        password=password,
        host=host,
        port=port,
        database=database,
    ).render_as_string(hide_password=False)


def _tool_url(user: str, database: str) -> str:
    return URL.create(
        "postgresql",
        username=user,
        database=database,
    ).render_as_string(hide_password=False)


def _create_database(container: str, admin_user: str, database: str) -> None:
    _docker_sql(container, admin_user, "postgres", f'CREATE DATABASE "{database}"')


@pytest.mark.integration
def test_pr006_disposable_migration_backup_restore_drill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker is unavailable")
    if subprocess.run(
        ["docker", "info"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    ).returncode:
        pytest.skip("Docker daemon is unavailable")

    suffix = uuid4().hex[:8]
    container = f"pr006-db-{suffix}"
    admin_user = "pr006_admin"
    admin_password = uuid4().hex
    application_runtime_role = f"pr006_app_{suffix}"
    analytics_reader_role = f"pr006_reader_{suffix}"
    analytics_runtime_role = f"pr006_analytics_{suffix}"
    application_source = f"pr006_app_source_{suffix}"
    application_restore = f"pr006_app_restore_{suffix}"
    analytics_source = f"pr006_analytics_source_{suffix}"
    analytics_restore = f"pr006_analytics_restore_{suffix}"
    container_started = False

    try:
        _run(
            [
                "docker",
                "run",
                "--rm",
                "-d",
                "--name",
                container,
                "--tmpfs",
                "/var/lib/postgresql/data:rw,size=512m",
                "-e",
                f"POSTGRES_USER={admin_user}",
                "-e",
                f"POSTGRES_PASSWORD={admin_password}",
                "-e",
                f"POSTGRES_DB={application_source}",
                "-p",
                "127.0.0.1::5432",
                POSTGRES_IMAGE,
            ]
        )
        container_started = True
        mount_state = _run(
            [
                "docker",
                "inspect",
                "--format",
                "{{json .HostConfig.Tmpfs}}|{{json .Mounts}}",
                container,
            ]
        )
        tmpfs_mounts, persistent_mounts = mount_state.split("|", maxsplit=1)
        assert "/var/lib/postgresql/data" in json.loads(tmpfs_mounts)
        assert json.loads(persistent_mounts) == []
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            ready = subprocess.run(
                [
                    "docker",
                    "exec",
                    container,
                    "pg_isready",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    admin_user,
                    "-d",
                    "postgres",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Disposable PostgreSQL did not become ready")

        published_port = _run(["docker", "port", container, "5432/tcp"])
        port = int(published_port.rsplit(":", 1)[1])
        _docker_sql(
            container,
            admin_user,
            "postgres",
            (
                f'CREATE ROLE "{application_runtime_role}" NOLOGIN; '
                f'CREATE ROLE "{analytics_reader_role}" NOLOGIN; '
                f'CREATE ROLE "{analytics_runtime_role}" NOLOGIN; '
                f'GRANT "{analytics_reader_role}" TO "{analytics_runtime_role}"'
            ),
        )
        for database in (application_restore, analytics_source, analytics_restore):
            _create_database(container, admin_user, database)

        application_source_url = _sql_url(
            admin_user, admin_password, "127.0.0.1", port, application_source
        )
        application_restore_url = _sql_url(
            admin_user, admin_password, "127.0.0.1", port, application_restore
        )
        analytics_source_url = _sql_url(
            admin_user, admin_password, "127.0.0.1", port, analytics_source
        )
        analytics_restore_url = _sql_url(
            admin_user, admin_password, "127.0.0.1", port, analytics_restore
        )

        environment = {
            "APPLICATION_ADMIN_DATABASE_URL": application_source_url,
            "APPLICATION_RUNTIME_DATABASE_ROLE": application_runtime_role,
            "ANALYTICS_DATABASE_ADMIN_URL": analytics_source_url,
            "ANALYTICS_RUNTIME_DATABASE_ROLE": analytics_runtime_role,
        }
        for name, value in environment.items():
            monkeypatch.setenv(name, value)
            monkeypatch.setattr(settings, name, value)
        monkeypatch.setattr(settings, "MIGRATION_TIMEOUT_SECONDS", 60)
        monkeypatch.setattr(settings, "APPLICATION_RESTORE_DATABASE_URL", application_restore_url)
        monkeypatch.setattr(settings, "ANALYTICS_RESTORE_DATABASE_URL", analytics_restore_url)
        monkeypatch.setattr(settings, "DEMO_ANALYTICS_ROLE", analytics_reader_role)

        assert run_migrations() == 0
        assert run_migrations() == 0

        lock_engine = create_engine(application_source_url)
        lock_connection = lock_engine.connect()
        lock_connection.execute(
            text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": MIGRATION_LOCK_ID}
        )
        lock_connection.commit()
        try:
            assert run_migrations() == 2
        finally:
            lock_connection.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": MIGRATION_LOCK_ID}
            )
            lock_connection.commit()
            lock_connection.close()
            lock_engine.dispose()

        offline_result = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "-c",
                str(ROOT / "alembic.ini"),
                "upgrade",
                "head",
                "--sql",
            ],
            cwd=ROOT,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert offline_result.returncode == 0
        assert "CREATE TABLE companies" in offline_result.stdout

        downgrade_result = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "-c",
                str(ROOT / "alembic.ini"),
                "downgrade",
                "base",
            ],
            cwd=ROOT,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert downgrade_result.returncode == 0
        assert run_migrations() == 0

        app_engine = create_engine(application_source_url)
        marker_id = f"pr006-marker-{suffix}"
        with app_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO companies "
                    "(id, name, status, created_at, updated_at) "
                    "VALUES (:id, 'point-consistency-marker', 'active', now(), now())"
                ),
                {"id": marker_id},
            )
            connection.execute(
                text(f'GRANT USAGE ON SCHEMA public TO "{application_runtime_role}"')
            )
        with app_engine.connect() as connection:
            runtime_state = connection.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, "
                    "has_table_privilege(:role, 'public.ai_usage_ledger', 'INSERT'), "
                    "has_table_privilege(:role, 'public.ai_usage_ledger', 'SELECT'), "
                    "has_schema_privilege(:role, 'public', 'CREATE') "
                    "FROM pg_roles WHERE rolname = :role"
                ),
                {"role": application_runtime_role},
            ).one()
            assert tuple(runtime_state) == (False, False, True, False, False)
        app_engine.dispose()

        analytics_engine = create_engine(analytics_source_url)
        apply_schema(analytics_engine)
        with analytics_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers "
                    "(customer_id, customer_unique_id, customer_city) "
                    "VALUES (:id, :id, 'fixture-marker')"
                ),
                {"id": marker_id},
            )
            connection.exec_driver_sql(
                f'GRANT USAGE ON SCHEMA public TO "{analytics_reader_role}", '
                f'"{analytics_runtime_role}"'
            )
            connection.exec_driver_sql(
                f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{analytics_reader_role}"'
            )
        analytics_engine.dispose()

        application_tool_url = _tool_url(admin_user, application_source)
        application_restore_tool_url = _tool_url(admin_user, application_restore)
        application_backup = backup_database(
            "application",
            directory=tmp_path,
            database_url=application_source_url,
            tool_url=application_tool_url,
            tool_prefix=("docker", "exec", container),
        )
        application_backup_size = application_backup["size_bytes"]
        assert isinstance(application_backup_size, int)
        assert application_backup_size > 0
        application_backup_path = next(tmp_path.glob("*application-*.dump"))
        with pytest.raises(ValueError, match="different database"):
            restore_database(
                "application",
                application_backup_path,
                source_url=application_source_url,
                target_url=application_source_url,
                tool_url=application_tool_url,
                tool_prefix=("docker", "exec", "-i", container),
            )

        restore_engine = create_engine(application_restore_url)
        with restore_engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE restore_guard_probe (id integer)")
        with pytest.raises(ValueError, match="pre-created empty database"):
            restore_database(
                "application",
                application_backup_path,
                source_url=application_source_url,
                target_url=application_restore_url,
                tool_url=application_restore_tool_url,
                tool_prefix=("docker", "exec", "-i", container),
            )
        with restore_engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE restore_guard_probe")
        restore_engine.dispose()

        restored_application = restore_database(
            "application",
            application_backup_path,
            source_url=application_source_url,
            target_url=application_restore_url,
            tool_url=application_restore_tool_url,
            tool_prefix=("docker", "exec", "-i", container),
        )
        assert restored_application["rls_verified"] is True
        assert restored_application["role_grants_verified"] is True

        restored_app_engine = create_engine(application_restore_url)
        with restored_app_engine.connect() as connection:
            marker_count = connection.execute(
                text("SELECT count(*) FROM companies WHERE id = :id"),
                {"id": marker_id},
            ).scalar_one()
            assert marker_count == 1
            restored_runtime_insert = connection.execute(
                text("SELECT has_table_privilege(:role, 'public.ai_usage_ledger', 'INSERT')"),
                {"role": application_runtime_role},
            ).scalar_one()
            assert restored_runtime_insert is True
        restored_app_engine.dispose()

        analytics_tool_url = _tool_url(admin_user, analytics_source)
        analytics_restore_tool_url = _tool_url(admin_user, analytics_restore)
        analytics_backup = backup_database(
            "analytics",
            directory=tmp_path,
            database_url=analytics_source_url,
            tool_url=analytics_tool_url,
            tool_prefix=("docker", "exec", container),
        )
        assert analytics_backup["schema_version"] == "olist-demo-v1"
        analytics_backup_path = next(tmp_path.glob("*analytics-*.dump"))
        restored_analytics = restore_database(
            "analytics",
            analytics_backup_path,
            source_url=analytics_source_url,
            target_url=analytics_restore_url,
            tool_url=analytics_restore_tool_url,
            tool_prefix=("docker", "exec", "-i", container),
        )
        assert restored_analytics["role_grants_verified"] is True
        restored_analytics_engine = create_engine(analytics_restore_url)
        with restored_analytics_engine.connect() as connection:
            restored_reader_grant = connection.execute(
                text("SELECT has_table_privilege(:role, 'public.customers', 'SELECT')"),
                {"role": analytics_reader_role},
            ).scalar_one()
            restored_membership = connection.execute(
                text("SELECT pg_has_role(:runtime, :reader, 'MEMBER')"),
                {
                    "runtime": analytics_runtime_role,
                    "reader": analytics_reader_role,
                },
            ).scalar_one()
            assert restored_reader_grant is True
            assert restored_membership is True
        restored_analytics_engine.dispose()
    finally:
        if container_started:
            subprocess.run(
                ["docker", "stop", container],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
