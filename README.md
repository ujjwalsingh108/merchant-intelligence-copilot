# Merchant Intelligence Copilot

Merchant Intelligence Copilot is a FastAPI application that turns natural-language merchant questions into PostgreSQL queries for an Olist e-commerce database, executes them through read-only database guardrails, optionally creates a chart in an E2B sandbox, and returns an LLM-generated answer. The implementation also caches successful query results in Qdrant using a local FastEmbed embedding model.

## Authentication setup

Local authentication uses email/password registration, console-email verification, HTTP-only access/refresh cookies, and optional Bearer access tokens. Copy `.env.example` to `.env`, set `APP_ENV=local` and `EMAIL_PROVIDER=console`, apply migrations with `alembic upgrade head`, and start with `make run`. For real delivery, merge `EMAIL_PROVIDER=resend`, `RESEND_API_KEY`, and `EMAIL_FROM` into the existing `.env`; `EMAIL_FROM` must use a verified Resend sending domain. See [docs/auth.md](docs/auth.md) for local setup, cookies/CSRF, Resend configuration, and known limitations.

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
- **What it explicitly does not do:** It does not implement authentication, authorization, tenancy, rate limiting, a queue or worker system, ORM entities, a frontend, or a production-ready evaluation runner. The corresponding files contain placeholders or comments where these features might be added.

## 2. Tech Stack

| Layer | Technology | Verified from file |
|---|---|---|
| Language | Python 3.10+ declared by Poetry; Docker runtime uses Python 3.11 | [pyproject.toml](pyproject.toml), [Dockerfile](Dockerfile) |
| API | FastAPI, Uvicorn | [pyproject.toml](pyproject.toml), [app/main.py](app/main.py) |
| Workflow | LangGraph `StateGraph` | [app/agent/graph.py](app/agent/graph.py) |
| LLM | Groq through `langchain-groq`; `ChatGroq` is constructed centrally | [app/core/llm.py](app/core/llm.py), [pyproject.toml](pyproject.toml) |
| Embeddings | FastEmbed local `TextEmbedding` wrapper | [app/tools/semantic_cache.py](app/tools/semantic_cache.py) |
| Vector cache | Qdrant Async client | [app/tools/semantic_cache.py](app/tools/semantic_cache.py), [docker-compose.yml](docker-compose.yml) |
| Database | PostgreSQL | [app/data/olist_schema.sql](app/data/olist_schema.sql), [docker-compose.yml](docker-compose.yml) |
| Database access | SQLAlchemy async/sync engines, asyncpg and psycopg2 | [app/core/database.py](app/core/database.py), [pyproject.toml](pyproject.toml) |
| Chart execution | E2B code interpreter and matplotlib | [app/tools/chart_generator.py](app/tools/chart_generator.py) |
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
    SQLGen --> Groq[Groq via app.core.llm]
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
├── docker-compose.yml           # Local PostgreSQL, pgAdmin, Qdrant, and API services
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
| [app/main.py](app/main.py) | Creates FastAPI app, configures CORS and lifespan | [app/api/routes.py](app/api/routes.py), [app/core/config.py](app/core/config.py), [app/core/database.py](app/core/database.py), [app/core/logging.py](app/core/logging.py) | Uvicorn/Docker command and tests | Engine disposal on shutdown; logging setup |
| [app/api/routes.py](app/api/routes.py) | Registers `/health` and `/api/v1/query` | Agent graph, API schemas, settings, database health, semantic cache | FastAPI app | Qdrant reads/writes, LLM/DB/chart calls through graph, HTTP 500 error |
| [app/api/schemas.py](app/api/schemas.py) | Pydantic validation and response models | Pydantic | API routes | None |
| [app/api/dependencies.py](app/api/dependencies.py) | Placeholder comment only | None | Not used | None |
| [app/schemas/api_models.py](app/schemas/api_models.py) | Placeholder comment only | None | Not used | None |
| [app/core/config.py](app/core/config.py) | Loads and validates settings from environment/.env | Pydantic settings | Main, database, LLM, tools, scripts | Reads local environment |
| [app/core/database.py](app/core/database.py) | Creates the async SQLAlchemy engine and health check | Settings and logging | Main, SQL retriever | Database connections |
| [app/core/llm.py](app/core/llm.py) | Constructs Groq chat models with optional retries | Settings | SQL, chart, synthesis modules | External LLM API calls |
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
| [app/scripts/seed_db.py](app/scripts/seed_db.py) | Applies DDL and loads raw CSV files | Settings, logging, schema SQL | Developer/CLI only | PostgreSQL writes and optional truncation |
| [app/scripts/export_schema.py](app/scripts/export_schema.py) | Inspects PostgreSQL and writes the schema dictionary | Settings, logging | Developer/CLI only | PostgreSQL reads and markdown file write |
| [app/scripts/test_sandbox.py](app/scripts/test_sandbox.py) | Placeholder comment only | None | Not used | None |
| [app/data/](app/data/) | DDL, data dictionary, sample data, and seed CSVs | Seed/export scripts | SQL generator and seed/export scripts | File reads; seed script database writes |
| [app/tests/](app/tests/) | Tests modules with mocks and FastAPI async clients | Application modules | pytest | Mocked external calls; test DB mocks |
| [app/infra/](app/infra/) | Placeholder Terraform declarations | Not implemented | Terraform if manually configured | Not implemented |
| [.github/workflows/](.github/workflows/) | Placeholder CI/CD workflow comments | None | GitHub Actions if configured | Not implemented |

