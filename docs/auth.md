# Authentication

## Architecture

PR-002 implements email/password identity for the pilot with Argon2id password hashing, short-lived JWT access tokens, server-side rotating refresh sessions, hashed action tokens, audit events, and a provider-neutral email interface.

The application database is separate from the Olist analytics database. Staging and production startup require `APPLICATION_RUNTIME_DATABASE_URL`, `APPLICATION_RUNTIME_DATABASE_ROLE`, `ANALYTICS_DATABASE_URL`, and `ANALYTICS_RUNTIME_DATABASE_ROLE`; the configured roles must match the runtime URL users. `APPLICATION_DATABASE_URL` remains a legacy application-only fallback. See [configuration.md](configuration.md) for all settings and [tenant-isolation.md](tenant-isolation.md) for database role requirements.

Company tenant isolation is implemented in the authenticated query and data-source paths. Its runtime roles, RLS requirements, and provisioning behavior are documented in [tenant-isolation.md](tenant-isolation.md).

## Local setup

1. Copy `.env.example` to `.env`, fill the required local service credentials, and configure local PostgreSQL values. Do not replace an existing `.env` wholesale; merge needed keys while preserving existing values.
2. Set `APP_ENV=local`, `EMAIL_PROVIDER=console`, and a local action URL.
3. Run `alembic upgrade head`.
4. Start the API with `make run`.
5. Use the console provider to see local action links.

## Cookies and CSRF

Browser clients receive HttpOnly access and refresh cookies plus a readable CSRF cookie. State-changing cookie-authenticated auth/query requests require `X-CSRF-Token`. Bearer-token requests do not require CSRF.

## Resend

Set `EMAIL_PROVIDER=resend`, `RESEND_API_KEY`, `EMAIL_FROM`, `AUTH_COOKIE_SECURE=true`, and an HTTPS `AUTH_ACTION_BASE_URL` in staging or production. The sender domain must be verified in Resend before real email delivery. Local development defaults to `EMAIL_PROVIDER=console`; automated tests use the fake provider or mocked Resend HTTP transport.

## Limitations

- This implementation does not provide database tenant isolation.
- PR-004 owns production-grade distributed rate limiting.
- PR-011 Phase B owns company onboarding and invite issuance administration.
- MFA and SSO are not implemented.
