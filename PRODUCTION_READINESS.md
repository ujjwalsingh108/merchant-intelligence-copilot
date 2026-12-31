# Production Readiness Report

## 1. Executive Verdict

| Gate | Status | Evidence | Main Blockers |
|---|---|---|---|
| Local Development | Verified for PR-005 local acceptance scope | Groq is active; Bedrock and provider fallback are disabled. Full pytest, targeted provider/Redis tests, local API readiness, and the usage-ledger migration/RLS were verified. | No remaining local PR-005 blocker. External provider/account approval and staging deployment remain separate gates. |
| Internal Staging | Red | Docker and unit tests exist, but AWS deployment, secrets, provider-account validation, CI/CD, and synthetic test isolation are missing. | PR-001, PR-005, PR-007, PR-008, PR-009, PR-010, PR-024 |
| Customer UAT Staging | Red | Local Docker application/analytics DB separation, non-owner runtime roles, tenant RLS, role matrix, auth flows, and two-company cache isolation are verified. Customer UAT still lacks an equivalent staging deployment, customer-source provisioning, and an explicit provider approval for customer data. | PR-003, PR-011, PR-027, PR-010, PR-029 |
| Ready for Production | Red | SQL guardrails, read-only execution, PII masking, provider adapters, and local tests are implemented. Staging deployment, provider evaluation, production AWS controls, and rollback evidence are absent. | PR-001, PR-003, PR-005, PR-006, PR-008, PR-009, PR-010, PR-029 |
| Ready for First Real Company | Red | Company identity and local tenant isolation are implemented, but customer data-source onboarding, lifecycle, export/deletion, support operations, and an explicit provider approval for customer data remain incomplete. | PR-002, PR-003, PR-011, PR-015, PR-027, PR-029 |
| Ready to Scale to Many Companies | Red | A local tenant design and company quota controls exist, but queue/worker scaling, provider-account quota verification, analytics partitioning, and capacity testing are not implemented or verified. | PR-003, PR-016, PR-019, PR-029 |

## 2. Provider and Deployment Strategy

### Local development

- **Verified current state:** Groq is the only active local LLM provider. The provider-neutral contract keeps Groq and Bedrock adapters behind one interface; `BEDROCK_ENABLED=false` disables Bedrock. The local ledger migration is at `20261231_0003`, its company RLS policy and runtime INSERT grant are verified, deployed API liveness/readiness returned 200/`ok`, and the container reports Groq active with Bedrock/fallback disabled. The full pytest suite passed 174 tests; provider tests use mocks.
- **Bedrock setup is deferred until after local testing.** Do not set up AWS accounts, IAM, model access, region, quotas, or billing; do not add AWS keys; and do not call live Bedrock for PR-005 local acceptance.
- **No remaining local PR-005 blocker is identified within this acceptance scope.** No live Groq, Bedrock, E2B, Resend, or email-provider calls were made for these tests/checks. This does not prove live provider account behavior or customer-data approval.
- Groq behavior must not leak into the LangGraph nodes or API error model.

### Internal staging

- Internal staging is an access-restricted synthetic-data environment using Olist fixtures or synthetic test-company data.
- Groq may be used temporarily to test application logic and deployment mechanics, but this does not prove Bedrock production quality, latency, cost, quota, Region, or legal/compliance suitability.
- Only after local testing, a Bedrock spike may be considered in an approved account with synthetic data; it is not required to accept PR-005 locally.

### Customer UAT staging

- Customer UAT must use the same provider, model family, model configuration, prompt version, and data-processing path planned for production.
- Before real-company staging data is used, provider approval must be explicit: either complete Bedrock setup and approve it, or explicitly approve Groq for that data. Customer UAT must use the approved provider/configuration.
- Customer UAT requires auth, tenancy, auditability, cache isolation, and the customer data ingestion controls listed in PR-027.

### Production and first real company

- Production provider selection remains a Product Decision Required. Bedrock may be selected only after setup and its go/no-go approval; Groq requires explicit approval for real-company data.
- Exact Bedrock model or inference-profile IDs must be pinned per environment. No model or provider switch may be silent.
- Model/prompt/guardrail changes require evaluation and regression testing before promotion.
- Groq and Bedrock must not silently fallback to one another for real company data. A fallback provider or model requires an explicit approved accuracy, cost, Region, residency, and customer-terms decision.

### Scale

- If Bedrock is selected after the provider decision, evaluate on-demand inference first.
- Provisioned throughput is not required initially and is not recommended for the pilot.
- Revisit provisioned throughput only when measured traffic, quotas, latency, and unit economics justify it.

## 3. Target AWS Architecture

**Proposed future design — not currently implemented.** Bedrock is a model provider and does not host the FastAPI application.

- Route 53 for DNS after a domain is owned.
- ACM for TLS certificates.
- AWS WAF in front of public production traffic.
- Application Load Balancer as the public HTTP entry point.
- Amazon ECR for immutable application images.
- ECS Fargate for the FastAPI and LangGraph service.
- Amazon RDS for PostgreSQL as the initial managed application and/or analytics database target, subject to PR-027.
- AWS Secrets Manager for remaining application secrets.
- IAM roles for ECS task access to Bedrock, RDS, S3, secrets, and other approved services.
- Amazon Bedrock Runtime for model inference.
- CloudWatch Logs, metrics, alarms, and dashboards.
- S3 for approved exports and evaluation artifacts, with separate retention and access controls.
- SQS plus an ECS worker only if asynchronous query, chart, export, or email processing becomes necessary.
- Resend or SES for transactional email after the domain and sender decision.
- Semantic cache selection remains open: Qdrant Cloud, self-hosted Qdrant, OpenSearch vector search, or RDS pgvector.

- Separate staging and production AWS accounts are preferred.
- ECS tasks and RDS should run in private subnets.
- Only the load balancer should be public-facing.
- GitHub Actions should use AWS OIDC instead of long-lived AWS access keys.
- Terraform should move from `app/infra` placeholders to top-level `infra/` with separate environment state.
- Database migrations should run as a controlled one-off ECS task or equivalent deployment step.
- Production should run at least two ECS tasks across Availability Zones.
- Internal staging may run one ECS task and a smaller single-AZ database.
- Production RDS should use Multi-AZ, automated backups, deletion protection, and tested restore.
- A VPC interface endpoint for Bedrock Runtime should be evaluated so model traffic can stay on private AWS networking.
- NAT Gateway cost and VPC endpoint cost should be compared for staging.
- Bedrock AgentCore Runtime migration, Bedrock Agents, Bedrock Knowledge Bases, Bedrock embeddings migration, and provisioned throughput are not required for the pilot.
- LangGraph remains inside the FastAPI service for the pilot. Bedrock AgentCore may later support long-running isolated agent sessions or independently scaled agents.

## 4. Provider Implementation and Remaining Requirements

The provider-neutral call path and provider adapters are implemented; the following records distinguish that code from provider/account acceptance:

1. `app/core/llm.py` defines the provider contract and Groq/Bedrock Converse adapters. SQL, chart, and synthesis calls use the shared interface. Separate per-operation model selection is not implemented.
2. Implemented settings are `LLM_PROVIDER`, `LLM_FALLBACK_ENABLED`, `LLM_FALLBACK_PROVIDER`, `LLM_FALLBACK_ALLOW_REAL_COMPANY`, `BEDROCK_ENABLED`, `BEDROCK_MODEL_ID`, `AWS_REGION`, `LLM_REQUEST_TIMEOUT_SECONDS`, `QUERY_DEADLINE_SECONDS`, token/retry/quota limits, provider pricing, and chart/cache controls. Bedrock model/Region settings are optional while Groq is active and Bedrock is disabled. `BEDROCK_SQL_MODEL_ID`, `BEDROCK_SYNTHESIS_MODEL_ID`, and guardrail ID/version settings are not implemented.
3. Startup validation requires the active provider's key; Bedrock also requires `BEDROCK_ENABLED=true`, model, and Region. Enabled fallbacks require their provider configuration and prices. Staging/production requires positive active-provider prices and a positive monthly company ceiling.
4. Bedrock uses boto3 Converse and the AWS SDK default credential chain. AWS account/IAM/model/Region access remains unverified; no live provider call has been run as part of this code change.
5. Prompt text remains in source constants. Calls record a prompt template ID/version and hash, but prompt storage/version management and model-change evaluation gates are not implemented.
6. The AI usage ledger records provider/model, request ID, prompt metadata, token counts, configured cost, latency, status, and error category under company RLS. Provider-generated request IDs are extracted but are not persisted.
7. Stable provider categories and neutral API errors are implemented. Staging behavior for provider throttling, auth denial, quota exhaustion, timeout, malformed output, and outage still needs fault-injection verification.
8. Bounded request timeouts/retries, output-token caps, company RPM/TPM/daily-token/monthly-cost/concurrency reservations, and Redis cost reconciliation are implemented. Per-user quotas and account-side Bedrock RPM/TPM approval are not verified.
9. A golden SQL/synthesis evaluation harness is still missing; the required quality, leakage, latency, token, and cost acceptance thresholds remain product decisions.
10. Mock-provider tests cover provider success, errors/retry, token limits, and fallback. A full Bedrock error matrix and deployed-provider tests remain outstanding and must use synthetic data.
11. Tenant context reaches provider requests before SQL generation and synthesis; unit tests exist, but data-minimization and cross-company isolation require staging validation.
12. FastEmbed and Qdrant remain in use. Cache queries and payloads check company/data-source/schema context and have configured timeouts and fail-open controls; retention/deletion and cross-company staging verification remain open.
13. E2B remains the chart execution service. Request/execution/termination bounds and network-disabled sandbox configuration are implemented; deterministic chart-spec generation, provider cost evidence, and external processor approval remain open.

## 5. Deferred Bedrock Spike and Go/No-Go Gate

This work is deferred until after local testing and is not a PR-005 local acceptance blocker. Before staging uses real-company data or production provider freeze, explicitly approve one path: complete Bedrock setup and its go/no-go gate, or approve Groq for that data.

- Development or staging AWS account setup and an agreed budget alert.
- IAM Identity Center or SSO for local spike access; no long-lived AWS access keys in `.env`.
- Candidate model selection and exact model/inference-profile IDs verified in the AWS account.
- Region, data-residency, India geographic-inference, and APAC/global inference implications recorded; no availability is assumed here.
- IAM policy scoped to approved model/inference-profile resources and cross-Region inference-profile requirements if applicable.
- Bedrock requests-per-minute/tokens-per-minute quota verification and quota-increase process.
- SQL accuracy and synthesis quality comparison against Groq.
- Latency, token usage, cost-per-successful-query, throttling, and timeout comparison.
- Guardrail evaluation including false positives and guardrail processing Region.
- Model invocation logging decision.
- CloudWatch metrics and alarms.
- Application inference profiles per environment for cost allocation if supported.
- Legal/customer terms review for questions, schema, and row previews.
- Pass thresholds for accuracy, latency, cost, quota, and guardrails are approval-required fields and are not invented here.

**Go:** Bedrock passes approved mandatory accuracy, latency, cost, quota, Region, IAM, and legal criteria. Bedrock is used for customer UAT and production.

**No-go:** Bedrock fails one or more mandatory criteria. Record whether another Bedrock model should be evaluated, the pilot should be delayed, or Groq should be explicitly approved for production with its own security, cost, Region, and legal review.

**Conditional go:** Bedrock passes with documented limitations, owners, and expiry dates for accepted risks.

## 6. Repository Inventory Snapshot

### Verified counts

