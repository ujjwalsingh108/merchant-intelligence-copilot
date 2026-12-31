# Merchant Intelligence Copilot

Merchant Intelligence Copilot is a FastAPI application that turns natural-language merchant questions into PostgreSQL queries for an Olist e-commerce database, executes them through read-only database guardrails, optionally creates a chart in an E2B sandbox, and returns an LLM-generated answer. The implementation also caches successful query results in Qdrant using a local FastEmbed embedding model.

## Authentication setup

Local authentication uses email/password registration, console-email verification, HTTP-only access/refresh cookies, and optional Bearer access tokens. Add the required local settings directly to the ignored `.env`, set `APP_ENV=local` and `EMAIL_PROVIDER=console`, configure `APPLICATION_ADMIN_DATABASE_URL` for the local application database, then run `make migrate` before starting with `make run`. For real delivery, merge `EMAIL_PROVIDER=resend`, `RESEND_API_KEY`, and `EMAIL_FROM` into the existing `.env`; `EMAIL_FROM` must use a verified Resend sending domain. See [docs/auth.md](docs/auth.md) for local setup, cookies/CSRF, Resend configuration, and known limitations.

PR-003 tenant isolation architecture, including active-company selection, data sources, SQL role/search-path behavior, RLS migration, and semantic-cache scoping, is documented in [docs/tenant-isolation.md](docs/tenant-isolation.md).

Docker Compose passes explicit runtime settings to the API; migration and tenant-provisioning admin URLs are intentionally not passed to that container. Configure separate application and analytics runtime URLs and roles before starting the API. Alembic uses `APPLICATION_ADMIN_DATABASE_URL`; tenant provisioning uses `ANALYTICS_DATABASE_ADMIN_URL` plus the application admin URL to register the data source.

Application Alembic migrations and the local/demo Olist schema are separate. Use the guarded migration, seed, and logical backup/restore procedures in [docs/database-operations.md](docs/database-operations.md); the local deployment command runs migrations before starting or rebuilding the API.

## 1. Objective

- **Problem solved:** Reduce the need for custom SQL or static dashboards when a merchant wants to analyze orders, customers, products, sellers, payments, reviews, and freight.
- **Who uses it:** Implemented as an API for developers or BI users; no browser UI or end-user frontend is present.
- **Core capabilities:**
  - Validate natural-language query requests.
  - Semantically cache complete query outcomes.
  - Generate PostgreSQL `SELECT` or `WITH` statements from a schema dictionary.
  - Retry SQL generation after read-only execution failures.
  - Execute SQL with a read-only transaction, statement timeout, row limit, and PII masking.
  - Generate matplotlib code and execute it in an E2B sandbox.
  - Synthesize a concise answer from the returned rows.
  - Expose database health and application environment through a health endpoint.
- **What it explicitly does not do:** It does not include a queue or worker system, a browser frontend, or a production-ready evaluation runner. Authentication, company authorization/tenant isolation, and Redis-backed rate limits exist, but this API is not yet a production launch claim.

## 2. Tech Stack

| Layer | Technology | Verified from file |
|---|---|---|
| Language | Python 3.10+ declared by Poetry; Docker runtime uses Python 3.11 | [pyproject.toml](pyproject.toml), [Dockerfile](Dockerfile) |
| API | FastAPI, Uvicorn | [pyproject.toml](pyproject.toml), [app/main.py](app/main.py) |
| Workflow | LangGraph `StateGraph` | [app/agent/graph.py](app/agent/graph.py) |
| LLM | Provider-neutral call layer; Groq is active locally, while the Bedrock adapter is disabled pending post-local setup and approval | [app/core/llm.py](app/core/llm.py), [app/core/config.py](app/core/config.py) |
| Embeddings | FastEmbed local `TextEmbedding` wrapper | [app/tools/semantic_cache.py](app/tools/semantic_cache.py) |
| Vector cache | Qdrant Async client | [app/tools/semantic_cache.py](app/tools/semantic_cache.py), [docker-compose.yml](docker-compose.yml) |
| Database | PostgreSQL | [app/data/olist_schema.sql](app/data/olist_schema.sql), [docker-compose.yml](docker-compose.yml) |
| Database access | SQLAlchemy async/sync engines, asyncpg and psycopg2 | [app/core/database.py](app/core/database.py), [pyproject.toml](pyproject.toml) |
| Chart execution | E2B code interpreter and matplotlib | [app/tools/chart_generator.py](app/tools/chart_generator.py) |
| Rate limiting | Redis-backed atomic sliding windows and login lockout | [app/core/rate_limit.py](app/core/rate_limit.py), [docker-compose.yml](docker-compose.yml) |
| Data ingestion | pandas and SQLAlchemy | [app/scripts/seed_db.py](app/scripts/seed_db.py) |
| Testing | pytest, pytest-asyncio, HTTPX | [pyproject.toml](pyproject.toml), [app/tests/](app/tests/) |
| Lint and types | Ruff and mypy | [pyproject.toml](pyproject.toml), [Makefile](Makefile) |
| Containerization | Docker multi-stage image and Docker Compose | [Dockerfile](Dockerfile), [docker-compose.yml](docker-compose.yml) |
| Infrastructure as code | Terraform files, currently placeholders | [app/infra/main.tf](app/infra/main.tf), [app/infra/backend.tf](app/infra/backend.tf) |
| CI/CD | GitHub Actions workflow files, currently placeholders | [.github/workflows/ci.yml](.github/workflows/ci.yml), [.github/workflows/deploy.yml](.github/workflows/deploy.yml) |

