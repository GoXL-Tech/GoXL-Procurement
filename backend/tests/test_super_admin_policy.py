"""Super Admin appointment, suspension and recovery policy (founder correction 22 Nov 2026).

1. First Super Admin: one-time platform bootstrap (covered in test_access.py).
2. Further Super Admins: appointed by an existing Super Admin.
3. Every appointment, removal, suspension and status change is audited.
4. The last active Super Admin cannot be removed, suspended or disabled.
5. Concurrent operations cannot remove all Super Admins.
6. Recovery needs explicit platform authority, verification, four eyes and audit.
7. Nobody without that authority can elevate themselves.
"""

from __future__ import annotations

import re
import threading
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import app_engine, owner_engine, set_tenant_context, tenant_session
from app.core.principal import OrgKind
from tests.access_harness import Acx, Buyer, put, super_admin_permissions


def actions(acx: Acx, org_id: uuid.UUID) -> list[str]:
    return [a for a, _ in acx.audit(org_id)]


def override(org_id: uuid.UUID, user_id: uuid.UUID, *perms: str) -> None:
    with owner_engine().begin() as conn:
        for p in perms:
            conn.execute(
                text(
                    "INSERT INTO user_permission_overrides (org_id, user_id,"
                    " permission_id, effect) VALUES (:o, :u, :p, 'grant')"
                ),
                {"o": org_id, "u": user_id, "p": p},
            )


def status(
    acx: Acx, b: Buyer, user_id: uuid.UUID, value: str, h: dict[str, str] | None = None
) -> int:
    return acx.client.put(
        f"/api/v1/access/users/{user_id}/status",
        json={"status": value, "reason": "test"},
        headers=h or b.admin,
    ).status_code


# -- 2. organisation-level appointment ------------------------------------------------------


def test_super_admin_appoints_another_super_admin(acx: Acx) -> None:
    b = acx.buyer()
    member, mh = acx.member(b)
    assert put(acx, b.admin, f"users/{member}/roles", {"roles": ["super_admin"]}) == 204
    assert set(acx.perms(b, member)) == super_admin_permissions()
    assert acx.client.get("/api/v1/access/roles", headers=mh).status_code == 200
    events = acx.audit(b.org_id)
    assert ("access.super_admin_appointed", {"via": "access_control"}) in events


def test_only_a_super_admin_can_appoint_or_remove_super_admins(acx: Acx) -> None:
    b = acx.buyer()
    manager, mh = acx.member(b)
    # Store In-charge's default rights, so the manager may hand that role out.
    override(
        b.org_id,
        manager,
        "access.manage",
        "organisations.configure",
        "costing.rules.view",
        "inventory.view",
        "projects.view",
        "purchase_orders.view",
        "procurement_assistant.use",
        "receiving.record",
        "receiving.view",
        "reconciliation.record",
        "reconciliation.view",
    )
    target, _ = acx.member(b)
    assert put(acx, mh, f"users/{target}/roles", {"roles": ["super_admin"]}) == 403
    assert put(acx, mh, f"users/{b.admin_id}/roles", {"roles": []}) == 403
    assert put(acx, mh, f"users/{target}/roles", {"roles": ["store_in_charge"]}) == 204


def test_super_admins_can_remove_each_other_but_not_themselves(acx: Acx) -> None:
    b = acx.buyer()
    second, sh = acx.member(b, "super_admin")
    assert put(acx, sh, f"users/{b.admin_id}/roles", {"roles": []}) == 204
    assert "access.super_admin_removed" in actions(acx, b.org_id)
    assert put(acx, sh, f"users/{second}/roles", {"roles": []}) == 403  # self


# -- 3/4. suspension (disable) -------------------------------------------------------------


def test_disable_revokes_sessions_enable_restores_and_both_are_audited(acx: Acx) -> None:
    b = acx.buyer()
    member, email = acx.user(b.org_id)
    h = acx.login(email)
    assert status(acx, b, member, "disabled") == 204
    assert acx.client.get("/api/v1/auth/session", headers=h).status_code == 401
    assert (
        acx.client.post(
            "/api/v1/auth/login",
            json={"identifier": email, "password": "an adequately long password"},
        ).status_code
        == 401
    )
    assert status(acx, b, member, "active") == 204
    acx.login(email)
    events = dict(acx.audit(b.org_id))
    assert events["access.user_disabled"]["reason"] == "test"
    assert events["access.user_enabled"]["after"] == "active"


