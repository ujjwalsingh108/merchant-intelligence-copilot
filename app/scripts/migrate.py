"""Run Alembic migrations behind a PostgreSQL session advisory lock."""

import json
import subprocess
import sys
import time
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings

ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_CONFIG = ROOT / "alembic.ini"
MIGRATION_LOCK_ID = 5_501_129_820_232_778_562


def _emit(event: str, **fields: object) -> None:
    print(json.dumps({"event": event, **fields}, sort_keys=True))


def _target_revision() -> str:
    script_directory = ScriptDirectory.from_config(Config(str(ALEMBIC_CONFIG)))
    heads = script_directory.get_heads()
    if len(heads) != 1:
        raise RuntimeError("Expected exactly one Alembic head")
    return heads[0]


def _current_revision(connection: Connection) -> str | None:
    version_table = connection.execute(
        text("SELECT to_regclass('public.alembic_version')")
    ).scalar_one()
    if version_table is None:
        return None
    result = connection.execute(
        text("SELECT version_num FROM alembic_version ORDER BY version_num LIMIT 1")
    )
    return result.scalar_one_or_none()


def run_migrations() -> int:
    started_at = time.monotonic()
    timeout_seconds = settings.MIGRATION_TIMEOUT_SECONDS
    engine = None

    try:
        engine = create_engine(
            settings.application_admin_sync_database_url,
            connect_args={"connect_timeout": min(timeout_seconds, 10)},
        )
        with engine.connect() as connection:
            acquired = connection.execute(
                text("SELECT pg_try_advisory_lock(:lock_id)"),
                {"lock_id": MIGRATION_LOCK_ID},
            ).scalar_one()
            connection.commit()
            if not acquired:
                _emit("migration_blocked", reason="lock_held")
                return 2

            try:
                source_revision = _current_revision(connection)
                target_revision = _target_revision()
                connection.commit()
                _emit(
                    "migration_started",
                    source_revision=source_revision,
                    target_revision=target_revision,
                    timeout_seconds=timeout_seconds,
                )
                try:
                    process = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "alembic",
                            "-c",
                            str(ALEMBIC_CONFIG),
                            "upgrade",
                            "head",
                        ],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        timeout=timeout_seconds,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    _emit(
                        "migration_failed",
                        reason="timeout",
                        duration_seconds=round(time.monotonic() - started_at, 3),
                    )
                    return 1
                except OSError as exc:
                    _emit(
                        "migration_failed",
                        reason="process_start_error",
                        error_type=type(exc).__name__,
                    )
                    return 1

                final_revision = _current_revision(connection)
                connection.commit()
                if process.returncode != 0 or final_revision != target_revision:
                    _emit(
                        "migration_failed",
                        reason="alembic_nonzero_exit"
                        if process.returncode != 0
                        else "revision_mismatch",
                        source_revision=source_revision,
                        final_revision=final_revision,
                        target_revision=target_revision,
                        exit_code=process.returncode,
                        duration_seconds=round(time.monotonic() - started_at, 3),
                    )
                    return process.returncode or 1

                _emit(
                    "migration_succeeded",
                    source_revision=source_revision,
                    final_revision=final_revision,
                    duration_seconds=round(time.monotonic() - started_at, 3),
                )
                return 0
            finally:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:lock_id)"),
                    {"lock_id": MIGRATION_LOCK_ID},
                )
                connection.commit()
    except (RuntimeError, SQLAlchemyError) as exc:
        _emit(
            "migration_failed",
            reason="configuration_or_database_error",
            error_type=type(exc).__name__,
            duration_seconds=round(time.monotonic() - started_at, 3),
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()


def main() -> None:
    raise SystemExit(run_migrations())


if __name__ == "__main__":
    main()
