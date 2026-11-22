"""Application factory."""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import FastAPI

from app.core.config import get_settings
from app.core.modules import ModuleRegistry
from app.core.principal import Authenticator, RejectAllAuthenticator
from app.core.registry_state import set_registry

# Platform modules: always installed, always available.
PLATFORM_PACKAGES: tuple[str, ...] = (
    "app.platform.organisations",
    "app.platform.audit",
    "app.platform.entitlements",
    "app.platform.jobs",
)

# Optional (licensable) modules are added here as they are built.
OPTIONAL_PACKAGES: tuple[str, ...] = ()

API_PREFIX = "/api/v1"


def build_registry(extra_packages: Sequence[str] = ()) -> ModuleRegistry:
    return ModuleRegistry.from_packages([*PLATFORM_PACKAGES, *OPTIONAL_PACKAGES, *extra_packages])


def create_app(
    *,
    extra_packages: Sequence[str] = (),
    authenticator: Authenticator | None = None,
) -> FastAPI:
    settings = get_settings()
    registry = build_registry(extra_packages)
    set_registry(registry)

    app = FastAPI(title=settings.product_name, version="0.1.0")
    app.state.registry = registry
    app.state.authenticator = authenticator or RejectAllAuthenticator()

    for module in registry.modules.values():
        if module.router is not None:
            app.include_router(module.router, prefix=API_PREFIX)

    # Fail start-up if any route guard names a capability no installed module declares.
    from app.platform.entitlements.public import validate_declared

    validate_declared()

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
