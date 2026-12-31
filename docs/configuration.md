# Environment Configuration

`app/core/config.py` is the application settings source of truth. Settings read `.env` and process environment variables; empty values are ignored, so an empty optional URL does not replace a configured runtime URL. Docker Compose reads `.env` for interpolation and passes an explicit subset into the API container. There is no `.env.example`; add local variables directly to the ignored `.env` and use the hosting or CI secret store for deployed environments.

## Application settings

| Variable | Required when | Default | Purpose | Used in |
|---|---|---|---|---|
| `PROJECT_NAME` | Optional | `Merchant Intelligence Copilot` | API title and startup log name | `app/core/config.py`, `app/main.py` |
| `APP_ENV` | Optional locally; set to `staging`/`production` for those deployments | `local` | Auth environment behavior and startup safety checks | `app/core/config.py`, `app/main.py`, `app/auth/service.py` |
| `ENVIRONMENT` | Optional locally; set for deployment runtime | `local` | Runtime environment, Docker host handling, and startup safety checks | `app/core/config.py`, `app/main.py`, `app/api/routes.py` |
| `LOG_LEVEL` | Optional | `INFO` | Logging verbosity | `app/core/config.py`, `app/main.py` |
| `APPLICATION_DATABASE_URL` | Optional legacy fallback when the application runtime URL is absent | None | Legacy application-only database URL | `app/core/config.py` |
| `APPLICATION_RUNTIME_DATABASE_URL` | Required by staging/production and Docker API startup | None | Application database URL for runtime identity, membership, sessions, and audit operations | `app/core/config.py`, `app/main.py`, `app/core/application_database.py` |
| `APPLICATION_RUNTIME_DATABASE_ROLE` | Required by staging/production and Docker API startup | None | Expected username for the application runtime URL | `app/main.py`, `app/core/application_database.py` |
| `APPLICATION_ADMIN_DATABASE_URL` | Required for Alembic and application-database admin operations | None | Privileged application database URL; do not pass it to the API container | `alembic/env.py`, `app/core/config.py` |
| `APPLICATION_RESTORE_DATABASE_URL` | Optional; required only to restore an application backup | None | Admin connection to a pre-created, empty application restore target distinct from the backup source; do not pass it to the API container | `app/core/config.py`, `app/scripts/database_backup.py` |
| `ANALYTICS_DATABASE_URL` | Required by staging/production and Docker API startup | None | Analytics database runtime URL | `app/main.py`, `app/core/database.py` |
| `ANALYTICS_RUNTIME_DATABASE_ROLE` | Required by staging/production and Docker API startup | None | Expected username for the analytics runtime URL | `app/main.py`, `app/core/database.py` |
| `ANALYTICS_DATABASE_ADMIN_URL` | Required for analytics provisioning/admin operations | None | Privileged analytics database URL; do not pass it to the API container | `app/core/config.py`, `app/scripts/provision_tenant.py` |
| `ANALYTICS_RESTORE_DATABASE_URL` | Optional; required only to restore an analytics backup | None | Admin connection to a pre-created, empty analytics restore target distinct from the backup source; do not pass it to the API container | `app/core/config.py`, `app/scripts/database_backup.py` |
| `MIGRATION_TIMEOUT_SECONDS` | Optional; used by the one-off migration runner | `600` (maximum `3600`) | Hard timeout for the Alembic subprocess; migration failure blocks local API rollout | `app/core/config.py`, `app/scripts/migrate.py` |
| `SEED_PROFILE` | Optional; must be explicitly selected for local/test seeding | `disabled` | Enables only `demo` or `test` Olist seed runs; application environments outside local/test are rejected | `app/core/config.py`, `app/scripts/seed_db.py` |
| `ALLOW_DESTRUCTIVE_SEED_RESET` | Set to `true` only for an intended synthetic-data reset | `false` | First of two reset guards; the CLI also requires both `--reset` and `--confirm-reset` | `app/core/config.py`, `app/scripts/seed_db.py` |
| `BACKUP_DIR` | Optional; local operator tooling only | `~/.merchant-intelligence-copilot/backups` | Destination for private logical backups; repository paths are rejected | `app/core/config.py`, `app/scripts/database_backup.py` |
| `GROQ_API_KEY` | Required when Groq is the active or fallback provider; staging/production startup validates it | None | Groq API credential | `app/core/config.py`, `app/core/llm.py`, `app/main.py` |
| `GROQ_MODEL` | Optional | `openai/gpt-oss-20b` | Groq-compatible model identifier | `app/core/config.py`, `app/core/llm.py` |
| `E2B_API_KEY` | Required when `CHART_GENERATION_MODE=e2b`; staging/production startup validates it | None | E2B sandbox credential | `app/core/config.py`, `app/tools/chart_generator.py`, `app/main.py` |
| `QDRANT_URL` | Optional | `http://localhost:6333` | Qdrant service URL | `app/core/config.py`, `app/tools/semantic_cache.py` |
| `DB_POOL_SIZE` | Optional; must be positive | `10` | SQLAlchemy connection pool size | `app/core/config.py`, `app/core/database.py` |
| `DB_MAX_OVERFLOW` | Optional; must be non-negative | `20` | Additional SQLAlchemy connections above pool size | `app/core/config.py`, `app/core/database.py` |
| `AUTH_REGISTRATION_ENABLED` | Must be explicitly set in staging/production | `None` (local behavior applies) | Enables account registration | `app/core/config.py`, `app/main.py`, `app/auth/routes.py` |
| `AUTH_REQUIRE_EMAIL_VERIFICATION` | Optional | `true` | Requires verified email for account access | `app/core/config.py`, `app/auth/service.py` |
| `AUTH_ACCESS_TOKEN_TTL_MINUTES` | Optional; must be positive | `15` | Access-token lifetime | `app/core/config.py`, `app/auth/service.py` |
| `AUTH_REFRESH_TOKEN_TTL_DAYS` | Optional; must be positive | `30` | Refresh-session lifetime | `app/core/config.py`, `app/auth/service.py` |
| `AUTH_SESSION_ABSOLUTE_TTL_DAYS` | Optional; must be positive | `30` | Maximum absolute session lifetime | `app/core/config.py`, `app/auth/service.py` |
| `AUTH_JWT_SECRET` | Must be explicitly secured in staging/production | Local-development placeholder | Signs authentication tokens; production startup rejects the local placeholder and secrets shorter than 32 characters | `app/core/config.py`, `app/main.py` |
| `AUTH_JWT_ISSUER` | Optional | `merchant-intelligence-copilot` | JWT issuer claim | `app/core/config.py`, `app/auth/service.py` |
| `AUTH_JWT_AUDIENCE` | Optional | `merchant-intelligence-copilot-api` | JWT audience claim | `app/core/config.py`, `app/auth/service.py` |
| `AUTH_COOKIE_SECURE` | Must be `true` in staging/production | Environment-derived | Controls the Secure attribute on auth cookies | `app/core/config.py`, `app/main.py`, `app/api/dependencies.py` |
| `AUTH_COOKIE_SAMESITE` | Optional | `lax` | SameSite attribute for auth cookies | `app/core/config.py`, `app/api/dependencies.py` |
| `AUTH_CORS_ALLOWED_ORIGINS` | Must contain explicit, non-local HTTPS origins in staging/production; `[]` is valid for API-only use | Localhost origins | Browser origins allowed by CORS | `app/core/config.py`, `app/main.py` |
| `ALLOWED_HOSTS` | Must contain explicit deployment hostnames in staging/production | `localhost,127.0.0.1,testserver,test` | Host header allowlist | `app/core/config.py`, `app/main.py` |
| `TRUSTED_PROXY_CIDRS` | Set only to actual ingress/proxy ranges when deployed behind a proxy; `/0` ranges are rejected | Empty; trusts no proxies | Trust boundary for forwarded client IP and protocol headers | `app/core/config.py`, `app/core/http_middleware.py` |
| `MAX_REQUEST_BODY_BYTES` | Optional; must be between 1 KiB and 10 MiB | `1048576` | Maximum streamed HTTP request body | `app/core/config.py`, `app/main.py`, `app/core/http_middleware.py` |
| `API_DOCS_ENABLED` | Must be `false` in staging/production | Application default: enabled only in local; Compose fallback: `false` | Enables `/docs`, `/redoc`, and `/openapi.json` | `app/core/config.py`, `app/main.py`, `docker-compose.yml` |
| `RATE_LIMIT_ENABLED` | Must be `true` in staging/production | `true` | Enables distributed HTTP, auth, user, company, and query limits | `app/core/config.py`, `app/main.py`, `app/core/rate_limit.py` |
| `RATE_LIMIT_FAIL_CLOSED` | Must be `true` in staging/production | `true` | Rejects protected requests when Redis is unavailable | `app/core/config.py`, `app/core/rate_limit.py`, `app/main.py` |
| `RATE_LIMIT_REDIS_URL` | Required Redis endpoint; staging/production requires `rediss://` | `redis://127.0.0.1:6379/0` | Shared atomic rate-limit and login-lockout storage | `app/core/config.py`, `app/core/rate_limit.py`, `docker-compose.yml` |
| `AUTH_ACTION_BASE_URL` | Must use HTTPS in staging/production | `http://localhost:8000/auth/action` | Base URL embedded in email action links | `app/core/config.py`, `app/main.py`, `app/auth/routes.py` |
| `EMAIL_PROVIDER` | Must be `resend` in staging/production | `console` | Selects email delivery adapter | `app/core/config.py`, `app/main.py`, `app/auth/routes.py` |
| `EMAIL_FROM` | Must be a verified sender in staging/production | `no-reply@example.local` | From address for auth emails | `app/core/config.py`, `app/auth/routes.py` |
| `EMAIL_FROM_NAME` | Optional | `Merchant Intelligence Copilot` | Display name for auth emails | `app/core/config.py`, `app/auth/routes.py` |
| `EMAIL_REPLY_TO` | Optional | None | Reply-To address for auth emails | `app/core/config.py`, `app/auth/routes.py` |
| `RESEND_API_KEY` | Required when using Resend; staging/production startup requires it | None | Resend API credential | `app/core/config.py`, `app/auth/routes.py` |
| `RESEND_TIMEOUT_SECONDS` | Optional; must be positive | `10.0` | HTTP timeout for Resend requests | `app/core/config.py`, `app/auth/routes.py` |
| `DEMO_DATA_SOURCE_ENABLED` | Must be `false` in staging/production | `true` | Enables demo data-source assignment for local registration | `app/core/config.py`, `app/main.py`, `app/auth/service.py` |
| `DEMO_ANALYTICS_ROLE` | Optional | `olist_demo_reader` | Database role used for demo analytics access | `app/core/config.py`, `app/tools/db_retriever.py` |
| `SEMANTIC_CACHE_TTL_HOURS` | Optional; must be positive | `24` | Semantic-cache expiration duration | `app/core/config.py`, `app/tools/semantic_cache.py` |
| `TENANT_QUERY_TIMEOUT_MS` | Optional; must be positive | `10000` | Tenant query execution timeout | `app/core/config.py`, `app/tools/db_retriever.py` |
| `TENANT_QUERY_MAX_ROWS` | Optional; must be positive | `500` | Maximum rows returned by tenant query execution | `app/core/config.py`, `app/tools/db_retriever.py` |