Queue and cache technologies other than the Qdrant semantic cache are **not present in this codebase**.

## 3. High-Level Architecture

```mermaid
flowchart LR
    Client[API client] --> Main[app.main FastAPI]
    Main --> Routes[app.api.routes]
    Routes --> Cache[app.tools.semantic_cache]
    Cache --> Qdrant[Qdrant]
    Routes --> Graph[app.agent.graph]
    Graph --> Nodes[app.agent.nodes]
    Nodes --> SQLGen[app.tools.sql_generator]
    SQLGen --> LLM[Provider-neutral app.core.llm]
    LLM --> Groq[Groq]
    LLM -. disabled until setup and approval .-> Bedrock[AWS Bedrock]
    Nodes --> LLM
    Nodes --> DB[app.tools.db_retriever]
    DB --> Postgres[PostgreSQL]
    Nodes --> Charts[app.tools.chart_generator]
    Charts --> E2B[E2B Sandbox]
    Nodes --> Cache
    Routes --> Schema[app.api.schemas]
    Config[app.core.config] --> Main
    Config --> Graph
    Config --> DB
    Config --> Charts
    Config --> Cache
```

## 4. Repository Map

```text
.
├── app/                         # Python application package
│   ├── main.py                  # FastAPI app creation and lifespan
│   ├── auth/                    # Identity, sessions, auth routes, and company memberships
│   ├── agent/                   # LangGraph workflow, nodes, state, prompt constants
│   ├── api/                     # Routes and Pydantic API request/response schemas
│   ├── core/                    # Settings, database engine, LLM factory, JSON logging
│   ├── data/                    # Olist DDL, raw CSVs, sample queries, generated schema dictionary
│   │   └── raw/                 # Source CSV files loaded by the seed script
│   ├── evals/                   # Evaluation placeholder and golden-data file
│   ├── infra/                   # Placeholder Terraform infrastructure configuration
│   ├── schemas/                 # Additional Pydantic model placeholder module
│   ├── scripts/                 # Database seeding, schema export, and sandbox scripts
│   └── tools/                   # SQL, chart, database, cache, and code-executor modules
├── app/tests/                   # Unit and async integration-style pytest tests
├── .github/workflows/           # CI and deployment workflow placeholders
├── Dockerfile                   # Multi-stage API container build
├── docker-compose.yml           # Local PostgreSQL, pgAdmin, Qdrant, Redis, and API services
├── Makefile                     # Verified shortcut commands
├── pyproject.toml               # Package metadata, dependencies, pytest, Ruff, and mypy settings
├── .env                         # Local environment values; excluded from version control by .gitignore
├── .venv/                       # Local virtual environment; generated/vendor folder, ignored
├── notes.md                     # Existing project planning notes
└── README.md                    # This repository guide
```

## 5. How Files and Folders Are Linked

