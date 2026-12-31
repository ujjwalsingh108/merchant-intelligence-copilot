# Shortcuts (e.g., `make run`, `make test`, `make seed`)
.PHONY: up down test lint typecheck check run migrate migrate-downgrade

up:
	docker compose up -d

down:
	docker compose down

test:
	pytest -v

lint:
	ruff check .

typecheck:
	mypy app/

check: lint typecheck test

run:
	uvicorn app.main:app --reload --host 0.0.0.0 --port 8000 --no-server-header

migrate:
	alembic upgrade head

migrate-downgrade:
	alembic downgrade -1