| Item | Count | Evidence |
|---|---:|---|
| Repository files excluding `.venv`, caches, `.git`, build, dist, coverage, node_modules | 105 | Tracked and non-ignored files at this audit snapshot |
| Python files under `app/` including tests | 65 | `app/**/*.py` |
| API routes | 16 | `app/api/routes.py`, `app/auth/routes.py` |
| API controllers/router modules | 2 | `app/api/routes.py`, `app/auth/routes.py` |
| Backend services/tools | 5 implemented tools | `app/tools/semantic_cache.py`, `app/tools/sql_generator.py`, `app/tools/db_retriever.py`, `app/tools/chart_generator.py`, plus `app/core/llm.py` |
| Agent/workflow modules | 1 compiled LangGraph workflow with 4 nodes | `app/agent/graph.py:15-38` |
| Agent nodes | 4 | `generate_sql`, `execute_sql`, `generate_chart`, `synthesize` in `app/agent/graph.py:20-23` |
| Olist analytics tables | 8 | `app/data/olist_schema.sql:3-67` |
| Application/auth/usage tables (excluding Alembic metadata) | 9 | `app/auth/models.py` and Alembic; companies, users, memberships, auth_sessions, auth_action_tokens, audit_events, email_deliveries, company_data_sources, ai_usage_ledger |
| Database migrations | 3 Alembic migrations; Olist DDL remains separate | `alembic/versions/`, `app/scripts/seed_db.py:41-49` |
| Queues/workers/scheduled jobs | 0 | No queue, Celery, RQ, APScheduler, cron, or worker implementation found in `app/` |
| Frontend pages/components | 0 | No frontend package or UI source found |
| Test files | 19 | `app/tests/test_*.py` |
| Automated tests | 194 passing | Direct `pytest -q` on the current PR-006 worktree |
| Config files | 7 core/config/deploy manifests | `pyproject.toml`, `Makefile`, `Dockerfile`, `docker-compose.yml`, 4 Terraform files |
| CI/CD workflow files | 2 placeholder workflows | `.github/workflows/ci.yml:1`, `.github/workflows/deploy.yml:1` |
| Terraform files | 4 placeholders | `app/infra/*.tf` |

### Tech stack verified from code

- Python 3.10+ declaration and Python 3.11 runtime: `pyproject.toml:1-3`, `Dockerfile:2,15`
- FastAPI and Uvicorn: `pyproject.toml:8-12`, `app/main.py:24-39`
- LangGraph/LangChain and Groq: `app/agent/graph.py:1-38`, `app/core/llm.py:9-24`
- PostgreSQL with asyncpg/psycopg2 and SQLAlchemy: `app/core/database.py:1-35`
- FastEmbed and Qdrant: `app/tools/semantic_cache.py:18-123`
- E2B: `app/tools/chart_generator.py:66-114`
- Docker and Docker Compose: `Dockerfile:1-35`, `docker-compose.yml:1-58`
- pytest, Ruff, mypy: `pyproject.toml:36-56`

## 7. README Claims and Code Verification

### README claim summary

| Classification | Count / status | Basis |
|---|---:|---|
| Verified in Code | 34 in the earlier full README review; PR-006 operational claims are verified separately below | Core API, graph, read-only SQL, PII masking, cache, charting, Docker, seed data, tests, and JSON logging. |
| Contradicted by Code | The earlier `make seed` discrepancy is corrected; the Makefile now provides `seed-schema` and `seed-data` | The current README describes the two implemented guarded targets. |
| Not Found in Code / Partial | 8 in the earlier full README review | Production-grade external operations, frontend, queues, working CI/CD/IaC, and evaluation runner; provider adapters and the usage ledger still require staging/deployment verification. |

### Step 1: README claims and code verification

| README claim | Result | Evidence |
|---|---|---|
| FastAPI turns natural-language questions into PostgreSQL queries and answers | Verified | `app/api/routes.py:25-63`, `app/agent/graph.py:15-38`, `app/tools/sql_generator.py:41-61` |
| Read-only database guardrails | Verified | `app/tools/db_retriever.py:32-52,68-94` |
| Optional chart in E2B sandbox | Verified | `app/tools/chart_generator.py:101-114` |
| Successful query results cached in Qdrant through FastEmbed | Verified | `app/tools/semantic_cache.py:18-123` |
| API is for developers/BI users and no browser UI exists | Verified | No frontend source found; README and `app/api/routes.py:15-26` |
| Authentication, authorization, tenant checks, and application rate limiting exist; queue/workers do not | Verified in part | `app/auth/routes.py`, `app/api/dependencies.py`, `app/core/rate_limit.py`, `app/core/http_middleware.py`; no queue/worker imports |
| LangGraph `StateGraph` workflow | Verified | `app/agent/graph.py:15-38` |
| Provider-neutral Groq and Bedrock adapters | Groq active locally; Bedrock adapter disabled by default and setup deferred | `app/core/llm.py`, `app/core/config.py`, `app/tests/test_llm.py` |
| PostgreSQL and async/sync SQLAlchemy access | Verified | `app/core/database.py:12-35`, `app/core/config.py:28-46` |
| Docker multi-stage and Compose | Verified | `Dockerfile:1-35`, `docker-compose.yml:1-58` |
| Ruff and mypy configuration | Verified | `pyproject.toml:48-56`; PR-006 modules pass targeted Ruff/mypy; full-app lint/typecheck still reports unrelated existing issues |
| CI/CD workflows are placeholders | Verified | `.github/workflows/ci.yml:1`, `.github/workflows/deploy.yml:1` |
| Terraform is placeholders | Verified | `app/infra/main.tf:1`, `backend.tf:1`, `variables.tf:1`, `outputs.tf:1` |
| `/health` reports database and environment | Verified | `app/api/routes.py:15-22`, `app/core/database.py:27-35` |
| Query cache threshold is 0.92 cosine | Verified | `app/tools/semantic_cache.py:34-44` |
| SQL limits to 500 returned rows and 501 fetched | Verified | `app/tools/db_retriever.py:68-93` |
| SQL self-healing retries | Verified | `app/agent/nodes.py:27-63,65-79` |
| PII masking for `customer_unique_id` | Verified | `app/tools/db_retriever.py:56-66` |
| CORS uses configured origins and explicit methods/headers; wildcard origins are rejected | Verified | `app/core/config.py`, `app/main.py` |
| Standard FastAPI 422 validation and fixed 500 detail | Verified | `app/api/schemas.py:12-29`, `app/api/routes.py:49-57` |
| JSON stdout logs | Verified | `app/core/logging.py:8-28` |
| No secret-redaction function | Verified | `app/core/logging.py:8-16` |
| Local settings are documented without a tracked `.env.example` | Verified | `.gitignore`, `docs/configuration.md` |
| `GCP_PROJECT_ID` is not read by code | Verified legacy local variable | Search found no application reference outside `.env`; it is not an AWS deployment target |
| Schema dictionary may be stale | Verified | `SCHEMA_DICT_PATH` loads committed file; `app/tools/sql_generator.py:7-33` |
| Docker image excludes tests | Verified | `Dockerfile:12,19-21` copies `app/` but README claim is about repository testing; runtime does include `app/tests` because `COPY app ./app` copies it |
| Guarded local seed commands are available | Verified | `Makefile` provides `seed-schema`/`seed-data`; `app/scripts/seed_db.py` requires explicit profile and mode |
| Docker Compose local seed occurs automatically | Not Found | Compose has no seed service or command; `docker-compose.yml:1-58` |
| Deployment is Docker-based and AWS is a target | Docker verified; AWS target proposed | Docker works locally; AWS ECS/ECR/RDS/Bedrock architecture is documented here but not implemented; workflow and Terraform files are placeholders |
| Evaluation runner exists | Not Found | `app/evals/run_evals.py:1` is a comment only; golden JSON has no implementation schema |
| ORM entities and migration framework exist | Verified | `app/auth/models.py`, `alembic/env.py`, and `alembic/versions/` |
| Browser UI exists | Not Found | README says it does not; no frontend files found |

## 8. Verified Done

- [x] FastAPI application factory and lifespan: `app/main.py:15-39`
- [x] Health endpoint checks PostgreSQL: `app/api/routes.py:15-22`, `app/core/database.py:27-35`
- [x] Pydantic question validation: `app/api/schemas.py:12-29`
- [x] Two API endpoints: `app/api/routes.py:15-26`
- [x] LangGraph text-to-SQL, execution, chart, and synthesis workflow: `app/agent/graph.py:15-38`
- [x] SQL generation prompt and schema injection: `app/tools/sql_generator.py:14-61`
- [x] SQL extraction and validation: `app/tools/sql_generator.py:35-61`, `app/tools/db_retriever.py:32-52`
- [x] Read-only PostgreSQL transactions and statement timeout: `app/tools/db_retriever.py:68-80`
- [x] 500-row API cap with truncation indication: `app/tools/db_retriever.py:68-94`
- [x] `customer_unique_id` masking: `app/tools/db_retriever.py:56-66`
- [x] LLM retry wrapper: `app/core/llm.py:17-24`
- [x] Semantic cache lookup/store with fail-open behavior: `app/tools/semantic_cache.py:66-123`
- [x] E2B chart execution in an external sandbox: `app/tools/chart_generator.py:66-114`
- [x] JSON stdout logging: `app/core/logging.py:8-28`
- [x] PostgreSQL schema, primary keys, foreign keys, and analytical indexes: `app/data/olist_schema.sql:3-67`
- [x] Idempotent Olist DDL with separate, guarded schema/data seed modes: `app/scripts/seed_db.py`, `app/data/olist_schema.sql`
- [x] Advisory-lock and timeout-bounded application migration runner with rollout blocking: `app/scripts/migrate.py`, `app/scripts/deploy_local.py`
- [x] Snapshot-consistent logical backup and verified restore into a distinct empty target: `app/scripts/database_backup.py`, `docs/database-operations.md`
- [x] Disposable PostgreSQL migration/backup/restore drill with RLS, grants, and marker checks: `app/tests/test_pr006_database_drill.py`
- [x] Docker image runs as non-root `appuser`: `Dockerfile:15-33`
- [x] Docker Compose local dependencies: `docker-compose.yml:1-58`
- [x] 194 passing unit/integration-style tests: direct `pytest -q`
- [x] Ruff check and formatting pass for all PR-006 changed Python files; full `ruff check app` still reports 3 existing `SIM117` findings in `app/tests/test_llm.py`
- [x] mypy passes for all 5 changed production modules; full `mypy app/` still reports 14 existing diagnostics in `app/tests/test_core.py`

## 9. Gap Register Summary

