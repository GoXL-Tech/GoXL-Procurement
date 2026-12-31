"""The demonstration's switch: its logins are shown only where GOXL_DEMO is on, never in
production, and the filling refuses a database that holds anything."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import ConfigurationError, Settings, get_settings, validate_for_environment
from app.demo import seed
from app.demo.people import PASSWORD, STAFF, logins
from app.main import create_app
from tests.conftest import EXTRA


def shown(monkeypatch: pytest.MonkeyPatch, on: bool) -> list[dict[str, str]]:
    monkeypatch.setattr(get_settings(), "demo", on)
    with TestClient(create_app(extra_packages=EXTRA)) as client:
        answer: list[dict[str, str]] = client.get("/api/v1/demo/logins").json()["logins"]
    return answer


def test_the_logins_are_shown_only_in_a_demonstration(monkeypatch: pytest.MonkeyPatch) -> None:
    assert shown(monkeypatch, False) == []
    assert shown(monkeypatch, True) == logins()
    assert len(logins()) > len(STAFF)
    assert PASSWORD in str(logins())


def test_production_refuses_to_be_a_demonstration() -> None:
    settings = Settings(environment="production", demo=True)  # type: ignore[arg-type]
    with pytest.raises(ConfigurationError, match="GOXL_DEMO"):
        validate_for_environment(settings)


def test_the_filling_needs_the_switch(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(get_settings(), "demo", False)
    assert seed.main() == 1
    assert "GOXL_DEMO" in capsys.readouterr().out
