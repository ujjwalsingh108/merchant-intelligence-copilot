import ipaddress
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.engine import make_url
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.routes import router
from app.auth.routes import router as auth_router
from app.core.application_database import application_engine
from app.core.config import settings
from app.core.database import engine
from app.core.http_middleware import (
    BodySizeLimitMiddleware,
    RateLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
    security_header_values,
)
from app.core.logging import get_logger, setup_logging
from app.core.rate_limit import RedisRateLimiter

logger = get_logger(__name__)


def validate_llm_provider_configuration() -> None:
    if settings.LLM_PROVIDER == "groq" and settings.GROQ_API_KEY is None:
        raise RuntimeError("GROQ_API_KEY is required when LLM_PROVIDER=groq")
    if settings.LLM_PROVIDER == "bedrock" and (
        not settings.BEDROCK_ENABLED or not settings.AWS_REGION or not settings.BEDROCK_MODEL_ID
    ):
        raise RuntimeError(
            "BEDROCK_ENABLED, AWS_REGION, and BEDROCK_MODEL_ID are required when "
            "LLM_PROVIDER=bedrock"
        )
    if settings.LLM_COMPANY_MONTHLY_COST_LIMIT_USD <= 0:
        raise RuntimeError("LLM_COMPANY_MONTHLY_COST_LIMIT_USD must be explicitly positive")
    active_prices = (
        (
            settings.LLM_GROQ_INPUT_USD_PER_MILLION,
            settings.LLM_GROQ_OUTPUT_USD_PER_MILLION,
        )
        if settings.LLM_PROVIDER == "groq"
        else (
            settings.LLM_BEDROCK_INPUT_USD_PER_MILLION,
            settings.LLM_BEDROCK_OUTPUT_USD_PER_MILLION,
        )
    )
    if any(price <= 0 for price in active_prices):
        raise RuntimeError("Active provider input/output pricing must be explicitly configured")
    if settings.LLM_FALLBACK_ENABLED and (
        not settings.LLM_FALLBACK_PROVIDER
        or settings.LLM_FALLBACK_PROVIDER == settings.LLM_PROVIDER
    ):
        raise RuntimeError(
            "An enabled LLM fallback requires a distinct configured fallback provider"
        )
    if settings.LLM_FALLBACK_ENABLED:
        if settings.LLM_FALLBACK_PROVIDER == "groq" and settings.GROQ_API_KEY is None:
            raise RuntimeError("GROQ_API_KEY is required for a Groq fallback")
        if settings.LLM_FALLBACK_PROVIDER == "bedrock" and (
            not settings.BEDROCK_ENABLED or not settings.AWS_REGION or not settings.BEDROCK_MODEL_ID
        ):
            raise RuntimeError(
                "BEDROCK_ENABLED, AWS_REGION, and BEDROCK_MODEL_ID are required for Bedrock fallback"
            )
        fallback_prices = (
            (
                settings.LLM_GROQ_INPUT_USD_PER_MILLION,
                settings.LLM_GROQ_OUTPUT_USD_PER_MILLION,
            )
            if settings.LLM_FALLBACK_PROVIDER == "groq"
            else (
                settings.LLM_BEDROCK_INPUT_USD_PER_MILLION,
                settings.LLM_BEDROCK_OUTPUT_USD_PER_MILLION,
            )
        )
        if any(price <= 0 for price in fallback_prices):
            raise RuntimeError(
                "Fallback provider input/output pricing must be explicitly configured"
            )
    if settings.CHART_GENERATION_MODE == "e2b" and settings.E2B_API_KEY is None:
        raise RuntimeError("E2B_API_KEY is required when CHART_GENERATION_MODE=e2b")
    if not settings.LLM_LEDGER_FAIL_CLOSED:
        raise RuntimeError("LLM_LEDGER_FAIL_CLOSED=true is required outside local development")


def _is_local_host(host: str) -> bool:
    normalized = host.rstrip(".").lower()
    if normalized in {"localhost", "test", "testserver"} or normalized.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified or address.is_link_local


