# Tenant Isolation Architecture

## Selected implementation

PR-003 uses server-selected active-company context, active memberships, and company data sources.

- Application identity tables are in the application database.
- Active company selection is stored on refresh sessions and validated on every request.
- `TenantContext` contains user, membership, company, role, permissions, data source, schema, role, and schema version.
- Company-owned application queries use `company_id` predicates and PostgreSQL Row Level Security where migrations are applied.
- The runtime role for staging and production must not be a table owner or `BYPASSRLS` role.
- The Olist analytics database is available only through an explicit `demo_olist` data source.
- Real tenant data sources use tenant schema and role values selected by the server, not request or LLM input.

## Database topology and credentials

The application and analytics connections are selected independently:

- `APPLICATION_RUNTIME_DATABASE_URL` and `APPLICATION_RUNTIME_DATABASE_ROLE` are for the API's identity, membership, session, data-source, and audit queries. The runtime role must be non-owner, non-superuser, and not `BYPASSRLS`.
- `ANALYTICS_DATABASE_URL` and `ANALYTICS_RUNTIME_DATABASE_ROLE` are for read-only query execution. The runtime login must be `NOINHERIT`; demo and tenant reader roles are entered with transaction-local `SET ROLE`.
- `APPLICATION_ADMIN_DATABASE_URL` is used by Alembic and controlled application-database administration.
- `ANALYTICS_DATABASE_ADMIN_URL` is used by tenant schema and reader-role provisioning.
- Docker Compose maps only runtime URLs and application settings into the API. It does not use `.env` as a container `env_file`, so admin connection strings are not forwarded.
- Auth account/token lookups set the transaction-local `app.auth_lookup` flag only for the lookup statement; the user ID context is then set for subsequent row operations.

The current local PostgreSQL cluster has the Olist tables in `olist_db`; the API must not use that database's cluster-admin login. Provisioning roles and databases is an operator action and must be verified before switching the running API. The Compose API port is bound to loopback for local development.

## SQL execution boundary

Generated SQL must be unqualified `SELECT` or `WITH ... SELECT` SQL. The validator rejects writes, schema-qualified names, stacked statements, `information_schema`, `pg_catalog`, role changes, and dangerous functions.

For a tenant schema data source, the executor sets the transaction-local role and search path. The SQL execution role must grant `SELECT` only on that tenant's views/tables.

## Semantic cache

Cache entries are scoped by company, data source, schema version, chart preference, normalized question identity, and cache format version. Cache points include tenant IDs, version, created/expiry timestamps, SQL, rows, final answer, and chart fields as applicable.

The default TTL is `SEMANTIC_CACHE_TTL_HOURS=24`. Expired entries are not returned and are deleted on lookup. Cache invalidation is limited to the current company and data source.

## Remaining deployment items

Database owner/superuser connections bypass RLS by privilege. The local Docker setup now uses separate application and analytics databases with non-owner runtime roles, and the API container does not receive admin URLs. Local deployed API checks verified the role matrix, two-company data and cache isolation, scoped cache invalidation, and auth workflows. Staging and production still need equivalent role/database provisioning and deployed verification. External customer database connectors and their onboarding controls remain a product/architecture decision tracked by PR-027.