def test_super_admin_can_suspend_another_super_admin_while_one_remains(acx: Acx) -> None:
    b = acx.buyer()
    second, _ = acx.member(b, "super_admin")
    assert status(acx, b, second, "disabled") == 204
    assert dict(acx.audit(b.org_id))["access.user_disabled"]["super_admin"] is True


def test_nobody_suspends_themselves(acx: Acx) -> None:
    b = acx.buyer()
    assert status(acx, b, b.admin_id, "disabled") == 403


def test_non_super_admin_cannot_suspend_a_super_admin(acx: Acx) -> None:
    b = acx.buyer()
    manager, mh = acx.member(b)
    override(b.org_id, manager, "access.manage")
    member, _ = acx.member(b)
    assert status(acx, b, b.admin_id, "disabled", mh) == 403
    assert status(acx, b, member, "disabled", mh) == 204


def test_database_refuses_disabling_the_last_active_super_admin(acx: Acx) -> None:
    b = acx.buyer()
    with (
        pytest.raises(DBAPIError, match="at least one active Super Admin"),
        tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db,
    ):
        db.execute(text("SELECT access_set_user_status(:u, 'disabled')"), {"u": b.admin_id})
    with owner_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT status FROM users WHERE id = :u"), {"u": b.admin_id}
            ).scalar_one()
            == "active"
        )


def test_app_role_cannot_change_account_status_directly(acx: Acx) -> None:
    b = acx.buyer()
    member, _ = acx.member(b)
    with (
        pytest.raises(DBAPIError, match="permission denied"),
        tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db,
    ):
        db.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": member})
    with (
        pytest.raises(DBAPIError, match="permission denied"),
        tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db,
    ):
        db.execute(text("SELECT identity_set_user_status_internal(:u, 'disabled')"), {"u": member})


def test_status_function_cannot_touch_another_organisation(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    victim, _ = acx.member(b)
    with (
        pytest.raises(DBAPIError, match="user not found"),
        tenant_session(org_id=a.org_id, org_kind=OrgKind.BUYER) as db,
    ):
        db.execute(text("SELECT access_set_user_status(:u, 'disabled')"), {"u": victim})
    with owner_engine().connect() as conn:
        assert (
            conn.execute(text("SELECT status FROM users WHERE id = :u"), {"u": victim}).scalar_one()
            == "active"
        )


def test_role_removal_counts_only_active_super_admins(acx: Acx) -> None:
    b = acx.buyer()
    second, _ = acx.member(b, "super_admin")
    with owner_engine().begin() as conn:
        conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": second})
    with (
        pytest.raises(DBAPIError, match="at least one active Super Admin"),
        owner_engine().begin() as conn,
    ):
        conn.execute(text("DELETE FROM user_roles WHERE user_id = :u"), {"u": b.admin_id})


# -- 5. concurrency -------------------------------------------------------------------------


def test_concurrent_suspension_and_removal_cannot_remove_all_super_admins(acx: Acx) -> None:
    b = acx.buyer()
    second, _ = acx.member(b, "super_admin")
    c1, c2 = app_engine().connect(), owner_engine().connect()
    t1, t2 = c1.begin(), c2.begin()
    errors: list[str] = []
    try:
        from sqlalchemy.orm import Session

        s1 = Session(bind=c1)
        set_tenant_context(s1, org_id=b.org_id, org_kind=OrgKind.BUYER, user_id=None)
        s1.execute(text("SELECT access_set_user_status(:u, 'disabled')"), {"u": b.admin_id})
        c2.execute(text("DELETE FROM user_roles WHERE user_id = :u"), {"u": second})

        def commit_second() -> None:
            try:
                t2.commit()  # blocks on the organisation lock until the first commits
            except DBAPIError as exc:
                errors.append(str(exc))

        worker = threading.Thread(target=commit_second)
        worker.start()
        worker.join(timeout=1)
        assert worker.is_alive()  # waiting for the lock held by the first transaction
        t1.commit()
        worker.join(timeout=10)
    finally:
        c1.close()
        c2.close()
    assert errors and "at least one active Super Admin" in errors[0]
    with owner_engine().connect() as conn:
        active = conn.execute(
            text(
                "SELECT count(*) FROM user_roles r JOIN users u ON u.id = r.user_id"
                " WHERE r.org_id = :o AND r.role_code = 'super_admin' AND u.status = 'active'"
            ),
            {"o": b.org_id},
        ).scalar_one()
        remaining = conn.execute(
            text("SELECT count(*) FROM user_roles WHERE org_id = :o AND role_code = 'super_admin'"),
            {"o": b.org_id},
        ).scalar_one()
    assert remaining == 2  # the removal was rolled back
    assert active == 1  # the second Super Admin is still active


# -- 6/7. recovery ------------------------------------------------------------------------


def officer(acx: Acx) -> dict[str, str]:
    """A platform user explicitly granted recovery authority."""
    plat = acx.world.org(OrgKind.PLATFORM)
    uid, email = acx.user(plat.id, kind=OrgKind.PLATFORM)
    acx.grant_role(plat.id, uid, "platform_administrator")
    override(plat.id, uid, "access.recover_super_admin")
    return acx.login(email)


VERIFICATION = {
    "method": "video_call",
    "document_type": "passport",
    "document_reference": "z1234567",
    "verified_by": "Recovery Officer A",
    "verified_at": "2026-11-22T10:00:00+00:00",
    "authority_evidence": [{"type": "board resolution", "reference": "BR-2026-17"}],
}


def open_case(
    acx: Acx,
    b: Buyer,
    nominee: uuid.UUID,
    h: dict[str, str],
    verification: dict[str, object] | None = None,
) -> tuple[int, dict[str, object]]:
    r = acx.client.post(
        f"/api/v1/platform/organisations/{b.org_id}/recovery-cases",
        json={"nominee_user_id": str(nominee), "verification": verification or VERIFICATION},
        headers=h,
    )
    return r.status_code, (r.json() if r.status_code < 300 else {})


def outbox(acx: Acx) -> list[object]:
    return acx.client.app.state.messaging.email.sent  # type: ignore[attr-defined, no-any-return]


def last_code(acx: Acx) -> str:
    for msg in reversed(outbox(acx)):
        m = re.search(r"recovery code is (\d{8})", msg.body)  # type: ignore[attr-defined]
        if m:
            return m.group(1)
    raise AssertionError("no recovery code sent")


def ready(case_id: str) -> None:
    """Skip the 24-hour cancellation window."""
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE super_admin_recovery_cases SET earliest_completion_at ="
                " now() - interval '1 second' WHERE id = :c"
            ),
            {"c": case_id},
        )


