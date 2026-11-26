"""Vendor profile extras from the reference prototype: the contractor kind, operating
areas, past experience, delivery mode and "vendor since" (ven_0008)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.db import owner_engine
from tests.access_harness import PW, Acx, Buyer
from tests.vendor_helpers import (
    API,
    act,
    approved_relationship,
    buyer,
    invite,
    register,
    staff,
    ticket,
    vendor_form,
)


def table(acx: Acx, b: Buyer, **params: Any) -> list[dict[str, Any]]:
    r = acx.client.get(f"{API}/vendors/relationships", params=params, headers=b.admin)
    assert r.status_code == 200, r.text
    return list(r.json())


def test_form_options_need_no_sign_in_and_hold_no_data(acx: Acx) -> None:
    r = acx.client.get(f"{API}/vendors/form-options")
    assert r.status_code == 200
    body = r.json()
    assert body["vendor_kinds"] == ["material_supplier", "service_provider", "contractor", "both"]
    assert [m["code"] for m in body["delivery_modes"]] == [
        "own_fleet",
        "logistics_partners",
        "ex_works",
        "own_fleet_and_rail",
    ]
    assert len(body["operating_states"]) == 36  # 28 states + 8 union territories
    assert "Maharashtra" in body["operating_states"]
    assert (len(body["product_categories"]), len(body["service_categories"])) == (15, 12)
    assert set(body) == {
        "vendor_kinds",
        "vendor_types",
        "delivery_modes",
        "operating_states",
        "product_categories",
        "service_categories",
    }


def test_registration_with_extras_and_contractor_kind(acx: Acx) -> None:
    v = register(
        acx,
        vendor_kind="contractor",
        product_categories=[],
        service_categories=["Civil & Structural Works"],
        operating_states=["maharashtra", "Gujarat", "jammu and kashmir", "Gujarat", " "],
        past_experience="  Supplied to 12 EPC projects in the last 5 years  ",
        delivery_mode="own_fleet",
    )
    p = acx.client.get(f"{API}/vendors/me/profile", headers=v.h).json()
    assert p["vendor_kind"] == "contractor"
    # Standard names, any case, "and" for "&", duplicates and blanks dropped.
    assert p["operating_states"] == ["Maharashtra", "Gujarat", "Jammu & Kashmir"]
    assert p["past_experience"] == "Supplied to 12 EPC projects in the last 5 years"
    assert p["delivery_mode"] == "own_fleet"


def test_extras_are_optional(acx: Acx) -> None:
    v = register(acx)
    p = acx.client.get(f"{API}/vendors/me/profile", headers=v.h).json()
    assert (p["operating_states"], p["past_experience"], p["delivery_mode"]) == ([], None, None)


@pytest.mark.parametrize(
    ("over", "words"),
    [
        ({"operating_states": ["Atlantis"]}, "unknown state"),
        ({"delivery_mode": "drone"}, "delivery_mode"),
        ({"past_experience": "x" * 2001}, "past_experience"),
        ({"vendor_kind": "works"}, "vendor_kind"),
    ],
)
def test_extras_validation_at_registration(acx: Acx, over: dict[str, Any], words: str) -> None:
    t, _ = ticket(acx)
    r = acx.client.post(
        f"{API}/vendors/register",
        json={
            "signup_ticket": t,
            "full_name": "A",
            "password": PW,
            "vendor": vendor_form(**over),
        },
    )
    assert r.status_code == 422, r.text
    assert words in r.text


def test_vendor_edits_extras(acx: Acx) -> None:
    v = register(acx)
    r = acx.client.patch(
        f"{API}/vendors/me/profile",
        json={
            "operating_states": ["Tamil Nadu", "Karnataka"],
            "past_experience": "Fabricated 4,000 t of structural steel",
            "delivery_mode": "logistics_partners",
            "vendor_kind": "contractor",
        },
        headers=v.h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["operating_states"] == ["Tamil Nadu", "Karnataka"]
    assert r.json()["vendor_kind"] == "contractor"
    # Clearing.
    r = acx.client.patch(
        f"{API}/vendors/me/profile",
        json={"operating_states": [], "past_experience": "  ", "delivery_mode": None},
        headers=v.h,
    )
    assert r.status_code == 200, r.text
    assert (r.json()["operating_states"], r.json()["past_experience"]) == ([], None)
    assert r.json()["delivery_mode"] is None
    bad = acx.client.patch(
        f"{API}/vendors/me/profile", json={"operating_states": ["Narnia"]}, headers=v.h
    )
    assert bad.status_code == 422 and "Narnia" in bad.json()["detail"]


def test_company_adds_vendor_with_extras(acx: Acx) -> None:
    b = buyer(acx)
    form = vendor_form(
        contact_email=f"sales{uuid.uuid4().hex[:8]}@example.com",
        operating_states=["Rajasthan"],
        past_experience="Pipelines for two refineries",
        delivery_mode="ex_works",
    )
    r = acx.client.post(
        f"{API}/vendors/relationships/add-vendor", json={"vendor": form}, headers=b.admin
    )
    assert r.status_code == 201, r.text
    rel = r.json()
    assert rel["operating_states"] == ["Rajasthan"]
    assert rel["delivery_mode"] == "ex_works"
    assert rel["past_experience"] == "Pipelines for two refineries"


def test_company_sees_extras_and_filters_by_area_served(acx: Acx) -> None:
    b = buyer(acx)
    based = register(acx, legal_name="Based In Gujarat", state="Gujarat")
    serves = register(
        acx, legal_name="Serves Gujarat", state="Maharashtra", operating_states=["Gujarat"]
    )
    other = register(acx, legal_name="Elsewhere", state="Kerala", operating_states=["Goa"])
    for v in (based, serves, other):
        invite(acx, b, v)
    names = [r["vendor_name"] for r in table(acx, b, serves_state="gujarat")]
    assert names == ["Based In Gujarat", "Serves Gujarat"]
    assert [r["vendor_name"] for r in table(acx, b, state="Gujarat")] == ["Based In Gujarat"]
    row = next(r for r in table(acx, b) if r["vendor_name"] == "Serves Gujarat")
    assert row["operating_states"] == ["Gujarat"]
    assert {"delivery_mode", "vendor_since"} <= set(row)
    # The table never carries the long text; the detail does.
    assert "past_experience" not in row


def test_contractor_filter_is_exact(acx: Acx) -> None:
    b = buyer(acx)
    c = register(
        acx,
        legal_name="Works Contractor",
        vendor_kind="contractor",
        service_categories=["Electrical Works"],
    )
    m = register(acx, legal_name="Steel Stockist")
    both = register(acx, legal_name="Both Kinds", vendor_kind="both")
    for v in (c, m, both):
        invite(acx, b, v)
    assert [r["vendor_name"] for r in table(acx, b, kind="contractor")] == ["Works Contractor"]
    assert [r["vendor_name"] for r in table(acx, b, kind="material_supplier")] == [
        "Both Kinds",
        "Steel Stockist",
    ]


def test_vendor_since_defaults_to_approval_year_and_company_can_set_it(acx: Acx) -> None:
    b, v, rel = approved_relationship(acx)
    this_year = datetime.now(UTC).year
    detail = acx.client.get(f"{API}/vendors/relationships/{rel}", headers=b.admin).json()
    assert (detail["vendor_since"], detail["vendor_since_set"]) == (this_year, None)

    r = acx.client.patch(
        f"{API}/vendors/relationships/{rel}", json={"vendor_since": 2014}, headers=b.admin
    )
    assert r.status_code == 200, r.text
    assert (r.json()["vendor_since"], r.json()["vendor_since_set"]) == (2014, 2014)
    future = acx.client.patch(
        f"{API}/vendors/relationships/{rel}",
        json={"vendor_since": this_year + 1},
        headers=b.admin,
    )
    assert future.status_code == 422
    early = acx.client.patch(
        f"{API}/vendors/relationships/{rel}", json={"vendor_since": 1900}, headers=b.admin
    )
    assert early.status_code == 422
    # Only people who manage vendors may change it.
    viewer = staff(acx, b, "vendors.view")
    r = acx.client.patch(
        f"{API}/vendors/relationships/{rel}", json={"vendor_since": 2015}, headers=viewer
    )
    assert r.status_code == 403
    # Not yet approved and never set: empty, never a guess.
    other = register(acx)
    pending = invite(acx, b, other)
    assert pending["vendor_since"] is None
    # The vendor's own view is unaffected and it cannot set the company's field.
    code, _ = act(acx, v.h, f"vendors/relationships/{rel}/approve")
    assert code == 404


def test_database_refuses_bad_values_directly(acx: Acx) -> None:
    v = register(acx)
    for sql in (
        "UPDATE vendor_profiles SET operating_states = ARRAY['Narnia'] WHERE org_id = :o",
        "UPDATE vendor_profiles SET delivery_mode = 'teleport' WHERE org_id = :o",
        "UPDATE vendor_profiles SET vendor_kind = 'works' WHERE org_id = :o",
        "UPDATE vendor_profiles SET past_experience = repeat('x', 2001) WHERE org_id = :o",
    ):
        with pytest.raises(IntegrityError), owner_engine().begin() as conn:
            conn.execute(text(sql), {"o": v.org_id})