| Folder or Key File | Responsibility | Imports From | Used By | Side Effects |
|---|---|---|---|---|
| [app/main.py](app/main.py) | Creates FastAPI app, configures CORS, security middleware, Redis limiter, and lifespan | API/auth routers, settings, database, logging, Redis limiter | Uvicorn/Docker command and tests | Engine and Redis disposal on shutdown |
| [app/api/routes.py](app/api/routes.py) | Registers health, company, audit, and query endpoints | Agent graph, API schemas, tenant dependencies, database health, semantic cache | FastAPI app | Qdrant reads/writes, LLM/DB/chart calls through graph, HTTP errors |
| [app/auth/routes.py](app/auth/routes.py) | Registers account, session, and company-switch auth endpoints | Auth service, models, verified-principal dependency, Redis rate-limit service | FastAPI app | Auth state changes, email actions, audit records |
| [app/api/schemas.py](app/api/schemas.py) | Pydantic validation and response models | Pydantic | API routes | None |
| [app/api/dependencies.py](app/api/dependencies.py) | Authenticates principals, resolves tenant context, checks roles/permissions, and validates CSRF | Auth models, application DB, config, rate-limit service | Protected API/auth routes | Database lookups and request rejection |
| [app/schemas/api_models.py](app/schemas/api_models.py) | Placeholder comment only | None | Not used | None |
| [app/core/config.py](app/core/config.py) | Loads and validates settings from environment/.env | Pydantic settings | Main, database, LLM, tools, scripts | Reads local environment |
| [app/core/database.py](app/core/database.py) | Creates the async SQLAlchemy engine and health check | Settings and logging | Main, SQL retriever | Database connections |
| [app/core/llm.py](app/core/llm.py) | Provider adapters, bounded calls, fallback policy, and usage-ledger writes | Settings and application DB session | SQL, chart, synthesis modules | External LLM API calls and usage-ledger writes |
| [app/core/logging.py](app/core/logging.py) | Configures JSON stdout logging | Python logging | Main and application modules | Writes log records to stdout |
| [app/agent/graph.py](app/agent/graph.py) | Builds and compiles the LangGraph state machine | Agent nodes and state | API route | Invokes tools through nodes |
| [app/agent/state.py](app/agent/state.py) | Defines `AgentState` keys | Typing | Graph and nodes | None |
| [app/agent/nodes.py](app/agent/nodes.py) | Executes graph stages and retry/routing decisions | LLM, SQL, DB, chart tools, state | Graph | DB, LLM, and sandbox calls |
| [app/agent/prompts.py](app/agent/prompts.py) | Placeholder comment only | None | Not used | None |
| [app/tools/sql_generator.py](app/tools/sql_generator.py) | Loads the schema dictionary and generates SQL | LLM factory and SQL validation | Agent nodes | External LLM call |
| [app/tools/db_retriever.py](app/tools/db_retriever.py) | Validates and executes read-only SQL | Database engine and logging | SQL generator and agent nodes | PostgreSQL reads |
| [app/tools/chart_generator.py](app/tools/chart_generator.py) | Generates matplotlib code and runs it through E2B | Settings, LLM, logging | Agent nodes | External LLM and E2B API calls |
| [app/tools/semantic_cache.py](app/tools/semantic_cache.py) | Embeds questions and stores/looks up query payloads | Settings, Qdrant, FastEmbed | API routes | Qdrant collection and point writes/reads |
| [app/tools/code_executor.py](app/tools/code_executor.py) | Placeholder comment only | None | Not used | None |
| [app/scripts/seed_db.py](app/scripts/seed_db.py) | Applies guarded Olist schema or loads raw CSV files | Settings, logging, schema SQL | Explicit local/demo/test CLI only | PostgreSQL writes; reset requires two explicit guards |
| [app/scripts/migrate.py](app/scripts/migrate.py) | Runs Alembic with a PostgreSQL advisory lock and timeout | Settings, Alembic | One-off CLI or local deployment | Application database schema changes |
| [app/scripts/database_backup.py](app/scripts/database_backup.py) | Creates checksummed logical backups and verifies restore | Settings, PostgreSQL client tools | Operator CLI only | Reads source; restores only into a distinct, empty target |
| [app/scripts/deploy_local.py](app/scripts/deploy_local.py) | Blocks local API rollout unless migrations succeed | Migration runner, Docker Compose | `make up` / `make deploy-local` | Rebuilds/starts the API service |
| [app/scripts/export_schema.py](app/scripts/export_schema.py) | Inspects PostgreSQL and writes the schema dictionary | Settings, logging | Developer/CLI only | PostgreSQL reads and markdown file write |
| [app/scripts/test_sandbox.py](app/scripts/test_sandbox.py) | Placeholder comment only | None | Not used | None |
| [app/data/](app/data/) | DDL, data dictionary, sample data, and seed CSVs | Seed/export scripts | SQL generator and seed/export scripts | File reads; seed script database writes |
| [app/tests/](app/tests/) | Unit/API tests plus disposable PostgreSQL migration/backup/restore drill | Application modules and isolated PostgreSQL test container | pytest | Mocked providers; PostgreSQL mutations only in disposable test DBs |
| [app/infra/](app/infra/) | Placeholder Terraform declarations | Not implemented | Terraform if manually configured | Not implemented |
| [.github/workflows/](.github/workflows/) | Placeholder CI/CD workflow comments | None | GitHub Actions if configured | Not implemented |

The implemented structure is a small two-directional layer: FastAPI routes orchestrate agent/tool modules, while shared `app/core/` modules provide settings, database access, LLM construction, and logging. Tool modules do not call the API layer. The agent nodes import tools directly; there is no dependency-injection container or formal repository/service interface.

## 6. Entry Points and Boot Sequence