## AI provider, quota, chart, and cache settings

| Variable | Required when | Default | Purpose | Used in |
|---|---|---|---|---|
| `LLM_PROVIDER` | Required provider choice; staging/production must have the matching provider config | `groq` | Selects `groq` or `bedrock` | `app/core/config.py`, `app/core/llm.py`, `app/main.py` |
| `LLM_FALLBACK_ENABLED` | Optional; enable only after provider decision and tests | `false` | Enables transient-error fallback | `app/core/config.py`, `app/core/llm.py` |
| `LLM_FALLBACK_PROVIDER` | Required when fallback is enabled; must differ from primary provider | None | Selects the fallback provider | `app/core/config.py`, `app/core/llm.py`, `app/main.py` |
| `LLM_FALLBACK_ALLOW_REAL_COMPANY` | Product/operations approval required before enabling real-company fallback | `false` | Explicitly permits fallback for non-demo company data | `app/core/config.py`, `app/core/llm.py` |
| `BEDROCK_ENABLED` | Set to `true` only after Bedrock setup and explicit provider approval; not required for Groq | `false` | Explicitly enables the Bedrock adapter | `app/core/config.py`, `app/core/llm.py`, `app/main.py`, `docker-compose.yml` |
| `BEDROCK_MODEL_ID` | Required only when Bedrock is enabled as the active or enabled fallback provider | None | Bedrock model or inference-profile identifier | `app/core/config.py`, `app/core/llm.py`, `app/main.py` |
| `AWS_REGION` | Required only when Bedrock is enabled as the active or enabled fallback provider | None | Region for the Bedrock Runtime client | `app/core/config.py`, `app/core/llm.py`, `app/main.py` |
| `QUERY_DEADLINE_SECONDS` | Optional; must be positive and at most 300 | `60` | Overall agent query deadline | `app/core/config.py`, `app/agent/graph.py` |
| `LLM_REQUEST_TIMEOUT_SECONDS` | Optional; must be positive and at most 120 | `15` | Per-provider request timeout | `app/core/config.py`, `app/core/llm.py` |
| `LLM_MAX_RETRIES` | Optional; 0–3 | `2` | Bounded retries for transient provider errors | `app/core/config.py`, `app/core/llm.py` |
| `LLM_MAX_INPUT_TOKENS` | Optional; must be positive and at most 32768 | `8192` | Input token cap per provider call | `app/core/config.py`, `app/core/llm.py` |
| `LLM_MAX_OUTPUT_TOKENS` | Optional; must be positive and at most 8192 | `2048` | Output token cap per provider call | `app/core/config.py`, `app/core/llm.py` |
| `LLM_COMPANY_RPM_LIMIT` | Optional; choose limits based on product and provider quotas | `60` | Per-company requests per minute | `app/core/config.py`, `app/core/llm_quota.py` |
| `LLM_COMPANY_TPM_LIMIT` | Optional; choose limits based on product and provider quotas | `30000` | Per-company in-flight/recent token budget | `app/core/config.py`, `app/core/llm_quota.py` |
| `LLM_COMPANY_DAILY_TOKEN_LIMIT` | Optional; choose a limit before customer use | `200000` | Per-company daily token budget | `app/core/config.py`, `app/core/llm_quota.py` |
| `LLM_COMPANY_MONTHLY_COST_LIMIT_USD` | Must be explicitly positive in staging/production | `0` | Per-company monthly cost ceiling in USD | `app/core/config.py`, `app/core/llm_quota.py`, `app/main.py` |
| `LLM_COMPANY_CONCURRENCY_LIMIT` | Optional; choose limits based on product and provider quotas | `2` | Per-company concurrent provider calls | `app/core/config.py`, `app/core/llm_quota.py` |
| `LLM_GROQ_INPUT_USD_PER_MILLION` / `LLM_GROQ_OUTPUT_USD_PER_MILLION` | Both must be positive when Groq is active or enabled as fallback in staging/production | `0` / `0` | Configured Groq input/output prices used for budget accounting | `app/core/config.py`, `app/core/llm.py`, `app/core/llm_quota.py`, `app/main.py` |
| `LLM_BEDROCK_INPUT_USD_PER_MILLION` / `LLM_BEDROCK_OUTPUT_USD_PER_MILLION` | Both must be positive when Bedrock is active or enabled as fallback in staging/production | `0` / `0` | Configured Bedrock input/output prices used for budget accounting | `app/core/config.py`, `app/core/llm.py`, `app/core/llm_quota.py`, `app/main.py` |
| `LLM_LEDGER_FAIL_CLOSED` | Must remain `true` in staging/production | `true` | Rejects provider calls when the usage ledger cannot be written | `app/core/config.py`, `app/core/llm.py`, `app/main.py` |
| `E2B_TIMEOUT_SECONDS` | Optional; must be positive and at most 120 | `30` | E2B sandbox request/execution timeout | `app/core/config.py`, `app/tools/chart_generator.py` |
| `E2B_TERMINATION_TIMEOUT_SECONDS` | Optional; must be positive and at most 30 | `5` | Bounded sandbox termination timeout | `app/core/config.py`, `app/tools/chart_generator.py` |
| `CHART_GENERATION_MODE` | Optional; choose `e2b` or `disabled` | `e2b` | Enables E2B chart execution or disables chart generation | `app/core/config.py`, `app/tools/chart_generator.py`, `app/main.py` |
| `QDRANT_TIMEOUT_SECONDS` | Optional; must be positive and at most 30 | `3` | Maximum duration for Qdrant operations | `app/core/config.py`, `app/tools/semantic_cache.py` |
| `EMBEDDING_TIMEOUT_SECONDS` | Optional; must be positive and at most 60 | `15` | Maximum duration for local embedding generation | `app/core/config.py`, `app/tools/semantic_cache.py` |
| `CACHE_LOOKUP_FAIL_OPEN` | Optional; explicitly choose availability versus cache dependency behavior | `true` | Serves without cache on lookup failure when true | `app/core/config.py`, `app/tools/semantic_cache.py` |
| `CACHE_STORE_FAIL_OPEN` | Optional; explicitly choose availability versus cache dependency behavior | `true` | Continues after cache-store failure when true | `app/core/config.py`, `app/tools/semantic_cache.py` |

