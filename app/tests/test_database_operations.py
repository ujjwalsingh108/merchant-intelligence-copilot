import json
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.scripts import database_backup, deploy_local, migrate


def test_migration_lock_contention_blocks_alembic_subprocess() -> None:
    fake_connection = MagicMock()
    fake_connection.execute.return_value.scalar_one.return_value = False
    fake_engine = MagicMock()
    fake_engine.connect.return_value.__enter__.return_value = fake_connection

    with (
        patch(
            "app.scripts.migrate.settings.APPLICATION_ADMIN_DATABASE_URL",
            "postgresql://admin@localhost/app",
        ),
        patch("app.scripts.migrate.create_engine", return_value=fake_engine),
        patch("app.scripts.migrate.subprocess.run") as run_process,
    ):
        result = migrate.run_migrations()

    assert result == 2
    run_process.assert_not_called()
    fake_engine.dispose.assert_called_once()


def test_local_rollout_does_not_start_when_migration_fails() -> None:
    with (
        patch("app.scripts.deploy_local.run_migrations", return_value=1),
        patch("app.scripts.deploy_local.subprocess.run") as run_process,
    ):
        result = deploy_local.deploy_local()

    assert result == 1
    run_process.assert_not_called()


def test_migration_timeout_returns_failure_and_releases_lock() -> None:
    fake_connection = MagicMock()
    fake_connection.execute.return_value.scalar_one.return_value = True
    fake_engine = MagicMock()
    fake_engine.connect.return_value.__enter__.return_value = fake_connection

    with (
        patch(
            "app.scripts.migrate.settings.APPLICATION_ADMIN_DATABASE_URL",
            "postgresql://admin@localhost/app",
        ),
        patch("app.scripts.migrate.settings.MIGRATION_TIMEOUT_SECONDS", 2),
        patch("app.scripts.migrate.create_engine", return_value=fake_engine),
        patch("app.scripts.migrate._current_revision", return_value="old"),
        patch("app.scripts.migrate._target_revision", return_value="head"),
        patch(
            "app.scripts.migrate.subprocess.run",
            side_effect=subprocess.TimeoutExpired("alembic", timeout=2),
        ) as run_process,
    ):
        result = migrate.run_migrations()

    assert result == 1
    assert run_process.call_args.kwargs["timeout"] == 2
    assert fake_connection.execute.call_count == 2
    fake_engine.dispose.assert_called_once()


def test_backup_directory_must_be_outside_repository() -> None:
    repository_directory = database_backup.ROOT / "unsafe-backup-test"
    with pytest.raises(ValueError, match="outside the repository"):
        database_backup._safe_directory(repository_directory)


def test_cleanup_only_removes_confirmed_expired_backup_files(tmp_path: Path) -> None:
    backup = tmp_path / "merchant-intelligence-application-20250101T000000Z-0123456789ab.dump"
    manifest = backup.with_suffix(".manifest.json")
    unrelated = tmp_path / "keep-me.dump"
    backup.write_bytes(b"backup")
    manifest.write_text("{}", encoding="utf-8")
    unrelated.write_bytes(b"keep")
    old_timestamp = 1_700_000_000
    os.utime(backup, (old_timestamp, old_timestamp))
    os.utime(manifest, (old_timestamp, old_timestamp))

    with pytest.raises(ValueError, match="--confirm-cleanup"):
        database_backup.cleanup_backups(tmp_path, 1, confirmed=False)

    removed = database_backup.cleanup_backups(tmp_path, 1, confirmed=True)

    assert removed == 1
    assert not backup.exists()
    assert not manifest.exists()
    assert unrelated.exists()


def test_backup_restore_rejects_manifest_checksum_mismatch(tmp_path: Path) -> None:
    backup = tmp_path / "merchant-intelligence-application-20250101T000000Z-0123456789ab.dump"
    backup.write_bytes(b"not-the-recorded-checksum")
    backup.with_suffix(".manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": database_backup.MANIFEST_VERSION,
                "scope": "application",
                "size_bytes": backup.stat().st_size,
                "sha256": "0" * 64,
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="checksum"):
        database_backup._load_manifest(backup, "application")


def test_migration_database_error_is_reported_without_connection_details(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_engine = MagicMock()
    fake_engine.connect.side_effect = SQLAlchemyError(
        "connection failed for postgresql://admin:must-not-print@localhost/app"
    )

    with (
        patch(
            "app.scripts.migrate.settings.APPLICATION_ADMIN_DATABASE_URL",
            "postgresql://admin:must-not-print@localhost/app",
        ),
        patch("app.scripts.migrate.create_engine", return_value=fake_engine),
    ):
        result = migrate.run_migrations()

    assert result == 1
    assert "must-not-print" not in capsys.readouterr().out
