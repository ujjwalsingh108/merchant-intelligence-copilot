# Database Operations

This runbook describes the repository's local PR-006 database controls. The migration/backup drill uses only a fresh disposable PostgreSQL container backed by `tmpfs`; it does not connect to the existing Compose database. No RDS, AWS account, staging environment, or production restore has been provisioned or tested.

## Database boundaries

- The application database contains identity, memberships, sessions, audit events, tenant sources, and the AI usage ledger. Alembic is the only application schema migration mechanism.
- The separate analytics database contains the local/demo Olist schema and optional CSV data. Its DDL is maintained in `app/data/olist_schema.sql`, identified by `olist-demo-v1`, and applied only by the explicit seed CLI; it is intentionally not an Alembic migration.
- The API receives runtime database URLs/roles only. Admin/migration/restore URLs are not passed into its Compose environment.
- No migration runs automatically during FastAPI startup.

## Migration and local rollout

`make migrate` runs `python -m app.scripts.migrate`. It:

1. Acquires a PostgreSQL session advisory lock; if another migration runner holds the lock, it exits nonzero without launching Alembic.
2. Detects the current revision and the single expected Alembic head.
3. Runs `alembic upgrade head` as a bounded subprocess using `MIGRATION_TIMEOUT_SECONDS`.
4. Verifies the final revision is the expected head, then releases the lock.

The configured timeout defaults to 600 seconds and is bounded to 3600 seconds. The runner emits structured success/failure events without database URLs or credentials. It never downgrades the database.

For the local Compose application:

```bash
docker compose up -d postgres qdrant redis
make deploy-local
```

`make deploy-local` applies migrations before `docker compose up -d --build api`; nonzero migration status blocks the API rollout. `make up` uses the same path. For a host-run API, `make run` migrates before invoking Uvicorn. Do not use an unguarded API startup command as a substitute for this order.

### Disposable migration acceptance drill

Run:

```bash
.\.venv\Scripts\pytest.exe -q app\tests\test_pr006_database_drill.py
```

The integration test creates one uniquely named PostgreSQL 15 container with a `tmpfs` data directory, a random loopback port, and no application Compose volume. It creates fresh source and restore databases and temporary roles, then verifies:

- upgrade from base, repeated upgrade at head, advisory-lock contention, offline SQL generation, downgrade to base, and upgrade to head again;
- the application runtime role is not superuser or `BYPASSRLS`, cannot create in `public`, cannot select the usage ledger, and has only the migration-granted usage-ledger `INSERT` privilege plus explicitly granted schema usage;
- application and Olist analytics custom-format backups, SHA-256/size manifests, empty/distinct restore targets, restored row counts and schema revision, RLS policies/forced-RLS state, runtime grants, analytics reader role membership, and a point-consistency marker;
- disposable container shutdown in a `finally` block.

The test uses synthetic marker rows only. It does not use the existing app/Olist database or call any external provider.

## Guarded Olist schema and CSV seed

The seed profile defaults to `SEED_PROFILE=disabled`. An operator must explicitly select `demo` or `test`; the command also refuses non-local/test app environments, non-local PostgreSQL hosts, and database names containing customer/staging/production markers.

Apply only Olist DDL:

```bash
python -m app.scripts.seed_db --profile demo --mode schema
```

Load CSV data into that already-created schema:

```bash
python -m app.scripts.seed_db --profile demo --mode data
```

Both commands accept `--dry-run` to report the selected profile/mode without connecting to PostgreSQL. Data mode never creates schema implicitly. Reset is disabled unless both of these operator controls are present:

```bash
ALLOW_DESTRUCTIVE_SEED_RESET=true python -m app.scripts.seed_db --profile demo --mode data --reset --confirm-reset
```

The reset truncates Olist tables only, in reverse dependency order, after validating the local/test profile and target. The setting alone does not truncate data, and `--reset` without `--confirm-reset` is rejected. Never point this script at a customer database. The application does not start the seed script.

### Dummy data inventory and purge verification

The repository's synthetic/demo data is the public Olist CSV dataset in `app/data/raw/`, loaded into the separate analytics database. It is not customer data. Before using a staging account or database for real company data:

