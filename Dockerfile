# --- Stage 1: Builder ---
FROM python:3.11-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY pyproject.toml README.md ./
COPY app ./app

RUN uv venv /app/.venv && \
    uv pip install --python /app/.venv/bin/python --no-cache .

# --- Stage 2: Runtime ---
FROM python:3.11-slim AS runtime

RUN groupadd --system appuser && \
    useradd --system --gid appuser --create-home appuser

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY app ./app

RUN chown -R appuser:appuser /app

USER appuser

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORT=8080

EXPOSE 8080

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --no-server-header"]