def request_code(acx: Acx, h: dict[str, str], case_id: str) -> int:
    return acx.client.post(
        f"/api/v1/access/recovery-cases/{case_id}/request-code", headers=h
    ).status_code


def accept(acx: Acx, h: dict[str, str], case_id: str, code: str) -> int:
    return acx.client.post(
        f"/api/v1/access/recovery-cases/{case_id}/accept", json={"code": code}, headers=h
    ).status_code


def approved_case(acx: Acx) -> tuple[Buyer, uuid.UUID, dict[str, str], str]:
    b = acx.buyer()
    nominee, nh = acx.member(b)
    o1, o2 = officer(acx), officer(acx)
    _, case = open_case(acx, b, nominee, o1)
    r = acx.client.post(f"/api/v1/platform/recovery-cases/{case['id']}/approve", headers=o2)
    assert r.status_code == 200, r.text
    return b, nominee, nh, str(case["id"])


def test_recovery_happy_path_with_four_eyes_waiting_period_and_audit(acx: Acx) -> None:
    b = acx.buyer()
    nominee, nh = acx.member(b)
    o1, o2 = officer(acx), officer(acx)
    code_status, case = open_case(acx, b, nominee, o1)
    assert code_status == 201 and case["status"] == "open" and "code_hash" not in case
    cid = str(case["id"])
    before = len(outbox(acx))
    r = acx.client.post(f"/api/v1/platform/recovery-cases/{cid}/approve", headers=o2)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    sent = outbox(acx)[before:]
    assert any("cancel it now" in m.body for m in sent)  # type: ignore[attr-defined]
    assert not any(re.search(r"\d{8}", m.body.split("case")[0]) for m in sent)  # type: ignore[attr-defined]  # no code at approval
    assert request_code(acx, nh, cid) == 409  # cancellation window still open
    ready(cid)
    assert request_code(acx, nh, cid) == 202
    code = last_code(acx)
    assert accept(acx, nh, cid, code) == 200
    assert "access.manage" in acx.perms(b, nominee)
    log = actions(acx, b.org_id)
    for a in (
        "access.recovery_opened",
        "access.recovery_approved",
        "access.recovery_code_issued",
        "access.recovery_completed",
        "access.super_admin_appointed",
    ):
        assert a in log
    assert accept(acx, nh, cid, code) == 409  # closed: single use
    opened = dict(acx.audit(b.org_id))["access.recovery_opened"]["verification"]
    assert opened["document_type"] == "passport" and opened["document_reference"] == "Z1234567"
    assert opened["verified_by"] == "Recovery Officer A" and opened["verified_at"]
    with owner_engine().connect() as conn:
        row = conn.execute(
            text("SELECT code_hash, code_expires_at FROM super_admin_recovery_cases WHERE id = :c"),
            {"c": cid},
        ).one()
    assert row.code_hash is None and row.code_expires_at is None  # cleared after use