| ID | Priority | Category | Requirement | Gate | Effort | Owner Type |
|---|---|---|---|---|---|---|
| PR-001 | P0 | Security | Verify credential exposure; keep local `.env` risk decision deferred; use fresh staging/prod secrets and secret management | Internal Staging | M | DevOps |
| PR-002 | P0 | Auth | Implement authentication after company/user data foundation; support enterprise API keys/OIDC SSO as decided | Customer UAT | L | Backend |
| PR-003 | P0 | Authorization/Tenancy | Partially implemented: tenant context, permissions, company switch, data sources, cache filters, RLS migration, and tenant role SQL boundaries; full two-company provisioning remains required | Customer UAT | L | Backend |
| PR-004 | P0 | Security | Validate application abuse controls in staging and provision AWS WAF/ALB controls | Production | M | Backend |
| PR-005 | P0 | AI/Integrations | Bound Bedrock/Groq provider calls, E2B/chart processing, and Qdrant/cache separately | Internal Staging | L | AI |
| PR-006 | P0 | Data | Local migration/backup/restore/seed controls verified; RDS backups/PITR, expand/contract rollout, and migration ECS task remain | Internal Staging | L | Backend |
| PR-007 | P0 | Configuration | Define provider and AWS environment contract with provider-neutral validation | Internal Staging | M | DevOps |
| PR-008 | P0 | DevOps | ECR/ECS/ALB, AWS OIDC, image scanning, Terraform remote state, migration task, smoke tests, rollback | Internal Staging | L | DevOps |
| PR-009 | P0 | Observability | CloudWatch and correlation metrics for Bedrock, ECS, RDS, cache, and runbook alarms | Customer UAT | L | DevOps |
| PR-010 | P0 | AI QA | Groq/Bedrock evaluation, prompt/model regression gate, and output guardrails | Before Customer UAT | L | AI |
| PR-011 | P0 | Product/Data | Split company/user data-model foundation from provisioning and onboarding flows | Customer UAT | L | Backend |
| PR-012 | P1 | Security/QA | Mocked Groq/Bedrock tests, provider failures, tenant isolation, and synthetic staging integrations | Internal Staging | L | QA |
| PR-013 | P1 | AI/Data | Prompt/row minimization, Bedrock Region/logging policy, guardrails, and subprocessor retention | Customer UAT | L | AI |
| PR-014 | P1 | API | Stable provider error taxonomy and partial chart/cache error semantics | Customer UAT | M | Backend |
| PR-015 | P1 | Data Rights | Export/deletion across database, cache, logs, Bedrock invocation data, S3 exports, E2B, and backups | First Real Company | L | Backend |
| PR-016 | P1 | Performance | ECS/RDS/Bedrock quota/concurrency testing and approved load targets | Before Scale | L | Backend |
| PR-017 | P1 | Frontend | Decide API-only, S3/CloudFront static frontend, or ECS-hosted frontend | First Real Company | L | Product |
| PR-018 | P1 | Operations | Runbooks for Bedrock throttling, access/quota errors, RDS, ECS rollback, and cache purge | Customer UAT | M | Product |
| PR-019 | P1 | Scale | SQS/ECS worker design only if asynchronous work becomes necessary | Scale | L | Backend |
| PR-020 | P1 | Legal/Product | AWS/Bedrock terms, data residency, AI disclosure, subprocessors, and customer consent | Before Customer UAT | M | Legal and Compliance |
| PR-021 | P1 | Documentation | AWS architecture, provider decision, quota/cost, model-selection, and operator runbooks | Internal Staging | M | DevOps |
| PR-022 | P2 | API | Idempotency preventing duplicate Bedrock/E2B and chart charges | Production | M | Backend |
| PR-023 | P0 | AI/Data | Tenant-scoped semantic cache isolation, TTL, invalidation, retention, and deletion | Customer UAT | L | AI |
| PR-024 | P0 | Data | Block Olist/reset outside explicitly approved internal test environments | Internal Staging | M | Backend |
| PR-025 | P2 | DevOps | Provider/model/guardrail/cache/chart feature flags with rollback behavior | Production | M | DevOps |
| PR-026 | P0 | AWS Platform | AWS account baseline: accounts, Identity Center, MFA, CloudTrail, GuardDuty, Security Hub, budgets, tags | Internal Staging | L | DevOps |
| PR-027 | P0 | Data Architecture | Decide and implement real customer ingestion and separate application/analytics databases | Before Customer UAT | L | Backend |
| PR-028 | P1 | Integrations | Domain, Route 53, ACM, Resend or SES, invite/reset email, bounce/complaint handling | Customer UAT | M | DevOps |
| PR-029 | P0 | AI/Cost | Bedrock model/inference-profile selection, quota, Region/residency, cost, and go/no-go record | Before Customer UAT | L | AI |
| PR-030 | P1 | Resilience | RTO/RPO, RDS resilience, backups, restore, rebuild, cross-Region and recovery Region decision | Production | L | DevOps |

## 10. Detailed Requirements

### PR-001 Credential exposure verification and secret management
- Priority and Gate: P0; Internal Staging
- Current state: The ignored `.env` is present locally and contains live-looking Groq, PostgreSQL, and E2B values. `.gitignore:20-24` excludes `.env`, but repository audit alone does not prove commit or push history. Docker Compose also contains hardcoded local passwords and a database URL. `app/core/config.py:12-16` reads settings, and `docker-compose.yml:7,14,50` contains literals.
- Evidence: `.env:3-13`, `docker-compose.yml:7,14,50`, `.gitignore:20-24`
- Gap: Exposure must be verified through git/history and secret scanning. Deferred local rotation is a documented local-development risk decision until staging/prod injection and Bedrock IAM are ready.
- Step by step tasks to complete it:
  1. Verify `.env` is untracked and inspect commit/push history and secret-sharing evidence without printing secret values.
  2. Record whether local credential rotation is deferred and who owns it.
  3. Fresh staging/prod providers and databases receive separately issued credentials.
  4. Configure AWS Secrets Manager for remaining database, E2B, Qdrant, email, and Groq secrets.
  5. Use ECS IAM/task roles for Bedrock where applicable; do not add an AWS access key to `.env`.
  6. Replace Compose literals with environment variables and add secret scanning to CI.
- Files or folders to create or change: `.gitignore`, `docker-compose.yml`, CI workflow, Secrets Manager configuration, ECS task roles. Keep local values in the ignored `.env`; do not commit a sample env file.
- Acceptance criteria: `.env` exposure status is documented; no secret is tracked; fresh staging/prod secrets are distinct; secret scan passes; Bedrock uses IAM; remaining Bedrock-ready provider keys are in Secrets Manager.
- Verification method: Repository/history secret scan, masked variable inventory, ECS task IAM test, and clean staging startup with injected secrets.
- Depends on: None
- Blocks real customers: Yes — exposed database/provider credentials can allow unauthorized access.

### PR-002 Implement authentication and account lifecycle
- Priority and Gate: P0; Customer UAT
- Implementation status: Implemented in repository as a minimum PR-002 slice. PR-003 two-company deployment verification and PR-004 staging/deployment verification remain required.
- Current state: `/api/v1/query` is protected by a verified active principal and the auth router provides registration, verification, login, refresh, logout, password, and session operations. The implementation also adds the minimum company/user/membership/role and auth migration foundation.
- Evidence: `app/auth/routes.py`, `app/auth/service.py`, `app/auth/models.py`, `app/api/dependencies.py`, `app/api/routes.py`, `alembic/versions/20261230_0001_auth_prerequisites.py`, `app/tests/test_auth.py`
- Gap: No identity principal or protected route exists.
- Step by step tasks to complete it:
  1. Decide and implement token/session mechanism and passwordless or password-based login.
  2. Add logout, expiry, refresh, password reset, and email verification.
  3. Add protected dependencies and apply them to `/health` and `/api/v1/query` as appropriate.
  4. Add token and secret handling, audit events, and secure cookie/header policy.
- Files or folders to create or change: `app/api/dependencies.py`, auth models/services, `app/api/routes.py`, configuration, tests.
- Acceptance criteria: Unauthenticated requests are denied; expired/revoked sessions are denied; reset/verification flows complete safely; logout invalidates active access.
- Verification method: Role-matrix API tests with valid, expired, revoked, malformed, and replayed credentials.
- Implementation evidence:
  - Authentication routes and services are in `app/auth/routes.py` and `app/auth/service.py`.
  - Minimum application identity models and migration are in `app/auth/models.py` and `alembic/versions/20261230_0001_auth_prerequisites.py`.
  - Protected query behavior is in `app/api/routes.py` with dependencies in `app/api/dependencies.py`.
  - Verification at implementation completion: 46 pytest tests passed; Ruff passed; mypy passed; disposable Alembic upgrade/downgrade/upgrade passed.
- Depends on: PR-006, PR-011 Phase A
- Blocks real customers: Yes — no accountable user identity.

### PR-003 Implement authorization and company tenant isolation
- Priority and Gate: P0; Customer UAT
- Implementation status: Partially implemented and locally deployed/verified. Application and analytics databases use separate non-owner runtime roles; admin URLs are absent from the API container. Tenant context, owner/admin/member/viewer permissions, active-company switching, company data sources, chart-aware tenant-filtered cache, RLS, tenant SQL role/search-path execution, Docker-safe demo guard, and a tenant provisioning CLI are implemented. Staging/production deployment and customer-specific source provisioning remain open.
- Evidence: `app/auth/tenant.py`, `app/api/dependencies.py`, `app/auth/routes.py`, `app/auth/models.py`, `app/tools/db_retriever.py`, `app/tools/semantic_cache.py`, `alembic/versions/20261231_0002_tenant_isolation.py`, `docs/tenant-isolation.md`
- Verification evidence: full pytest passed 102 tests (one existing LangGraph deprecation warning); Ruff and mypy passed. Disposable PostgreSQL upgrade/downgrade/upgrade and ORM UUID-to-migration storage tests passed. Local API checks verified the role matrix, two-company company/data-source/audit scoping, unauthorized membership/query denial, role downgrade, multi-company switching, cross-user session denial, email verification, invite acceptance, password reset, refresh/logout, tenant-specific cache hits, and company-scoped cache invalidation. Qdrant test points and synthetic application rows were removed after verification; no LLM provider was called.
- Gap: Equivalent staging/production deployment and customer data-source provisioning have not been verified. Local code and Docker checks do not prove cloud RLS roles, external customer database boundaries, or operational tenant lifecycle.
- Step by step tasks to complete it:
  1. Provision separate application and analytics databases plus non-owner runtime roles in staging; keep admin credentials outside the API environment.
  2. Apply migrations and tenant provisioning in staging, then verify the deployed role matrix and two-company RLS/data-source isolation.
  3. Decide and implement the customer-source onboarding/provisioning path with PR-027, including its credentials and least-privilege boundary.
  4. Verify cache invalidation, customer deletion/retention, and audit behavior in staging before customer UAT.
- Files or folders to create or change: Database migration, auth dependencies, route files, cache, SQL execution, tests.
- Acceptance criteria: Company A cannot read Company B application or analytics rows, SQL, cache entries, or charts; LLM-generated predicates alone cannot grant access; unauthorized IDs are rejected; every mutation is audited.
- Verification method: Two-company negative test suite and direct DB/cache inspection.
- Depends on: PR-002, PR-006, PR-011 Phase A
- Blocks real companies: Yes — staging role verification and a customer-source provisioning path remain open despite the passing local two-company checks.

### PR-004 Secure CORS, headers, and abuse controls
- Priority and Gate: P0; Production
- Current state: Application code now enforces configured CORS/hosts, request-body limits, security headers, trusted-proxy client IP parsing, Redis-backed global/auth/user/company/query rate limits, and progressive login lockout. These changes have targeted regression coverage; real Redis, staging proxy settings, and deployment-side AWS controls remain to be verified.
- Evidence: `app/core/config.py`, `app/core/http_middleware.py`, `app/core/rate_limit.py`, `app/main.py`, `app/auth/routes.py`, `app/api/dependencies.py`, `app/api/routes.py`, `docker-compose.yml`, `app/tests/test_rate_limit.py`
- Gap: Staging must validate real Redis failure behavior, trusted ingress CIDRs, approved browser origins, deployed hostnames, and load policy. AWS WAF/ALB configuration is not present in the repository.
- Step by step tasks to complete it:
  1. Run targeted tests and verify Redis Lua behavior against the staging Redis service.
  2. Set `RATE_LIMIT_REDIS_URL` to the approved TLS endpoint and test Redis outage behavior remains fail-closed.
  3. Configure exact `ALLOWED_HOSTS`, approved HTTPS `AUTH_CORS_ALLOWED_ORIGINS`, and only verified `TRUSTED_PROXY_CIDRS`.
  4. Select company/user/query limits with product and operations using expected use cases and load evidence; current code limits are initial defaults.
  5. Configure AWS WAF and ALB protections in the deployment account and verify forwarded headers, TLS termination, and health checks.
  6. Re-run staging abuse, oversized-body, host/CORS, lockout, and Redis-failure tests.