1. [Dockerfile](Dockerfile) or [Makefile](Makefile) starts Uvicorn against `app.main:app`.
2. [app/main.py](app/main.py) imports settings and database engines, creates the FastAPI app, installs security/CORS/host/body/rate-limit middleware, and includes API and auth routers.
3. [app/core/config.py](app/core/config.py) loads settings from `.env` and the process environment.
4. [app/core/database.py](app/core/database.py) constructs the SQLAlchemy async engine.
5. [app/core/logging.py](app/core/logging.py) replaces root logging with JSON stdout logs during lifespan startup.
6. [app/api/routes.py](app/api/routes.py) registers the health and query routes.
7. [app/agent/graph.py](app/agent/graph.py) constructs the LangGraph workflow at import time.
8. Route execution imports the cached `copilot_graph`; no worker, queue, cron, or separate agent registry is present.

Developer/operator entry points include [app/scripts/seed_db.py](app/scripts/seed_db.py), [app/scripts/migrate.py](app/scripts/migrate.py), [app/scripts/database_backup.py](app/scripts/database_backup.py), and [app/scripts/export_schema.py](app/scripts/export_schema.py). They are not started automatically by FastAPI.

## 7. End-to-End Flows

### Flow 1: Natural-language query with cache miss

1. The client calls `POST /api/v1/query`; Pydantic in [app/api/schemas.py](app/api/schemas.py) requires 3–1000 characters, validates `needs_chart`, and bounds `max_retries` from 1–5.
2. [app/api/routes.py](app/api/routes.py) asks [app/tools/semantic_cache.py](app/tools/semantic_cache.py) for a similar question.
3. The cache creates/uses `merchant_query_cache` in Qdrant, embeds the question with FastEmbed, and applies a 0.92 cosine score threshold.
4. On a miss, [app/agent/graph.py](app/agent/graph.py) invokes [app/agent/nodes.py](app/agent/nodes.py) through `generate_sql -> execute_sql`.
5. [app/tools/sql_generator.py](app/tools/sql_generator.py) loads [app/data/schema_dictionary.md](app/data/schema_dictionary.md), prompts the configured provider through [app/core/llm.py](app/core/llm.py), extracts SQL, and calls the read-only validator.
6. [app/tools/db_retriever.py](app/tools/db_retriever.py) rejects unsafe statements, sets PostgreSQL read-only mode and statement timeout, fetches at most 501 rows, masks `customer_unique_id`, and returns at most 500 rows.
7. If execution fails and retries remain, the graph routes back to SQL generation with the database error; otherwise it routes to synthesis.
8. If charting is requested and rows exist, [app/tools/chart_generator.py](app/tools/chart_generator.py) asks the configured provider for matplotlib code and executes it in a bounded E2B sandbox, unless chart generation is disabled.
9. [app/agent/nodes.py](app/agent/nodes.py) builds a synthesis prompt from SQL, row metadata, chart status, and up to 25 rows, then calls the configured provider.
10. [app/api/routes.py](app/api/routes.py) stores non-error state in Qdrant and returns `QueryResponse`; unhandled agent exceptions become HTTP 500 with a fixed detail message.

### Flow 2: Health check

1. `GET /health/live` returns process liveness; `GET /health/ready` checks the application database, analytics database, and Redis limiter.
2. The readiness response reports `ok` or `degraded`; health paths bypass the global Redis request limiter so a Redis outage does not block health reporting.

### Flow 3: Database seeding

1. `make up` or `make deploy-local` runs [app/scripts/migrate.py](app/scripts/migrate.py) before the API container is built or started.
2. The application tables are managed only by Alembic; the Olist analytics database remains separate.
3. `python -m app.scripts.seed_db --profile demo --mode schema` applies the Olist DDL in its own transaction; it does not load CSVs.
4. `python -m app.scripts.seed_db --profile demo --mode data` loads CSVs parent-first and skips already populated tables.
5. Olist seeding requires local/test settings and a local PostgreSQL host. Reset additionally requires `ALLOW_DESTRUCTIVE_SEED_RESET=true` and both `--reset --confirm-reset`.

```mermaid
sequenceDiagram
    participant C as API client
    participant R as app.api.routes
    participant Q as app.tools.semantic_cache
    participant G as app.agent.graph
    participant N as app.agent.nodes
    participant S as app.tools.sql_generator
    participant D as app.tools.db_retriever
    participant P as PostgreSQL

    C->>R: POST /api/v1/query
    R->>R: Validate QueryRequest
    R->>Q: lookup(question, needs_chart)
    Q-->>R: cache miss
    R->>G: run_copilot
    G->>N: generate_sql
    N->>S: generate_sql
    S-->>N: validated SQL
    N->>D: execute_read_only_query
    D->>P: READ ONLY SELECT
    P-->>D: result rows
    D-->>N: QueryResult
    N-->>G: route to chart or synthesis
    G-->>R: AgentState
    R->>Q: store(question, state)
    R-->>C: QueryResponse
```

## 8. Core Modules Deep Dive

### `app/api`

