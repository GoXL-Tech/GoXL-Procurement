"""The demonstration's switch: its logins are shown only where GOXL_DEMO is on, never in
production, and the filling refuses a database that holds anything."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import ConfigurationError, Settings, get_settings, validate_for_environment
from app.demo import seed
from app.demo.people import FIRMS, KINDS, PASSWORD, logins
from app.demo.people import passwords as shown_passwords
from app.main import create_app
from tests.conftest import EXTRA


def shown(monkeypatch: pytest.MonkeyPatch, on: bool) -> list[dict[str, Any]]:
    monkeypatch.setattr(get_settings(), "demo", on)
    with TestClient(create_app(extra_packages=EXTRA)) as client:
        answer: list[dict[str, Any]] = client.get("/api/v1/demo/logins").json()["logins"]
    return answer


def test_the_logins_are_shown_only_in_a_demonstration(monkeypatch: pytest.MonkeyPatch) -> None:
    assert shown(monkeypatch, False) == []
    assert shown(monkeypatch, True) == logins()


def test_each_kind_of_company_has_its_own_people() -> None:
    everyone = logins()
    assert len(everyone) == sum(len(f.people) for f in FIRMS) + 1  # and one vendor
    for kind, firm in zip(KINDS, FIRMS, strict=True):
        people = [p for p in everyone if kind in p["kinds"]]
        assert len({p["user_id"] for p in people}) == len(people) == len(firm.people) + 1
        assert {p["company"] for p in people if p["role"] != "Vendor"} == {firm.name}
        assert {p["group"] for p in people} == {"company", "team", "departments", "external"}
    assert len({p["identifier"] for p in everyone}) == len(everyone)
    assert shown_passwords() == {p["identifier"]: p["password"] for p in everyone}
    assert PASSWORD not in str(everyone)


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


def test_the_governments_prices_come_with_the_demonstration() -> None:
    """Nothing is downloaded: a hosted demonstration once opened with an empty price screen."""
    from app.modules.market_rates import fetch, service
    from app.modules.market_rates.basket import BASKET

    for page, name in (
        (fetch.PAGE_URL, fetch.MONTHLY_WPI),
        (fetch.HISTORY_PAGE_URL, fetch.OLD_MONTHLY_WPI),
    ):
        html = seed.government_file(page).decode()
        parsed = service.parse_wpi(
            seed.government_file(fetch.find_file_url(html, page, named_like=name))
        )
        assert len(parsed["points"]) + len(parsed["missing"]) == len(BASKET)
        assert not parsed["missing"]
