from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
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
    env = (settings.APP_ENV or settings.ENVIRONMENT).lower()
    if env in {"staging", "production", "prod"}:
        if settings.AUTH_REGISTRATION_ENABLED is None:
            raise RuntimeError(
                "AUTH_REGISTRATION_ENABLED must be explicitly set outside local development"
            )
        if len(settings.AUTH_JWT_SECRET) < 32 or "local-development" in settings.AUTH_JWT_SECRET:
            raise RuntimeError("Unsafe staging/production auth configuration")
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