- Files or folders to create or change: Application files are implemented; staging environment configuration and AWS infrastructure are still required.
- Acceptance criteria: Unknown origins/hosts are denied; headers and request IDs are present; configured limits return generic 429 with retry metadata; lockout activates at tested thresholds; oversized bodies are rejected; Redis outage fails closed without blocking health reporting; trusted proxy tests pass.
- Verification method: Run `pytest app/tests/test_rate_limit.py app/tests/test_auth.py app/tests/test_api.py`; run a staging HTTP test matrix against approved Redis/proxy/WAF configuration; retain deployment evidence for AWS WAF/ALB.
- Depends on: PR-002
- Blocks real customers: Yes — staging and deployment controls must be verified before exposing authenticated company data publicly.

### PR-005 Bound external AI and integration calls
- Priority and Gate: P0; Internal Staging
- Current state: Groq is the only active local provider. The provider-neutral interface, disabled-by-default Bedrock adapter, bounded retries/timeouts, token limits, per-company Redis quota reservations, AI usage ledger, explicit fallback policy, bounded E2B execution, and Qdrant/embedding timeouts are implemented. `BEDROCK_ENABLED=false`; Bedrock cannot be called or used as fallback until explicitly enabled after setup and approval. Local migration `20261231_0003`, ledger RLS/policy/runtime grant, API liveness/readiness, provider controls, and the 174-test full suite have been verified.
- Evidence: `app/core/llm.py`, `app/core/llm_quota.py`, `app/auth/models.py`, `alembic/versions/20261231_0003_ai_usage_ledger.py`, `app/tools/chart_generator.py`, `app/tools/semantic_cache.py`, `app/tests/test_llm.py`
- Gap: Actual staging Redis/database grants, approved live provider behavior, and staging outage/latency behavior remain deployment gates.
- **1. PR-005 local blockers**
  - None remain for the defined local acceptance scope. Verification: Groq success/error/timeout and disabled-Bedrock/no-fallback tests; focused provider tests (20 passed); Redis quota integration tests (3 passed); full pytest (174 passed); Ruff and focused mypy passed; Compose configuration passed.
  - Local application migration `20261231_0003` is current; ledger schema columns, RLS/FORCE RLS, company policy, and runtime INSERT grant are verified. Deployed local API liveness/readiness returned 200/`ok`.
  - Tests/checks made no live Groq, Bedrock, E2B, Resend, or email-provider calls.
- **2. Deferred Bedrock setup after local testing**
  1. Only after local testing, decide whether to provision AWS account/IAM, model access, region, quotas, and billing.
  2. If Bedrock is approved, configure it explicitly and evaluate the provider using synthetic data; keep fallback disabled until setup and approval are complete.
- **3. Staging/production deployment tasks**
  1. Verify isolated Redis/PostgreSQL services, runtime-role grants and ledger RLS, secret injection, provider approval, and fault behavior in staging. Local Compose Redis has persistence disabled; rate-limit/quota counters reset on restart, and no usage-ledger-to-Redis reconstruction exists yet.
  2. Approve model/provider, data handling, quotas, pricing, budgets, and quality criteria before using real-company data.
- **4. Deterministic-chart and circuit-breaker follow-ups**
  1. Deterministic chart-spec generation is not implemented; evaluate it separately from local provider acceptance.
  2. A circuit breaker is not implemented; decide whether it is needed from synthetic staging fault and latency evidence.
- Files or folders to create or change: `app/core/llm.py`, chart/cache modules, configuration, tests.
- Acceptance criteria: Staging calls remain within configured deadlines; provider failures map to stable API errors; quota reservations reconcile in micros; unauthorized fallback is denied; tenant usage records are RLS-protected; E2B cleanup is bounded; cache policy matches the configured mode.
- Verification method: Unit suite, Redis/PostgreSQL integration tests, disposable migration checks, and synthetic-data staging fault-injection/evaluation run.
- Depends on: PR-007
- Blocks real customers: Yes — provider outage or cost runaway affects availability and billing.

### PR-006 Add migrations, backup, and restore
- Priority and Gate: P0; Internal Staging
- Current state: **Local PR-006 controls, disposable-database acceptance, and deployed local API rollout/readiness are verified.** Application Alembic and local/demo Olist DDL remain intentionally separate. The one-off migration runner uses a PostgreSQL session advisory lock and timeout; unit tests verify that a failed migration blocks API rollout. Logical backups use an exported repeatable-read snapshot, private custom-format dump, checksum manifest, and restore checks for empty/distinct targets, revision/schema version, row counts, RLS/policies, and configured grants. Olist seeding defaults disabled and requires local/test guards; destructive reset requires a setting plus two CLI flags.
- Evidence: `app/scripts/migrate.py`, `app/scripts/deploy_local.py`, `app/scripts/database_backup.py`, `app/scripts/seed_db.py`, `app/tests/test_database_operations.py`, `app/tests/test_pr006_database_drill.py`, `docs/database-operations.md`
- **1. PR-006 local blockers**
  - None remain for the defined local rollout scope. The API image built successfully and only the API container was recreated with dependencies left running. Since application Alembic was already at head `20261231_0003`, no migration was run. Liveness and readiness returned HTTP 200/`ok`, OpenAPI exposed 24 paths, and the unauthenticated current-company route returned HTTP 401. Readiness is aggregate and does not expose a per-dependency breakdown. A sanitized post-restart log scan found 0 error lines, 1 warning line, and 0 secret-pattern matches; these health/auth checks made no provider calls.
  - The disposable PostgreSQL 15 `tmpfs` drill verified base→head, repeated head, lock contention, offline SQL, head→base→head, custom-format backup/restore for both databases, checksums, point-consistency marker, RLS/policies, and application/analytics grants. The test creates no Compose DB or persistent volume and removes only its own uniquely named disposable container.
  - Seed schema creation and CSV loading are separate modes; reset is rejected unless local/test target, `ALLOW_DESTRUCTIVE_SEED_RESET=true`, `--reset`, and `--confirm-reset` are all present. Unit tests cover disallowed profiles/targets, schema/data separation, and reset guards.
  - Before/after aggregates matched across all nine application tables and eight Olist tables; application revision remained `20261231_0003`. Company and usage-ledger RLS, forced RLS, policies, and the runtime INSERT privilege remained present. The runtime role is not superuser or `BYPASSRLS`; its usage-ledger SELECT/UPDATE/DELETE privileges were also present before and after the rollout. Existing application/Olist data was not reset, overwritten, backed up, restored, truncated, or downgraded.
- **2. Deferred staging/production work**
  1. PR-007 environment separation and PR-026 AWS landing-zone/account controls remain prerequisites to AWS staging; neither RDS nor ECS migration tasks were provisioned or tested.
  2. Configure RDS backup/PITR, restore access, encryption, monitoring, retention, RPO/RTO, deletion protection, and a staging restore drill. These are product/operations decisions; no targets are inferred here.
  3. Implement CI/CD gating so the migration one-off task succeeds before application rollout, and rehearse expand/contract migration and application rollback.
  4. Verify database roles and grants in deployed staging, then restore into an isolated staging target and run API/readiness/tenant-isolation checks before any real-company data.
  5. Decide whether local/demo Olist fixtures belong in staging. Before real-company staging data, inventory and purge any demo rows/data-source assignments with the documented count and isolation checks; no automatic staging purge is implemented.
- **3. Data recovery and seed follow-ups**
  1. PostgreSQL roles/memberships are cluster-scoped and are not included in per-database dumps; provision and verify them before restore.
  2. Local Compose Redis persistence is disabled. Its quota/rate-limit counters reset on restart, and there is no reconstruction from the durable usage ledger; decide persistence or implement and test reconstruction before staging.
  3. Qdrant cache recovery is not automated; decide whether cache contents are rebuilt or backed up and verify tenant scope/expiry after recovery.
  4. Select backup retention, encrypted storage, backup ownership/alerts, restore approval, and restore objectives explicitly.
- Files or folders to create or change: migration directory/configuration, `seed_db.py`, deployment scripts, runbooks.
- Acceptance criteria: Local migration/backup/restore/seed controls pass on disposable PostgreSQL and the guarded local API rollout/readiness check succeeds; staging additionally requires the deferred infrastructure, deployment pipeline, operational decisions, and a deployed restore/rollback rehearsal.
- Verification method: `pytest -q app/tests/test_database_operations.py app/tests/test_ingestion.py app/tests/test_pr006_database_drill.py`, Ruff, mypy, and the documented disposable PostgreSQL drill.
- Depends on: PR-007, PR-026
- Blocks real customers: Yes — data loss or failed schema change can damage customer data.

### PR-007 Separate environments and document configuration
- Priority and Gate: P0; Staging
- Current state: Settings support `.env` and environment variables. Local values are added directly to the ignored `.env`; the tracked `.env.example` has been removed. Compose defaults API docs off and startup rejects docs enabled in staging/production.
- Evidence: `app/core/config.py`, `app/main.py`, `docker-compose.yml`, `.gitignore`, `docs/configuration.md`
- Gap: A clean environment cannot be provisioned without discovery and the same data/config assumptions can leak across environments.
- Step by step tasks to complete it:
  1. Document required setting names and defaults; add local values directly to the ignored `.env` and use the deployment secret store outside local development.
  2. Reject unsafe local defaults in staging/prod.
  3. Define separate database, cache, storage, provider account, and key policy per environment.
  4. Remove hardcoded Compose credentials and local-only URL defaults.
- Files or folders to create or change: `.gitignore`, `app/core/config.py`, `docker-compose.yml`, deployment config, and the ignored local `.env`.
- Acceptance criteria: Clean staging boots with only documented variables; local/prod databases are visibly separated; required secrets fail startup if absent.
- Verification method: Build a clean container and start it with staged environment variables.
- Depends on: PR-001
- Blocks real customers: Yes — configuration drift risks wrong provider/database usage.

### PR-008 Implement CI/CD and deployment rollback
- Priority and Gate: P0; Internal Staging
- Current state: CI and deploy workflows contain comments only. Terraform files contain comments only. Docker image exists. No branch/release policy or CD implementation is present.
- Evidence: `.github/workflows/ci.yml:1`, `.github/workflows/deploy.yml:1`, `app/infra/main.tf:1`, `app/infra/backend.tf:1`
- Gap: No automated build/test/deploy/migration/rollback pipeline or provisioned staging.
- Step by step tasks to complete it:
  1. Implement CI build, test, lint, typecheck, secret scan, dependency scan, and container image scan.
  2. Push immutable images with digests to Amazon ECR.
  3. Use GitHub Actions AWS OIDC and least-privilege deployment roles.
  4. Deploy ECS Fargate behind an ALB and execute migrations as a one-off ECS task.
  5. Provision with Terraform remote state and separate environment state/account structure.
  6. Implement smoke tests, previous-image rollback, and rollback rehearsal.
- Files or folders to create or change: `.github/workflows/*`, `app/infra/*`, Docker, Makefile.
- Acceptance criteria: A clean commit reaches staging through CI/CD; failed migration stops deploy; previous image is deployable; rollback is rehearsed.
- Verification method: Deploy a clean commit and deliberately verify migration rollback and previous-image restore.
- Depends on: PR-001, PR-006, PR-007
- Blocks real customers: Yes — no safe deployment or rollback path.