Groq is the only active local LLM provider. AWS Bedrock setup is deferred until after local testing: do not create an AWS account/IAM setup for PR-005 local acceptance, add AWS access keys, or call live Bedrock. `BEDROCK_ENABLED=false` by default, and choosing Bedrock while it is disabled fails with `provider_configuration_error`; there is no silent switch between Groq and Bedrock. An existing `BEDROCK_MODEL_ID` or `AWS_REGION` value is optional while Groq is active and Bedrock is disabled.

The provider-neutral adapter interface being ready is not the same as Bedrock being configured. Before staging uses real-company data, explicitly approve Groq for that data or complete and approve Bedrock setup. Bedrock fallback remains disabled until setup and approval are complete. `.env.example` is not used and must not be recreated; add new local keys directly to the ignored `.env` and document their names here, without copying values.

Quota and pricing defaults are local-development defaults, not approved production limits or provider price commitments. Staging/production startup requires a positive monthly ceiling and positive input/output prices for the active provider and any enabled fallback. Bedrock uses the AWS SDK default credential chain after it is configured; no Bedrock API key setting is used. Provider/model, Region, prices, fallback policy, and company quota values require environment-specific approval and verification.

Positive constraints exist for numeric settings, but upper bounds for pool size, token lifetimes, cache lifetime, query timeout, and row count are not defined in code. Product/operations must select and validate these caps before production sizing; this document does not invent launch or load targets.