The implemented structure is a small two-directional layer: FastAPI routes orchestrate agent/tool modules, while shared `app/core/` modules provide settings, database access, LLM construction, and logging. Tool modules do not call the API layer. The agent nodes import tools directly; there is no dependency-injection container or formal repository/service interface.

## 6. Entry Points and Boot Sequence

1. [Dockerfile](Dockerfile) or [Makefile](Makefile) starts Uvicorn against `app.main:app`.
2. [app/main.py](app/main.py) imports settings and the database engine, creates the FastAPI app, installs CORS middleware, and includes [app/api/routes.py](app/api/routes.py).
3. [app/core/config.py](app/core/config.py) loads settings from `.env` and the process environment.
4. [app/core/database.py](app/core/database.py) constructs the SQLAlchemy async engine.
5. [app/core/logging.py](app/core/logging.py) replaces root logging with JSON stdout logs during lifespan startup.
6. [app/api/routes.py](app/api/routes.py) registers the health and query routes.
7. [app/agent/graph.py](app/agent/graph.py) constructs the LangGraph workflow at import time.
8. Route execution imports the cached `copilot_graph`; no worker, queue, cron, or separate agent registry is present.

Developer entry points are [app/scripts/seed_db.py](app/scripts/seed_db.py) and [app/scripts/export_schema.py](app/scripts/export_schema.py). They are invoked as Python modules/scripts and are not started by FastAPI.

## 7. End-to-End Flows

### Flow 1: Natural-language query with cache miss

1. The client calls `POST /api/v1/query`; Pydantic in [app/api/schemas.py](app/api/schemas.py) requires 3–1000 characters, validates `needs_chart`, and bounds `max_retries` from 1–5.
2. [app/api/routes.py](app/api/routes.py) asks [app/tools/semantic_cache.py](app/tools/semantic_cache.py) for a similar question.
3. The cache creates/uses `merchant_query_cache` in Qdrant, embeds the question with FastEmbed, and applies a 0.92 cosine score threshold.
4. On a miss, [app/agent/graph.py](app/agent/graph.py) invokes [app/agent/nodes.py](app/agent/nodes.py) through `generate_sql -> execute_sql`.
5. [app/tools/sql_generator.py](app/tools/sql_generator.py) loads [app/data/schema_dictionary.md](app/data/schema_dictionary.md), prompts Groq through [app/core/llm.py](app/core/llm.py), extracts SQL, and calls the read-only validator.
6. [app/tools/db_retriever.py](app/tools/db_retriever.py) rejects unsafe statements, sets PostgreSQL read-only mode and statement timeout, fetches at most 501 rows, masks `customer_unique_id`, and returns at most 500 rows.
7. If execution fails and retries remain, the graph routes back to SQL generation with the database error; otherwise it routes to synthesis.
8. If charting is requested and rows exist, [app/tools/chart_generator.py](app/tools/chart_generator.py) asks Groq for matplotlib code and executes it in E2B.
9. [app/agent/nodes.py](app/agent/nodes.py) builds a synthesis prompt from SQL, row metadata, chart status, and up to 25 rows, then calls Groq.
10. [app/api/routes.py](app/api/routes.py) stores non-error state in Qdrant and returns `QueryResponse`; unhandled agent exceptions become HTTP 500 with a fixed detail message.