- **Purpose:** HTTP boundary, request validation, route registration, and response formatting.
- **Key files:** [app/api/routes.py](app/api/routes.py) contains health, company, audit, and query endpoints; [app/auth/routes.py](app/auth/routes.py) contains auth endpoints; [app/api/schemas.py](app/api/schemas.py) defines query types; [app/api/dependencies.py](app/api/dependencies.py) enforces principal, tenant, permission, and CSRF checks.
- **Inputs/outputs:** JSON request bodies; Pydantic/HTTP JSON responses.
- **Depends on:** Agent graph, core settings/database/logging, semantic cache.
- **Depended on by:** FastAPI app and API tests.
- **Safe extension:** Add a route in the API or auth router, add matching Pydantic types in the appropriate schema module, and add an async pytest in [app/tests/](app/tests/). Reuse the tenant and permission dependencies for protected company routes.

### `app/agent`

- **Purpose:** Stateful LangGraph orchestration for SQL, execution, charting, retries, and answer synthesis.
- **Key files:** [app/agent/graph.py](app/agent/graph.py) registers nodes and edges; [app/agent/nodes.py](app/agent/nodes.py) implements stages; [app/agent/state.py](app/agent/state.py) defines state; [app/agent/prompts.py](app/agent/prompts.py) is a placeholder.
- **Inputs/outputs:** Question, chart preference, retry limit; `AgentState`.
- **Depends on:** Core LLM/logging and tool modules.
- **Depended on by:** API routes and agent tests.
- **Safe extension:** Add a node in [app/agent/nodes.py](app/agent/nodes.py), register it and its edges in [app/agent/graph.py](app/agent/graph.py), and add only the required keys to [app/agent/state.py](app/agent/state.py).

### `app/tools`

- **Purpose:** Concrete integrations and data operations used by the agent.
- **Key files:** [app/tools/sql_generator.py](app/tools/sql_generator.py), [app/tools/db_retriever.py](app/tools/db_retriever.py), [app/tools/chart_generator.py](app/tools/chart_generator.py), [app/tools/semantic_cache.py](app/tools/semantic_cache.py).
- **Inputs/outputs:** Questions/SQL/rows become SQL, `QueryResult`, chart images, or cache payloads.
- **Depends on:** Core settings/database/LLM/logging and external services.
- **Depended on by:** Agent nodes and API routes.
- **Safe extension:** Keep a tool independent of FastAPI routes, validate external inputs, return a typed result, and add focused tests.

### `app/core`

- **Purpose:** Shared process configuration, database lifecycle, LLM construction, and logging.
- **Key files:** [app/core/config.py](app/core/config.py), [app/core/database.py](app/core/database.py), [app/core/llm.py](app/core/llm.py), [app/core/logging.py](app/core/logging.py).
- **Inputs/outputs:** Environment variables and settings; engine/model/logger objects.
- **Depends on:** Third-party libraries only.
- **Depended on by:** Main, API, agent, tools, and scripts.
- **Safe extension:** Put cross-cutting configuration or resources here; do not import API routes or agent modules into core.

### `app/data` and `app/scripts`

- **Purpose:** Store source data and provide seeding/schema export operations.
- **Key files:** [app/data/olist_schema.sql](app/data/olist_schema.sql), [app/data/schema_dictionary.md](app/data/schema_dictionary.md), [app/scripts/seed_db.py](app/scripts/seed_db.py), [app/scripts/export_schema.py](app/scripts/export_schema.py).
- **Inputs/outputs:** Raw CSV files become PostgreSQL tables; live schema becomes markdown.
- **Depends on:** SQLAlchemy, pandas, settings, and logging.
- **Depended on by:** SQL generator and developers.
- **Safe extension:** Update the CSV map, DDL, and schema-dictionary export together when adding a table.

## 9. AI Layer

The AI layer is an implemented LangGraph workflow, not a multi-agent framework.

- **Agent/workflow:** [app/agent/graph.py](app/agent/graph.py) compiles `generate_sql`, `execute_sql`, `generate_chart`, and `synthesize`.
- **State:** [app/agent/state.py](app/agent/state.py) holds the question, SQL, retry count, rows, chart fields, and final answer.
- **Prompt locations:** SQL and chart prompts are defined in [app/tools/sql_generator.py](app/tools/sql_generator.py) and [app/tools/chart_generator.py](app/tools/chart_generator.py); synthesis prompt text is in [app/agent/nodes.py](app/agent/nodes.py). [app/agent/prompts.py](app/agent/prompts.py) is not used.
- **Model selection:** Groq is the only active local provider. The provider-neutral interface keeps a Bedrock adapter available for future setup, but `BEDROCK_ENABLED=false` disables it; Bedrock is not configured or called during local testing. Provider, timeout, retry, token, quota, cost, and fallback settings are documented in [docs/configuration.md](docs/configuration.md).
- **Context/memory:** The graph carries state for one invocation. There is no persistent conversational memory.
- **RAG/embeddings:** No retrieval-augmented schema search is implemented. The SQL generator injects the complete [app/data/schema_dictionary.md](app/data/schema_dictionary.md). Semantic cache embeddings use FastEmbed and Qdrant.
- **Tool calling:** LangGraph directly calls Python functions; it does not use a generic agent tool registry.
- **Add a workflow stage:** Modify [app/agent/state.py](app/agent/state.py), implement the stage in [app/agent/nodes.py](app/agent/nodes.py), register it in [app/agent/graph.py](app/agent/graph.py), and test it in [app/tests/test_agent.py](app/tests/test_agent.py).
- **Add a tool:** Implement it in [app/tools/](app/tools/), wire imports and invocation in [app/agent/nodes.py](app/agent/nodes.py), and add a test under [app/tests/](app/tests/).

