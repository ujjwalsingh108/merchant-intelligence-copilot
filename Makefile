# Shortcuts (e.g., `make run`, `make test`, `make seed`)
.PHONY: up down test lint typecheck check run migrate deploy-local seed-schema seed-data

up:
	python -m app.scripts.deploy_local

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
	python -m app.scripts.migrate
	uvicorn app.main:app --reload --host 0.0.0.0 --port 8000 --no-server-header

migrate:
	python -m app.scripts.migrate

deploy-local:
	python -m app.scripts.deploy_local

seed-schema:
	python -m app.scripts.seed_db --profile demo --mode schema

seed-data:
	python -m app.scripts.seed_db --profile demo --mode data