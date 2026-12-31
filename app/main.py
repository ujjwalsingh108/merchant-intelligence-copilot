from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.engine import make_url
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.api.routes import router
from app.auth.routes import router as auth_router
from app.core.application_database import application_engine
from app.core.config import settings
from app.core.database import engine
from app.core.logging import get_logger, setup_logging

logger = get_logger(__name__)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith("/api/v1/auth"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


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
        if (
            not settings.AUTH_CORS_ALLOWED_ORIGINS.strip()
            or "*" in settings.AUTH_CORS_ALLOWED_ORIGINS
        ):
            raise RuntimeError(
                "Explicit AUTH_CORS_ALLOWED_ORIGINS is required outside local development"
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
        if settings.AUTH_COOKIE_SECURE is not True:
            raise RuntimeError("AUTH_COOKIE_SECURE=true is required outside local development")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    setup_logging(settings.LOG_LEVEL)
    validate_auth_startup()
    logger.info("Starting %s (%s)", settings.PROJECT_NAME, settings.ENVIRONMENT)
    yield
    await engine.dispose()
    await application_engine.dispose()
    logger.info("Shutdown complete; database engine disposed.")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.PROJECT_NAME,
        version="0.1.0",
        lifespan=lifespan,
    )

    allowed_origins = [
        origin.strip() for origin in settings.AUTH_CORS_ALLOWED_ORIGINS.split(",") if origin.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-Request-ID"],
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(router)
    app.include_router(auth_router)
    return app


app = create_app()
