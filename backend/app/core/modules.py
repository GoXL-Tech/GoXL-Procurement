"""Module manifests, the module registry and capability dependency resolution.

A *module* is a unit of code that owns tables, routes and permissions. A *capability* is
what a customer is licensed for; every capability belongs to exactly one module. See
ADR-0010 and ADR-0013.
"""

from __future__ import annotations

import importlib
import importlib.resources
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import ModuleType

import yaml
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ModuleKind(StrEnum):
    PLATFORM = "platform"  # always installed and always available
    OPTIONAL = "optional"  # available only through entitlements


class CapabilitySpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    name: str
    default: bool = False  # added automatically when the module is pulled in as a dependency
    requires: tuple[str, ...] = ()


class PermissionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    description: str
    # Provider-level permission: only ever effective for Platform Administrators, never
    # grantable inside a buyer or vendor organisation.
    platform_only: bool = False
    # Vendor-side permission (e.g. managing the vendor's own profile): never effective in a
    # buyer organisation, so a buyer's Super Admin ("all rights") does not receive it.
    vendor_only: bool = False


# File types the documents module can recognise by content (app.platform.documents.sniff).
DOCUMENT_TYPES = ("pdf", "png", "jpeg", "docx", "xlsx", "csv", "txt", "zip")


class DocumentPurposeSpec(BaseModel):
    """A kind of file a module stores through the documents module (e.g. a vendor's GST
    certificate). Types are decided by content sniffing, never by the client."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    types: tuple[str, ...] = Field(min_length=1)
    max_mb: int = Field(default=10, ge=1, le=100)

    @field_validator("types")
    @classmethod
    def _known_types(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        unknown = sorted(set(v) - set(DOCUMENT_TYPES))
        if unknown:
            raise ValueError(f"unknown document types {unknown}; known: {list(DOCUMENT_TYPES)}")
        return v


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    kind: ModuleKind
    depends_on: tuple[str, ...] = ()
    capabilities: tuple[CapabilitySpec, ...] = ()
    permissions: tuple[PermissionSpec, ...] = ()
    owns_tables: tuple[str, ...] = ()
    api_prefix: str | None = None
    events_published: tuple[str, ...] = ()
    events_consumed: tuple[str, ...] = ()
    document_purposes: tuple[DocumentPurposeSpec, ...] = ()
    docs: str | None = None

    @field_validator("capabilities")
    @classmethod
    def _unique_capabilities(cls, v: tuple[CapabilitySpec, ...]) -> tuple[CapabilitySpec, ...]:
        ids = [c.id for c in v]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate capability id")
        return v

    @model_validator(mode="after")
    def _rules(self) -> Manifest:
        for cap in self.capabilities:
            if not cap.id.startswith(f"{self.id}."):
                raise ValueError(f"capability {cap.id!r} must be prefixed with {self.id!r}.")
        for perm in self.permissions:
            if not perm.id.startswith(f"{self.id}."):
                raise ValueError(f"permission {perm.id!r} must be prefixed with {self.id!r}.")
        if self.kind is ModuleKind.OPTIONAL:
            if not self.capabilities:
                raise ValueError("an optional module needs at least one capability")
            if not any(c.default for c in self.capabilities):
                raise ValueError("an optional module needs at least one default capability")
        if self.kind is ModuleKind.PLATFORM and self.capabilities:
            raise ValueError("platform modules are always on and declare no capabilities")
        if self.id in self.depends_on:
            raise ValueError("a module cannot depend on itself")
        return self


@dataclass(frozen=True)
class LoadedModule:
    manifest: Manifest
    package: str
    router: APIRouter | None


class RegistryError(ValueError):
    pass


class DependencyError(ValueError):
    """Raised when an entitlement change would break dependency closure."""


def load_manifest(package: str) -> Manifest:
    text = importlib.resources.files(package).joinpath("manifest.yaml").read_text("utf-8")
    return Manifest.model_validate(yaml.safe_load(text))


def _optional_router(package: str) -> APIRouter | None:
    try:
        api: ModuleType = importlib.import_module(f"{package}.api")
    except ModuleNotFoundError as exc:
        if exc.name == f"{package}.api":
            return None
        raise
    router = getattr(api, "router", None)
    if router is not None and not isinstance(router, APIRouter):
        raise RegistryError(f"{package}.api.router is not an APIRouter")
    return router


class ModuleRegistry:
    """Validated set of installed modules. Built once at start-up."""

    def __init__(self, modules: Iterable[LoadedModule]) -> None:
        self.modules: dict[str, LoadedModule] = {}
        for m in modules:
            if m.manifest.id in self.modules:
                raise RegistryError(f"duplicate module id {m.manifest.id!r}")
            self.modules[m.manifest.id] = m
        self.capabilities: dict[str, tuple[CapabilitySpec, str]] = {}
        self.table_owner: dict[str, str] = {}
        self._validate()

    @classmethod
    def from_packages(cls, packages: Iterable[str]) -> ModuleRegistry:
        return cls(LoadedModule(load_manifest(p), p, _optional_router(p)) for p in packages)

    # -- validation -------------------------------------------------------------------
    def _validate(self) -> None:
        for mid, m in self.modules.items():
            for dep in m.manifest.depends_on:
                if dep not in self.modules:
                    raise RegistryError(f"{mid} depends on unknown module {dep!r}")
                if (
                    m.manifest.kind is ModuleKind.PLATFORM
                    and self.modules[dep].manifest.kind is ModuleKind.OPTIONAL
                ):
                    raise RegistryError(f"platform module {mid} cannot depend on optional {dep}")
            for cap in m.manifest.capabilities:
                if cap.id in self.capabilities:
                    raise RegistryError(f"duplicate capability {cap.id!r}")
                self.capabilities[cap.id] = (cap, mid)
            for table in m.manifest.owns_tables:
                if table in self.table_owner:
                    raise RegistryError(
                        f"table {table!r} claimed by {self.table_owner[table]} and {mid}"
                    )
                self.table_owner[table] = mid
        for cap, _ in self.capabilities.values():
            for req in cap.requires:
                if req not in self.capabilities:
                    raise RegistryError(f"{cap.id} requires unknown capability {req!r}")
        self._check_cycles()

    def _check_cycles(self) -> None:
        state: dict[str, int] = {}

        def visit(mid: str, path: list[str]) -> None:
            if state.get(mid) == 1:
                raise RegistryError("dependency cycle: " + " -> ".join([*path, mid]))
            if state.get(mid) == 2:
                return
            state[mid] = 1
            for dep in self.modules[mid].manifest.depends_on:
                visit(dep, [*path, mid])
            state[mid] = 2

        for mid in self.modules:
            visit(mid, [])

    # -- queries ----------------------------------------------------------------------
    def module_of(self, capability: str) -> str:
        try:
            return self.capabilities[capability][1]
        except KeyError as exc:
            raise RegistryError(f"unknown capability {capability!r}") from exc

    def is_platform(self, module_id: str) -> bool:
        return self.modules[module_id].manifest.kind is ModuleKind.PLATFORM

    def caps_of(self, module_id: str) -> list[CapabilitySpec]:
        return list(self.modules[module_id].manifest.capabilities)

    def permissions(self) -> Mapping[str, PermissionSpec]:
        return {p.id: p for m in self.modules.values() for p in m.manifest.permissions}

    def document_purpose(self, module_id: str, purpose: str) -> DocumentPurposeSpec | None:
        module = self.modules.get(module_id)
        if module is None:
            return None
        return next((p for p in module.manifest.document_purposes if p.id == purpose), None)

    # -- dependency resolution (pure) ---------------------------------------------------
    def _missing(self, caps: set[str]) -> set[str]:
        """Capabilities that must be added for `caps` to satisfy every dependency."""
        need: set[str] = set()
        for cid in caps:
            cap, mid = self.capabilities[cid]
            need.update(r for r in cap.requires if r not in caps)
            for dep in self._unmet_modules(mid, caps):
                need.update(c.id for c in self.caps_of(dep) if c.default)
        return need

    def _unmet_modules(self, module_id: str, caps: set[str]) -> list[str]:
        return [
            dep
            for dep in self.modules[module_id].manifest.depends_on
            if not self.is_platform(dep) and not any(c.id in caps for c in self.caps_of(dep))
        ]

    def closure(self, selected: Iterable[str]) -> set[str]:
        """Smallest superset of `selected` that satisfies all hard dependencies."""
        caps = set(selected)
        for cid in caps:
            self.module_of(cid)  # validates ids
        while missing := self._missing(caps):
            caps |= missing
        return caps

    def check_removal(self, current: set[str], remove: set[str]) -> set[str]:
        """Return the new entitlement set, or raise if something still depends on `remove`."""
        remaining = current - remove
        blocked = self.closure(remaining) & remove
        if blocked:
            dependants = sorted(c for c in remaining if self._missing_for(c, remaining))
            raise DependencyError(f"cannot remove {sorted(blocked)}: required by {dependants}")
        return remaining

    def effective(self, entitled: set[str], switched_off: set[str]) -> set[str]:
        """Capabilities usable now: entitled, not switched off, and with dependencies met.

        Re-verifies closure at run time (defence in depth): if a dependency is switched off
        or missing, its dependants are unavailable too.
        """
        caps = {c for c in entitled - switched_off if c in self.capabilities}
        while True:
            unmet = {c for c in caps if self._missing_for(c, caps)}
            if not unmet:
                return caps
            caps -= unmet

    def _missing_for(self, cid: str, caps: set[str]) -> set[str]:
        cap, mid = self.capabilities[cid]
        need = {r for r in cap.requires if r not in caps}
        need.update(f"<module:{dep}>" for dep in self._unmet_modules(mid, caps))
        return need
