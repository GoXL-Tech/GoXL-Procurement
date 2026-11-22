"""Who is making a request. Tenant context is derived only from here, never from input."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from fastapi import Request


class OrgKind(StrEnum):
    BUYER = "buyer"
    VENDOR = "vendor"
    PLATFORM = "platform"


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: uuid.UUID
    org_id: uuid.UUID
    org_kind: OrgKind
    permissions: frozenset[str] = field(default_factory=frozenset)

    @property
    def is_platform(self) -> bool:
        return self.org_kind is OrgKind.PLATFORM


@dataclass(frozen=True, slots=True)
class SystemPrincipal:
    """Used by background jobs acting inside one organisation's tenant context."""

    org_id: uuid.UUID
    org_kind: OrgKind


class Authenticator(Protocol):
    """Resolves a request to a principal, or returns None if unauthenticated.

    Implemented by core.identity (PR 3). Until then the application installs
    `RejectAllAuthenticator`, so every protected route answers 401.
    """

    def authenticate(self, request: Request) -> Principal | None: ...


class RejectAllAuthenticator:
    def authenticate(self, request: Request) -> Principal | None:
        return None
