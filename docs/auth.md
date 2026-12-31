# Authentication

## Architecture

PR-002 implements email/password identity for the pilot with Argon2id password hashing, short-lived JWT access tokens, server-side rotating refresh sessions, hashed action tokens, audit events, and a provider-neutral email interface.

The application database is separate from the Olist analytics database. Staging and production startup require `APPLICATION_RUNTIME_DATABASE_URL`, `APPLICATION_RUNTIME_DATABASE_ROLE`, `ANALYTICS_DATABASE_URL`, and `ANALYTICS_RUNTIME_DATABASE_ROLE`; the configured roles must match the runtime URL users. `APPLICATION_DATABASE_URL` remains a legacy application-only fallback. See [configuration.md](configuration.md) for all settings and [tenant-isolation.md](tenant-isolation.md) for database role requirements.

Company tenant isolation is implemented in the authenticated query and data-source paths. Its runtime roles, RLS requirements, and provisioning behavior are documented in [tenant-isolation.md](tenant-isolation.md).

## Local setup

1. Add required local service variables directly to `.env`. Do not replace an existing `.env` wholesale; merge missing keys while preserving existing values.
2. Set `APP_ENV=local`, `EMAIL_PROVIDER=console`, and a local action URL.
3. Run `make migrate` to apply the application Alembic migrations through the advisory-lock/timeout runner.
4. Start Redis with `docker compose up -d redis` when running the API outside Compose.
5. Start the API with `make run`.
6. Use the console provider to see local action links.

## Cookies and CSRF

Browser clients receive HttpOnly access and refresh cookies plus a readable CSRF cookie. State-changing cookie-authenticated auth/query requests require `X-CSRF-Token`. Bearer-token requests do not require CSRF.

## Resend

Set `EMAIL_PROVIDER=resend`, `RESEND_API_KEY`, `EMAIL_FROM`, `AUTH_COOKIE_SECURE=true`, and an HTTPS `AUTH_ACTION_BASE_URL` in staging or production. The sender domain must be verified in Resend before real email delivery. Local development defaults to `EMAIL_PROVIDER=console`; automated tests use the fake provider or mocked Resend HTTP transport.

## Rate limits and request boundary

The API uses Redis-backed atomic sliding windows. Requests are limited by source IP, public auth action/account, verified user, active company, and a stricter query-specific policy. Login failures trigger progressive account lockout (five failures: one minute; ten: five minutes; twenty: fifteen minutes, within a one-hour counter). Redis identifiers are HMAC-derived so raw IP addresses, account identifiers, and tokens are not stored in Redis keys.

`ALLOWED_HOSTS` restricts the HTTP Host header. `TRUSTED_PROXY_CIDRS` must list only the actual proxy networks before forwarded client IP/protocol headers are trusted. `MAX_REQUEST_BODY_BYTES` limits streamed request bodies. Production startup requires enabled, fail-closed Redis rate limiting over TLS, explicit non-local hosts, and secure CORS origins.

## Limitations

- Application-level tenant checks and Redis-backed rate limiting are implemented; production still requires deployment-side ingress/WAF policy, real TLS/proxy configuration, and staging verification.
- PR-011 Phase B owns company onboarding and invite issuance administration.
- MFA and SSO are not implemented.