def test_recovery_needs_explicit_authority(acx: Acx) -> None:
    b = acx.buyer()
    nominee, nh = acx.member(b)
    assert open_case(acx, b, nominee, acx.platform_admin())[0] == 403  # default role: no
    assert open_case(acx, b, nominee, b.admin)[0] == 404  # tenant
    assert open_case(acx, b, nominee, nh)[0] == 404
    vendor = acx.world.org(OrgKind.VENDOR, status="active")
    vid, email = acx.user(vendor.id, kind=OrgKind.VENDOR)
    override(vendor.id, vid, "access.recover_super_admin")  # forced in: still not effective
    assert open_case(acx, b, nominee, acx.login(email))[0] == 404


def test_recovery_four_eyes_enforced_in_api_and_database(acx: Acx) -> None:
    b = acx.buyer()
    nominee, _ = acx.member(b)
    o1 = officer(acx)
    _, case = open_case(acx, b, nominee, o1)
    r = acx.client.post(f"/api/v1/platform/recovery-cases/{case['id']}/approve", headers=o1)
    assert r.status_code == 403
    with pytest.raises(DBAPIError, match="ck_recovery_four_eyes"), owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE super_admin_recovery_cases SET approved_by = opened_by WHERE id = :c"),
            {"c": case["id"]},
        )


def test_recovery_nominee_and_organisation_rules(acx: Acx) -> None:
    b, other = acx.buyer(), acx.buyer()
    o1 = officer(acx)
    outsider, _ = acx.member(other)
    unverified, _ = acx.user(b.org_id, verified=False)
    assert open_case(acx, b, outsider, o1)[0] == 409
    assert open_case(acx, b, unverified, o1)[0] == 409
    org_id, pending_user, _ = acx.pending_buyer()
    pending = Buyer(org_id, pending_user, {})
    assert open_case(acx, pending, pending_user, o1)[0] == 409  # use activation instead
    nominee, _ = acx.member(b)
    assert open_case(acx, b, nominee, o1)[0] == 201
    assert open_case(acx, b, nominee, o1)[0] == 409  # one live case per organisation


def test_existing_super_admin_can_cancel_recovery(acx: Acx) -> None:
    b, nominee, nh, cid = approved_case(acx)
    cases = acx.client.get("/api/v1/access/recovery-cases", headers=b.admin).json()
    assert cases[0]["id"] == cid
    r = acx.client.post(
        f"/api/v1/access/recovery-cases/{cid}/cancel",
        json={"reason": "not requested by us"},
        headers=b.admin,
    )
    assert r.status_code == 204
    ready(cid)
    assert request_code(acx, nh, cid) == 409
    assert accept(acx, nh, cid, "12345678") == 409
    assert "access.manage" not in acx.perms(b, nominee)
    assert "access.recovery_cancelled" in actions(acx, b.org_id)