### PR-009 Add observability and operations monitoring
- Priority and Gate: P0; Customer UAT
- Current state: JSON stdout logging exists, one `/health` route checks DB, and startup/shutdown logs exist. There are no liveness/readiness separation, metrics, tracing, correlation ID, external error tracking, Bedrock invocation metrics, uptime, or alert configuration.
- Evidence: `app/core/logging.py:8-28`, `app/api/routes.py:15-22`, `app/main.py:16-21`
- Gap: Operators cannot correlate requests or prove Qdrant/Groq/E2B/PostgreSQL health.
- Step by step tasks to complete it:
  1. Add a minimal public liveness endpoint and a readiness endpoint for ECS/ALB; keep detailed diagnostics admin-only or dashboard-only.
  2. Do not call Bedrock on every health check. Use a separate controlled synthetic canary if needed.
  3. Add request/correlation IDs and structured fields.
  4. Export CloudWatch metrics for Bedrock throttles, latency, token counts, provider errors, ECS/RDS health, and cache behavior.
  5. Add cost/budget alarms and per-company usage alarms once tenant identity exists.
  6. Add dashboards, uptime checks, alert tests, PII/secret redaction, and runbooks.
- Files or folders to create or change: logging/main/routes, middleware, infrastructure monitoring, runbook docs.
- Acceptance criteria: Synthetic transaction emits correlation ID and metrics; Bedrock failure is not masked by liveness; readiness failure and alert tests work; PII/token data is absent from logs.
- Verification method: Trigger a test dependency failure and confirm alert, dashboard, and log correlation.
- Depends on: PR-005, PR-007, PR-026
- Blocks real customers: Yes — incidents cannot be detected or traced quickly.

### PR-010 Implement AI evaluation and output guardrails
- Priority and Gate: P0; Before Customer UAT
- Current state: An evaluation placeholder and golden JSON exist; no runner or schema. Prompts are embedded in code and there is no prompt version, output schema validation, PII policy, or fallback for synthesis failure.
- Evidence: `app/evals/run_evals.py:1`, `app/evals/golden_dataset.json`, `app/tools/sql_generator.py:14-61`, `app/agent/nodes.py:16-24,107-134`
- Gap: Generated SQL and answers are not measured or version-controlled beyond code.
- Step by step tasks to complete it:
  1. Implement a Groq-baseline and Bedrock-candidate evaluation runner with explicit SQL/answer cases.
  2. Record approved pass thresholds for accuracy, valid SQL, execution/result correctness, unsafe-SQL rejection, latency, tokens, and cost; zero cross-tenant leakage.
  3. Store prompt, model, provider, and guardrail versions.
  4. Validate SQL and synthesis/JSON outputs before use.
  5. Add prompt PII minimization, guardrail false-positive evaluation, and log suppression.
  6. Add negative cases for harmful, inaccessible, and fabricated answers.
- Files or folders to create or change: `app/evals`, prompt modules, agent nodes, CI.
- Acceptance criteria: Evaluation suite runs in CI; unsafe SQL, hallucinated numbers, and prompt PII cases fail; model/prompt version is recorded.
- Verification method: Run golden and negative evaluation suites and verify machine-readable report.
- Depends on: PR-007, PR-029
- Blocks real customers: Yes — untested model behavior can execute wrong SQL or expose/invent data.

### PR-011 Build company provisioning and first-admin lifecycle
- Priority and Gate: P0; First Real Company
- Current state: No company entity, invite flow, first admin creation, onboarding route, or provisioning system exists.
- Evidence: No company/user models or routes found in `app/api/`, `app/core/`, `app/data/`, or `app/scripts/`
- Gap: The application cannot model or onboard a customer company.
- Phase A — company, user, membership, and role data model:
  1. Add company, user, membership, role, invite, and tenant identifiers.
  2. Add migrations and database-level tenant enforcement.
  3. Add audit ownership and lifecycle timestamps.
- Phase B — provisioning, first-admin, invite, and onboarding:
  1. Implement first admin bootstrap and invite/acceptance.
  2. Implement company-scoped users, roles, deactivation, and invitations.
  3. Provision isolated database/cache namespace or enforce explicit tenant predicates.
  4. Record onboarding and audit events.
- Step by step tasks to complete it:
  1. Complete Phase A before authentication.
  2. Implement authentication in PR-002.
  3. Implement authorization and isolation in PR-003.
  4. Complete Phase B provisioning and onboarding.
- Files or folders to create or change: New auth/company modules, migration, routes, tests, onboarding docs.
- Acceptance criteria: Pilot company receives one owner, invited users work only in that tenant, deactivated users lose access, and provisioning is audited.
- Verification method: End-to-end onboarding test and database/cache two-company isolation test.
- Depends on: PR-006, PR-007
- Blocks real customers: Yes — a company cannot be created or administered safely.

### PR-012 Add role, tenancy, security, and negative test coverage
- Priority and Gate: P1; Internal Staging
- Current state: 142 tests pass locally and cover endpoints, auth, role permissions, tenant SQL boundaries, rate limits, SQL/PII, cache, chart, agent retries, ingestion, and disposable real-Redis enforcement/lockout behavior. Most API/integration coverage remains mocked or local SQLite and does not prove deployment-level two-company isolation or live provider behavior.
- Evidence: `app/tests/test_api.py`, `app/tests/test_auth.py`, `app/tests/test_rate_limit.py`, `app/tests/test_tenant_isolation.py`, `app/tests/test_pr3_postgres_integration.py`, `app/tests/test_agent.py`, `app/tests/test_sql_tools.py`
- Gap: Staging needs real-PostgreSQL role/tenant tests, provider-failure checks, and operational smoke tests before the security claims can be accepted for launch.
- Step by step tasks to complete it:
  1. Add role matrix tests for all roles.
  2. Add two-company positive/negative isolation tests.
  3. Mock Groq and Bedrock success, throttling, timeout, access denied, malformed output, invalid SQL, and synthesis failure.
  4. Add malformed SQL, auth replay, CORS, 429, provider timeout, and cache isolation tests.
  5. Add synthetic-data integration tests against disposable PostgreSQL/Qdrant.
  6. Keep live Bedrock tests out of every pull request unless approved by cost/flakiness controls.
- Files or folders to create or change: `app/tests/`, CI workflow, test fixtures.
- Acceptance criteria: Security suite fails on one cross-tenant result or missing auth; all P0 routes have negative coverage.
- Verification method: Run unit, integration, and staged E2E suites with a clean disposable environment.
- Depends on: PR-002, PR-003, PR-007
- Blocks real customers: Yes — launch without these checks does not prove isolation.

### PR-013 Protect prompts, logs, and AI audit trails
- Priority and Gate: P1; Production
- Current state: SQL/database errors can be logged into state and exception logs; the logger has no redaction. Question data and 25-row synthesis preview are sent to Groq; semantic cache stores questions/SQL/rows.
- Evidence: `app/agent/nodes.py:125-134`, `app/tools/semantic_cache.py:98-123`, `app/core/logging.py:8-16`
- Gap: PII policy, prompt versioning, cache retention, and sensitive-action audit trail are absent.
- Step by step tasks to complete it:
  1. Inventory PII sent to providers/cache/logs.
  2. Implement redaction and policy-based field filtering.
  3. Minimize SQL prompts to question plus approved schema and synthesis to necessary masked/aggregated rows.
  4. Version prompts and record model/provider/prompt/guardrail metadata.
  5. Record the Bedrock processing Region and invocation-logging decision.
  6. Evaluate Bedrock guardrails and classify E2B/Qdrant subprocessors.
  7. Add audit events for queries and chart/workflow side effects.
  8. Define cache, CloudWatch, Bedrock invocation, S3 artifact, and log retention.
- Files or folders to create or change: prompt/node/tool modules, logging, cache, audit data model.
- Acceptance criteria: Secrets and masked PII do not appear in logs/cache/provider payload unless policy allows it; every AI query has an audit record.
- Verification method: Send sensitive fixture values and search logs/cache/provider mock payloads.
- Depends on: PR-009, PR-010
- Blocks real customers: Yes — personal data handling must be controlled.

### PR-014 Improve API semantics and response handling
- Priority and Gate: P1; Production
- Current state: Query request is bounded and returns 500 rows; there is no pagination/filter/sorting contract, and health always returns 200 even degraded.
- Evidence: `app/api/schemas.py:12-29`, `app/api/routes.py:15-22`, `app/tools/db_retriever.py:68-94`
- Gap: API behavior is limited and inconsistent for degraded status and large result handling.
- Step by step tasks to complete it:
  1. Define an explicit success/error response schema.
  2. Map throttled, timeout, model-unavailable, access-denied, quota-exhausted, invalid-output, and provider-unavailable states to stable API categories.
  3. Return appropriate degraded/readiness statuses and retry metadata.
  3. Add pagination/filter/sorting only to routes that expose collection resources.
  4. Prevent partial chart/cache errors from masquerading as query success.
- Files or folders to create or change: `app/api/schemas.py`, `app/api/routes.py`, health handler.
- Acceptance criteria: Failure cases use documented status/detail fields and health readiness semantics are testable.
- Verification method: API contract tests for 200/400/422/429/500/503 and partial workflow outcomes.
- Depends on: PR-004, PR-009
- Blocks real customers: Yes — ambiguous failure semantics complicate safe integration.

### PR-015 Implement data export, deletion, and retention
- Priority and Gate: P1; First Real Company
- Current state: Olist data is public sample data. No company account deletion, export, retention, or hard/soft-delete policy exists.
- Evidence: `app/data/olist_schema.sql:3-67`, no account/company route or module found in `app/`
- Gap: Real company lifecycle cannot satisfy data exit and deletion needs.
- Step by step tasks to complete it:
  1. Decide retention periods and deletion policy.
  2. Implement company export and asynchronous S3-delivery if needed.
  3. Implement account/company deletion and purge verification across RDS/analytics data, semantic cache, application and CloudWatch logs, Bedrock invocation logs, S3 exports, and E2B artifacts.
  4. Apply provider retention/export constraints and backup deletion/restoration cancellation rules.
  5. Record deletion/export audit events.
- Files or folders to create or change: New data-rights service/routes, migration, jobs/runbook, tests.
- Acceptance criteria: Export contains only company data; deletion removes active/cache/provider copies as policy defines; audit is retained.
- Verification method: End-to-end export and deletion with database/cache/provider test fixtures.
- Depends on: PR-003, PR-006, PR-011 Phase B
- Blocks real customers: Yes — no safe exit or deletion process.

### PR-016 Establish load, cache, and capacity targets
- Priority and Gate: P1; Scale
- Current state: SQLAlchemy pool, 500-row cap, Qdrant cache, and LLM/chart calls exist. No load test or target/caching strategy is present.
- Evidence: `app/core/database.py:12-20`, `app/tools/db_retriever.py:68-94`, `app/tools/semantic_cache.py:34-44`
- Gap: Capacity and slow-query behavior are unknown.
- Step by step tasks to complete it:
  1. Have Product decide concurrency, latency, and availability targets.
  2. Profile likely SQL queries and add indexes.
  3. Load-test ECS, ALB, RDS pools, FastEmbed memory, cache, Groq/Bedrock quotas, and E2B under expected concurrency.
  4. Measure Bedrock RPM/TPM/headroom and test throttling behavior.
  5. Add explicit cache TTL/size policy and N+1 review.
