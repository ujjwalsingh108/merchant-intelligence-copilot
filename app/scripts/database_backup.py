"""Create and verify logical PostgreSQL backups outside the repository."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO, Literal, cast
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.scripts.seed_db import OLIST_SCHEMA_VERSION

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_VERSION = 1
BACKUP_NAME = re.compile(
    r"^merchant-intelligence-(application|analytics)-\d{8}T\d{6}Z-[0-9a-f]{12}\.dump$"
)
TABLES_BY_SCOPE: dict[str, tuple[str, ...]] = {
    "application": (
        "companies",
        "users",
        "memberships",
        "auth_sessions",
        "auth_action_tokens",
        "audit_events",
        "email_deliveries",
        "company_data_sources",
        "ai_usage_ledger",
        "alembic_version",
    ),
    "analytics": (
        "customers",
        "sellers",
        "product_category_name_translation",
        "products",
        "orders",
        "order_items",
        "order_payments",
        "order_reviews",
    ),
}

Scope = Literal["application", "analytics"]
UTC = timezone.utc  # noqa: UP017 - keep compatibility with the Python 3.10 minimum


def _emit(event: str, **fields: object) -> None:
    print(json.dumps({"event": event, **fields}, sort_keys=True))


def _safe_directory(directory: Path) -> Path:
    resolved = directory.expanduser().resolve()
    if resolved == ROOT or ROOT in resolved.parents:
        raise ValueError("Backup directory must be outside the repository")
    resolved.mkdir(parents=True, exist_ok=True)
    if not resolved.is_dir():
        raise ValueError("Backup destination is not a directory")
    try:
        resolved.chmod(0o700)
    except OSError:
        if os.name != "nt":
            raise
    return resolved


def _url_for_scope(scope: Scope, restore: bool = False) -> str:
    if scope == "application":
        if restore:
            url = settings.APPLICATION_RESTORE_DATABASE_URL
            if not url:
                raise RuntimeError("APPLICATION_RESTORE_DATABASE_URL is required for restore")
            return url
        return settings.application_admin_sync_database_url
    if restore:
        url = settings.ANALYTICS_RESTORE_DATABASE_URL
        if not url:
            raise RuntimeError("ANALYTICS_RESTORE_DATABASE_URL is required for restore")
        return url
    return settings.analytics_admin_sync_database_url


def _postgres_url(url: str) -> URL:
    parsed = make_url(url)
    if parsed.drivername.split("+", 1)[0] != "postgresql":
        raise ValueError("Database backup operations require PostgreSQL")
    return parsed


def _tool_environment(url: URL) -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()
        if name.upper()
        in {
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "HOME",
            "USERPROFILE",
        }
    }
    if url.password is not None:
        environment["PGPASSWORD"] = url.password
    for query_name in ("sslmode", "sslcert", "sslkey", "sslrootcert", "connect_timeout"):
        value = url.query.get(query_name)
        if value is not None:
            environment[f"PG{query_name.upper()}"] = str(value)
    return environment


def _tool_arguments(url: URL) -> list[str]:
    arguments: list[str] = []
    if url.host:
        arguments.extend(["--host", url.host])
    if url.port:
        arguments.extend(["--port", str(url.port)])
    if url.username:
        arguments.extend(["--username", url.username])
    if url.database:
        arguments.extend(["--dbname", url.database])
    return arguments


def _run_tool(
    tool: str,
    arguments: list[str],
    url: URL,
    tool_prefix: tuple[str, ...] = (),
    *,
    output_path: Path | None = None,
    suppress_stdout: bool = False,
    input_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    if not tool_prefix and shutil.which(tool) is None:
        raise RuntimeError(f"Required PostgreSQL tool is unavailable: {tool}")
    command = [*tool_prefix, tool, *arguments]
    stdin_stream: BinaryIO | None = None
    stdout_stream: BinaryIO | None = None
    try:
        if input_path:
            stdin_stream = input_path.open("rb")
        if output_path:
            file_descriptor = os.open(
                output_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            stdout_stream = os.fdopen(file_descriptor, "wb")
        stdin_target = stdin_stream or subprocess.DEVNULL
        stdout_target = (
            stdout_stream
            if stdout_stream
            else subprocess.DEVNULL
            if suppress_stdout
            else subprocess.PIPE
        )
        return subprocess.run(
            command,
            env=_tool_environment(url),
            stdin=stdin_target,
            stdout=stdout_target,
            stderr=subprocess.PIPE,
            text=output_path is None and not suppress_stdout,
            check=False,
        )
    finally:
        if stdin_stream:
            stdin_stream.close()
        if stdout_stream:
            stdout_stream.close()


def _database_identity(url: str) -> tuple[str | None, int | None, str | None]:
    engine = create_engine(url, connect_args={"connect_timeout": 10})
    try:
        with engine.connect() as connection:
            result = connection.execute(
                text("SELECT inet_server_addr()::text, inet_server_port(), current_database()")
            )
            return result.one()
    finally:
        engine.dispose()


def _snapshot(url: str, scope: Scope, exported_snapshot_id: str | None = None) -> dict[str, object]:
    engine = create_engine(url, connect_args={"connect_timeout": 10})
    try:
        with engine.connect() as connection:
            if exported_snapshot_id is not None:
                if not re.fullmatch(r"[0-9A-Fa-f]+-[0-9A-Fa-f]+-\d+", exported_snapshot_id):
                    raise ValueError("PostgreSQL returned an invalid exported snapshot identifier")
                connection.exec_driver_sql(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                )
                connection.exec_driver_sql(f"SET TRANSACTION SNAPSHOT '{exported_snapshot_id}'")
            table_counts: dict[str, int] = {}
            for table_name in TABLES_BY_SCOPE[scope]:
                exists = connection.execute(
                    text(
                        "SELECT EXISTS ("
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = :table_name"
                        ")"
                    ),
                    {"table_name": table_name},
                ).scalar_one()
                if exists:
                    count = connection.execute(
                        text(f'SELECT COUNT(*) FROM public."{table_name}"')
                    ).scalar_one()
                    table_counts[table_name] = int(count)

            revision = None
            if scope == "application" and "alembic_version" in table_counts:
                revision = (
                    connection.execute(
                        text("SELECT version_num FROM public.alembic_version ORDER BY version_num")
                    )
                    .scalars()
                    .all()
                )

            rls_state: dict[str, dict[str, object]] = {}
            if scope == "application":
                for table_name in TABLES_BY_SCOPE[scope]:
                    row = connection.execute(
                        text(
                            "SELECT c.relrowsecurity, c.relforcerowsecurity "
                            "FROM pg_class c "
                            "JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE n.nspname = 'public' AND c.relname = :table_name"
                        ),
                        {"table_name": table_name},
                    ).one_or_none()
                    if row is not None:
                        policy_names = (
                            connection.execute(
                                text(
                                    "SELECT policyname FROM pg_policies "
                                    "WHERE schemaname = 'public' AND tablename = :table_name "
                                    "ORDER BY policyname"
                                ),
                                {"table_name": table_name},
                            )
                            .scalars()
                            .all()
                        )
                        rls_state[table_name] = {
                            "enabled": bool(row[0]),
                            "forced": bool(row[1]),
                            "policies": list(policy_names),
                        }

            role_grants: dict[str, bool] = {}
            if scope == "application":
                runtime_role = settings.APPLICATION_RUNTIME_DATABASE_ROLE
                if runtime_role and "ai_usage_ledger" in table_counts:
                    role_exists = connection.execute(
                        text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :role)"),
                        {"role": runtime_role},
                    ).scalar_one()
                    role_grants["application_runtime_usage_insert"] = bool(
                        role_exists
                        and connection.execute(
                            text(
                                "SELECT has_table_privilege("
                                ":role, 'public.ai_usage_ledger', 'INSERT')"
                            ),
                            {"role": runtime_role},
                        ).scalar_one()
                    )
            else:
                analytics_role = settings.DEMO_ANALYTICS_ROLE
                if "customers" in table_counts:
                    role_exists = connection.execute(
                        text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :role)"),
                        {"role": analytics_role},
                    ).scalar_one()
                    role_grants["analytics_demo_reader_select"] = bool(
                        role_exists
                        and connection.execute(
                            text("SELECT has_table_privilege(:role, 'public.customers', 'SELECT')"),
                            {"role": analytics_role},
                        ).scalar_one()
                    )
                    runtime_role = settings.ANALYTICS_RUNTIME_DATABASE_ROLE
                    if runtime_role:
                        runtime_exists = connection.execute(
                            text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :role)"),
                            {"role": runtime_role},
                        ).scalar_one()
                        role_grants["analytics_runtime_demo_reader_membership"] = bool(
                            role_exists
                            and runtime_exists
                            and connection.execute(
                                text("SELECT pg_has_role(:runtime, :reader, 'MEMBER')"),
                                {"runtime": runtime_role, "reader": analytics_role},
                            ).scalar_one()
                        )

            return {
                "revision": revision,
                "schema_version": (
                    OLIST_SCHEMA_VERSION
                    if scope == "analytics"
                    and set(TABLES_BY_SCOPE["analytics"]).issubset(table_counts)
                    else None
                ),
                "table_counts": table_counts,
                "rls_state": rls_state,
                "role_grants": role_grants,
            }
    finally:
        engine.dispose()


@contextmanager
def _export_snapshot(url: str) -> Iterator[str]:
    engine = create_engine(url, connect_args={"connect_timeout": 10})
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            snapshot_id = connection.execute(text("SELECT pg_export_snapshot()")).scalar_one()
            yield str(snapshot_id)
    finally:
        engine.dispose()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tool_version(tool: str, url: URL, tool_prefix: tuple[str, ...]) -> str:
    result = _run_tool(tool, ["--version"], url, tool_prefix)
    if result.returncode != 0:
        raise RuntimeError(f"Unable to read {tool} version")
    return (result.stdout or "").strip()


def _tool_error_code(result: subprocess.CompletedProcess[str]) -> str:
    stderr = result.stderr
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")
    normalized = (stderr or "").lower()
    categories = (
        ("input file does not appear to be a valid archive", "invalid_archive"),
        ("input file", "archive_input_error"),
        ("unexpected end of file", "truncated_archive"),
        ("could not execute query", "restore_sql_error"),
        ("could not connect to server", "connection_failed"),
        ("password authentication failed", "authentication_failed"),
        ("connection refused", "connection_failed"),
        ("permission denied", "permission_denied"),
        ("executable file not found", "tool_missing"),
        ("error:", "tool_error"),
    )
    for phrase, code in categories:
        if phrase in normalized:
            return code
    return "tool_nonzero_exit"


def backup_database(
    scope: Scope,
    *,
    directory: Path | None = None,
    database_url: str | None = None,
    tool_url: str | None = None,
    tool_prefix: tuple[str, ...] = (),
) -> dict[str, object]:
    destination = _safe_directory(directory or settings.BACKUP_DIR)
    source_url = database_url or _url_for_scope(scope)
    parsed_tool_url = _postgres_url(tool_url or source_url)

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_path = destination / (
        f"merchant-intelligence-{scope}-{timestamp}-{uuid4().hex[:12]}.dump"
    )
    partial_path = backup_path.with_suffix(".dump.partial")
    manifest_path = backup_path.with_suffix(".manifest.json")
    temporary_manifest = manifest_path.with_suffix(".manifest.json.partial")
    backup_created = False
    try:
        with _export_snapshot(source_url) as snapshot_id:
            snapshot = _snapshot(source_url, scope, snapshot_id)
            dump_result = _run_tool(
                "pg_dump",
                [
                    "--format=custom",
                    "--no-owner",
                    f"--snapshot={snapshot_id}",
                    *_tool_arguments(parsed_tool_url),
                ],
                parsed_tool_url,
                tool_prefix,
                output_path=partial_path,
            )
            if dump_result.returncode != 0:
                raise RuntimeError(
                    f"pg_dump failed ({_tool_error_code(dump_result)}); "
                    "no backup manifest was written"
                )
            partial_path.replace(backup_path)
            backup_created = True
            checksum = _sha256(backup_path)
            size_bytes = backup_path.stat().st_size
            manifest = {
                "manifest_version": MANIFEST_VERSION,
                "scope": scope,
                "created_at": datetime.now(UTC).isoformat(),
                "revision": snapshot["revision"],
                "schema_version": snapshot["schema_version"],
                "table_counts": snapshot["table_counts"],
                "rls_state": snapshot["rls_state"],
                "role_grants": snapshot["role_grants"],
                "size_bytes": size_bytes,
                "sha256": checksum,
                "tool_version": _tool_version("pg_dump", parsed_tool_url, tool_prefix),
            }
            file_descriptor = os.open(
                temporary_manifest,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as manifest_file:
                manifest_file.write(json.dumps(manifest, indent=2) + "\n")
            temporary_manifest.replace(manifest_path)
            try:
                backup_path.chmod(0o600)
            except OSError:
                if os.name != "nt":
                    raise
            return {
                "scope": scope,
                "revision": snapshot["revision"],
                "schema_version": snapshot["schema_version"],
                "size_bytes": size_bytes,
                "sha256": checksum,
                "tool_version": manifest["tool_version"],
            }
    finally:
        partial_path.unlink(missing_ok=True)
        if not manifest_path.is_file():
            temporary_manifest.unlink(missing_ok=True)
            if backup_created:
                backup_path.unlink(missing_ok=True)


def _load_manifest(backup_path: Path, scope: Scope) -> dict[str, object]:
    if backup_path.is_symlink() or not backup_path.is_file():
        raise ValueError("Backup file must be a regular file")
    manifest_path = backup_path.with_suffix(".manifest.json")
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("Backup manifest is missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise TypeError("Backup manifest format is invalid")
    if manifest.get("manifest_version") != MANIFEST_VERSION or manifest.get("scope") != scope:
        raise ValueError("Backup manifest version or scope does not match")
    expected_hash = manifest.get("sha256")
    if not isinstance(expected_hash, str) or _sha256(backup_path) != expected_hash:
        raise ValueError("Backup checksum verification failed")
    if backup_path.stat().st_size != manifest.get("size_bytes"):
        raise ValueError("Backup size does not match its manifest")
    return manifest


def _assert_empty_target(target_url: str, source_url: str) -> None:
    source_identity = _database_identity(source_url)
    target_identity = _database_identity(target_url)
    if source_identity == target_identity:
        raise ValueError("Restore target must be a different database from the backup source")

    engine = create_engine(target_url, connect_args={"connect_timeout": 10})
    try:
        with engine.connect() as connection:
            object_count = (
                connection.execute(
                    text(
                        "SELECT COUNT(*) FROM pg_namespace "
                        "WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'public') "
                        "AND nspname NOT LIKE 'pg_%' "
                        "UNION ALL "
                        "SELECT COUNT(*) FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'public') "
                        "AND n.nspname NOT LIKE 'pg_%' "
                        "UNION ALL "
                        "SELECT COUNT(*) FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'public' "
                        "AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')"
                    )
                )
                .scalars()
                .all()
            )
            if sum(int(count) for count in object_count) != 0:
                raise ValueError("Restore target must be a pre-created empty database")
    finally:
        engine.dispose()


def restore_database(
    scope: Scope,
    backup_path: Path,
    *,
    source_url: str | None = None,
    target_url: str | None = None,
    tool_url: str | None = None,
    tool_prefix: tuple[str, ...] = (),
) -> dict[str, object]:
    source = source_url or _url_for_scope(scope)
    target = target_url or _url_for_scope(scope, restore=True)
    parsed_tool_url = _postgres_url(tool_url or target)
    selected_backup = backup_path.expanduser().absolute()
    manifest = _load_manifest(selected_backup, scope)
    _assert_empty_target(target, source)

    restore_result = _run_tool(
        "pg_restore",
        [
            "--exit-on-error",
            "--no-owner",
            *_tool_arguments(parsed_tool_url),
        ],
        parsed_tool_url,
        tool_prefix,
        suppress_stdout=True,
        input_path=selected_backup,
    )
    if restore_result.returncode != 0:
        raise RuntimeError(
            "pg_restore failed "
            f"({_tool_error_code(restore_result)}); the target may be partially restored"
        )

    restored_snapshot = _snapshot(target, scope)
    for field in ("revision", "schema_version", "table_counts", "rls_state", "role_grants"):
        if restored_snapshot[field] != manifest.get(field):
            raise RuntimeError(f"Restored database verification failed for {field}")
    return {
        "scope": scope,
        "revision": restored_snapshot["revision"],
        "schema_version": restored_snapshot["schema_version"],
        "table_counts": restored_snapshot["table_counts"],
        "rls_verified": True,
        "role_grants_verified": True,
    }


def cleanup_backups(directory: Path, older_than_days: int, *, confirmed: bool) -> int:
    if not confirmed:
        raise ValueError("Backup cleanup requires --confirm-cleanup")
    if older_than_days < 1:
        raise ValueError("--older-than-days must be at least 1")
    backup_directory = _safe_directory(directory)
    cutoff = datetime.now(UTC) - timedelta(days=older_than_days)
    removed = 0
    for path in backup_directory.iterdir():
        if path.is_symlink() or not path.is_file() or not BACKUP_NAME.fullmatch(path.name):
            continue
        modified = datetime.fromtimestamp(path.stat().st_mtime, UTC)
        if modified >= cutoff:
            continue
        manifest_path = path.with_suffix(".manifest.json")
        path.unlink()
        if manifest_path.is_file() and not manifest_path.is_symlink():
            manifest_path.unlink()
        removed += 1
    return removed


def _scope_argument(value: str) -> Scope:
    if value not in {"application", "analytics"}:
        raise argparse.ArgumentTypeError("scope must be application or analytics")
    return cast(Scope, value)


def main() -> None:
    parser = argparse.ArgumentParser(description="Logical PostgreSQL backup and restore.")
    commands = parser.add_subparsers(dest="command", required=True)

    backup_parser = commands.add_parser("backup")
    backup_parser.add_argument("--scope", type=_scope_argument, required=True)
    backup_parser.add_argument("--directory", type=Path, default=None)

    restore_parser = commands.add_parser("restore")
    restore_parser.add_argument("--scope", type=_scope_argument, required=True)
    restore_parser.add_argument("--file", type=Path, required=True)

    cleanup_parser = commands.add_parser("cleanup")
    cleanup_parser.add_argument("--directory", type=Path, default=settings.BACKUP_DIR)
    cleanup_parser.add_argument("--older-than-days", type=int, required=True)
    cleanup_parser.add_argument("--confirm-cleanup", action="store_true")

    args = parser.parse_args()
    try:
        if args.command == "backup":
            result = backup_database(args.scope, directory=args.directory)
            _emit("backup_succeeded", **result)
        elif args.command == "restore":
            result = restore_database(args.scope, args.file)
            _emit("restore_succeeded", **result)
        else:
            removed = cleanup_backups(
                args.directory,
                args.older_than_days,
                confirmed=args.confirm_cleanup,
            )
            _emit("backup_cleanup_succeeded", removed=removed)
    except SQLAlchemyError as exc:
        _emit(
            "database_operation_failed",
            error_type=type(exc).__name__,
            reason="database_connection_or_query_failed",
        )
        raise SystemExit(1) from None
    except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError) as exc:
        reason = (
            "backup_manifest_invalid"
            if isinstance(exc, (TypeError, json.JSONDecodeError))
            else str(exc)
            if isinstance(exc, (RuntimeError, ValueError))
            else "file_operation_failed"
        )
        _emit("database_operation_failed", error_type=type(exc).__name__, reason=reason)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
