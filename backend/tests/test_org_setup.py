"""The two Super Admin setup screens, finished.

Company Registration & Organisation Chart (screen 2, step 3) and Organisation Setup &
Rules (screen 3). Both had working parts already; these cover what was missing: the org
chart, the stock guard's "off", the CAPEX justification rule, switching the company's own
modules on and off, and renaming designations.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.access_harness import Acx, Buyer

ORG = "/api/v1/organisation"
ACCESS = "/api/v1/access"


@pytest.fixture
def buyer(acx: Acx) -> Buyer:
    """An activated company whose Super Admin may configure it."""
    return acx.buyer()


def chart(acx: Acx, b: Buyer, entries: list[dict[str, Any]]) -> Any:
    return acx.client.put(f"{ORG}/chart", json={"entries": entries}, headers=b.admin)


def person(name: str, **over: Any) -> dict[str, Any]:
    return {"full_name": name, "designation": None, "role_code": None, **over}


# -- the org chart (screen 2, step 3) ----------------------------------------------------


def test_the_chart_starts_empty_and_is_saved_whole(acx: Acx, buyer: Buyer) -> None:
    assert acx.client.get(f"{ORG}/chart", headers=buyer.admin).json() == []

    saved = chart(
        acx,
        buyer,
        [
            person("Anil Deshmukh", designation="Project Manager", role_code="project_manager"),
            person("Sunita Rao", designation="Engineering Head", role_code="engineering_head"),
        ],
    )

    assert saved.status_code == 200, saved.text
    rows = saved.json()
    assert [r["full_name"] for r in rows] == ["Anil Deshmukh", "Sunita Rao"]
    assert rows[0]["position"] == 0 and rows[1]["position"] == 1


def test_reports_to_is_kept_across_an_edit(acx: Acx, buyer: Buyer) -> None:
    rows = chart(acx, buyer, [person("Anil Deshmukh"), person("Karan Shah")]).json()
    boss, report = rows[0]["id"], rows[1]["id"]

    linked = chart(
        acx,
        buyer,
        [
            person("Anil Deshmukh", id=boss),
            person("Karan Shah", id=report, reports_to=boss),
        ],
    ).json()
    assert linked[1]["reports_to"] == boss

    renamed = chart(
        acx,
        buyer,
        [
            person("Anil Deshmukh", id=boss, designation="Project Manager"),
            person("Karan Shah", id=report, reports_to=boss),
        ],
    ).json()
    assert renamed[1]["reports_to"] == boss, "an edit must not break the links"
    assert renamed[0]["designation"] == "Project Manager"


def test_a_row_without_a_name_is_refused(acx: Acx, buyer: Buyer) -> None:
    """The validation message of screenshot 02d."""
    refused = chart(acx, buyer, [person("Anil Deshmukh"), person("   ")])

    assert refused.status_code in (409, 422)
    assert acx.client.get(f"{ORG}/chart", headers=buyer.admin).json() == [], "nothing was saved"


def test_a_manager_who_is_not_in_the_chart_is_refused(acx: Acx, buyer: Buyer) -> None:
    refused = chart(acx, buyer, [person("Anil Deshmukh", reports_to=str(uuid.uuid4()))])

    assert refused.status_code == 409
    assert "not in the chart" in refused.json()["detail"]


def test_the_chart_cannot_loop(acx: Acx, buyer: Buyer) -> None:
    rows = chart(acx, buyer, [person("A"), person("B")]).json()
    one, two = rows[0]["id"], rows[1]["id"]

    refused = chart(
        acx,
        buyer,
        [person("A", id=one, reports_to=two), person("B", id=two, reports_to=one)],
    )

    assert refused.status_code == 409
    assert "loop" in refused.json()["detail"]


def test_removing_someone_removes_them(acx: Acx, buyer: Buyer) -> None:
    rows = chart(acx, buyer, [person("A"), person("B")]).json()

    left = chart(acx, buyer, [person("A", id=rows[0]["id"])]).json()

    assert [r["full_name"] for r in left] == ["A"]


def test_a_manager_who_is_removed_leaves_their_report_in_place(acx: Acx, buyer: Buyer) -> None:
    rows = chart(acx, buyer, [person("Boss"), person("Report")]).json()
    boss, report = rows[0]["id"], rows[1]["id"]
    chart(acx, buyer, [person("Boss", id=boss), person("Report", id=report, reports_to=boss)])

    left = chart(acx, buyer, [person("Report", id=report)]).json()

    assert len(left) == 1 and left[0]["reports_to"] is None


def test_one_company_cannot_see_anothers_chart(acx: Acx, buyer: Buyer) -> None:
    chart(acx, buyer, [person("Anil Deshmukh")])
    other = acx.buyer()

    assert acx.client.get(f"{ORG}/chart", headers=other.admin).json() == []


def test_saving_the_chart_needs_the_configure_permission(acx: Acx, buyer: Buyer) -> None:
    _, member = acx.member(buyer, "procurement_manager")

    assert acx.client.put(f"{ORG}/chart", json={"entries": []}, headers=member).status_code == 403


# -- designations (screen 3) -------------------------------------------------------------
# The stock guard and the CAPEX rule are tested in test_organisations.py, where a company
# is registered through the real endpoint and so has a settings row.


def test_designations_can_be_renamed_and_put_back(acx: Acx, buyer: Buyer) -> None:
    renamed = acx.client.put(
        f"{ACCESS}/designations",
        json={"names": {"engineer_in_charge": "Plant Engineer"}},
        headers=buyer.admin,
    )
    assert renamed.status_code == 200, renamed.text

    roles = acx.client.get(f"{ACCESS}/roles", headers=buyer.admin).json()
    row = next(r for r in roles if r["code"] == "engineer_in_charge")
    assert row["name"] == "Plant Engineer"
    assert row["system_name"] == "Engineer-in-charge" and row["renamed"] is True

    acx.client.put(
        f"{ACCESS}/designations",
        json={"names": {"engineer_in_charge": ""}},
        headers=buyer.admin,
    )
    roles = acx.client.get(f"{ACCESS}/roles", headers=buyer.admin).json()
    row = next(r for r in roles if r["code"] == "engineer_in_charge")
    assert row["name"] == "Engineer-in-charge" and row["renamed"] is False


def test_renaming_does_not_change_anyone_s_rights(acx: Acx, buyer: Buyer) -> None:
    user_id, _ = acx.member(buyer, "procurement_manager")
    before = acx.perms(buyer, user_id)

    acx.client.put(
        f"{ACCESS}/designations",
        json={"names": {"procurement_manager": "Head of Buying"}},
        headers=buyer.admin,
    )

    assert acx.perms(buyer, user_id) == before


def test_an_unknown_designation_is_refused(acx: Acx, buyer: Buyer) -> None:
    refused = acx.client.put(
        f"{ACCESS}/designations", json={"names": {"chief_of_vibes": "Boss"}}, headers=buyer.admin
    )

    assert refused.status_code == 409


def test_one_company_s_renaming_does_not_reach_another(acx: Acx, buyer: Buyer) -> None:
    acx.client.put(
        f"{ACCESS}/designations", json={"names": {"ceo": "Managing Director"}}, headers=buyer.admin
    )
    other = acx.buyer()

    roles = acx.client.get(f"{ACCESS}/roles", headers=other.admin).json()
    assert next(r for r in roles if r["code"] == "ceo")["name"] == "CEO"