The Redis limiter uses atomic sliding windows and HMAC-derived identifiers. Login lockout begins after five invalid credentials, then increases to five and fifteen minutes after ten and twenty failures within the one-hour failure window. These are current code defaults, not customer-configurable settings. Readiness reports Redis as a dependency; health endpoints bypass the global request limiter so they remain usable during backend outages.

Application migrations run through the one-off advisory-lock/timeout runner before the local API rollout; API startup does not run migrations. Application Alembic schema and the versioned local/demo Olist schema are intentionally separate. Logical backup/restore commands, empty-target and checksum guards, recovery checks, backup cleanup, and required operator decisions are documented in [docs/database-operations.md](database-operations.md). Backup manifests contain revision/schema version, table counts, RLS/policy and grant status, tool version, size, and checksum, but no connection URL or database name. Backup files contain database contents and must be protected as sensitive data.

## Local Docker service settings

These are consumed by Docker Compose and are not application settings. Compose requires all five values to be present; use local-only credentials and do not reuse them outside local development.

| Variable | Required when | Default | Purpose | Used in |
|---|---|---|---|---|
| `POSTGRES_USER` | Local Compose | No Compose fallback | Local PostgreSQL bootstrap user | `docker-compose.yml` |
| `POSTGRES_PASSWORD` | Local Compose | No Compose fallback | Local PostgreSQL bootstrap password | `docker-compose.yml` |
| `POSTGRES_DB` | Local Compose | No Compose fallback | Local PostgreSQL database name and health check | `docker-compose.yml` |
| `PGADMIN_DEFAULT_EMAIL` | Local Compose | No Compose fallback | Local pgAdmin initial account | `docker-compose.yml` |
| `PGADMIN_DEFAULT_PASSWORD` | Local Compose | No Compose fallback | Local pgAdmin initial password | `docker-compose.yml` |

## Repository-specific notes

- `GCP_PROJECT_ID` was present in the existing local `.env` during this configuration review, but no application, Compose, script, test, or workflow consumer was found. It is not required by this repository's current code.
- No `USESEND_*` variable is referenced by the repository. Email delivery is configured through `EMAIL_PROVIDER` and the Resend settings above.
- Add needed local keys directly to `.env` and preserve existing entries. Empty optional values are ignored; Compose requires non-empty local PostgreSQL and pgAdmin credentials before the stack starts.
- GitHub workflows do not consume the local `.env` file. Configure deployment secrets in the hosting/CI secret store rather than committing them.