### Flow 2: Health check

1. `GET /health` enters [app/api/routes.py](app/api/routes.py).
2. [app/core/database.py](app/core/database.py) executes `SELECT 1` through the async engine.
3. The route returns `ok`/`connected` or `degraded`/`unreachable` with the configured environment. Database failures are logged and do not raise the HTTP request.

### Flow 3: Database seeding

1. [app/scripts/seed_db.py](app/scripts/seed_db.py) loads settings and creates a synchronous SQLAlchemy engine.
2. It reads [app/data/olist_schema.sql](app/data/olist_schema.sql), splits statements on semicolons, and applies DDL in a transaction.
3. Tables are loaded parent-first from the CSV files in [app/data/raw/](app/data/raw/).
4. Existing tables are skipped unless `--reset` is supplied; reset truncates the loaded tables in reverse dependency order.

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
- **Key files:** [app/api/routes.py](app/api/routes.py) contains endpoints; [app/api/schemas.py](app/api/schemas.py) defines Pydantic models; [app/api/dependencies.py](app/api/dependencies.py) is a placeholder.
- **Inputs/outputs:** JSON request bodies; Pydantic/HTTP JSON responses.
- **Depends on:** Agent graph, core settings/database/logging, semantic cache.
- **Depended on by:** FastAPI app and API tests.
- **Safe extension:** Add a route in [app/api/routes.py](app/api/routes.py), add matching Pydantic types in [app/api/schemas.py](app/api/schemas.py), and add an async pytest in [app/tests/](app/tests/). Implement dependencies in [app/api/dependencies.py](app/api/dependencies.py) before relying on them.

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
- **Model selection:** [app/core/llm.py](app/core/llm.py) reads `GROQ_MODEL` and constructs `ChatGroq`; temperature and max tokens are supplied by callers.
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

There is no SQLAlchemy ORM model layer or migration framework. The [app/scripts/seed_db.py](app/scripts/seed_db.py) script applies idempotent DDL and appends CSVs only when a table is empty. Transactions are explicit in the seed and read-only query paths. No seed command is registered in [Makefile](Makefile) or [pyproject.toml](pyproject.toml); run [app/scripts/seed_db.py](app/scripts/seed_db.py) directly.

## 11. Auth, Tenancy, and Security Boundaries

- **Authentication:** Not present.
- **Authorization/roles:** Not present.
- **Tenant or ownership checks:** Not present.
- **CORS:** [app/main.py](app/main.py) allows all origins, methods, and headers and has credential support enabled.
- **Request validation:** Pydantic field constraints in [app/api/schemas.py](app/api/schemas.py).
- **SQL validation:** [app/tools/db_retriever.py](app/tools/db_retriever.py) only permits `SELECT`/`WITH`, blocks stacked statements and forbidden DML/DDL keywords, uses a read-only transaction, and sets a statement timeout.
- **PII:** `customer_unique_id` is masked in returned rows.
- **Chart isolation:** Generated Python is executed in E2B rather than in the API process.
- **Error format:** Route unhandled agent exceptions are converted to HTTP 500 with fixed detail text. Pydantic validation errors use FastAPI's standard 422 response.
- **Logging:** JSON stdout logs in [app/core/logging.py](app/core/logging.py); no secret-redaction function is implemented.

## 12. Configuration

