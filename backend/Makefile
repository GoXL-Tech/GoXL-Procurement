.PHONY: db db-stop migrate sync check lint typecheck test run

db:            ## start local PostgreSQL 16 without Docker (or: docker compose up -d)
	scripts/local-postgres.sh start
db-stop:
	scripts/local-postgres.sh stop
migrate:       ## apply all module migrations (owner role)
	uv run alembic upgrade heads
sync:          ## upsert module/capability catalogue from manifests (owner role)
	uv run python -m app.cli sync-registry
lint:
	uv run ruff check . && uv run ruff format --check .
typecheck:
	uv run mypy app
test:          ## needs the database from `make db`
	uv run pytest -q
check: lint typecheck test
run:
	uv run uvicorn app.asgi:app --reload
