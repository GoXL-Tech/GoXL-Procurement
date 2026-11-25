"""Automatic GSTIN / PAN check (BR-002, D22, ADR-0009)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import ConfigurationError, Environment, Settings, get_settings
from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.integrations.tax_identity import (
    GstinLookup,
    NoProvider,
    gstin_check_digit,
    offline_check,
    set_provider,
)
from app.main import create_app
from tests.access_harness import PW, Acx
from tests.vendor_helpers import (
    API,
    Vendor,
    act,
    buyer,
    check,
    invite,
    random_gstin,
    register,
    ticket,
    vendor_form,
)


class RealProvider:
    """Stands in for a real GST data provider."""

    name = "test-gsp"
    simulated = False

    def __init__(self, status: str = "active", name: str | None = None, fail: bool = False):
        self.status, self.registered, self.fail = status, name, fail

    def lookup_gstin(self, gstin: str, *, claimed_name: str) -> GstinLookup:
        if self.fail:
            raise TimeoutError("provider down")
        return GstinLookup(
            self.status,
            registered_name=self.registered or claimed_name,
            taxpayer_type="Regular",
            registration_date=date(2019, 7, 1),
        )


@pytest.fixture(autouse=True)
def default_provider() -> Iterator[None]:
    yield
    set_provider(None)


def checks(acx: Acx, v: Vendor) -> list[dict[str, Any]]:
    return list(acx.client.get(f"{API}/vendors/me/tax-checks", headers=v.h).json())


def accepted(acx: Acx) -> tuple[Any, Vendor, str]:
    b = buyer(acx)
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    return b, v, rel


# -- offline checks ----------------------------------------------------------------------


def test_check_digit_and_offline_checks() -> None:
    assert gstin_check_digit("27AAPFU0939F1Z") == "V"  # a published sample GSTIN
    ok = offline_check("27AAPFU0939F1ZV", "AAPFU0939F")
    assert ok.problems == ()
    assert (ok.state_name, ok.pan_holder_type, ok.pan_matches_gstin) == (
        "Maharashtra",
        "Firm / LLP",
        True,
    )
    assert "check digit" in offline_check("27AAPFU0939F1ZX", None).problems[0]
    bad_state = "00AAPFU0939F1Z"
    assert "state code 00" in " ".join(
        offline_check(bad_state + gstin_check_digit(bad_state), None).problems
    )
    bad_holder = "27AAPXU0939F1Z"
    problems = offline_check(bad_holder + gstin_check_digit(bad_holder), None).problems
    assert "holder type" in " ".join(problems)


def test_registration_refuses_typing_mistakes(acx: Acx) -> None:
    gstin, pan = random_gstin()
    wrong = gstin[:14] + ("A" if gstin[14] != "A" else "B")
    t, _ = ticket(acx)
    r = acx.client.post(
        f"{API}/vendors/register",
        json={
            "signup_ticket": t,
            "full_name": "X",
            "password": PW,
            "vendor": vendor_form(gstin=wrong, pan=pan),
        },
    )
    assert r.status_code == 422 and "check digit" in r.json()["detail"]


# -- automatic check ---------------------------------------------------------------------


def test_registration_runs_a_simulated_check_that_never_verifies(acx: Acx) -> None:
    v = register(acx)
    [c] = checks(acx, v)
    assert (c["provider"], c["simulated"], c["gstin_status"], c["outcome"]) == (
        "simulated",
        True,
        "active",
        "not_verified",
    )
    assert (c["state_name"], c["pan_holder_type"], c["checksum_ok"]) == (
        "Maharashtra",
        "Company",
        True,
    )
    assert c["requested_by_org"] == str(v.org_id)


def test_simulated_bad_result_is_shown_but_never_blocks(acx: Acx) -> None:
    gstin, pan = random_gstin(entity="9")  # simulated provider: cancelled
    b = buyer(acx)
    v = register(acx, gstin=gstin, pan=pan)
    [c] = checks(acx, v)
    assert (c["gstin_status"], c["outcome"]) == ("cancelled", "not_verified")
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    assert check(acx, b.admin, b, v, rel) == 200  # simulated results never block


def test_real_provider_problem_blocks_step_one(acx: Acx) -> None:
    b, v, rel = accepted(acx)
    set_provider(RealProvider(status="cancelled"))
    r = acx.client.post(f"{API}/vendors/relationships/{rel}/tax-check", headers=b.admin)
    assert r.status_code == 201, r.text
    assert (r.json()["outcome"], r.json()["problems"]) == (
        "problem",
        ["GST registration is cancelled"],
    )
    assert r.json()["requested_by_org"] == str(b.org_id)
    code = check(acx, b.admin, b, v, rel)
    assert code == 409
    _, body = act(acx, b.admin, f"vendors/relationships/{rel}/check/mark_checked")
    assert body["detail"] == "GST / PAN check: GST registration is cancelled"
    # The registration is reactivated; a new check clears the block.
    set_provider(RealProvider(status="active"))
    r = acx.client.post(f"{API}/vendors/relationships/{rel}/tax-check", headers=b.admin)
    assert r.json()["outcome"] == "verified" and r.json()["name_matches"] is True
    assert act(acx, b.admin, f"vendors/relationships/{rel}/check/mark_checked")[0] == 200
    detail = acx.client.get(f"{API}/vendors/relationships/{rel}", headers=b.admin).json()
    assert detail["tax_check"]["outcome"] == "verified"


def test_real_provider_name_mismatch_and_outage(acx: Acx) -> None:
    b, _, rel = accepted(acx)
    set_provider(RealProvider(name="Some Other Traders Pvt Ltd"))
    r = acx.client.post(f"{API}/vendors/relationships/{rel}/tax-check", headers=b.admin)
    assert r.json()["outcome"] == "problem"
    assert r.json()["problems"] == ["registered name differs from the vendor's legal name"]
    set_provider(RealProvider(name="SHREE STEEL TRADERS PRIVATE LIMITED"))
    r = acx.client.post(f"{API}/vendors/relationships/{rel}/tax-check", headers=b.admin)
    assert r.json()["outcome"] == "verified"  # "Pvt Ltd", case and punctuation ignored
    set_provider(RealProvider(fail=True))
    r = acx.client.post(f"{API}/vendors/relationships/{rel}/tax-check", headers=b.admin)
    assert r.status_code == 201
    assert (r.json()["gstin_status"], r.json()["outcome"]) == ("unavailable", "not_verified")


def test_no_provider_means_manual_review(acx: Acx) -> None:
    set_provider(NoProvider())
    v = register(acx)
    [c] = checks(acx, v)
    assert (c["provider"], c["gstin_status"], c["outcome"]) == (
        "none",
        "not_checked",
        "not_verified",
    )
    assert "by hand" in c["note"]


def test_vendor_can_rerun_its_own_check(acx: Acx) -> None:
    v = register(acx)
    r = acx.client.post(f"{API}/vendors/me/tax-check", headers=v.h)
    assert r.status_code == 201
    assert len(checks(acx, v)) == 2


# -- who sees what -------------------------------------------------------------------------


def test_company_sees_checks_only_after_vendor_accepts(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    detail = acx.client.get(f"{API}/vendors/relationships/{rel}", headers=b.admin).json()
    assert detail["tax_check"] is None
    r = acx.client.post(f"{API}/vendors/relationships/{rel}/tax-check", headers=b.admin)
    assert r.status_code == 409
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    detail = acx.client.get(f"{API}/vendors/relationships/{rel}", headers=b.admin).json()
    assert detail["tax_check"]["provider"] == "simulated"
    other = buyer(acx)
    r = acx.client.post(f"{API}/vendors/relationships/{rel}/tax-check", headers=other.admin)
    assert r.status_code == 404


def test_checks_are_private_and_append_only(acx: Acx) -> None:
    v1, v2 = register(acx), register(acx)
    assert all(c["gstin"] == v1.gstin for c in checks(acx, v1))
    assert all(c["gstin"] == v2.gstin for c in checks(acx, v2))
    org = acx.world.org(OrgKind.PLATFORM)
    with tenant_session(org_id=org.id, org_kind=OrgKind.PLATFORM) as db:
        assert db.scalar(text("SELECT count(*) FROM vendor_tax_checks")) == 0
    with pytest.raises(DBAPIError, match="append-only"):
        with owner_engine().begin() as conn:
            conn.execute(
                text("UPDATE vendor_tax_checks SET outcome = 'verified' WHERE org_id = :o"),
                {"o": v1.org_id},
            )
    with pytest.raises(DBAPIError):  # a simulated check can never be "verified"
        with owner_engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO vendor_tax_checks (id, org_id, gstin, provider, simulated,"
                    " checksum_ok, gstin_status, outcome, requested_by_org) VALUES"
                    " (gen_random_uuid(), :o, :g, 'simulated', true, true, 'active',"
                    " 'verified', :o)"
                ),
                {"o": v1.org_id, "g": v1.gstin},
            )


def test_company_added_vendor_is_checked_too(acx: Acx) -> None:
    b = buyer(acx)
    form = vendor_form(contact_email="checks@example.com")
    r = acx.client.post(
        f"{API}/vendors/relationships/add-vendor", json={"vendor": form}, headers=b.admin
    )
    assert r.status_code == 201, r.text
    with owner_engine().connect() as conn:
        n = conn.scalar(
            text("SELECT count(*) FROM vendor_tax_checks WHERE gstin = :g"), {"g": form["gstin"]}
        )
    assert n == 1


def test_production_refuses_simulated_lookup_but_allows_none() -> None:
    base = {
        **get_settings().model_dump(),
        "environment": Environment.PRODUCTION,
        "tax_identity_provider": "simulated",
    }
    with pytest.raises(ConfigurationError, match="TAX_IDENTITY_PROVIDER"):
        create_app(settings=Settings(**base))
    with pytest.raises(ConfigurationError) as exc:
        create_app(settings=Settings(**{**base, "tax_identity_provider": "none"}))
    assert "TAX_IDENTITY_PROVIDER" not in str(exc.value)  # fails only for other reasons