## 10. Data Layer

PostgreSQL is the primary relational data store. The DDL is [app/data/olist_schema.sql](app/data/olist_schema.sql), and the seed script loads raw CSV data in parent-first order.

### Main entities and relationships

- `customers` has many `orders`.
- `orders` has many `order_items`, `order_payments`, and `order_reviews`.
- `order_items` references `orders`, `products`, and `sellers`.
- `products` uses `product_category_name` but the schema has no SQL foreign key to `product_category_name_translation`.
- `sellers` has many `order_items`.

The schema also defines analytical indexes on order timestamps/status/customer and item, payment, review foreign keys.

Qdrant collection `merchant_query_cache` is a vector cache. It is not a relational migration or source of truth. The collection stores question, SQL, row fields, chart fields, and final answer.

SQLAlchemy ORM models cover application identity, tenancy, audit, and AI usage data; Alembic migrations version application-database changes. The analytics Olist DDL is still managed by [app/scripts/seed_db.py](app/scripts/seed_db.py), which separates schema creation from CSV loading. Transactions are explicit in the seed and read-only query paths. `make seed-schema` and `make seed-data` are local operator shortcuts; both require explicit demo profile selection.

## 11. Auth, Tenancy, and Security Boundaries

- **Authentication:** Email/password lifecycle, JWT access tokens, rotating server-side refresh sessions, and session operations are implemented in [app/auth/routes.py](app/auth/routes.py) and [app/auth/service.py](app/auth/service.py).
- **Authorization/roles:** [app/api/dependencies.py](app/api/dependencies.py) enforces verified principals, active membership, and role permissions on protected routes.
- **Tenant or ownership checks:** Company context and tenant-scoped application/analytics access are implemented; full production provisioning and cross-company deployment verification remain required.
- **CORS and hosts:** Explicit `AUTH_CORS_ALLOWED_ORIGINS` and `ALLOWED_HOSTS` settings are used; wildcard origins are rejected by settings validation.
- **Abuse controls:** Redis-backed IP, auth/account, user, company, and query limits; progressive login lockout; body-size limit; request IDs; security headers; and trusted-proxy parsing are configured in [app/core/http_middleware.py](app/core/http_middleware.py) and [app/core/rate_limit.py](app/core/rate_limit.py).
- **Request validation:** Pydantic field constraints in [app/api/schemas.py](app/api/schemas.py).
- **SQL validation:** [app/tools/db_retriever.py](app/tools/db_retriever.py) only permits `SELECT`/`WITH`, blocks stacked statements and forbidden DML/DDL keywords, uses a read-only transaction, and sets a statement timeout.
- **PII:** `customer_unique_id` is masked in returned rows.
- **Chart isolation:** Generated Python is executed in E2B rather than in the API process.
- **Error format:** Route unhandled agent exceptions are converted to HTTP 500 with fixed detail text. Pydantic validation errors use FastAPI's standard 422 response.
- **Logging:** JSON stdout logs in [app/core/logging.py](app/core/logging.py); no secret-redaction function is implemented.

## 12. Configuration

The complete variable inventory, defaults, required environments, and consumers are in [docs/configuration.md](docs/configuration.md). Add local settings directly to the ignored `.env`; do not commit an environment sample file. Configure separate application and analytics runtime URLs and roles; no shared fallback URL is required. Docker Compose also requires local PostgreSQL and pgAdmin values from `.env`.

## 13. Local Setup and Run

### Prerequisites

- Python: Poetry declares `^3.10`; [Dockerfile](Dockerfile) uses Python 3.11-slim and mypy targets Python 3.11.
- Docker: Required for the complete Compose stack.
- PostgreSQL and Qdrant endpoints, Groq credentials, and `E2B_API_KEY` when chart mode is `e2b` are required as needed. AWS/Bedrock setup is deferred until after local testing; do not add AWS credentials, and Bedrock model/Region settings are not required for local Groq operation.