def validate_auth_startup() -> None:
    app_env = settings.APP_ENV.strip().lower()
    deployment_env = settings.ENVIRONMENT.strip().lower()
    production_envs = {"staging", "production", "prod"}
    requires_production_auth = app_env in production_envs or deployment_env in production_envs
    requires_database_roles = requires_production_auth or deployment_env == "docker"
    if requires_database_roles:
        if not settings.APPLICATION_RUNTIME_DATABASE_URL:
            raise RuntimeError(
                "APPLICATION_RUNTIME_DATABASE_URL is required outside local development"
            )
        if not settings.APPLICATION_RUNTIME_DATABASE_ROLE:
            raise RuntimeError(
                "APPLICATION_RUNTIME_DATABASE_ROLE is required outside local development"
            )
        if not settings.ANALYTICS_DATABASE_URL:
            raise RuntimeError("ANALYTICS_DATABASE_URL is required outside local development")
        if not settings.ANALYTICS_RUNTIME_DATABASE_ROLE:
            raise RuntimeError(
                "ANALYTICS_RUNTIME_DATABASE_ROLE is required outside local development"
            )
        app_url = make_url(settings.APPLICATION_RUNTIME_DATABASE_URL)
        analytics_url = make_url(settings.ANALYTICS_DATABASE_URL)
        if app_url.username != settings.APPLICATION_RUNTIME_DATABASE_ROLE:
            raise RuntimeError("Application runtime database role does not match its URL user")
        if analytics_url.username != settings.ANALYTICS_RUNTIME_DATABASE_ROLE:
            raise RuntimeError("Analytics runtime database role does not match its URL user")
        if (
            app_url.host == analytics_url.host
            and app_url.port == analytics_url.port
            and app_url.database == analytics_url.database
        ):
            raise RuntimeError("Application and analytics databases must be separate")

    if requires_production_auth:
        if settings.DEMO_DATA_SOURCE_ENABLED:
            raise RuntimeError(
                "DEMO_DATA_SOURCE_ENABLED=false is required outside local development"
            )
        if settings.AUTH_REGISTRATION_ENABLED is None:
            raise RuntimeError(
                "AUTH_REGISTRATION_ENABLED must be explicitly set outside local development"
            )
        if len(settings.AUTH_JWT_SECRET) < 32 or "local-development" in settings.AUTH_JWT_SECRET:
            raise RuntimeError("Unsafe staging/production auth configuration")
        if settings.AUTH_COOKIE_SECURE is not True:
            raise RuntimeError("AUTH_COOKIE_SECURE=true is required outside local development")
        if any(
            urlsplit(origin).scheme != "https" or _is_local_host(urlsplit(origin).hostname or "")
            for origin in settings.cors_allowed_origins
        ):
            raise RuntimeError(
                "AUTH_CORS_ALLOWED_ORIGINS must use non-local HTTPS origins outside local development"
            )
        allowed_hosts = settings.allowed_hosts
        if not allowed_hosts or any(_is_local_host(host) for host in allowed_hosts):
            raise RuntimeError(
                "Explicit non-local ALLOWED_HOSTS are required outside local development"
            )
        if settings.API_DOCS_ENABLED is True:
            raise RuntimeError("API_DOCS_ENABLED=false is required outside local development")
        redis_url = urlsplit(settings.RATE_LIMIT_REDIS_URL.get_secret_value())
        if (
            not settings.RATE_LIMIT_ENABLED
            or not settings.RATE_LIMIT_FAIL_CLOSED
            or redis_url.scheme != "rediss"
            or _is_local_host(redis_url.hostname or "")
        ):
            raise RuntimeError(
                "Secure, fail-closed Redis rate limiting is required outside local development"
            )
        if not settings.AUTH_ACTION_BASE_URL.lower().startswith("https://"):
            raise RuntimeError("AUTH_ACTION_BASE_URL must use HTTPS outside local development")
        if settings.EMAIL_PROVIDER.lower() != "resend":
            raise RuntimeError("EMAIL_PROVIDER=resend is required outside local development")
        if not settings.RESEND_API_KEY:
            raise RuntimeError("RESEND_API_KEY is required outside local development")
        if not settings.EMAIL_FROM or settings.EMAIL_FROM.endswith("@example.local"):
            raise RuntimeError(
                "A verified Resend sender EMAIL_FROM is required outside local development"
            )
        validate_llm_provider_configuration()


async def unhandled_exception_handler(request: Request, _exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    logger.error("Unhandled request error (request_id=%s)", request_id)
    return JSONResponse(
        {"detail": {"code": "internal_error"}},
        status_code=500,
        headers=security_header_values(request.scope),
    )


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    setup_logging(settings.LOG_LEVEL)
    validate_auth_startup()
    logger.info("Starting %s (%s)", settings.PROJECT_NAME, settings.ENVIRONMENT)
    yield
    await engine.dispose()
    await application_engine.dispose()
    await _app.state.rate_limiter.close()
    logger.info("Shutdown complete; database engine disposed.")


def create_app() -> FastAPI:
    is_local = (
        settings.APP_ENV.strip().lower() == "local"
        and settings.ENVIRONMENT.strip().lower() in {"local", "docker"}
    )
    docs_enabled = settings.API_DOCS_ENABLED if settings.API_DOCS_ENABLED is not None else is_local
    app = FastAPI(
        title=settings.PROJECT_NAME,
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        exception_handlers={Exception: unhandled_exception_handler},
    )
    app.state.rate_limiter = RedisRateLimiter()

    app.add_middleware(
        RateLimitMiddleware,
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=settings.allowed_hosts,
        www_redirect=False,
    )
    app.add_middleware(BodySizeLimitMiddleware, max_body_bytes=settings.MAX_REQUEST_BODY_BYTES)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-Request-ID"],
        expose_headers=[
            "X-Request-ID",
            "RateLimit-Limit",
            "RateLimit-Remaining",
            "RateLimit-Reset",
            "Retry-After",
        ],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(router)
    app.include_router(auth_router)
    return app


app = create_app()
