"""Process-wide access to the module registry (set once by the application factory)."""

from __future__ import annotations

from app.core.modules import ModuleRegistry

_registry: ModuleRegistry | None = None


def set_registry(registry: ModuleRegistry) -> None:
    global _registry
    _registry = registry


def get_registry() -> ModuleRegistry:
    if _registry is None:
        raise RuntimeError("module registry not initialised")
    return _registry
