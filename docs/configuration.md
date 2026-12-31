# Environment Configuration

`app/core/config.py` is the application settings source of truth. Settings read `.env` and process environment variables; empty values are ignored, so an empty optional URL does not replace a configured runtime URL. Docker Compose reads `.env` for interpolation and passes an explicit subset into the API container. The root `.env.example` contains only safe PR-004 local defaults, not a complete environment manifest. Add local variables directly to the ignored `.env`; use the hosting or CI secret store for deployed environments.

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
| `ANALYTICS_DATABASE_URL` | Required by staging/production and Docker API startup | None | Analytics database runtime URL | `app/main.py`, `app/core/database.py` |
| `ANALYTICS_RUNTIME_DATABASE_ROLE` | Required by staging/production and Docker API startup | None | Expected username for the analytics runtime URL | `app/main.py`, `app/core/database.py` |
| `ANALYTICS_DATABASE_ADMIN_URL` | Required for analytics provisioning/admin operations | None | Privileged analytics database URL; do not pass it to the API container | `app/core/config.py`, `app/scripts/provision_tenant.py` |
| `GROQ_API_KEY` | Application startup in every environment | None; required setting | Groq API credential | `app/core/config.py`, `app/core/llm.py` |
| `GROQ_MODEL` | Optional | `openai/gpt-oss-20b` | Groq-compatible model identifier | `app/core/config.py`, `app/core/llm.py` |
| `E2B_API_KEY` | Application startup in every environment | None; required setting | E2B sandbox credential | `app/core/config.py`, `app/tools/chart_generator.py` |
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

Positive constraints exist for numeric settings, but upper bounds for pool size, token lifetimes, cache lifetime, query timeout, and row count are not defined in code. Product/operations must select and validate these caps before production sizing; this document does not invent launch or load targets.

The Redis limiter uses atomic sliding windows and HMAC-derived identifiers. Login lockout begins after five invalid credentials, then increases to five and fifteen minutes after ten and twenty failures within the one-hour failure window. These are current code defaults, not customer-configurable settings. Readiness reports Redis as a dependency; health endpoints bypass the global request limiter so they remain usable during backend outages.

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
