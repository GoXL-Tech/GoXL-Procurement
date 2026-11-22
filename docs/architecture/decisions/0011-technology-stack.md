# ADR-0011: Technology stack

**Status:** Backend proposed. Frontend open. Founder brief v2.0 §11: do not reconstruct the
frontend from screenshots; build backend foundations and API contracts first; request the
original source before building the reference-matched frontend.

## Context
The repository contains no code, so there is no existing technology to preserve on the
backend. The frontend technology of the reference is unknown.

## Backend — proposed (as suggested in the execution brief)
Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, PostgreSQL, Docker.
Background work: transactional outbox in PostgreSQL plus a worker (Celery with Redis).
Money as integer paise; quantities as fixed-precision decimals; never floats.
Tooling: pytest, ruff, mypy (strict), import-linter for module boundaries.

No objection to any of these; nothing in the references conflicts.

## Frontend — open
What is known from screenshots only: a fixed dark sidebar with grouped navigation and count
badges, a top bar with project selector, card-and-table pages, modals, tabbed pages, a
floating "Ask AI" button. One screen shows "Chart library not loaded (offline)", which
suggests a charting library loaded from a CDN.

What is not known: the framework (if any), the CSS system, the tokens, the breakpoints.

Until the source is inspected, no frontend framework is chosen. Two cases:

- **The prototype is built with a framework and components** → keep it, extract the shell,
  add routing guards and a typed API client.
- **The prototype is a single HTML file with inline script and simulated data** → its CSS
  and markup can be preserved exactly, but its script cannot become a production
  application. A framework would then have to be chosen and the markup ported component by
  component against visual-regression baselines. That is a controlled rewrite of the
  script layer and needs explicit approval.

## Needs
The prototype source, then a decision between the two cases.