- Files or folders to create or change: load test scripts, indexes/migrations, configuration, dashboards.
- Acceptance criteria: Product-approved targets are met in staging and bottlenecks trigger alarms.
- Verification method: Repeatable load test with reports for latency, pool saturation, Qdrant misses, and provider errors.
- Depends on: PR-009
- Blocks real customers: No for one pilot, but Yes for many companies.

### PR-017 Decide and implement product frontend readiness
- Priority and Gate: P1; First Real Company
- Current state: This is explicitly an API-only application; no frontend exists.
- Evidence: README objective: `README.md:12-18`; no frontend package/files in repository inventory
- Gap: Product must decide whether first company operates through API/BI integration or requires UI.
- Step by step tasks to complete it:
  1. Decide API-only pilot versus frontend launch.
  2. If required, choose S3/CloudFront static hosting or ECS-hosted server-rendered frontend.
  3. Add protected pages and role matrix.
  3. Implement loading, empty, error, validation, logout-expiry, and accessibility states.
  4. Remove dummy/debug UI and test responsive behavior.
- Files or folders to create or change: Product decision; new frontend or API docs if API-only.
- Acceptance criteria: User-facing pilot flow is approved, accessible, protected, and free of dummy data.
- Verification method: UAT across supported roles/devices and route-protection tests.
- Depends on: PR-002, PR-003
- Blocks real customers: Depends on product — Yes if a UI is required, No for an API-only contract.

### PR-018 Create support, incident, and UAT operations
- Priority and Gate: P1; First Real Company
- Current state: No support channel, runbooks, status process, incident escalation, UAT checklist, or acceptance criteria exist.
- Evidence: No runbook/support files found; `README.md:449-459` only identifies gaps
- Gap: Pilot launch has no operational ownership or customer communication plan.
- Step by step tasks to complete it:
  1. Define support owner and escalation path.
  2. Create runbooks for Bedrock throttling/access/quota, Groq fallback, DB/RDS failover, ECS rollback, cache purge, chart, and auth failures.
  3. Create staging UAT checklist and first-company acceptance criteria.
  4. Add status communication and incident severity process.
- Files or folders to create or change: `docs/runbooks/`, support/onboarding docs, status process.
- Acceptance criteria: Named owner acknowledges a test page and follows a rehearsed incident path; UAT sign-off is documented.
- Verification method: Pager/alert drill and tabletop incident exercise.
- Depends on: PR-009
- Blocks real customers: Yes — customer incidents need ownership and communication.

### PR-019 Define queue and backpressure strategy
- Priority and Gate: P1; Scale
- Current state: LangGraph runs synchronously in request handling. Chart and LLM work can block API requests; no queue, worker, or scheduled job exists.
- Evidence: `app/api/routes.py:31-63`, `app/agent/nodes.py:27-134`
- Gap: Traffic spikes have no independent retry, backpressure, or worker scaling.
- Step by step tasks to complete it:
  1. Decide synchronous versus asynchronous workflow model.
  2. Add SQS plus an ECS worker only if query, chart, export, or email processing requires it.
  3. Add idempotency keys and dead-letter/retry policy.
  4. Add worker autoscaling and stale-job cleanup.
- Files or folders to create or change: new queue/worker modules, infrastructure, API route, tests.
- Acceptance criteria: Burst load queues without duplicate side effects and failed jobs retry or dead-letter safely.
- Verification method: Inject provider delay and repeated retries in load tests.
- Depends on: PR-005, PR-016
- Blocks real customers: No for pilot; Yes for scale.

### PR-020 Decide legal, privacy, and customer terms
- Priority and Gate: P1; First Real Company
- Current state: No terms, privacy, DPA, support, or deletion pages are found. The application sends questions and row previews to Groq and stores cache payloads.
- Evidence: No terms/privacy routes/files found; `app/agent/nodes.py:125-134`, `app/tools/semantic_cache.py:98-123`
- Gap: Legal/product obligations and customer contract terms are unimplemented and not declared.
- Step by step tasks to complete it:
  1. Product/Legal decide AWS/Bedrock terms, data residency, privacy, retention, DPA, subprocessors, AI disclosure, and customer consent.
  2. Publish documents or document API-only contract terms.
  3. Add customer-facing links if a UI exists.
  4. Record company consent/version.
- Files or folders to create or change: Legal documents or application pages; company agreement data model.
- Acceptance criteria: Company-specific acceptance is recorded and current terms are linked.
- Verification method: Legal/Contract review and audit record check.
- Depends on: PR-011
- Blocks real customers: Yes if required by jurisdiction/contract; otherwise product decision.

### PR-021 Complete setup and operational documentation
- Priority and Gate: P1; Staging
- Current state: README and configuration/auth/tenant docs exist and now document provider/quota/cache settings. A seed Make target, complete CI/CD, operator/onboarding runbooks, and deployment-specific API documentation remain incomplete or absent.
- Evidence: `Makefile:1-17` has no seed target; provider configuration is documented in `docs/configuration.md`.
- Gap: A clean operator cannot provision, document, diagnose, or onboard reliably.
- Step by step tasks to complete it:
  1. Generate API OpenAPI documentation and add auth/error examples.
  2. Correct README setup and deployment claims.
  3. Add AWS architecture, staging/prod setup, migration, seed, backup, incident, customer onboarding, and Bedrock spike runbooks.
  4. Add provider decision record, model-selection record, quota/cost model, architecture, and dependency account ownership.
- Files or folders to create or change: `README.md` would normally change, but it is excluded by this audit; create `docs/`, OpenAPI examples, and scripts.
- Acceptance criteria: A clean operator completes staging setup and rollback from docs only.
- Verification method: Two-person dry run on a clean environment.
- Depends on: PR-007, PR-008
- Blocks real customers: Yes — onboarding/support cannot be reliable.

### PR-022 Add idempotency for workflow actions
- Priority and Gate: P2; Production
- Current state: Only two routes exist and one is a read/query endpoint. Semantic cache uses a deterministic question hash. No explicit idempotency key or replay protection exists.
- Evidence: `app/api/routes.py:25-63`, `app/tools/semantic_cache.py:102-123`
- Gap: Retries may trigger provider charges or chart/workflow side effects and lack a formal replay contract.
- Step by step tasks to complete it:
  1. Define idempotency key and TTL for workflow actions.
  2. Return cached response for repeated key before Bedrock/Groq/E2B calls.
  3. Reject conflicting payloads for an existing key.
  4. Count provider and chart charges only once for repeated workflow retries.
- Files or folders to create or change: Query route/schema, cache/model, tests.
- Acceptance criteria: Repeated key/payload creates no duplicate provider charge or result; conflict is 409.
- Verification method: Repeated HTTP requests with the same/different payload and provider call counters.
- Depends on: PR-005
- Blocks real customers: No for a read-only pilot, but Yes for any paid/mutating workflow.

### PR-023 Define semantic cache retention and invalidation
- Priority and Gate: P0; Customer UAT
- Current state: Qdrant cache has no TTL, tenant isolation, per-company namespace, or invalidation policy. It stores rows and chart content.
- Evidence: `app/tools/semantic_cache.py:98-123`
- Gap: Stale or sensitive customer data can persist indefinitely.
- Step by step tasks to complete it:
  1. Add tenant namespace/key and TTL.
  2. Define invalidation on data/company changes.
  3. Set max payload size and retention.
  4. Prefer not caching result rows for the first real-company pilot unless isolation, TTL, invalidation, and deletion are proven.
- Files or folders to create or change: `app/tools/semantic_cache.py`, migration/configuration, tests.
- Acceptance criteria: Stale entries expire or are invalidated and tenant boundaries prevent cross-company hits.
- Verification method: Two-company cache test plus TTL/deletion verification.
- Depends on: PR-003
- Blocks real customers: Yes — tenant-scoped cache isolation is required before first real company.

### PR-024 Separate seed/dummy data from production
- Priority and Gate: P2; Staging
- Current state: Olist schema/data modes are separate, disabled by default, limited to local/test app environments and local PostgreSQL, and reset requires explicit environment and CLI confirmation. The staging demo-data inventory/purge process is documented but not deployed or executed.
- Evidence: `app/scripts/seed_db.py`, `app/tests/test_ingestion.py`, `docs/database-operations.md`, `app/data/raw/`
- Gap: Staging/production AWS account guards and purge verification are not implemented or run.
- Step by step tasks to complete it:
  1. Keep the seed profile disabled in deployed environments and verify that no production runtime URL is used by local seed operators.
  2. After PR-007/026, enforce AWS account/environment/deployment guards preventing seed/reset outside an explicitly synthetic internal environment.
  3. Before real-company staging data, inventory, remove, and verify Olist/demo source assignments and rows using the documented process.
- Files or folders to create or change: `app/scripts/seed_db.py`, environment config, CI/deploy checks.
- Acceptance criteria: Production startup cannot truncate/load Olist data; staging/dummy purge is verified.
- Verification method: Run seed/reset against disposable protected environments and confirm production guard rejects it.
- Depends on: PR-006, PR-007
- Blocks real customers: Yes if dummy Olist data would be presented as customer data.

### PR-025 Add feature flags and deployment strategy
- Priority and Gate: P2; Production
- Current state: No feature flags or rollout/rollback strategy is implemented.
- Evidence: `app/main.py:24-39`, `app/api/routes.py:25-63`
- Gap: Chart/provider behavior cannot be disabled independently and no documented rollout strategy exists.
- Step by step tasks to complete it:
  1. Add feature flags for chart/E2B, cache, provider fallback, Groq/Bedrock model, guardrail, and vector provider.
  2. Document canary/maintenance/zero-downtime policy.
  3. Rehearse rollback independent of data schema changes.
- Files or folders to create or change: configuration/provider modules, deployment runbooks/workflows.
- Acceptance criteria: An operator disables each external feature without redeployment and production rollback is rehearsed.
- Verification method: Toggle flags in staging and verify requests degrade safely.
- Depends on: PR-008, PR-009
- Blocks real customers: No for one pilot, but improves production safety.

### PR-026 AWS landing zone and account baseline
- Priority and Gate: P0; Internal Staging
- Current state: No AWS account structure or landing-zone configuration is present. `.github/workflows/` and `app/infra/` contain placeholders.
- Evidence: `.github/workflows/ci.yml:1`, `.github/workflows/deploy.yml:1`, `app/infra/main.tf:1`, `app/infra/backend.tf:1`
- Gap: AWS staging/production lacks account separation, identities, audit, security monitoring, budgets, ownership, and tagging.
- Step by step tasks to complete it:
  1. Establish separate staging and production AWS accounts where practical.
  2. Configure IAM Identity Center, MFA, role separation, root-user restrictions, and account ownership.
  3. Enable CloudTrail and central logging.
  4. Enable GuardDuty and Security Hub, define remediation ownership, and set budgets and cost tags.
  5. Establish top-level Terraform structure and separate environment remote state.
- Files or folders to create or change: Top-level `infra/`, AWS IAM/SSO policies, GitHub environments, account-level documentation.
- Acceptance criteria: No root usage; non-human deployment uses OIDC; audit/security/budget controls are active; staging/prod state and ownership are separate.
- Verification method: IAM/CloudTrail audit, AWS security-dashboard review, budget-alert test, and Terraform state inspection.
- Depends on: PR-007
- Blocks real customers: Yes — staging and production cannot be operated safely without an account baseline.

