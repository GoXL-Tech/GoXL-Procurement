"""Database engines and tenant-scoped sessions.

Every request and job runs in one transaction on the *application* role, with tenant
context set via SET LOCAL so PostgreSQL row-level-security policies apply. The values
come only from an authenticated Principal or a job envelope, never from client input.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings
from app.core.principal import OrgKind

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


@lru_cache
def app_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def owner_engine() -> Engine:
    return create_engine(get_settings().database_owner_url, pool_pre_ping=True)


def _session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def remember_reads(session: Session) -> None:
    """For a request that only reads (GET): what `remembered` finds once is not asked again
    before the request ends. A request that changes something always asks afresh."""
    session.info["remembered"] = {}


def remembered[T](session: Session, key: tuple[object, ...], find: Callable[[], T]) -> T:
    kept: dict[tuple[object, ...], T] | None = session.info.get("remembered")
    if kept is None:
        return find()
    if key not in kept:
        kept[key] = find()
    return kept[key]


def set_tenant_context(
    session: Session,
    *,
    org_id: uuid.UUID | None,
    org_kind: OrgKind | None,
    user_id: uuid.UUID | None,
) -> None:
    """Set transaction-local context read by RLS (app.org_id, app.org_kind, app.user_id)."""
    if "remembered" in session.info:
        remember_reads(session)  # another company may see other things
    session.execute(
        text(
            "SELECT set_config('app.org_id', :org, true),"
            " set_config('app.org_kind', :kind, true),"
            " set_config('app.user_id', :user, true)"
        ),
        {
            "org": str(org_id) if org_id else "",
            "kind": org_kind.value if org_kind else "",
            "user": str(user_id) if user_id else "",
        },
    )


@contextmanager
def tenant_session(
    *,
    org_id: uuid.UUID | None,
    org_kind: OrgKind | None,
    user_id: uuid.UUID | None = None,
    engine: Engine | None = None,
) -> Iterator[Session]:
    """One transaction with tenant context. Commits on success, rolls back on error."""
    factory = _session_factory(engine or app_engine())
    with factory() as session, session.begin():
        set_tenant_context(session, org_id=org_id, org_kind=org_kind, user_id=user_id)
        yield session