1. Inventory Olist tables/data sources in the staging analytics database and identify any demo `company_data_sources` rows that refer to them.
2. Confirm from deployment configuration that no application runtime URL points at the local/demo database.
3. Back up the disposable/demo target before any purge; use a separately approved, empty target for restore testing.
4. Remove demo source assignments and Olist rows through an explicitly reviewed staging-only operation; do not use production reset flags as a purge mechanism.
5. Re-query the Olist table counts and data-source assignments, verify no demo source is selectable by a real company, and retain sanitized count/checksum evidence for sign-off.

No automatic staging purge or company-data migration is implemented. The exact staging purge mechanism and owner remain an operations decision; do not execute it against a live customer database.

## Logical backup and restore

The CLI is:

```bash
python -m app.scripts.database_backup backup --scope application
python -m app.scripts.database_backup backup --scope analytics
python -m app.scripts.database_backup restore --scope application --file <backup-file>
python -m app.scripts.database_backup restore --scope analytics --file <backup-file>
```

The local host must have compatible PostgreSQL client tools (`pg_dump`, `pg_restore`) on `PATH`. The current development host did not have those binaries; the integration test runs the PostgreSQL 15 tools inside its disposable container instead.

Backups are custom-format dumps written under `BACKUP_DIR` (default `~/.merchant-intelligence-copilot/backups`), which is outside the repository. Repository paths are refused. POSIX backup directories/files are restricted to owner-only permissions; on Windows, verify the inherited ACL on the backup directory. The CLI records scope, Alembic revision or Olist schema version, selected table counts, RLS/policy state, grant checks, PostgreSQL tool version, byte size, and SHA-256 checksum. It does not record the source URL/database name. The dump itself contains database contents and is sensitive; store it only in approved encrypted/restricted storage.

For each backup, a read-only repeatable-read transaction exports a PostgreSQL snapshot. `pg_dump --snapshot` uses that same snapshot, so the manifest counts and dump describe one database point in time. PostgreSQL roles are cluster-level objects and are not included in a per-database dump; provision required runtime/reader roles and role memberships before restore.

To restore:

1. Create a new, empty target database separately. Do not reuse the source database or a target that contains any user schema/object.
2. Set `APPLICATION_RESTORE_DATABASE_URL` or `ANALYTICS_RESTORE_DATABASE_URL` to the chosen target. Keep the source admin URL configured; the tool compares actual server/database identity and requires the source to be reachable.
3. Confirm the target is empty and distinct, then invoke the matching restore command. Restore verifies the manifest and checksum before calling `pg_restore`.
4. The restore is not atomic. If restore or verification fails, the tool leaves the target in place and reports failure; do not switch traffic to it. Investigate, then discard/recreate only that specifically named disposable target.
5. On success, the tool compares revision/schema version, selected row counts, RLS enable/force state, policy names, and configured grants/memberships with the backup manifest. Independently run the deployed API health/readiness and access checks before any cutover.

Restore does not drop databases, delete files, alter the source, or clean partial targets automatically. The CLI cleanup operation only removes old files matching its generated backup filename format, requires an explicit positive age and `--confirm-cleanup`, and does not choose a retention period:

```bash
python -m app.scripts.database_backup cleanup --older-than-days <approved-age> --confirm-cleanup
```

## Recovery expectations and decisions

- **PostgreSQL:** Local logical dumps are an operator tool, not a managed backup service. Encryption at rest, offsite copy, retention, restore access, RPO/RTO, and alerting require explicit operations decisions. AWS RDS automated backups/PITR, Multi-AZ, deletion protection, and a production restore drill are not implemented or verified here.
- **Redis:** Local Compose explicitly disables RDB snapshots and AOF. Rate-limit and quota counters can reset when Redis is restarted; the durable usage ledger does not currently rebuild Redis counters on startup. Before staging/customer use, decide on persistence or implement and test a safe ledger-based reconstruction, retaining fail-closed behavior where required.
- **Qdrant:** The semantic cache is derived data, but no repository backup/restore automation exists. Decide whether to rebuild or back up the cache, and verify tenant scoping and expiration after recovery.
- **Migrations:** Expand/contract compatibility, deploy rollback, and any downgrade that can destroy data require separate rehearsals. Downgrade testing in this repository is limited to the disposable integration container.
- **Production seed policy:** Staging/production environment separation is not yet backed by deployed AWS resources. Keep seed profile disabled and do not use Olist fixtures to represent real-company data.
- **Product/operations decisions:** Select backup retention, RPO/RTO, encryption/storage location, backup ownership/alerts, managed Redis recovery behavior, Qdrant rebuild/restore policy, and who approves a production restore. No targets or dates are invented here.