def own_case(acx: Acx, h: dict[str, str]) -> Any:
    r = acx.client.get("/api/v1/access/recovery-cases/mine", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_nominee_finds_their_own_case_and_nobody_else_does(acx: Acx) -> None:
    b = acx.buyer()
    nominee, nh = acx.member(b)
    _, colleague = acx.member(b)
    o1, o2 = officer(acx), officer(acx)
    _, case = open_case(acx, b, nominee, o1)
    cid = str(case["id"])
    assert own_case(acx, nh) is None  # nobody has been told before it is approved
    acx.client.post(f"/api/v1/platform/recovery-cases/{cid}/approve", headers=o2)
    mine = own_case(acx, nh)
    assert set(mine) == {
        "id",
        "approved_at",
        "earliest_completion_at",
        "ready",
        "locked",
        "code_valid_until",
    }  # not the identity check, the officers, or anything of the code
    assert (mine["id"], mine["ready"], mine["locked"]) == (cid, False, False)
    other_company = acx.buyer()
    assert own_case(acx, colleague) is None
    assert own_case(acx, b.admin) is None
    assert own_case(acx, other_company.admin) is None
    assert acx.client.get("/api/v1/access/recovery-cases/mine", headers=o1).status_code == 404
    assert acx.client.get("/api/v1/access/recovery-cases", headers=nh).status_code == 403
    acx.client.cookies.clear()
    assert acx.client.get("/api/v1/access/recovery-cases/mine").status_code == 401

    ready(cid)
    assert (own_case(acx, nh)["ready"], own_case(acx, nh)["code_valid_until"]) == (True, None)
    assert request_code(acx, nh, cid) == 202
    assert own_case(acx, nh)["code_valid_until"]
    code = last_code(acx)
    wrong = "00000000" if code != "00000000" else "11111111"
    assert accept(acx, nh, cid, wrong) == 400
    assert own_case(acx, nh)["locked"] is False
    assert accept(acx, nh, cid, code) == 200
    assert own_case(acx, nh) is None  # finished


def test_the_nominee_is_told_when_their_case_is_locked_or_stopped(acx: Acx) -> None:
    b, _, nh, cid = approved_case(acx)
    ready(cid)
    request_code(acx, nh, cid)
    wrong = "00000000" if last_code(acx) != "00000000" else "11111111"
    for _ in range(5):
        accept(acx, nh, cid, wrong)
    assert own_case(acx, nh)["locked"] is True
    acx.client.post(f"/api/v1/access/recovery-cases/{cid}/cancel", json={}, headers=b.admin)
    assert own_case(acx, nh) is None


def test_recovery_code_rules(acx: Acx) -> None:
    b, _, nh, cid = approved_case(acx)
    _, other_h = acx.member(b)
    ready(cid)
    assert accept(acx, nh, cid, "12345678") == 409  # no code requested yet
    assert request_code(acx, other_h, cid) == 404  # only the nominee
    assert request_code(acx, nh, cid) == 202
    code = last_code(acx)
    assert accept(acx, other_h, cid, code) == 404
    wrong = "00000000" if code != "00000000" else "11111111"
    results = [accept(acx, nh, cid, wrong) for _ in range(5)]
    assert results == [400, 400, 400, 400, 429]
    assert accept(acx, nh, cid, code) == 429  # locked even with the right code
    assert request_code(acx, nh, cid) == 429  # and no new codes once locked
    assert "access.recovery_code_rejected" in actions(acx, b.org_id)


def test_recovery_code_lives_30_minutes(acx: Acx) -> None:
    _, _, nh, cid = approved_case(acx)
    ready(cid)
    request_code(acx, nh, cid)
    with owner_engine().connect() as conn:
        minutes = conn.execute(
            text(
                "SELECT extract(epoch FROM code_expires_at - now()) / 60 FROM"
                " super_admin_recovery_cases WHERE id = :c"
            ),
            {"c": cid},
        ).scalar_one()
    assert 29 < float(minutes) <= 30


def test_expired_recovery_code_refused(acx: Acx) -> None:
    _, _, nh, cid = approved_case(acx)
    ready(cid)
    request_code(acx, nh, cid)
    code = last_code(acx)
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE super_admin_recovery_cases SET code_expires_at = now() -"
                " interval '1 second' WHERE id = :c"
            ),
            {"c": cid},
        )
    assert accept(acx, nh, cid, code) == 410


def test_new_code_replaces_the_previous_one(acx: Acx) -> None:
    _, _, nh, cid = approved_case(acx)
    ready(cid)
    request_code(acx, nh, cid)
    first = last_code(acx)
    request_code(acx, nh, cid)
    second = last_code(acx)
    if first != second:
        assert accept(acx, nh, cid, first) == 400
    assert accept(acx, nh, cid, second) == 200


def test_code_requests_are_rate_limited(acx: Acx) -> None:
    _, _, nh, cid = approved_case(acx)
    ready(cid)
    assert [request_code(acx, nh, cid) for _ in range(4)] == [202, 202, 202, 429]
    with owner_engine().begin() as conn:  # an hour later the limit resets
        conn.execute(
            text(
                "UPDATE super_admin_recovery_cases SET code_request_times ="
                " ARRAY(SELECT t - interval '61 minutes' FROM"
                " unnest(code_request_times) t) WHERE id = :c"
            ),
            {"c": cid},
        )
    assert request_code(acx, nh, cid) == 202