Before staging uses real-company data, explicitly approve Groq for that data or complete the Bedrock setup and provider approval. Bedrock fallback remains disabled until setup and approval are complete. `.env.example` is not used and must not be recreated; add new local variable names directly to the ignored `.env` and document names only in [docs/configuration.md](docs/configuration.md).

### Install

Poetry dependencies are declared in [pyproject.toml](pyproject.toml). A verified manifest install command is:

```bash
poetry install
```

Docker builds dependencies with `uv` in [Dockerfile](Dockerfile):

```bash
docker compose build
```

### Environment

Create or configure `.env` with the required settings in the Configuration table. Do not copy real values from an existing `.env` file.

### Services and guarded local deployment

```bash
docker compose up -d postgres qdrant redis
make deploy-local
```

The deploy command applies migrations first and does not start or rebuild the API if migration fails. It then builds/starts the API through Compose; no Docker volume is removed. `make up` uses the same guarded path. For a direct host run, `make run` also migrates first. Avoid starting the API with a direct unguarded `docker compose up api` before migrations.

### Database seed

Application migrations and the Olist demo schema/data are separate. Seeding defaults to disabled. From the repository root, explicitly apply the Olist DDL and then load CSVs:

```bash
make seed-schema
make seed-data
```

Reset is destructive and requires both an environment opt-in and a CLI confirmation:

```bash
ALLOW_DESTRUCTIVE_SEED_RESET=true python -m app.scripts.seed_db --profile demo --mode data --reset --confirm-reset
```

The seed script refuses non-local/test app environments and non-local PostgreSQL targets. The explicit reset command is for synthetic demo/test data only; never point it at customer data. See [docs/database-operations.md](docs/database-operations.md) for migration, backup, restore, and purge guidance.

Export the PostgreSQL schema dictionary with:

```bash
python app/scripts/export_schema.py
```

### Development run

```bash
make run
```

The Makefile runs Uvicorn on host `0.0.0.0`, port `8000`, with reload.

### Build

```bash
docker compose build
```

### Test and quality commands

```bash
make test
make lint
make typecheck
make check
```

Direct equivalents are `pytest -v`, `ruff check .`, `mypy app/`, and `pytest -v`.

## 14. Where to Change What

| Goal | Start Here | Also Touch | Test Here |
|---|---|---|---|
| Add an API route | [app/api/routes.py](app/api/routes.py) | [app/api/schemas.py](app/api/schemas.py), [app/main.py](app/main.py) if it needs a separate router | [app/tests/test_api.py](app/tests/test_api.py) |
| Change request validation | [app/api/schemas.py](app/api/schemas.py) | API route if returned fields change | [app/tests/test_api.py](app/tests/test_api.py) |
| Add a graph stage | [app/agent/nodes.py](app/agent/nodes.py) | [app/agent/state.py](app/agent/state.py), [app/agent/graph.py](app/agent/graph.py) | [app/tests/test_agent.py](app/tests/test_agent.py) |
| Add an SQL-safe tool | [app/tools/db_retriever.py](app/tools/db_retriever.py) | [app/tools/sql_generator.py](app/tools/sql_generator.py) and [app/agent/nodes.py](app/agent/nodes.py) if called by the workflow | [app/tests/test_sql_tools.py](app/tests/test_sql_tools.py) |
| Add a chart integration | [app/tools/chart_generator.py](app/tools/chart_generator.py) | [app/core/config.py](app/core/config.py), [app/agent/nodes.py](app/agent/nodes.py) | [app/tests/test_chart_tool.py](app/tests/test_chart_tool.py) |
| Change semantic caching | [app/tools/semantic_cache.py](app/tools/semantic_cache.py) | [app/api/routes.py](app/api/routes.py) | [app/tests/test_semantic_cache.py](app/tests/test_semantic_cache.py) |
| Add a database table | [app/data/olist_schema.sql](app/data/olist_schema.sql) | [app/scripts/seed_db.py](app/scripts/seed_db.py), [app/data/schema_dictionary.md](app/data/schema_dictionary.md) | [app/tests/test_ingestion.py](app/tests/test_ingestion.py) |
| Change database seed data | [app/scripts/seed_db.py](app/scripts/seed_db.py) | [app/data/raw/](app/data/raw/) | [app/tests/test_ingestion.py](app/tests/test_ingestion.py) |
| Change settings | [app/core/config.py](app/core/config.py) | Consumers of `settings`, local `.env` setup, Docker Compose if containerized | [app/tests/test_core.py](app/tests/test_core.py) |
| Change auth rules | Implemented auth and tenant dependencies | [app/auth/routes.py](app/auth/routes.py), [app/auth/service.py](app/auth/service.py), and [app/api/dependencies.py](app/api/dependencies.py) | Auth and rate-limit tests exist; production role/tenant verification remains |
| Change deployment | [Dockerfile](Dockerfile) or [docker-compose.yml](docker-compose.yml) | Workflow/Terraform files only after implementation | No deployment tests |

