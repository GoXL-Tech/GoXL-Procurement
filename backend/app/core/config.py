"""Application settings, read from the environment (prefix GOXL_)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GOXL_", env_file=".env", extra="ignore")

    environment: Environment = Environment.DEVELOPMENT
    product_name: str = "Go Procurement Suite"

    # Runtime connection: the non-owner role, subject to row-level security.
    database_url: str = "postgresql+psycopg://goxl_app:goxl_app_dev@localhost:5433/goxl"
    # Owner connection: migrations and registry sync only. Never used to serve requests.
    database_owner_url: str = "postgresql+psycopg://goxl_owner:goxl_owner_dev@localhost:5433/goxl"

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()
