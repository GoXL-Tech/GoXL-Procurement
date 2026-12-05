"""Application factory."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from importlib import import_module

from fastapi import FastAPI
from sqlalchemy.orm import Session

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
    "app.platform.project_teams",
)

# Optional (licensable) modules are added here as they are built.
OPTIONAL_PACKAGES: tuple[str, ...] = (
    "app.modules.vendors",
    "app.modules.materials",
    "app.modules.payables",
    "app.modules.service_orders",
    "app.modules.services",
    "app.modules.requisitions",
    "app.modules.capex",
    "app.modules.rfq",
    "app.modules.vendor_portal",
    "app.modules.reporting",
    "app.modules.inventory",
)

API_PREFIX = "/api/v1"


def wire_project_directory(registry: ModuleRegistry) -> None:
    """Join Material Master and Service Master to the projects module.

    Each of them asks "does this project exist in this company?" through a port rather
    than inventing a lookup, and refuses project work while nobody answers it. They cannot
    import `projects` and `projects` cannot import them: they are optional modules and
    `projects` is platform, which the module boundary forbids in both directions. The
    composition root is the one place that may know about both, so it joins them here.

    The answer is read under the caller's own row-level security, so it can only ever
    confirm a project of the caller's own company.
    """
    from app.platform.projects.public import exists as project_exists

    def check(db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return project_exists(db, project_id)

    for module_id in ("materials", "services"):
        if module_id in registry.modules:
            public = import_module(f"{registry.modules[module_id].package}.public")
            public.register_project_directory(check)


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
    wire_project_directory(registry)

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
