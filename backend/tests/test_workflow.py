"""Approval engine (workflow module): rules, chains, actions, safety rules, setup."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind, Principal
from app.platform.workflow import public as wf
from tests.access_harness import Acx, Buyer

API = "/api/v1"
LAKH = 100_000  # rupees


def start(
    b: Buyer,
    raiser: uuid.UUID,
    ladder: str,
    rupees: int,
    *,
    project: uuid.UUID | None = None,
    subject: str | None = None,
    module: str = "test",
) -> dict[str, Any]:
    """What an owning module does: start approval of one of its records."""
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=raiser) as db:
        return wf.start(
            db,
            Principal(raiser, b.org_id, OrgKind.BUYER),
            ladder=ladder,
            owner_module=module,
            subject_type="record",
            subject_id=subject or uuid.uuid4().hex,
            amount_paise=rupees * 100,
            project_id=project,
            title="Test record",
        )


def act(acx: Acx, h: dict[str, str], rid: str, action: str, comment: str | None = None) -> Any:
    return acx.client.post(f"{API}/approvals/{rid}/{action}", json={"comment": comment}, headers=h)


def inbox(acx: Acx, h: dict[str, str]) -> list[str]:
    r = acx.client.get(f"{API}/approvals/inbox", headers=h)
    assert r.status_code == 200, r.text
    return [i["id"] for i in r.json()]


def get(acx: Acx, h: dict[str, str], rid: str) -> Any:
    return acx.client.get(f"{API}/approvals/{rid}", headers=h)


def chain(view: dict[str, Any]) -> list[tuple[str, str]]:
    return [(s["role"], s["status"]) for s in view["steps"]]


def events(org_id: uuid.UUID, event_type: str) -> list[dict[str, Any]]:
    with owner_engine().connect() as conn:
        return [
            r.payload
            for r in conn.execute(
                text(
                    "SELECT payload FROM outbox_events WHERE org_id = :o AND event_type = :t"
                    " ORDER BY id"
                ),
                {"o": org_id, "t": event_type},
            )
        ]


def team(acx: Acx) -> dict[str, Any]:
    b = acx.buyer()
    out: dict[str, Any] = {"b": b}
    for role in ("procurement_officer", "procurement_manager", "accounts_finance", "ceo"):
        out[role] = acx.member(b, role)
    return out


# -- default rules -----------------------------------------------------------------------------


def test_company_without_rules_gets_the_simple_reference_defaults(acx: Acx) -> None:
    b = acx.buyer()
    r = acx.client.get(f"{API}/approvals/rules", headers=b.admin)
    assert r.status_code == 200, r.text
    by_ladder = {x["ladder"]: x for x in r.json()}
    assert set(by_ladder) == {"requisition", "order", "payment"}
    order = by_ladder["order"]
    assert (order["applies_to"], order["preset"], order["version"]) == ("company", "simple", 1)
    assert [(x["up_to_paise"], x["steps"]) for x in order["bands"]] == [
        (5 * LAKH * 100, ["procurement_manager"]),
        (25 * LAKH * 100, ["procurement_manager", "accounts_finance"]),
        (None, ["procurement_manager", "accounts_finance", "ceo"]),
    ]
    assert [x["steps"] for x in by_ladder["requisition"]["bands"]] == [["project_manager"]]
    assert [x["steps"] for x in by_ladder["payment"]["bands"]] == [
        ["super_admin"],
        ["super_admin", "ceo"],
    ]
    # Everyone in the company may read the rules (to see who will approve).
    _, h = acx.member(b, "procurement_officer")
    assert acx.client.get(f"{API}/approvals/rules", headers=h).status_code == 200


# -- the main flow -------------------------------------------------------------------------------


def test_steps_go_in_order_and_the_last_approval_decides(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, rh = t["procurement_officer"]
    (_, pm), (_, af), (_, ceo) = (
        t["procurement_manager"],
        t["accounts_finance"],
        t["ceo"],
    )
    req = start(b, raiser, "order", 8 * LAKH)  # band 2: Procurement Manager, then Accounts
    rid = str(req["id"])
    assert chain(req) == [("procurement_manager", "pending"), ("accounts_finance", "waiting")]

    assert rid in inbox(acx, pm) and rid not in inbox(acx, af) and rid not in inbox(acx, ceo)
    assert act(acx, af, rid, "approve").status_code in (403, 404)  # not their turn

    r = act(acx, pm, rid, "approve", "ok")
    assert r.status_code == 200, r.text
    assert chain(r.json()) == [("procurement_manager", "approved"), ("accounts_finance", "pending")]
    assert rid in inbox(acx, af) and rid not in inbox(acx, pm)

    r = act(acx, af, rid, "approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["decided_at"] is not None
    decided = events(b.org_id, "workflow.approval_decided")
    assert decided[-1]["outcome"] == "approved" and decided[-1]["subject_id"] == req["subject_id"]
    pending = events(b.org_id, "workflow.approval_step_pending")
    assert [p["role"] for p in pending[-2:]] == ["procurement_manager", "accounts_finance"]

    # The raiser sees the request and its full history.
    v = get(acx, rh, rid).json()
    assert v["you_raised_it"] is True
    assert [h["action"] for h in v["history"]] == ["submitted", "approve", "approve", "approved"]
    assert act(acx, af, rid, "approve").status_code == 409  # already decided


def test_bands_pick_the_chain_by_amount(acx: Acx) -> None:
    t = team(acx)
    raiser, _ = t["procurement_officer"]
    small = start(t["b"], raiser, "order", 5 * LAKH)  # "up to" includes the limit
    big = start(t["b"], raiser, "order", 30 * LAKH)
    assert [s["role"] for s in small["steps"]] == ["procurement_manager"]
    assert [s["role"] for s in big["steps"]] == [
        "procurement_manager",
        "accounts_finance",
        "ceo",
    ]


def test_the_raisers_own_role_is_skipped(acx: Acx) -> None:
    t = team(acx)
    pm_id, _ = t["procurement_manager"]
    req = start(t["b"], pm_id, "order", 8 * LAKH)
    assert chain(req) == [("procurement_manager", "skipped"), ("accounts_finance", "pending")]
    assert req["steps"][0]["skip_reason"] == "raiser_role"
    # When every step is the raiser's own role, the request is approved at once.
    alone = start(t["b"], pm_id, "order", 2 * LAKH)
    assert alone["status"] == "approved"


def test_nobody_approves_their_own_request_not_even_the_super_admin(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    req = start(b, b.admin_id, "order", 2 * LAKH)  # step: Procurement Manager
    rid = str(req["id"])
    assert rid not in inbox(acx, b.admin)
    assert act(acx, b.admin, rid, "approve").status_code == 403
    assert act(acx, t["procurement_manager"][1], rid, "approve").status_code == 200


# -- reject, clarify, resubmit, withdraw ---------------------------------------------------------


def test_reject_and_clarify_need_a_comment_and_go_back_to_the_raiser(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, rh = t["procurement_officer"]
    pm = t["procurement_manager"][1]
    rid = str(start(b, raiser, "order", 8 * LAKH)["id"])

    assert act(acx, pm, rid, "clarify").status_code == 422
    r = act(acx, pm, rid, "clarify", "Which site is this for?")
    assert r.status_code == 200 and r.json()["status"] == "clarification"
    assert events(b.org_id, "workflow.approval_decided")[-1]["outcome"] == (
        "clarification_requested"
    )
    assert act(acx, pm, rid, "approve").status_code == 409
    assert act(acx, pm, rid, "resubmit", "x").status_code == 403  # only the raiser

    r = act(acx, rh, rid, "resubmit", "Site B, see drawing 4")
    assert r.status_code == 200, r.text
    assert (r.json()["round"], r.json()["status"]) == (2, "pending")
    assert chain(r.json()) == [("procurement_manager", "pending"), ("accounts_finance", "waiting")]

    assert act(acx, pm, rid, "reject").status_code == 422
    r = act(acx, pm, rid, "reject", "Over budget")
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert chain(r.json()) == [
        ("procurement_manager", "rejected"),
        ("accounts_finance", "cancelled"),
    ]
    r = act(acx, rh, rid, "resubmit", "Reduced quantity")
    assert r.status_code == 200 and r.json()["round"] == 3


def test_resubmitting_a_changed_amount_picks_the_band_again(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    pm = t["procurement_manager"][1]
    req = start(b, raiser, "order", 30 * LAKH)
    rid = req["id"]
    assert act(acx, pm, str(rid), "clarify", "Too high").status_code == 200
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=raiser) as db:
        again = wf.resubmit(
            db, Principal(raiser, b.org_id, OrgKind.BUYER), rid, amount_paise=3 * LAKH * 100
        )
    assert [s["role"] for s in again["steps"]] == ["procurement_manager"]


def test_raiser_can_withdraw_an_open_request(acx: Acx) -> None:
    t = team(acx)
    raiser, rh = t["procurement_officer"]
    rid = str(start(t["b"], raiser, "order", 8 * LAKH)["id"])
    assert act(acx, t["procurement_manager"][1], rid, "withdraw").status_code == 403
    r = act(acx, rh, rid, "withdraw", "No longer needed")
    assert r.status_code == 200 and r.json()["status"] == "withdrawn"
    assert act(acx, rh, rid, "withdraw").status_code == 409


def test_one_open_request_per_record(acx: Acx) -> None:
    t = team(acx)
    raiser, _ = t["procurement_officer"]
    start(t["b"], raiser, "order", LAKH, subject="REQ-1")
    with pytest.raises(HTTPException) as err:
        start(t["b"], raiser, "order", LAKH, subject="REQ-1")
    assert err.value.status_code == 409


# -- safety rules ----------------------------------------------------------------------------


def test_one_person_never_approves_two_steps_of_one_request(acx: Acx) -> None:
    """Founder decision W5 (10 Dec 2026): a different person for every step, always; no
    rule may relax it, and the Super Admin is held to it too."""
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    _, both = acx.member(b, "procurement_manager", "accounts_finance")
    rid = str(start(b, raiser, "order", 8 * LAKH)["id"])
    assert act(acx, both, rid, "approve").status_code == 200
    assert rid not in inbox(acx, both)
    assert act(acx, both, rid, "approve").status_code == 403
    assert act(acx, t["accounts_finance"][1], rid, "approve").status_code == 200

    rules = acx.client.get(f"{API}/approvals/rules", headers=b.admin).json()
    order = next(x for x in rules if x["ladder"] == "order")
    r = acx.client.put(
        f"{API}/approvals/rules/order",
        json={
            "bands": [
                {"up_to_paise": x["up_to_paise"], "steps": x["steps"]} for x in order["bands"]
            ],
            "same_person_many_steps": True,
        },
        headers=b.admin,
    )
    assert r.status_code == 422

    # the Super Admin may act on any step (W8), but not on two steps of one request
    rid = str(start(b, raiser, "order", 8 * LAKH)["id"])
    assert act(acx, b.admin, rid, "approve").status_code == 200
    assert act(acx, b.admin, rid, "approve").status_code == 403


def test_super_admin_can_act_on_any_step_and_is_asked_when_nobody_else_can(acx: Acx) -> None:
    b = acx.buyer()
    raiser, _ = acx.member(b, "procurement_officer")
    _, pm = acx.member(b, "procurement_manager")
    # Nobody holds Accounts / Finance in this company.
    rid = str(start(b, raiser, "order", 8 * LAKH)["id"])
    assert rid not in inbox(acx, b.admin)  # a Procurement Manager exists for step 1
    assert act(acx, pm, rid, "approve").status_code == 200
    items = acx.client.get(f"{API}/approvals/inbox", headers=b.admin).json()
    mine = next(i for i in items if i["id"] == rid)
    assert (mine["step_role"], mine["no_other_approver"]) == ("accounts_finance", True)
    v = get(acx, b.admin, rid).json()
    assert "no_approver" in [h["action"] for h in v["history"]]
    assert events(b.org_id, "workflow.approval_step_pending")[-1]["no_approver"] is True

    r = act(acx, b.admin, rid, "approve")
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["steps"][1]["as_super_admin"] is True


def test_project_roles_act_only_for_their_own_projects(acx: Acx) -> None:
    b = acx.buyer()
    raiser, _ = acx.member(b, "engineering_officer")
    project_a, project_b = uuid.uuid4(), uuid.uuid4()
    pm_a_id, pm_a = acx.member(b, "project_manager")
    pm_b_id, pm_b = acx.member(b, "project_manager")
    for uid, project in ((pm_a_id, project_a), (pm_b_id, project_b)):
        r = acx.client.put(
            f"{API}/access/users/{uid}/scopes",
            json={"scopes": [{"type": "project", "id": str(project)}]},
            headers=b.admin,
        )
        assert r.status_code == 204, r.text
    req = start(b, raiser, "requisition", 3 * LAKH, project=project_a)  # Simple: PM only
    rid = str(req["id"])
    assert req["steps"][0]["project_scoped"] is True
    assert rid in inbox(acx, pm_a) and rid not in inbox(acx, pm_b)
    assert act(acx, pm_b, rid, "approve").status_code == 404
    assert act(acx, pm_a, rid, "approve").status_code == 200


def test_a_hold_from_the_owning_module_blocks_approval(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    pm = t["procurement_manager"][1]
    rid = start(b, raiser, "order", LAKH, module="invoices")["id"]
    p = Principal(raiser, b.org_id, OrgKind.BUYER)
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=raiser) as db:
        with pytest.raises(HTTPException) as err:
            wf.set_hold(db, p, rid, owner_module="other", reason="x")
        assert err.value.status_code == 403
        wf.set_hold(db, p, rid, owner_module="invoices", reason="GST hold: GSTR-2B mismatch")
    r = act(acx, pm, str(rid), "approve")
    assert r.status_code == 409 and "GST hold" in r.json()["detail"]
    assert act(acx, pm, str(rid), "clarify", "Waiting for GST").status_code == 200
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=raiser) as db:
        wf.release_hold(db, p, rid, owner_module="invoices")
        wf.resubmit(db, p, rid, comment="GST filed")
    assert act(acx, pm, str(rid), "approve").json()["status"] == "approved"


# -- who sees what -----------------------------------------------------------------------------


def test_visibility_inside_and_across_companies(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, rh = t["procurement_officer"]
    rid = str(start(b, raiser, "order", 8 * LAKH)["id"])
    _, outsider = acx.member(b, "store_manager")
    assert get(acx, outsider, rid).status_code == 404
    assert get(acx, t["procurement_manager"][1], rid).status_code == 200  # current approver
    assert get(acx, b.admin, rid).status_code == 200  # workflow.view_all (Super Admin)
    assert acx.client.get(f"{API}/approvals", headers=outsider).status_code == 403
    mine = acx.client.get(f"{API}/approvals", params={"mine": "true"}, headers=rh).json()
    assert [m["id"] for m in mine] == [rid]
    every = acx.client.get(f"{API}/approvals", headers=b.admin).json()
    assert rid in [x["id"] for x in every]

    other = acx.buyer()
    assert get(acx, other.admin, rid).status_code == 404
    assert act(acx, other.admin, rid, "approve").status_code == 404
    assert rid not in inbox(acx, other.admin)

    s = acx.client.get(f"{API}/approvals/summary", headers=b.admin).json()
    assert s["in_progress"] >= 1 and s["value_in_approval_paise"] >= 8 * LAKH * 100
    elsewhere = acx.client.get(
        f"{API}/approvals/summary",
        params={"project_id": "00000000-0000-0000-0000-000000000001"},
        headers=b.admin,
    ).json()
    assert elsewhere["in_progress"] == 0 and elsewhere["value_in_approval_paise"] == 0


# -- Approval Workflow Setup -------------------------------------------------------------------


def band(up_to_rupees: int | None, *steps: str) -> dict[str, Any]:
    return {"up_to_paise": None if up_to_rupees is None else up_to_rupees * 100, "steps": steps}


def test_only_the_super_admin_changes_rules_and_bad_rules_are_refused(acx: Acx) -> None:
    b = acx.buyer()
    _, pm = acx.member(b, "procurement_manager")
    good = {"bands": [band(LAKH, "procurement_manager"), band(None, "procurement_manager", "ceo")]}
    acx.client.get(f"{API}/approvals/rules", headers=b.admin)  # creates the default (version 1)
    assert acx.client.put(f"{API}/approvals/rules/order", json=good, headers=pm).status_code == 403
    bad = [
        [band(LAKH, "ceo")],  # the last band must be open-ended
        [band(None, "ceo"), band(None, "ceo")],  # only the last band may be open-ended
        [band(5 * LAKH, "ceo"), band(LAKH, "ceo"), band(None, "ceo")],  # limits must rise
        [band(None, "ceo", "ceo")],  # the same role twice
        [band(None, "vendor")],  # not a company role
        [band(None, "chief_wizard")],
        [band(i * LAKH, "ceo") for i in range(1, 9)] + [band(None, "ceo")],  # 9 bands
    ]
    for bands in bad:
        r = acx.client.put(f"{API}/approvals/rules/order", json={"bands": bands}, headers=b.admin)
        assert r.status_code == 422, (bands, r.text)
    r = acx.client.put(f"{API}/approvals/rules/order", json=good, headers=b.admin)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2  # version 1 was the reference default


def test_rule_changes_apply_to_new_requests_only(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    old = start(b, raiser, "order", 8 * LAKH)  # PM, then Accounts
    r = acx.client.put(
        f"{API}/approvals/rules/order",
        json={"bands": [band(None, "ceo")]},
        headers=b.admin,
    )
    assert r.status_code == 200
    new = start(b, raiser, "order", 8 * LAKH)
    assert [s["role"] for s in new["steps"]] == ["ceo"]
    pm, af = t["procurement_manager"][1], t["accounts_finance"][1]
    assert act(acx, pm, str(old["id"]), "approve").status_code == 200
    assert act(acx, af, str(old["id"]), "approve").json()["status"] == "approved"
    history = acx.client.get(f"{API}/approvals/rules/order/history", headers=b.admin).json()
    assert [(h["version"], h["active"]) for h in history] == [(2, True), (1, False)]


def test_a_project_can_have_its_own_rule_and_go_back_to_the_company_rule(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    project = uuid.uuid4()
    r = acx.client.put(
        f"{API}/approvals/rules/order",
        json={"bands": [band(None, "ceo")], "project_id": str(project)},
        headers=b.admin,
    )
    assert r.status_code == 200 and r.json()["applies_to"] == "project"
    assert [s["role"] for s in start(b, raiser, "order", LAKH, project=project)["steps"]] == ["ceo"]
    assert [s["role"] for s in start(b, raiser, "order", LAKH)["steps"]] == ["procurement_manager"]
    view = acx.client.get(
        f"{API}/approvals/rules", params={"project_id": str(project)}, headers=b.admin
    ).json()
    assert next(x for x in view if x["ladder"] == "order")["project_has_own_rule"] is True
    path = f"{API}/approvals/rules/order/projects/{project}"
    assert acx.client.delete(path, headers=b.admin).status_code == 204
    assert acx.client.delete(path, headers=b.admin).status_code == 409
    assert [s["role"] for s in start(b, raiser, "order", LAKH, project=project)["steps"]] == [
        "procurement_manager"
    ]


def test_applying_a_preset_sets_all_three_ladders(acx: Acx) -> None:
    b = acx.buyer()
    names = [
        p["preset"] for p in acx.client.get(f"{API}/approvals/presets", headers=b.admin).json()
    ]
    assert names == ["simple", "small_business", "mid_size", "large_enterprise"]
    r = acx.client.post(f"{API}/approvals/presets/large_enterprise", headers=b.admin)
    assert r.status_code == 200, r.text
    by = {x["ladder"]: x for x in r.json()}
    assert len(by["requisition"]["bands"]) == 4 and len(by["order"]["bands"]) == 5
    assert by["requisition"]["bands"][-1]["steps"] == [
        "department_head",
        "procurement_manager",
        "accounts_finance",
        "ceo",
        "super_admin",
    ]
    assert {x["preset"] for x in r.json()} == {"large_enterprise"}


# -- the history cannot be changed -------------------------------------------------------------


def test_history_and_rule_versions_cannot_be_changed(acx: Acx) -> None:
    t = team(acx)
    rid = start(t["b"], t["procurement_officer"][0], "order", LAKH)["id"]
    for sql in (
        "UPDATE approval_actions SET comment = 'edited' WHERE request_id = :r",
        "DELETE FROM approval_actions WHERE request_id = :r",
        "UPDATE approval_policy_bands SET steps = ARRAY['ceo'] WHERE policy_id ="
        " (SELECT policy_id FROM approval_requests WHERE id = :r)",
        "UPDATE approval_policies SET version = 99 WHERE id ="
        " (SELECT policy_id FROM approval_requests WHERE id = :r)",
    ):
        with pytest.raises(DBAPIError), owner_engine().begin() as conn:
            conn.execute(text(sql), {"r": rid})


def test_vendor_users_have_no_approvals(acx: Acx) -> None:
    from tests.vendor_helpers import register

    v = register(acx)
    assert acx.client.get(f"{API}/approvals/inbox", headers=v.h).status_code == 403


def _manufacturer(b: Buyer) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_settings (org_id, business_model)"
                " VALUES (:o, 'manufacturer')"
                " ON CONFLICT (org_id) DO UPDATE SET business_model = 'manufacturer'"
            ),
            {"o": b.org_id},
        )


def test_a_manufacturer_has_the_engineering_head_in_the_simple_requisition_chain(
    acx: Acx,
) -> None:
    """approval-matrix.md: Simple, requisition - Project Manager (Engineering Head in a
    manufacturer). Nothing else changes."""
    b = acx.buyer()
    _manufacturer(b)
    by = {x["ladder"]: x for x in acx.client.get(f"{API}/approvals/rules", headers=b.admin).json()}
    assert [x["steps"] for x in by["requisition"]["bands"]] == [["engineering_head"]]
    assert by["order"]["bands"][0]["steps"] == ["procurement_manager"]
    presets = acx.client.get(f"{API}/approvals/presets", headers=b.admin).json()
    simple = next(p for p in presets if p["preset"] == "simple")
    assert simple["ladders"]["requisition"][0]["steps"] == ["engineering_head"]
    mid = next(p for p in presets if p["preset"] == "mid_size")
    assert mid["ladders"]["requisition"][0]["steps"] == ["procurement_manager", "accounts_finance"]
    # Applying Simple again keeps the manufacturer's chain.
    r = acx.client.post(f"{API}/approvals/presets/simple", headers=b.admin)
    assert r.status_code == 200, r.text
    req = next(x for x in r.json() if x["ladder"] == "requisition")
    assert req["bands"][0]["steps"] == ["engineering_head"]
    # An EPC company keeps the Project Manager.
    other = acx.buyer()
    by = {
        x["ladder"]: x for x in acx.client.get(f"{API}/approvals/rules", headers=other.admin).json()
    }
    assert [x["steps"] for x in by["requisition"]["bands"]] == [["project_manager"]]


def test_requisition_approval_can_be_switched_off_for_new_requisitions(acx: Acx) -> None:
    """Prototype, Approval Workflow Setup, requisition tab: "Require approval before
    procurement acts". Off: requisitions go straight to procurement. Requests already in
    progress keep their chain; other ladders are not affected; a preset switches it on."""
    t = team(acx)
    b = t["b"]
    raiser, officer = t["procurement_officer"]
    r = acx.client.get(f"{API}/approvals/settings", headers=officer)
    assert r.status_code == 200, r.text
    assert r.json() == {"requisition_approval": True}
    # Only the Super Admin switches it.
    off = {"requisition_approval": False}
    assert acx.client.put(f"{API}/approvals/settings", json=off, headers=officer).status_code == 403
    old = start(b, raiser, "requisition", 2 * LAKH)
    assert old["status"] == "pending"
    r = acx.client.put(f"{API}/approvals/settings", json=off, headers=b.admin)
    assert r.status_code == 200, r.text
    assert r.json() == {"requisition_approval": False}
    new = start(b, raiser, "requisition", 2 * LAKH)
    assert new["status"] == "approved"
    assert {(s["status"], s["skip_reason"]) for s in new["steps"]} == {("skipped", "approval_off")}
    decided = [e for e in events(b.org_id, "workflow.approval_decided")]
    assert decided[-1]["request_id"] == str(new["id"])
    assert decided[-1]["outcome"] == "approved"
    # The request already in progress still waits; orders still need approval.
    assert get(acx, b.admin, str(old["id"])).json()["status"] == "pending"
    assert start(b, raiser, "order", 2 * LAKH)["status"] == "pending"
    # Applying a preset switches it back on.
    assert acx.client.post(f"{API}/approvals/presets/mid_size", headers=b.admin).status_code == 200
    assert acx.client.get(f"{API}/approvals/settings", headers=b.admin).json() == {
        "requisition_approval": True
    }
    assert start(b, raiser, "requisition", 2 * LAKH)["status"] == "pending"
    # Another company is not affected.
    other = acx.buyer()
    assert acx.client.get(f"{API}/approvals/settings", headers=other.admin).json() == {
        "requisition_approval": True
    }


# -- leave hand-over (founder decision W6) ----------------------------------------------------


def hand_over(acx: Acx, b: Buyer, frm: uuid.UUID, to: uuid.UUID, **over: Any) -> Any:
    from datetime import date, timedelta

    body = {
        "from_user_id": str(frm),
        "to_user_id": str(to),
        "starts_on": date.today().isoformat(),
        "ends_on": (date.today() + timedelta(days=3)).isoformat(),
        "reason": "On leave",
        **over,
    }
    return acx.client.post(f"{API}/approvals/delegations", json=body, headers=b.admin)


def test_the_company_hands_an_absent_approvers_steps_to_a_stand_in(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser, _ = t["procurement_officer"]
    pm_id, pm = t["procurement_manager"]
    stand_id, stand = acx.member(b, "engineering_officer")  # holds no approval role
    rid = str(start(b, raiser, "order", 8 * LAKH)["id"])
    assert act(acx, stand, rid, "approve").status_code in (403, 404)

    # only whoever sets up approvals may hand over
    assert (
        acx.client.post(
            f"{API}/approvals/delegations",
            json={
                "from_user_id": str(pm_id),
                "to_user_id": str(stand_id),
                "starts_on": "2026-12-10",
                "ends_on": "2026-12-11",
            },
            headers=pm,
        ).status_code
        == 403
    )
    r = hand_over(acx, b, pm_id, stand_id)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "active"
    assert hand_over(acx, b, pm_id, raiser).status_code == 409  # overlapping days
    assert hand_over(acx, b, stand_id, stand_id).status_code == 422

    # the stand-in now sees and decides the absent approver's step, for them
    assert rid in inbox(acx, stand)
    r = act(acx, stand, rid, "approve")
    assert r.status_code == 200, r.text
    step = r.json()["steps"][0]
    assert (step["acted_by"], step["on_behalf_of"]) == (str(stand_id), str(pm_id))
    # W5: the absent approver's step counts as theirs - they cannot take the next one
    _, both = acx.member(b, "accounts_finance")
    assert act(acx, both, rid, "approve").status_code == 200

    # the stand-in is told when a step waits for the absent approver
    rid2 = str(start(b, raiser, "order", 8 * LAKH)["id"])
    with owner_engine().connect() as conn:
        told = conn.execute(
            text(
                "SELECT count(*) FROM notifications WHERE recipient_user_id = :u"
                " AND subject_id = :s"
            ),
            {"u": stand_id, "s": rid2},
        ).scalar_one()
    assert told == 1

    # a person sees their own hand-overs; the company sees all; it can be cancelled
    mine = acx.client.get(f"{API}/approvals/delegations", headers=stand).json()
    assert [x["id"] for x in mine] == [d["id"]]
    r = acx.client.post(f"{API}/approvals/delegations/{d['id']}/cancel", headers=b.admin)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert rid2 not in inbox(acx, stand)


def test_a_stand_in_never_approves_their_own_request_or_a_second_step(acx: Acx) -> None:
    t = team(acx)
    b = t["b"]
    raiser_id, _ = t["procurement_officer"]
    pm_id, _ = t["procurement_manager"]
    af_id, af = t["accounts_finance"]
    # the Accounts person stands in for the Procurement Manager
    assert hand_over(acx, b, pm_id, af_id).status_code == 201
    rid = str(start(b, raiser_id, "order", 8 * LAKH)["id"])
    assert act(acx, af, rid, "approve").status_code == 200  # step 1, for the PM
    assert act(acx, af, rid, "approve").status_code == 403  # step 2 would be their second

    # nor their own request, even through the hand-over they hold
    own = str(start(b, af_id, "order", 8 * LAKH)["id"])
    assert own not in inbox(acx, af)
    assert act(acx, af, own, "approve").status_code in (403, 404)
