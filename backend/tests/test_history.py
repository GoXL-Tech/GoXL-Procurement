"""History log screen (Analytics & Reports): who did what and when."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.platform.history.service import _safe, action_label, area_name, detail, reference
from tests.access_harness import Acx, Buyer
from tests.vendor_helpers import API, buyer, invite, register

TODAY = datetime.now(ZoneInfo("Asia/Kolkata")).date()


def history(acx: Acx, h: dict[str, str], **params: Any) -> Any:
    return acx.client.get(f"{API}/history/events", params=params, headers=h)


def grant(acx: Acx, b: Buyer, permission: str, role: str = "procurement_officer") -> Any:
    uid, h = acx.member(b, role)
    r = acx.client.put(
        f"{API}/access/users/{uid}/overrides", json={"grant": [permission]}, headers=b.admin
    )
    assert r.status_code == 204, r.text
    return uid, h


def test_super_admin_sees_who_did_what_newest_first(acx: Acx) -> None:
    b = buyer(acx)
    v = register(acx, legal_name="Shree Steel")
    invite(acx, b, v)
    r = history(acx, b.admin)
    assert r.status_code == 200, r.text
    events = r.json()["events"]
    ids = [e["id"] for e in events]
    assert ids == sorted(ids, reverse=True)
    invited = next(e for e in events if e["action"] == "vendors.relationship_invited")
    assert invited["area"] == "vendors" and invited["area_name"] == "Vendors"
    assert invited["action_label"] == "Relationship invited"
    assert invited["who"]["user_id"] == str(b.admin_id)
    assert invited["who"]["name"] and invited["who"]["outside_company"] is False
    assert invited["subject_type"] == "vendor_relationship"
    assert invited["details"]["to"] == "invited"


def test_people_outside_the_company_are_not_named(acx: Acx) -> None:
    b = acx.buyer()  # activated by the GoXL platform administrator
    events = history(acx, b.admin).json()["events"]
    outside = [e for e in events if e["who"]["outside_company"]]
    assert outside, "the activation by the platform should be in the history"
    assert all(e["who"]["name"] is None and e["who"]["user_id"] is None for e in outside)


def test_filters_by_person_area_action_record_and_dates(acx: Acx) -> None:
    b = buyer(acx)
    officer_id, _ = grant(acx, b, "vendors.view")
    v = register(acx)
    rel = invite(acx, b, v)["id"]

    by_admin = history(acx, b.admin, user_id=str(b.admin_id)).json()["events"]
    assert by_admin and {e["who"]["user_id"] for e in by_admin} == {str(b.admin_id)}
    by_officer = history(acx, b.admin, user_id=str(officer_id)).json()["events"]
    assert all(e["who"]["user_id"] == str(officer_id) for e in by_officer)
    access = history(acx, b.admin, area="access").json()["events"]
    assert access and {e["area"] for e in access} == {"access"}
    one = history(acx, b.admin, action="access.overrides_changed").json()["events"]
    assert [e["action"] for e in one] == ["access.overrides_changed"]
    rec = history(acx, b.admin, subject_type="vendor_relationship", subject_id=rel).json()
    assert [e["action"] for e in rec["events"]] == ["vendors.relationship_invited"]

    assert history(acx, b.admin, date_from=TODAY, date_to=TODAY).json()["events"]
    tomorrow = TODAY + timedelta(days=1)
    assert history(acx, b.admin, date_from=tomorrow).json()["events"] == []
    yesterday = TODAY - timedelta(days=1)
    assert history(acx, b.admin, date_to=yesterday).json()["events"] == []
    assert history(acx, b.admin, date_from=TODAY, date_to=yesterday).status_code == 422


def test_pages(acx: Acx) -> None:
    b = buyer(acx)
    for _ in range(3):
        grant(acx, b, "vendors.view")
    first = history(acx, b.admin, limit=2).json()
    assert len(first["events"]) == 2 and first["next_before_id"]
    second = history(acx, b.admin, limit=2, before_id=first["next_before_id"]).json()
    assert second["events"] and second["events"][0]["id"] < first["events"][-1]["id"]
    everything = history(acx, b.admin, limit=200).json()
    assert everything["next_before_id"] is None


def test_filter_choices(acx: Acx) -> None:
    b = buyer(acx)
    invite(acx, b, register(acx))
    r = acx.client.get(f"{API}/history/filters", headers=b.admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert {"code": "vendors", "name": "Vendors"} in body["areas"]
    assert any(a["code"] == "vendors.relationship_invited" for a in body["actions"])
    assert str(b.admin_id) in [p["user_id"] for p in body["people"]]


def test_only_people_with_the_right_see_the_history(acx: Acx) -> None:
    b = buyer(acx)
    _, plain = acx.member(b, "procurement_manager")
    assert history(acx, plain).status_code == 403
    assert acx.client.get(f"{API}/history/filters", headers=plain).status_code == 403
    assert acx.client.get(f"{API}/history/export.csv", headers=plain).status_code == 403
    _, auditor = grant(acx, b, "history.view")
    assert history(acx, auditor).status_code == 200
    v = register(acx)
    assert history(acx, v.h).status_code == 403  # vendors: not in this release


def test_companies_never_see_each_others_history(acx: Acx) -> None:
    a, other = buyer(acx), buyer(acx)
    rel = invite(acx, a, register(acx))["id"]
    theirs = history(acx, other.admin, subject_id=rel).json()["events"]
    assert theirs == []
    assert all(
        e["who"]["user_id"] != str(a.admin_id) for e in history(acx, other.admin).json()["events"]
    )


def test_export_csv_is_safe_and_recorded(acx: Acx) -> None:
    b = buyer(acx)
    invite(acx, b, register(acx))
    r = acx.client.get(f"{API}/history/export.csv", params={"area": "vendors"}, headers=b.admin)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == [
        "When (India time)",
        "Who",
        "Role",
        "Area",
        "What",
        "Reference",
        "Detail",
        "Record type",
        "Record id",
    ]
    assert any(row[4] == "Relationship invited" for row in rows[1:])
    assert {row[3] for row in rows[1:]} == {"Vendors"}
    exported = history(acx, b.admin, action="history.exported").json()["events"]
    assert exported and exported[0]["details"]["filters"] == {"area": "vendors"}
    assert exported[0]["area_name"] == "History log"


def test_labels_and_spreadsheet_safety() -> None:
    assert action_label("workflow.step_approved") == "Approved"
    step = {"step_no": 1, "steps": 4}
    assert action_label("workflow.step_approved", step) == "Approved (step 1/4)"
    assert action_label("negotiation.round_started", {"round": 2}) == "Negotiation round 2 started"
    assert reference({"ref": "RFQ-1", "name": "x"}) == "RFQ-1" and reference({}) is None
    said = {"ref": "A", "value_paise": 1_234_567_00, "qty": "5.000", "user_id": "u", "x": None}
    assert detail(said) == "value: \u20b912,34,567, qty: 5"
    assert detail({"note": "4 vendors invited", "qty": 1}) == "4 vendors invited"
    assert area_name("organisation") == "Company settings"
    assert area_name("new_module") == "New module"
    assert _safe("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert _safe("+91 98") == "'+91 98" and _safe("Normal") == "Normal" and _safe(None) == ""
    assert isinstance(date.today(), date)


def test_the_audit_log_is_searched_by_words_and_by_role(acx: Acx) -> None:
    b = buyer(acx)
    grant(acx, b, "vendors.view")
    invite(acx, b, register(acx, legal_name="Shree Steel"))
    every = history(acx, b.admin, limit=1).json()
    assert len(every["events"]) == 1 and every["total"] > 1

    found = history(acx, b.admin, q="shree st").json()
    assert found["total"] == len(found["events"]) >= 1
    assert {e["reference"] for e in found["events"]} == {"Shree Steel"}
    by_action = history(acx, b.admin, q="relationship invited").json()["events"]
    assert {e["action"] for e in by_action} == {"vendors.relationship_invited"}
    assert history(acx, b.admin, q="100%_").json()["total"] == 0, "no wildcard from outside"

    mine = history(acx, b.admin, role="super_admin").json()["events"]
    assert mine and all("Super Admin" in e["who"]["role"] for e in mine)
    assert history(acx, b.admin, role="ceo").json()["total"] == 0
    roles = acx.client.get(f"{API}/history/filters", headers=b.admin).json()["roles"]
    assert {"code": "super_admin", "name": "Super Admin"} in roles
