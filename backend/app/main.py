"""Application factory."""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import FastAPI

from app.core.config import Settings, get_settings, validate_for_environment
from app.core.modules import ModuleRegistry
from app.core.principal import Authenticator
from app.core.registry_state import set_registry
from app.integrations.messaging import Messaging, build_messaging

# Platform modules: always installed, always available.
PLATFORM_PACKAGES: tuple[str, ...] = (
    "app.platform.organisations",
    "app.platform.audit",
    "app.platform.identity",
    "app.platform.access",
    "app.platform.entitlements",
    "app.platform.jobs",
    "app.platform.onboarding",
    "app.platform.documents",
    "app.platform.workflow",
    "app.platform.history",
    "app.platform.notifications",
    "app.platform.relay",
    "app.platform.projects",
)

# Optional (licensable) modules are added here as they are built.
OPTIONAL_PACKAGES: tuple[str, ...] = (
    "app.modules.vendors",
    "app.modules.materials",
    "app.modules.payables",
    "app.modules.service_orders",
    "app.modules.services",
)

API_PREFIX = "/api/v1"


def build_registry(extra_packages: Sequence[str] = ()) -> ModuleRegistry:
    return ModuleRegistry.from_packages([*PLATFORM_PACKAGES, *OPTIONAL_PACKAGES, *extra_packages])


def create_app(
    *,
    extra_packages: Sequence[str] = (),
    authenticator: Authenticator | None = None,
    messaging: Messaging | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    validate_for_environment(settings)  # refuses dev secrets / simulated providers in prod
    registry = build_registry(extra_packages)
    set_registry(registry)

    app = FastAPI(title=settings.product_name, version="0.1.0")
    app.state.registry = registry
    if authenticator is None:
        from app.platform.access.public import resolve_for_session
        from app.platform.identity.public import SessionAuthenticator

        authenticator = SessionAuthenticator(permissions=resolve_for_session)
    app.state.authenticator = authenticator
    app.state.messaging = messaging or build_messaging(
        settings.email_provider, settings.sms_provider
    )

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
