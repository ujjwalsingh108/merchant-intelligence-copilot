# Authentication

## Architecture

PR-002 implements email/password identity for the pilot with Argon2id password hashing, short-lived JWT access tokens, server-side rotating refresh sessions, hashed action tokens, audit events, and a provider-neutral email interface.

The application database is separate from the Olist analytics database. Set `APPLICATION_DATABASE_URL` in staging and production. Local development falls back to `DATABASE_URL` only.

PR-003 still owns company tenant isolation. The semantic cache is not used for authenticated query results until tenant-scoped cache keys are implemented.

## Local setup

1. Copy `.env.example` to `.env` and configure local PostgreSQL values.
2. Set `APP_ENV=local`, `EMAIL_PROVIDER=console`, and a local action URL.
3. Run `alembic upgrade head`.
4. Start the API with `make run`.
5. Use the console provider to see local action links.

## Cookies and CSRF

Browser clients receive HttpOnly access and refresh cookies plus a readable CSRF cookie. State-changing cookie-authenticated auth/query requests require `X-CSRF-Token`. Bearer-token requests do not require CSRF.

## Resend

Set `EMAIL_PROVIDER=resend`, `RESEND_API_KEY`, `EMAIL_FROM`, and an HTTPS `AUTH_ACTION_BASE_URL` in staging or production. The sender domain must be verified in Resend before real email delivery. Local development defaults to `EMAIL_PROVIDER=console`; automated tests use the fake provider or mocked Resend HTTP transport. Existing `.env` files should be updated by adding or changing only these variable names, not by overwriting the file with `.env.example`.

## Limitations

- This implementation does not provide database tenant isolation.
- PR-004 owns production-grade distributed rate limiting.
- PR-011 Phase B owns company onboarding and invite issuance administration.
- MFA and SSO are not implemented.