### PR-027 Customer data ingestion and analytics database architecture
- Priority and Gate: P0; Before Customer UAT
- Current state: The system has only the public Olist CSV dataset and no company data onboarding or analytics database boundary.
- Evidence: `app/data/raw/`, `app/scripts/seed_db.py:17-112`, `app/data/olist_schema.sql:1-67`
- Gap: A real company data path, tenant data model, schema discovery, refresh behavior, and data freshness are not defined.
- Step by step tasks to complete it:
  1. Decide among CSV/Excel upload, managed ETL, direct read-only customer database connection, and external connectors.
  2. Separate application metadata/auth/audit tables from customer analytics data.
  3. Implement tenant-bound schema discovery and schema versioning.
  4. Define validation, data freshness, refresh/import scheduling, and failure/retry behavior.
  5. Provision read-only analytics roles that cannot access password hashes, session/invite tokens, audit/application secrets, or the application database.
  6. Select tenant enforcement: RLS, tenant views/schema/database, or direct customer database connections.
- Files or folders to create or change: New ingestion modules/jobs, migrations, analytics schema, read-only roles, upload/export storage, tests.
- Acceptance criteria: Pilot company data is isolated, schema and freshness are visible, refresh is reproducible, and generated SQL cannot access application secrets or another tenant.
- Verification method: Synthetic-company CSV/upload and direct-database/connector negative tests, schema drift tests, and database privilege inspection.
- Depends on: PR-006, PR-011 Phase A, PR-003
- Blocks real customers: Yes — no approved mechanism exists to ingest and isolate company analytics data.

### PR-028 Domain, DNS, TLS, and transactional email
- Priority and Gate: P1; Customer UAT
- Current state: No domain, TLS, DNS, email sender, invite, password-reset, bounce, or complaint process exists.
- Evidence: No domain/email configuration or route found in `app/`; `docker-compose.yml:1-58` exposes only local ports.
- Gap: The application cannot securely send invitations or account/reset email or serve a production domain.
- Step by step tasks to complete it:
  1. Decide the owned domain and frontend/API DNS names.
  2. Configure Route 53 and ACM certificate validation.
  3. Decide Resend or SES and production sender limits. Resend requires `RESEND_API_KEY`, `EMAIL_FROM`, and a verified sending domain.
  4. Configure SPF, DKIM, DMARC, bounce, complaint, and suppression handling.
  5. Implement invite and password-reset email flows only after auth and secrets are ready.
- Files or folders to create or change: Domain/DNS infrastructure, email sender module, auth routes/templates, Secrets Manager, runbooks.
- Acceptance criteria: HTTPS is valid; verified sender identity passes; invite/reset messages deliver; bounces/complaints are processed and suppressed; production limits are approved.
- Verification method: DNS/TLS inspection, controlled mailbox delivery test, and bounce/complaint simulation.
- Depends on: PR-002, PR-006, PR-008
- Blocks real customers: Yes if passwordless/invite email is required.

### PR-029 Bedrock model selection, quota, and unit economics
- Priority and Gate: P0; Before Customer UAT
- Current state: Bedrock Converse adapter, model/Region settings, provider quota accounting, and configured unit pricing are implemented. No account-verified model/inference profile, Region, quota, guardrail, quality result, or provider decision is verified.
- Evidence: `app/core/llm.py`, `app/core/llm_quota.py`, `app/core/config.py`, `app/main.py`, `app/tests/test_llm.py`
- Gap: Complete the Bedrock spike and make a provider decision from account, quality, cost, data-handling, and customer-terms evidence.
- Step by step tasks to complete it:
  1. Record candidate Bedrock models and exact account-verified model/inference-profile IDs.
  2. Verify Region, data residency, India geographic inference, and cross-Region inference implications.
  3. Verify IAM, provider quotas, guardrail behavior, and application inference profiles.
  4. Compare Groq and Bedrock SQL/synthesis quality, latency, token usage, and cost per successful query.
  5. Configure budget alerts and confirm ledger/quota accounting in staging; decide on-demand versus provisioned throughput.
  6. Record Go, No-go, or Conditional go and expiry/owner details.
- Files or folders to create or change: Future provider configuration, evaluation reports, budget/CloudWatch config, provider decision record.
- Acceptance criteria: Mandatory approved thresholds are documented and met, provider and Region/legal approval are recorded, and no silent provider switch exists.
- Verification method: Completed Bedrock spike with synthetic data, account quota/IAM evidence, evaluation report, and legal/finance sign-off.
- Depends on: PR-007
- Blocks real customers: Yes — Bedrock selection or explicit Groq fallback must be decided before customer UAT.

### PR-030 Disaster recovery and Region strategy
- Priority and Gate: P1; Production
- Current state: RTO/RPO, RDS resilience, cross-Region backups, Terraform rebuild, and Bedrock recovery Region are not defined.
- Evidence: No operational infrastructure beyond placeholder Terraform; `app/infra/` contains no resources.
- Gap: Recovery objectives and provider/data Region strategy are unknown.
- Step by step tasks to complete it:
  1. Product/operations approve RTO and RPO.
  2. Enable RDS Multi-AZ and point-in-time recovery; define backup retention.
  3. Decide whether cross-Region backup copy or recovery Region is required.
  4. Verify Terraform rebuild from state and run ECS/RDS restore drills.
  5. Record whether a Bedrock Region is only an inference destination or also a recovery Region.
- Files or folders to create or change: Infra modules, backup policies, DR runbooks, recovery test scripts.
- Acceptance criteria: Restore/rebuild is tested within approved RTO/RPO and cross-Region limitations are documented.
- Verification method: Scheduled restore, RDS failover, ECS rebuild, and tabletop/actual Region recovery exercise.
- Depends on: PR-006, PR-026
- Blocks real customers: No for a single carefully controlled pilot, but Yes for a production/scale launch.

## 11. Step by Step Roadmap in Execution Order

### Phase 0: Product decisions required before sizing or launch
- Requirement IDs: PR-017, PR-020, PR-027, PR-029, PR-030
- Entry criteria: Business owner, pilot company profile, and contract/AI privacy constraints are available.
- Exit criteria:
  - API-only versus frontend decision recorded.
  - Customer data ingestion model, tenant database enforcement, load targets, RTO/RPO, and legal terms are decided.
  - Bedrock evaluation criteria and provider fallback policy are documented.
- Product decisions required:
  - API-only versus frontend.
  - Roles and permissions.
  - CSV/Excel, ETL, direct database, or connector ingestion.
  - Tenant database enforcement.
  - Load, latency, availability, cost, RTO, and RPO targets.
  - Bedrock Region/residency/guardrail and customer terms.

### Phase 1: Provider contract and evaluation foundation
- Requirement IDs: PR-007 -> PR-005 -> PR-010 -> PR-029
- Entry criteria: Provider and AWS decisions are recorded; no code changes implement infrastructure.
- Exit criteria:
  - Groq remains local-only and the provider-neutral contract is testable.
  - Evaluation harness and provider mocks exist.
  - Bedrock spike completes and is approved or explicitly rejected.

### Phase 2: Application database and AWS internal-staging foundation
- Requirement IDs: PR-026 -> PR-001 -> PR-006 -> PR-027 -> PR-008 -> PR-007 -> PR-024
- Entry criteria: Provider contract and AWS account ownership are available.
- Exit criteria:
  - AWS staging account and Secrets Manager/IAM baseline exist.
  - Synthetic Olist/test-company migrations run on disposable RDS/PostgreSQL.
  - ECS/ECR/ALB deployment and OIDC are reproducible.
  - No Olist/reset operation is allowed outside synthetic test controls.

### Phase 3: Identity, tenant isolation, and onboarding foundation
- Requirement IDs: PR-011 Phase A -> PR-002 -> PR-011 Phase B -> PR-003 -> PR-023 -> PR-004
- Entry criteria: Application/analytics database and provider contract are ready.
- Exit criteria:
  - Company/user/membership/role model exists.
  - Authentication and provisioning are implemented.
  - Database-enforced tenant isolation and tenant cache isolation pass negative tests.
  - AWS WAF/ALB/application abuse controls pass.

### Phase 4: Internal staging deployment and validation
- Requirement IDs: PR-008 -> PR-009 -> PR-012 -> PR-021 -> PR-018
- Entry criteria: Identity and tenant isolation pass synthetic tests.
- Exit criteria:
  - Access-restricted synthetic staging is deployed.
  - Role, provider-failure, and two-company tests pass.
  - CloudWatch dashboards and alerts pass controlled tests.
  - Internal staging is signed off before customer UAT.

### Phase 5: Customer UAT staging
- Requirement IDs: PR-027 -> PR-029 -> PR-013 -> PR-028 -> PR-020 -> PR-015
- Entry criteria: Internal staging gate passes; provider approval for real-company data is explicit—complete Bedrock setup and approve it, or explicitly approve Groq for that data.
- Exit criteria:
  - Auth/tenancy/audit/provider parity/data controls pass.
  - Customer UAT uses the explicitly approved provider; if Bedrock is selected, it must be configured and approved before use.
  - Domain, email, export/deletion, legal, and support conditions are ready.

### Phase 6: Production hardening and deployment
- Requirement IDs: PR-006 -> PR-008 -> PR-009 -> PR-022 -> PR-025 -> PR-030
- Entry criteria: Customer UAT gate passes and production AWS accounts/secrets are ready.
- Exit criteria:
  - Multi-AZ ECS/RDS, TLS, WAF, backups/PITR, restore, rollback, and DR rehearsal pass.
  - Production provider freeze and quotas are approved.

### Phase 7: First real company pilot and hypercare
- Requirement IDs: PR-011 Phase B -> PR-003 -> PR-015 -> PR-018 -> PR-017
- Entry criteria: Production and Customer UAT gates pass.
- Exit criteria:
  - One company is provisioned, tested for isolation, exported/deleted, and accepted.
  - Hypercare dashboards, alerts, support, and incident drills prove stable operation.

## 12. Internal Staging Gate Checklist

- [ ] A clean environment is provisioned using the documented variable names, local `.env`, and deployment secret store.
- [ ] `.env` exposure is verified, no provider/database credential is tracked, and secret scanning passes.
- [ ] Docker build completes and image runs as non-root.
- [ ] PostgreSQL migration runs successfully on a disposable database.
- [ ] Olist seed or test company creation is explicit and environment-protected.
- [ ] Health and readiness checks pass for API and PostgreSQL.
- [ ] Liveness is public and minimal; readiness is used for ECS/ALB; detailed diagnostics are restricted.
- [ ] Bedrock is not called by health checks.
- [ ] Short/long/unsafe/malformed query cases return expected validation results.
- [ ] Smoke test covers cache miss, cache hit, SQL retry, chart success, chart failure, and synthesis.
- [ ] If authentication/tenancy is available, role matrix tests execute; if not, their absence is explicitly documented rather than calling this customer UAT.
- [ ] Two-company isolation test proves no company can read another company’s rows/cache/chart/SQL.
- [ ] SQL blocked statements and stacked statements are rejected.
- [ ] Groq, mocked Bedrock, E2B, and Qdrant timeout/failure tests pass.
- [ ] CI runs pytest, Ruff, mypy, secret scan, and dependency scan.
- [ ] Staging deployment and migration stop safely on failure.
- [ ] AWS account, IAM Identity Center/MFA, CloudTrail, GuardDuty, Security Hub, budgets, and tagging are configured.
- [ ] Monitoring test alert fires and includes correlation data.
- [ ] Internal synthetic-data sign-off is complete; customer UAT is tracked separately in the Customer UAT gate.

## 13. Customer UAT Gate Checklist

