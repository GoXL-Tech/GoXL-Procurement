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
app/platform/    always-installed modules: organisations, audit, identity, access,
                 entitlements, jobs, onboarding
app/integrations/ provider-independent ports (messaging); simulated adapters are marked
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

## Identity

OTP sign-up verification (email or SMS), password login, sessions (HttpOnly cookie or
Bearer token), logout and password reset under `/api/v1/auth`. Cookie-authenticated
state-changing requests must send `X-Goxl-Csrf: 1`.

Email and SMS go through `app/integrations/messaging`. Only the simulated adapter exists
(decision D07): messages are kept in memory and logged as `[SIMULATED] … not delivered`,
never with their content. With `GOXL_ENVIRONMENT=production` the app refuses to start while
a provider is `simulated` or `GOXL_SECRET_KEY` is the development default.

## Buyer registration

`POST /api/v1/register/buyer` takes a signup ticket (from `/auth/otp/verify`) and the
wizard's company details. The organisation starts `pending_activation` with no
capabilities; a Platform Administrator activates it
(`POST /api/v1/platform/organisations/{id}/activate`, naming the initial Super Admin)
and assigns a package. Company size
and rule preset are separate settings; registration never picks a preset.

## Access control

Deny by default. Seeded role defaults are only the documented ones (see
`docs/founder-requirements/permission-gap-register.md`). A buyer workspace becomes active
only when a Platform Administrator appoints its initial Super Admin from the
organisation's own verified users (`POST /api/v1/platform/organisations/{id}/activate`);
that bootstrap is one-time. After activation only existing Super Admins appoint, remove,
disable or enable Super Admins, and the last active Super Admin can never be removed or
disabled (enforced in the database). Lost access to every Super Admin is handled by the
recovery procedure in ADR-0014.

Operational commands (owner role):

```bash
uv run python -m app.cli create-platform-admin "Name" email@example.com  # prints a one-time link
uv run python -m app.cli grant-recovery-authority email@example.com      # named recovery officer
```

The set-password link is single-use, expires after `GOXL_PASSWORD_RESET_TTL_MINUTES`
(default 30), is stored only as a hash, and carries the token in the URL fragment so it is
never sent to servers or proxies in a request line.

## Documents (file storage)

Platform module `documents`: every module stores files through `documents.public.store`,
declaring allowed types per purpose in its manifest. Types are checked by content, files are
private to their organisation, and downloads use short-lived links bound to one user.
Files go to `GOXL_STORAGE_LOCAL_DIR` in development; production needs an object store
(adapter not built yet). Spec: `../docs/implementation/module-specifications/documents.md`.

## Vendors (optional module `vendors`, ADR-0004)

Two layers, both required before a buyer may use a vendor (`vendors.public.is_eligible`):

- **Layer A — GoXL verification.** `POST /api/v1/vendors/register` (signup ticket, vendor
  form) creates one global vendor per GSTIN, pending verification. A Platform
  Administrator approves, suspends, reinstates or blacklists it under
  `/api/v1/platform/vendors`. Suspension or blacklisting applies to every buyer at once.
- **Layer B — each buyer's approval.** The buyer finds vendors under
  `/api/v1/vendors/directory` (minimal card only), invites them
  (`POST /api/v1/vendors/relationships`), the vendor accepts under
  `/api/v1/vendors/me/relationships`, and the buyer's Super Admin approves.

- **Bank accounts.** Account numbers are encrypted (AES-256-GCM, key in
  `GOXL_DATA_ENCRYPTION_KEYS`, never in the database). New or changed accounts are held
  until GoXL verifies them; buyers' finance users see verified accounts of approved vendors
  only, and every full view is audited.

Details, status rules and open questions: `../docs/implementation/module-specifications/vendors.md`.

## Not yet present

Org chart and user invitations (PR 5b), vendor documents, the outbox relay,
Redis/Celery transport for jobs, real messaging providers, a production container image.
