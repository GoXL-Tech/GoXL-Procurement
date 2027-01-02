"""Application settings, read from the environment (prefix GOXL_)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


DEV_SECRET_KEY = "development-only-secret-key-do-not-deploy"  # noqa: S105
# Development/test only: a fixed, publicly known AES-256 key. Refused in production.
DEV_DATA_KEY_ID = "dev"
DEV_DATA_ENCRYPTION_KEYS = "dev:ZGV2ZWxvcG1lbnQtb25seS1kYXRhLWtleS0zMmJ5dGU="


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GOXL_", env_file=".env", extra="ignore")

    environment: Environment = Environment.DEVELOPMENT
    product_name: str = "Go Procurement Suite"

    # A public demonstration (app/demo): the sign-in page shows the invented company's logins.
    demo: bool = False

    # Runtime connection: the non-owner role, subject to row-level security.
    database_url: str = "postgresql+psycopg://goxl_app:goxl_app_dev@localhost:5433/goxl"
    # Owner connection: migrations and registry sync only. Never used to serve requests.
    database_owner_url: str = "postgresql+psycopg://goxl_owner:goxl_owner_dev@localhost:5433/goxl"

    # HMAC key for OTP codes. Must be overridden outside development and test.
    secret_key: str = DEV_SECRET_KEY

    # Field encryption keys (app.core.crypto): "id:base64-32-bytes", current key first,
    # older keys after it for decryption during rotation. Must be overridden in production.
    data_encryption_keys: str = DEV_DATA_ENCRYPTION_KEYS

    # Messaging providers (provider-independent ports, app/integrations/messaging).
    # Only "simulated" exists until providers are chosen (decision D07).
    email_provider: str = "simulated"
    sms_provider: str = "simulated"
    # GSTIN / PAN lookup (app/integrations/tax_identity.py): "simulated" (development only)
    # or "none" (no provider: offline checks plus manual review, D22 default).
    tax_identity_provider: str = "simulated"
    # AI provider (app/integrations/ai.py): "simulated" (development only) or "none"
    # (no provider: every capability answers "no extraction available", D24 default).
    # "anthropic" is Claude (app/integrations/ai_anthropic.py): it needs the key and the model
    # name below, and costs money with every question.
    ai_provider: str = "simulated"
    anthropic_api_key: SecretStr = SecretStr("")
    ai_model: str = ""
    # What a million tokens cost in rupees, to count each company's spending (about the
    # provider's list price), and where a company's asking stops each calendar month. 0: never.
    ai_rupees_per_million_in: float = 360.0
    ai_rupees_per_million_out: float = 1800.0
    ai_monthly_limit_rupees: int = 1000
    # Whether the simulated AI provider may return its fixtures. Off by default, so a
    # simulated result is empty rather than a realistic-looking invention. Production
    # refuses it. Per installation, not per tenant: nothing records a demo tenant yet.
    ai_fixtures: bool = False

    # File storage (app.platform.documents). "local" keeps files on this server's disk, for
    # development and test only, and production refuses it. "s3" is any S3-compatible store:
    # leave the endpoint empty for AWS itself, and the two keys empty where the server has a
    # role of its own.
    storage_backend: str = "local"
    storage_local_dir: str = ".storage"
    storage_s3_bucket: str = ""
    storage_s3_region: str = ""
    storage_s3_endpoint: str = ""
    storage_s3_access_key_id: str = ""
    storage_s3_secret_access_key: SecretStr = SecretStr("")
    document_link_ttl_seconds: int = 300

    session_ttl_hours: int = 12
    otp_ttl_minutes: int = 10
    signup_ticket_ttl_minutes: int = 30
    password_reset_ttl_minutes: int = 30
    public_base_url: str = "http://localhost:8000"

    # Super Admin recovery (founder decisions 22 Nov 2026, ADR-0014): cancellation window
    # after approval; lifetime of each code; code requests allowed per case per hour.
    recovery_waiting_hours: int = 24
    recovery_code_ttl_minutes: int = 30
    recovery_code_requests_per_hour: int = 3

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def secure_cookies(self) -> bool:
        return self.environment not in (Environment.DEVELOPMENT, Environment.TEST)


class ConfigurationError(RuntimeError):
    """Raised at start-up when settings are unsafe for the environment."""


def validate_for_environment(settings: Settings) -> None:
    """Refuse to start production with development secrets or simulated providers."""
    if not settings.is_production:
        return
    problems = []
    if settings.secret_key == DEV_SECRET_KEY or len(settings.secret_key) < 32:
        problems.append("GOXL_SECRET_KEY must be set to a random value of 32+ characters")
    from app.core.crypto import CryptoError, parse_keys

    try:
        if any(kid == DEV_DATA_KEY_ID for kid, _ in parse_keys(settings.data_encryption_keys)):
            problems.append("GOXL_DATA_ENCRYPTION_KEYS must not use the development key")
    except CryptoError as exc:
        problems.append(f"GOXL_DATA_ENCRYPTION_KEYS is invalid: {exc}")
    for name in ("email_provider", "sms_provider"):
        if getattr(settings, name) == "simulated":
            problems.append(f"GOXL_{name.upper()} is 'simulated'; choose a real provider")
    if settings.tax_identity_provider == "simulated":
        problems.append(
            "GOXL_TAX_IDENTITY_PROVIDER is 'simulated'; use 'none' (manual review) or a provider"
        )
    if settings.storage_backend == "local":
        problems.append("GOXL_STORAGE_BACKEND is 'local'; production needs an object store ('s3')")
    if settings.storage_backend == "s3" and not settings.storage_s3_bucket:
        problems.append("GOXL_STORAGE_BACKEND is 's3'; set GOXL_STORAGE_S3_BUCKET")
    if settings.ai_provider == "simulated":
        problems.append(
            "GOXL_AI_PROVIDER is 'simulated'; use 'none' (manual entry) or an approved provider"
        )
    if settings.ai_provider == "anthropic" and not (
        settings.anthropic_api_key.get_secret_value() and settings.ai_model
    ):
        problems.append(
            "GOXL_AI_PROVIDER is 'anthropic'; set GOXL_ANTHROPIC_API_KEY and GOXL_AI_MODEL"
        )
    if settings.demo:
        problems.append("GOXL_DEMO is on; it shows logins to everyone who opens the page")
    if settings.ai_fixtures:
        problems.append("GOXL_AI_FIXTURES is on; simulated AI examples must not reach production")
    if problems:
        raise ConfigurationError("unsafe production configuration: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