| Environment Variable | Purpose | Read In File | Required or Optional |
|---|---|---|---|
| `PROJECT_NAME` | FastAPI title and startup log name | [app/core/config.py](app/core/config.py), [app/main.py](app/main.py) | Optional; default in code |
| `ENVIRONMENT` | Reported by health endpoint and startup log | [app/core/config.py](app/core/config.py), [app/main.py](app/main.py), [app/api/routes.py](app/api/routes.py) | Optional; default in code |
| `LOG_LEVEL` | Logging level for startup | [app/core/config.py](app/core/config.py), [app/main.py](app/main.py), scripts | Optional; default in code |
| `DATABASE_URL` | PostgreSQL connection URL | [app/core/config.py](app/core/config.py), [app/core/database.py](app/core/database.py), scripts | Required by settings |
| `GROQ_API_KEY` | Groq client credential | [app/core/config.py](app/core/config.py), [app/core/llm.py](app/core/llm.py) | Required by settings |
| `GROQ_MODEL` | Groq model identifier | [app/core/config.py](app/core/config.py), [app/core/llm.py](app/core/llm.py) | Optional; default in code |
| `E2B_API_KEY` | E2B sandbox credential | [app/core/config.py](app/core/config.py), [app/tools/chart_generator.py](app/tools/chart_generator.py) | Required by settings |
| `QDRANT_URL` | Qdrant service location | [app/core/config.py](app/core/config.py), [app/tools/semantic_cache.py](app/tools/semantic_cache.py) | Optional; default in code |
| `DB_POOL_SIZE` | Async SQLAlchemy pool size | [app/core/config.py](app/core/config.py), [app/core/database.py](app/core/database.py) | Optional; default in code |
| `DB_MAX_OVERFLOW` | Async SQLAlchemy overflow pool size | [app/core/config.py](app/core/config.py), [app/core/database.py](app/core/database.py) | Optional; default in code |
| `GCP_PROJECT_ID` | Present in the local `.env` file | No application module reads it | Present locally; not used by code |

The repository does not include `.env.example`. `.env` is ignored. Docker Compose supplies service-specific environment values and is itself the only place that names the local database and Qdrant URLs.

## 13. Local Setup and Run

### Prerequisites

- Python: Poetry declares `^3.10`; [Dockerfile](Dockerfile) uses Python 3.11-slim and mypy targets Python 3.11.
- Docker: Required for the complete Compose stack.
- PostgreSQL, Qdrant, Groq, and E2B credentials are required as needed by settings and live integrations.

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

### Services

```bash
docker compose up -d
```

This starts PostgreSQL, pgAdmin, Qdrant, and the API as declared in [docker-compose.yml](docker-compose.yml).

### Database seed

No Makefile target exists for seeding. From the repository root, run:

```bash
python app/scripts/seed_db.py
```

Use `--reset` to truncate and reload existing Olist tables:

```bash
python app/scripts/seed_db.py --reset
```

Export the live PostgreSQL schema dictionary with:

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
| Change auth rules | Not present | [app/main.py](app/main.py), [app/api/routes.py](app/api/routes.py), and [app/api/dependencies.py](app/api/dependencies.py) would need implementation | No dedicated auth tests |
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

- [app/api/dependencies.py](app/api/dependencies.py), [app/schemas/api_models.py](app/schemas/api_models.py), [app/agent/prompts.py](app/agent/prompts.py), [app/tools/code_executor.py](app/tools/code_executor.py), and [app/scripts/test_sandbox.py](app/scripts/test_sandbox.py) are placeholder files and are not wired into application behavior.
- [app/evals/run_evals.py](app/evals/run_evals.py) is a placeholder and [app/evals/golden_dataset.json](app/evals/golden_dataset.json) has no implemented evaluation schema or runner.
- Authentication, authorization, tenancy, and rate limiting are not present.
- ORM models, migrations, and queue/worker infrastructure are not present.
- No `.env.example` exists.
- `GCP_PROJECT_ID` exists in the local `.env` but is not read by repository code.
- [app/data/schema_dictionary.md](app/data/schema_dictionary.md) is a generated or previously exported file; it may become stale until [app/scripts/export_schema.py](app/scripts/export_schema.py) is run.
- [app/tests/](app/tests/) is not present in Docker Compose/API runtime because [Dockerfile](Dockerfile) explicitly copies the application package but not tests.
- CI, deployment workflows, and Terraform files contain placeholders rather than working infrastructure.
- The Docker Compose file defines local service credentials; these are infrastructure defaults and should not be copied into application configuration docs.
