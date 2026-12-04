"""The Users & Access Control screen: the accounts list and creating a colleague.

The founder's reference screen shows each user's password to the Super Admin and lets
them "generate a new password" (screen 5, JM p.12-13). Production must not: these tests
pin that a password is never chosen by the administrator, never returned by the API, and
that the person sets their own through a single-use link.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text

from app.core.db import owner_engine
from tests.access_harness import PW, Acx


def _new(**over: object) -> dict[str, object]:
    """A fresh colleague. `users.email` and `users.phone` are unique **platform-wide**
    (uq_users_email / uq_users_phone), not per company, because a person signs in with
    one identifier, so each test needs its own."""
    return {
        "full_name": "Meera Iyer",
        "email": f"meera{uuid.uuid4().hex[:12]}@example.com",
        **over,
    }


def _users(acx: Acx, headers: dict[str, str]) -> list[dict[str, object]]:
    response = acx.client.get("/api/v1/access/users", headers=headers)
    assert response.status_code == 200, response.text
    return list(response.json())


def _sent(acx: Acx) -> list[object]:
    return list(acx.client.app.state.messaging.email.sent)  # type: ignore[attr-defined]


def test_the_accounts_list_shows_colleagues_with_their_roles(acx: Acx) -> None:
    buyer = acx.buyer()
    member_id, _ = acx.member(buyer, "procurement_manager")

    listed = _users(acx, buyer.admin)

    by_id = {u["user_id"]: u for u in listed}
    assert str(member_id) in by_id
    assert by_id[str(member_id)]["roles"] == ["procurement_manager"]
    assert by_id[str(buyer.admin_id)]["roles"] == ["super_admin"]


def test_the_accounts_list_never_contains_credentials(acx: Acx) -> None:
    buyer = acx.buyer()
    acx.member(buyer, "accounts_finance")

    body = acx.client.get("/api/v1/access/users", headers=buyer.admin).text.lower()

    for leak in ("password", "password_hash", "token", "credential"):
        assert leak not in body, f"the accounts list leaked {leak!r}"


def test_one_company_cannot_see_another_companys_users(acx: Acx) -> None:
    a, b = acx.buyer(), acx.buyer()
    acx.member(b, "procurement_manager")

    ids = {u["user_id"] for u in _users(acx, a.admin)}

    assert str(b.admin_id) not in ids
    assert len(ids) == 1, "a company's list holds only its own people"


def test_creating_a_colleague_sends_a_link_and_returns_no_secret(acx: Acx) -> None:
    buyer = acx.buyer()
    before = len(_sent(acx))
    new = _new(roles=["procurement_officer"])

    response = acx.client.post("/api/v1/access/users", json=new, headers=buyer.admin)

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["full_name"] == "Meera Iyer"
    assert created["roles"] == ["procurement_officer"]
    assert created["status"] == "active"
    assert "token" not in response.text and "password" not in response.text.lower()

    sent = _sent(acx)
    assert len(sent) == before + 1
    message = sent[-1]
    assert message.to == new["email"]
    assert "reset-password#token=" in message.body, "the person gets a link, not a password"


def test_the_new_colleague_sets_their_own_password_and_can_sign_in(acx: Acx) -> None:
    buyer = acx.buyer()
    new = _new()
    acx.client.post("/api/v1/access/users", json=new, headers=buyer.admin)
    token = _sent(acx)[-1].body.split("reset-password#token=")[1].strip()

    done = acx.client.post(
        "/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": PW}
    )
    assert done.status_code == 204, done.text

    assert acx.login(str(new["email"]))

    spent = acx.client.post(
        "/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": PW}
    )
    assert spent.status_code != 204, "the link is single use"


def test_a_colleague_cannot_sign_in_before_setting_a_password(acx: Acx) -> None:
    buyer = acx.buyer()
    new = _new()
    acx.client.post("/api/v1/access/users", json=new, headers=buyer.admin)

    refused = acx.client.post(
        "/api/v1/auth/login", json={"identifier": new["email"], "password": PW}
    )
    assert refused.status_code != 200


def test_roles_and_scopes_given_at_creation_take_effect(acx: Acx) -> None:
    buyer = acx.buyer()
    project = uuid.uuid4()

    response = acx.client.post(
        "/api/v1/access/users",
        json=_new(roles=["project_manager"], scopes=[{"type": "project", "id": str(project)}]),
        headers=buyer.admin,
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["roles"] == ["project_manager"]
    assert created["scopes"] == [{"type": "project", "id": str(project)}]

    explained = acx.client.get(
        f"/api/v1/access/users/{created['user_id']}/permissions", headers=buyer.admin
    ).json()
    assert explained["roles"] == ["project_manager"]
    # No `projects.*` permission comes with the role: project access is deny-by-default
    # until the founder confirms the matrix (permission-gap register, D-16). Other modules
    # have since seeded their own designation defaults, so this names what it checks
    # instead of demanding that the whole list be empty.
    assert [p for p in explained["effective"] if p.startswith("projects.")] == []


def test_a_failed_invitation_leaves_no_user_behind(acx: Acx) -> None:
    buyer = acx.buyer()
    before_users = len(_users(acx, buyer.admin))
    before_sent = len(_sent(acx))

    refused = acx.client.post(
        "/api/v1/access/users", json=_new(roles=["not_a_real_role"]), headers=buyer.admin
    )

    assert refused.status_code == 409
    assert len(_users(acx, buyer.admin)) == before_users
    assert len(_sent(acx)) == before_sent, "no link is sent for an invitation that failed"


def test_an_email_already_in_use_is_refused(acx: Acx) -> None:
    buyer, other = acx.buyer(), acx.buyer()
    new = _new()
    assert acx.client.post("/api/v1/access/users", json=new, headers=buyer.admin).status_code == 201

    again = acx.client.post("/api/v1/access/users", json=new, headers=buyer.admin)
    elsewhere = acx.client.post("/api/v1/access/users", json=new, headers=other.admin)

    assert again.status_code == 409
    assert elsewhere.status_code == 409, "an email belongs to one account platform-wide"


def test_a_colleague_needs_an_email_or_a_phone(acx: Acx) -> None:
    buyer = acx.buyer()

    refused = acx.client.post(
        "/api/v1/access/users", json={"full_name": "Nobody"}, headers=buyer.admin
    )

    assert refused.status_code == 422


def test_an_invitation_by_phone_goes_by_sms(acx: Acx) -> None:
    buyer = acx.buyer()

    response = acx.client.post(
        "/api/v1/access/users",
        json={"full_name": "Rohan Patel", "phone": f"+9198{uuid.uuid4().int % 10**8:08d}"},
        headers=buyer.admin,
    )

    assert response.status_code == 201, response.text
    sms = acx.client.app.state.messaging.sms.sent[-1]  # type: ignore[attr-defined]
    assert sms.to == response.json()["phone"] and "reset-password#token=" in sms.body


def test_resending_the_link_issues_a_new_one_and_shows_no_password(acx: Acx) -> None:
    buyer = acx.buyer()
    made = acx.client.post("/api/v1/access/users", json=_new(), headers=buyer.admin)
    assert made.status_code == 201, made.text
    created = made.json()
    first = _sent(acx)[-1].body

    again = acx.client.post(
        f"/api/v1/access/users/{created['user_id']}/password-setup", headers=buyer.admin
    )

    assert again.status_code == 204
    assert again.text == ""
    second = _sent(acx)[-1].body
    assert "reset-password#token=" in second and second != first


def test_only_an_administrator_may_list_or_create(acx: Acx) -> None:
    buyer = acx.buyer()
    _, member = acx.member(buyer, "procurement_officer")

    assert acx.client.get("/api/v1/access/users", headers=member).status_code == 403
    assert acx.client.post("/api/v1/access/users", json=_new(), headers=member).status_code == 403


def test_an_administrator_cannot_hand_out_rights_they_do_not_hold(acx: Acx) -> None:
    """Already true for role changes; it must hold at creation too, or the guard could be
    walked around by inviting a new account instead of promoting an existing one."""
    buyer = acx.buyer()
    deputy_id, deputy = acx.member(buyer, "procurement_manager")
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_permission_overrides (org_id, user_id, permission_id, effect)"
                " VALUES (:o, :u, 'access.manage', 'grant')"
            ),
            {"o": buyer.org_id, "u": deputy_id},
        )
    before_sent = len(_sent(acx))

    refused = acx.client.post(
        "/api/v1/access/users", json=_new(roles=["super_admin"]), headers=deputy
    )

    assert refused.status_code == 403
    assert len(_sent(acx)) == before_sent, "nothing is sent for an invitation that was refused"


def test_creating_a_colleague_is_audited(acx: Acx) -> None:
    buyer = acx.buyer()
    acx.client.post(
        "/api/v1/access/users", json=_new(roles=["accounts_finance"]), headers=buyer.admin
    )

    actions = [a for a, _ in acx.audit(buyer.org_id)]

    assert "access.user_invited" in actions