def test_recovery_code_stored_only_as_hash_and_never_logged(
    acx: Acx, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    b, _, nh, cid = approved_case(acx)
    ready(cid)
    request_code(acx, nh, cid)
    code = last_code(acx)
    assert code not in caplog.text
    with owner_engine().connect() as conn:
        stored = conn.execute(
            text("SELECT code_hash FROM super_admin_recovery_cases WHERE id = :c"), {"c": cid}
        ).scalar_one()
        audit = conn.execute(
            text("SELECT string_agg(data::text, ' ') FROM audit_events WHERE org_id = :o"),
            {"o": b.org_id},
        ).scalar_one()
    assert bytes(stored) != code.encode() and len(bytes(stored)) == 32  # HMAC-SHA256
    assert code not in audit


@pytest.mark.parametrize(
    ("change", "ok"),
    [
        # masked Aadhaar: last four digits only; the full 12-digit number is refused
        ({"document_type": "masked_aadhaar", "document_reference": "XXXX-XXXX-1234"}, True),
        ({"document_type": "masked_aadhaar", "document_reference": "xxxx xxxx 1234"}, True),
        ({"document_type": "masked_aadhaar", "document_reference": "1234"}, True),
        ({"document_type": "masked_aadhaar", "document_reference": "1234 5678 9012"}, False),
        ({"document_type": "masked_aadhaar", "document_reference": "123456789012"}, False),
        # other documents are validated on their own; 12 digits alone is not a reason to refuse
        ({"document_type": "passport", "document_reference": "Z1234567"}, True),
        ({"document_type": "passport", "document_reference": "123456789012"}, True),
        ({"document_type": "passport", "document_reference": "Z12-34567"}, False),
        ({"document_type": "driving_licence", "document_reference": "GJ01 20110012345"}, True),
        ({"document_type": "driving_licence", "document_reference": "MH12/123456789012"}, True),
        ({"document_type": "driving_licence", "document_reference": "GJ1"}, False),
        ({"document_type": "voter_id", "document_reference": "ABC1234567"}, True),
        ({"document_type": "voter_id", "document_reference": "123456789012"}, True),
        ({"document_type": "voter_id", "document_reference": "GJ/01/123/456789"}, True),
        ({"document_type": "voter_id", "document_reference": "AB#123"}, False),
        # record structure
        ({"document_type": "pan_card"}, False),
        ({"method": "email"}, False),
        ({"verified_at": "2099-01-01T00:00:00+00:00"}, False),
        ({"document_image": "data:image/png;base64,AAAA"}, False),
        ({"verified_by": ""}, False),
    ],
)
def test_verification_record_rules(acx: Acx, change: dict[str, object], ok: bool) -> None:
    b = acx.buyer()
    nominee, _ = acx.member(b)
    code, case = open_case(acx, b, nominee, officer(acx), {**VERIFICATION, **change})
    assert code == (201 if ok else 422), case
    if change.get("document_type") == "masked_aadhaar" and ok:
        assert str(case["verification"]["document_reference"]).endswith("1234")  # type: ignore[index]
        assert str(case["verification"]["document_reference"]).startswith("XXXX-XXXX-")  # type: ignore[index]


def test_recovery_gives_the_platform_no_tenant_access(acx: Acx) -> None:
    b = acx.buyer()
    nominee, nh = acx.member(b)
    o1, o2 = officer(acx), officer(acx)
    _, case = open_case(acx, b, nominee, o1)
    acx.client.post(f"/api/v1/platform/recovery-cases/{case['id']}/approve", headers=o2)
    ready(str(case["id"]))
    request_code(acx, nh, str(case["id"]))
    assert accept(acx, nh, str(case["id"]), last_code(acx)) == 200
    for h in (o1, o2):
        assert acx.client.get("/api/v1/access/roles", headers=h).status_code == 404
        assert (
            acx.client.put(
                f"/api/v1/access/users/{nominee}/roles", json={"roles": []}, headers=h
            ).status_code
            == 404
        )


def test_recovery_accept_function_rejects_wrong_organisation_context(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    nominee, _ = acx.member(b)
    o1, o2 = officer(acx), officer(acx)
    _, case = open_case(acx, b, nominee, o1)
    acx.client.post(f"/api/v1/platform/recovery-cases/{case['id']}/approve", headers=o2)
    with tenant_session(org_id=a.org_id, org_kind=OrgKind.BUYER) as db:
        result = db.scalar(
            text("SELECT access_recovery_accept(:c, :u, :h, 5)"),
            {"c": case["id"], "u": nominee, "h": b"x"},
        )
    assert result == "not_found"


# -- CLI first Platform Administrator link --------------------------------------------------


def test_cli_platform_admin_link_is_single_use_expiring_and_not_logged(
    acx: Acx, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    import logging

    from app import cli

    acx.world.org(OrgKind.PLATFORM)  # ensure a platform organisation exists
    email = f"ops{uuid.uuid4().hex[:8]}@example.com"
    caplog.set_level(logging.DEBUG)
    assert cli.main(["create-platform-admin", "Ops Admin", email]) == 0
    out = capsys.readouterr().out
    link = out.strip().splitlines()[-1]
    assert "#token=" in link  # fragment: never sent to servers or proxies in requests
    token = link.split("#token=", 1)[1]
    assert token not in caplog.text  # not in any log record
    with owner_engine().connect() as conn:
        stored = conn.execute(
            text(
                "SELECT t.token_hash, t.expires_at > now() AS live,"
                " t.expires_at <= now() + interval '31 minutes' AS short_lived"
                " FROM password_reset_tokens t JOIN users u ON u.id = t.user_id"
                " WHERE lower(u.email) = :e"
            ),
            {"e": email},
        ).one()
        audit_dump = conn.execute(
            text("SELECT string_agg(data::text, ' ') FROM audit_events")
        ).scalar()
    assert stored.token_hash != token.encode() and stored.live and stored.short_lived
    assert token not in (audit_dump or "")
    # The account has no usable password until the link is used.
    bad = acx.client.post("/api/v1/auth/login", json={"identifier": email, "password": "x" * 20})
    assert bad.status_code == 401
    new_pw = "first platform admin password"
    ok = acx.client.post(
        "/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": new_pw}
    )
    assert ok.status_code == 204
    again = acx.client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "another long password"},
    )
    assert again.status_code == 400  # single use
    login = acx.client.post("/api/v1/auth/login", json={"identifier": email, "password": new_pw})
    assert login.status_code == 200