- [ ] Provider approval for customer data is explicit: Bedrock setup/go decision is complete, or Groq is expressly approved for that data.
- [ ] Customer UAT uses the approved provider/model/prompt/guardrail configuration planned for production.
- [ ] No real or realistic customer data is sent to an unapproved provider.
- [ ] Auth, company roles, invitations, audit logs, and database-level tenant isolation pass.
- [ ] Semantic cache is tenant-scoped and result-row caching is disabled unless isolation/TTL/deletion is proven.
- [ ] Customer ingestion model and analytics database separation are implemented and tested.
- [ ] Generated SQL cannot access application secrets, passwords, session/invite tokens, or audit tables.
- [ ] Bedrock Region, residency, quotas, IAM, guardrails, invocation logging, and legal terms are approved.
- [ ] Groq/Bedrock/SQ/Qdrant/E2B failure tests and stable error responses pass.
- [ ] Domain/TLS/email, export/deletion, support, and incident escalation are ready.
- [ ] UAT passes approved model quality, latency, cost, and cross-tenant leakage criteria.

## 14. Production Gate Checklist

- [ ] Production provider decision is documented; if Bedrock is selected, model/inference-profile and guardrail IDs are pinned per environment.
- [ ] Groq is not silently used as a fallback for real-company data.
- [ ] Live AWS, RDS, Bedrock, E2B, Qdrant/cache, and remaining secrets/accounts are approved.
- [ ] SSL and domain/DNS are configured and verified.
- [ ] CORS is restricted to approved origins.
- [ ] Security headers, rate limits, and brute-force controls pass tests.
- [ ] Authentication and authorization are enabled on every protected route.
- [ ] Tenant isolation is verified by cross-company negative tests.
- [ ] Database migrations are versioned, run through one-off ECS task/deployment control, and rollback/expand-contract is rehearsed.
- [ ] RDS Multi-AZ, automated backups, deletion protection, PITR, and a tested restore are confirmed.
- [ ] Qdrant/cache backup/retention or recreate policy is approved.
- [ ] Monitoring, readiness, metrics, uptime checks, and alert tests are firing.
- [ ] Structured logs do not contain credentials or prohibited PII.
- [ ] AI evaluation suite and negative output tests pass.
- [ ] Bedrock/Groq timeout/quota/fallback behavior is verified with no unapproved provider switch.
- [ ] Dummy Olist data, test accounts, and test credentials are absent or explicitly segregated.
- [ ] Previous image rollback is rehearsed.
- [ ] Support and incident escalation paths are staffed.
- [ ] Terms/privacy/DPA/consent and data-rights decisions are recorded.
- [ ] Load targets from Product are approved and the load test passes.

## 15. First Real Company Gate Checklist

- [ ] Company provisioning and first-admin creation are successful.
- [ ] Admin invite and role assignment are verified.
- [ ] Invited/deactivated users follow the role matrix.
- [ ] Company isolation is tested with Company A and Company B fixtures.
- [ ] Query, chart, SQL, and cache outputs remain inside the pilot company.
- [ ] Export for the pilot company succeeds and excludes unrelated data.
- [ ] Data deletion/export request workflow is rehearsed.
- [ ] Support contact and incident escalation path are shared with the company.
- [ ] Status communication channel and support hours are agreed.
- [ ] Terms/privacy/DPA/AI disclosure are accepted.
- [ ] Backup/restore owner and restore proof are documented.
- [ ] Pilot acceptance criteria are approved and signed.

## 16. Cannot Verify From Repository

| Item | Where to check | Proof to collect |
|---|---|---|
| Whether live credentials are valid or exposed | Provider consoles and repository/history without printing values | Untracked status, scan result, account status, fresh credential inventory |
| AWS accounts, ECS, ALB, RDS, WAF, ECR, Route 53, ACM, Secrets Manager, IAM, and CloudWatch status | AWS consoles | Account ownership, architecture diagram, DNS/TLS, deployment and monitoring evidence |
| Staging/production RDS provisioning | AWS RDS console | Database names, Region, SSL, Multi-AZ for production, pool limits, access policy |
| RDS backup schedule and restore/PITR result | AWS RDS/backup console | Backup retention and timestamped restore/PITR test report |
| Qdrant staging/production account and TLS | Qdrant cloud/local infrastructure console | Endpoint, authentication, backup policy, network policy |
| Groq account quotas, spend limits, and model availability | Groq console | Account tier, limits, model name, billing controls |
| E2B account limits and network policy | E2B console | Sandbox/credit limits and account approval |
| CI secret/configuration variables | GitHub Actions repository settings | Protected environment, approvals, masked variable inventory |
| Terraform remote state and IAM | AWS S3/DynamoDB or approved backend and AWS IAM | Separate environment state, IAM roles, plan/apply audit |
| Email domain/auth if invite/reset is implemented later | Email provider and DNS | SPF/DKIM/DMARC and sender identity verification |
| Payment/billing account, if applicable | Product/provider decision and account console | No payment implementation exists; billing decision is required |
| Legal terms, DPA, privacy, jurisdiction, and AI use | Legal/Compliance | Signed DPA/terms and retention/disclosure review |
| Branch/release policy | GitHub settings and team process | Protected branches, required checks, release approval |
| Uptime monitoring and paging | External monitor/pager console | Test alert timestamp and escalation acknowledgement |
| Restore and disaster recovery objectives | Hosting owners and provider console | Restored sample and recovery test record |
| Bedrock candidate model/inference-profile IDs and availability | AWS Bedrock console | Account/Region-verified model and profile IDs, no value invented here |
| Bedrock Region, data residency, India/APAC/global inference implications | AWS documentation and account/legal review | Region/data-processing decision and signed legal review |
| Bedrock quotas and model access | AWS Service Quotas and Bedrock console | RPM/TPM/headroom evidence and quota-increase record |
| Bedrock guardrails and invocation logging | AWS Bedrock console | Guardrail ID/version, processing Region, invocation-log decision |
| Bedrock per-query and per-company unit economics | AWS billing and application cost ledger | Approved cost model and budget/alarm evidence |
| Domain ownership, Route 53, ACM, and Resend or SES sender approval | Domain/DNS/provider consoles | Valid certificates, DNS records, SPF/DKIM/DMARC, sender limits |
| AWS WAF, OIDC, ALB, ECS scaling, and image scanning | AWS/GitHub settings | Policy, trust policy, deployment approval, scan report |
| RTO/RPO and cross-Region recovery | Operations/business owner and AWS console | Approved objectives and restore/failover test |

## 17. Open Decisions

- Final production provider after the Bedrock spike: Bedrock Go, Bedrock Conditional Go, or explicitly approved Groq fallback.
- Candidate Bedrock models and exact model/inference-profile IDs.
- AWS Region and data-residency requirement, including India geographic inference and APAC/global inference implications.
- Evaluation pass thresholds for SQL accuracy, synthesis quality, latency, cost, and guardrail false positives.
- Real-customer data ingestion: CSV/Excel upload, managed ETL, direct read-only database, external connectors, or a combination.
- Tenant database enforcement: RLS, tenant views, tenant schema, database-per-tenant, or direct customer database.
- API-only product versus frontend hosting via S3/CloudFront or ECS.
- Email provider and owned domain: Resend or SES, sender, and SPF/DKIM/DMARC.
- Semantic cache: Qdrant Cloud, self-hosted Qdrant, OpenSearch vector search, or RDS pgvector.
- E2B versus deterministic Plotly/Vega-Lite chart-spec generation.
- Whether first-pilot semantic-cache payloads include result rows.
- Load, latency, availability, concurrency, and cost targets.
- RTO and RPO and whether a cross-Region recovery copy is required.
- Billing model and per-company usage/request/token limits.

## 18. Risks If Launched Today

1. **A production/staging deployment has not been verified.** Local API authentication and tenant isolation pass, but cloud networking, runtime-role grants, secret separation, and deployment rollback are still unproven. Linked to PR-001, PR-003, PR-006, PR-008, PR-009.
2. **The local `.env` contains live-looking values and Compose contains literals, while repository history exposure is not yet verified.** Impact: possible account/database compromise; verify history and fresh staging/prod secrets. Linked to PR-001.
3. **The local semantic cache is tenant-scoped, but production cache access, deletion, retention, and backup behavior are not verified.** Impact: customer cache data may outlive access or be unavailable during recovery. Linked to PR-003, PR-023.
4. **The local company/user model is implemented, but customer data-source provisioning and company lifecycle/export/deletion are incomplete.** Impact: a real company cannot yet be safely provisioned and supported end to end. Linked to PR-011, PR-003, PR-015, PR-027.
5. **Deployment and infrastructure are placeholders.** Impact: no reproducible staging/production or rollback. Linked to PR-008, PR-006.
6. **No production migration pipeline or managed restore evidence exists.** Local migration and logical restore drills pass, but RDS/ECS deployment and production recovery remain unverified. Linked to PR-006, PR-008, PR-026.
7. **LLM/E2B/Qdrant controls have not been verified against staging services.** Impact: provider, quota, ledger, or cleanup behavior may differ under outages or real usage. Linked to PR-005, PR-029.
8. **LLM outputs are not evaluated and prompt/response PII handling is ad hoc.** Impact: wrong SQL, fabricated answers, or sensitive data exposure. Linked to PR-010, PR-013.
9. **Logging and health lack correlation, metrics, readiness, and alerting.** Impact: incidents may go unnoticed and be untraceable. Linked to PR-009.
10. **No customer support, export/deletion, legal, or UAT process exists.** Impact: no safe pilot exit or incident ownership. Linked to PR-015, PR-018, PR-020.
11. **No account-level provider approval evidence or data-ingestion tenant boundary exists.** The application now disables Bedrock by default, but operational approval and the customer analytics boundary still require verification. Impact: customer UAT may send data to an unapproved provider or analytics database. Linked to PR-010, PR-027, PR-029.

## 19. Recommended Next Sprint Plan

1. **PR-007/PR-001 — Environment and credential exposure decisions** — estimate M; DevOps/Backend. Verify `.env` history and expose only variable names, then define staging/prod secrets.
2. **PR-026 — AWS landing-zone baseline** — estimate L; DevOps. Separate accounts/Identity Center/MFA/audit/budgets before resource provisioning.
3. **PR-005 — Complete local provider controls and acceptance evidence** — estimate M; AI/Backend/QA. Verify local migration/API/tests; keep Bedrock setup deferred.
4. **PR-010/PR-029 — Provider evaluation and approval gate** — estimate L; AI/Backend/Product. After local testing, evaluate Bedrock or explicitly approve Groq for customer data.
5. **PR-006 — Migrations and RDS/backup foundation** — estimate L; Backend/DevOps. Depends on environment and AWS baseline.
6. **PR-027 — Customer analytics ingestion decision and foundation** — estimate L; Backend/Product. Decide ingestion model and tenant database architecture.
7. **PR-011 Phase A — Company/user/membership/role data model** — estimate L; Backend. Depends on migrations.
8. **PR-002 — Authentication** — estimate L; Backend. Depends on company/user model.
9. **PR-011 Phase B — Provisioning and invite flow** — estimate L; Backend. Depends on auth and migrations.
10. **PR-003/PR-023 — Authorization and tenant/cache isolation** — estimate L; Backend/QA. Depends on auth and data model.
11. **PR-004 — Application abuse controls plus AWS WAF/ALB** — estimate M; Backend/DevOps.
12. **PR-008/PR-009 — ECS/ECR/ALB/OIDC deployment and CloudWatch** — estimate L; DevOps. Depends on AWS baseline and migrations.
13. **PR-012/PR-018/PR-021 — Synthetic staging tests, runbooks, and documentation** — estimate L; QA/DevOps.