## 15. Testing and Code Conventions

### Test structure

- [app/tests/test_api.py](app/tests/test_api.py): health and query endpoints with ASGI transport and mocked dependencies.
- [app/tests/test_agent.py](app/tests/test_agent.py): LangGraph happy path, SQL self-healing, and retry limit.
- [app/tests/test_sql_tools.py](app/tests/test_sql_tools.py): SQL extraction/validation, PII masking, and read-only execution mocks.
- [app/tests/test_chart_tool.py](app/tests/test_chart_tool.py): chart code extraction and mocked E2B execution.
- [app/tests/test_semantic_cache.py](app/tests/test_semantic_cache.py): Qdrant lookup/store behavior with mocked clients.
- [app/tests/test_ingestion.py](app/tests/test_ingestion.py): schema, timestamps, deduplication, seed skips, and dictionary formatting.
- [app/tests/test_core.py](app/tests/test_core.py): settings URL conversion, logging, database health, and LLM construction.

Run all tests with `make test` or `pytest -v`.

### Conventions observed

- Python modules use snake_case files and functions, `AgentState` TypedDict, Pydantic models, dataclasses for tool results, and `app.*` absolute imports.
- Async network/database operations use `async def`; blocking pandas and E2B work is invoked through appropriate sync or thread boundaries.
- Tool functions use injected optional clients/engines/LLMs in tests.
- SQL and chart generated text is stripped and fenced-code markers are extracted.
- SQL execution rejects unsafe statements before database execution and uses read-only PostgreSQL transactions.
- Application logs use JSON records to stdout.
- Unexpected agent and tool exceptions are caught in their responsible modules and converted to state fields or logged fail-open behavior.
- Semantic cache lookup/store failures intentionally fail open.

## 16. Deployment

Docker deployment is implemented through [Dockerfile](Dockerfile) and [docker-compose.yml](docker-compose.yml). The container runs Uvicorn on port `8080` and can be supplied with `PORT`.

GitHub Actions CI/CD and Terraform files contain only comments/placeholders. Deployment config to GCP Cloud Run or AWS is not implemented. Terraform values and GitHub workflow behavior are not operational configuration.

## 17. Glossary

- **AgentState:** Typed dictionary passed through LangGraph nodes.
- **Copilot graph:** Compiled LangGraph workflow named `copilot_graph`.
- **E2B:** External sandbox service used to execute generated Python chart code.
- **FastEmbed:** Library used to load the local text embedding model for semantic cache vectors.
- **Olist:** E-commerce dataset represented by the raw CSV files and PostgreSQL tables.
- **PII masking:** Replacing `customer_unique_id` values with asterisks plus the final characters in API rows.
- **Qdrant:** Vector database used for semantic cache lookup and storage.
- **Read-only SQL:** SQL guardrail permitting only `SELECT` or `WITH` and executing inside a PostgreSQL read-only transaction.
- **Schema dictionary:** Markdown file generated from live PostgreSQL metadata and injected into the SQL-generation prompt.
- **Semantic cache:** Qdrant similarity lookup for a prior question result.
- **Text-to-SQL:** Conversion of a natural-language question into a PostgreSQL statement.

## 18. Known Gaps and Open Questions

- [app/schemas/api_models.py](app/schemas/api_models.py), [app/agent/prompts.py](app/agent/prompts.py), [app/tools/code_executor.py](app/tools/code_executor.py), and [app/scripts/test_sandbox.py](app/scripts/test_sandbox.py) are placeholder files and are not wired into application behavior.
- [app/evals/run_evals.py](app/evals/run_evals.py) is a placeholder and [app/evals/golden_dataset.json](app/evals/golden_dataset.json) has no implemented evaluation schema or runner.
- Authentication, authorization, tenant checks, and application-level rate limits are implemented; production rollout, ingress/WAF configuration, and staging evidence remain open.
- Application ORM models and Alembic migrations are present; queue/worker infrastructure is not.
- No `.env.example` is maintained; use [docs/configuration.md](docs/configuration.md) for the settings inventory and add local values directly to the ignored `.env`.
- `GCP_PROJECT_ID` exists in the local `.env` but is not read by repository code.
- [app/data/schema_dictionary.md](app/data/schema_dictionary.md) is a generated or previously exported file; it may become stale until [app/scripts/export_schema.py](app/scripts/export_schema.py) is run.
- [app/tests/](app/tests/) is not present in Docker Compose/API runtime because [Dockerfile](Dockerfile) explicitly copies the application package but not tests.
- CI, deployment workflows, and Terraform files contain placeholders rather than working infrastructure.
- The Docker Compose file defines local service credentials; these are infrastructure defaults and should not be copied into application configuration docs.