def test_cli_platform_admin_link_expires(acx: Acx, capsys: pytest.CaptureFixture[str]) -> None:
    from app import cli

    acx.world.org(OrgKind.PLATFORM)
    email = f"ops{uuid.uuid4().hex[:8]}@example.com"
    cli.main(["create-platform-admin", "Ops Admin", email])
    token = capsys.readouterr().out.strip().splitlines()[-1].split("#token=", 1)[1]
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE password_reset_tokens SET expires_at = now() - interval '1s'"
                " WHERE user_id = (SELECT id FROM users WHERE lower(email) = :e)"
            ),
            {"e": email},
        )
    r = acx.client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "first platform admin password"},
    )
    assert r.status_code == 400


def test_cli_grants_recovery_authority_only_to_platform_administrators(
    acx: Acx, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    plat = acx.world.org(OrgKind.PLATFORM)
    uid, email = acx.user(plat.id, kind=OrgKind.PLATFORM)
    with pytest.raises(SystemExit):  # not a Platform Administrator yet
        cli.grant_recovery_authority(email)
    acx.grant_role(plat.id, uid, "platform_administrator")
    h = acx.login(email)
    b = acx.buyer()
    nominee, _ = acx.member(b)
    assert open_case(acx, b, nominee, h)[0] == 403
    assert cli.main(["grant-recovery-authority", email]) == 0
    assert open_case(acx, b, nominee, acx.login(email))[0] == 201
    assert "access.recovery_authority_granted" in actions(acx, plat.id)
    buyer_email = acx.user(b.org_id)[1]
    with pytest.raises(SystemExit):  # buyer users can never receive it
        cli.grant_recovery_authority(buyer_email)


# -- server-side enforcement under concurrent requests ---------------------------------------


def _parallel(n: int, fn: object) -> list[str]:
    """Run fn() n times at once (separate threads, separate database transactions)."""
    barrier = threading.Barrier(n)
    results: list[str] = []
    lock = threading.Lock()

    def run() -> None:
        barrier.wait()
        value = fn()  # type: ignore[operator]
        with lock:
            results.append(value)

    threads = [threading.Thread(target=run) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return sorted(results)


def _nominee_principal(b: Buyer, nominee: uuid.UUID) -> object:
    from app.core.principal import Principal

    return Principal(nominee, b.org_id, OrgKind.BUYER, frozenset())


def test_concurrent_code_requests_respect_the_hourly_limit(acx: Acx) -> None:
    from app.core.config import get_settings
    from app.platform.access import recovery

    b, nominee, _, cid = approved_case(acx)
    ready(cid)
    me = _nominee_principal(b, nominee)
    messaging = acx.client.app.state.messaging  # type: ignore[attr-defined]
    results = _parallel(
        8, lambda: recovery.request_code(get_settings(), messaging, me, case_id=uuid.UUID(cid))
    )  # type: ignore[arg-type]
    assert results.count("ok") == 3 and results.count("rate_limited") == 5
    with owner_engine().connect() as conn:
        n = conn.execute(
            text(
                "SELECT cardinality(code_request_times) FROM"
                " super_admin_recovery_cases WHERE id = :c"
            ),
            {"c": cid},
        ).scalar_one()
    assert n == 3


def test_concurrent_correct_codes_complete_exactly_once(acx: Acx) -> None:
    from app.core.config import get_settings
    from app.platform.access import recovery

    b, nominee, nh, cid = approved_case(acx)
    ready(cid)
    request_code(acx, nh, cid)
    code = last_code(acx)
    me = _nominee_principal(b, nominee)
    results = _parallel(
        6, lambda: recovery.accept_case(get_settings(), me, case_id=uuid.UUID(cid), code=code)
    )  # type: ignore[arg-type]
    assert results.count("ok") == 1 and results.count("closed") == 5
    assert actions(acx, b.org_id).count("access.recovery_completed") == 1


def test_concurrent_wrong_codes_cannot_exceed_the_attempt_limit(acx: Acx) -> None:
    from app.core.config import get_settings
    from app.platform.access import recovery

    b, nominee, nh, cid = approved_case(acx)
    ready(cid)
    request_code(acx, nh, cid)
    code = last_code(acx)
    wrong = "00000000" if code != "00000000" else "11111111"
    me = _nominee_principal(b, nominee)
    results = _parallel(
        12, lambda: recovery.accept_case(get_settings(), me, case_id=uuid.UUID(cid), code=wrong)
    )  # type: ignore[arg-type]
    assert results.count("invalid") == 4 and results.count("locked") == 8
    with owner_engine().connect() as conn:
        attempts = conn.execute(
            text("SELECT attempts FROM super_admin_recovery_cases WHERE id = :c"), {"c": cid}
        ).scalar_one()
    assert attempts == 5
    assert accept(acx, nh, cid, code) == 429


def test_code_issue_and_accept_race_never_accepts_a_replaced_code(acx: Acx) -> None:
    """A new code issued concurrently with acceptance of the old one: the old code is either
    accepted before the replacement or rejected after it, never both outcomes at once."""
    from app.core.config import get_settings
    from app.platform.access import recovery

    b, nominee, nh, cid = approved_case(acx)
    ready(cid)
    request_code(acx, nh, cid)
    old = last_code(acx)
    me = _nominee_principal(b, nominee)
    messaging = acx.client.app.state.messaging  # type: ignore[attr-defined]
    calls = iter(
        [
            lambda: (
                "accept:"
                + recovery.accept_case(get_settings(), me, case_id=uuid.UUID(cid), code=old)
            ),  # type: ignore[arg-type]
            lambda: (
                "issue:"
                + recovery.request_code(get_settings(), messaging, me, case_id=uuid.UUID(cid))
            ),  # type: ignore[arg-type]
        ]
    )
    lock = threading.Lock()

    def next_call() -> str:
        with lock:
            fn = next(calls)
        return fn()

    results = _parallel(2, next_call)
    accept_result = next(r for r in results if r.startswith("accept:"))
    issue_result = next(r for r in results if r.startswith("issue:"))
    assert (accept_result, issue_result) in {
        ("accept:ok", "issue:closed"),  # accepted first; issue then sees a closed case
        ("accept:invalid", "issue:ok"),  # replaced first; the old code no longer works
    }


def test_window_and_nominee_are_enforced_in_the_database(acx: Acx) -> None:
    """Calling the database functions directly (bypassing the API) still enforces the
    cancellation window and the nominee's identity."""
    b, nominee, _, cid = approved_case(acx)
    other, _ = acx.member(b)
    with tenant_session(org_id=b.org_id, org_kind=OrgKind.BUYER) as db:
        early = db.scalar(
            text("SELECT access_recovery_issue_code(:c, :u, :h, 30, 3, 5)"),
            {"c": cid, "u": nominee, "h": b"x" * 32},
        )
        wrong_user = db.scalar(
            text("SELECT access_recovery_issue_code(:c, :u, :h, 30, 3, 5)"),
            {"c": cid, "u": other, "h": b"x" * 32},
        )
    assert (early, wrong_user) == ("not_ready", "not_found")
