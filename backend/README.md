# Go Procurement Suite — backend

Modular monolith: FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16. Architecture decisions are
in `../docs/architecture/decisions/` (start with ADR-0005, ADR-0010, ADR-0013).

## Local development

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), PostgreSQL 16 binaries **or**
Docker.

```bash
uv sync                     # install dependencies
make db                     # local PostgreSQL on :5433 (or: docker compose up -d)
make migrate sync           # apply migrations, load module catalogue
make check                  # ruff, mypy --strict, pytest
make run                    # http://localhost:8000/healthz
```

Two database roles are used on purpose:

| Role | Used by | Notes |
|---|---|---|
| `goxl_owner` | migrations, `app.cli` | owns the schema; BYPASSRLS; never serves requests |
| `goxl_app` | API and workers | not an owner, NOBYPASSRLS — every RLS policy applies |

The passwords in `scripts/init-db.sql` and `.env.example` are local placeholders.

## Layout

```
app/core/        shared infrastructure (config, tenant sessions, manifests, outbox, SQL helpers)
app/platform/    always-installed modules: organisations, audit, entitlements, jobs
app/modules/     licensable modules (none yet)
app/migrations/  Alembic env; each module keeps its own versions/ under <module>/migrations
tests/           isolation, entitlement, job, audit, RLS-coverage and boundary tests
tests/fixtures/  test-only reference modules used to prove enforcement
```

## Rules enforced by tests

- Tenant context comes only from the authenticated principal; RLS is forced on every
  tenant table (`test_rls_coverage.py`).
- A capability is usable only if the workspace is active, it is entitled, its dependencies
  are satisfied and it is not switched off — on routes, cross-module service calls and
  background jobs (`test_entitlements.py`, `test_jobs.py`).
- Modules import each other only through `public` and only along declared dependencies,
  and touch only their own tables (`test_boundaries.py`).
- The audit log cannot be updated, deleted or truncated (`test_audit.py`).

## Not yet present

Authentication (PR 3 — until then every protected route returns 401), the outbox relay,
Redis/Celery transport for jobs, a production container image.
