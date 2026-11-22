"""Identity acceptance tests (Phase 1, PR 3)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import ConfigurationError, Environment, Settings, get_settings
from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.integrations.messaging import Messaging, SimulatedMessenger
from app.main import create_app
from app.platform.identity.public import CSRF_HEADER, consume_signup_ticket, create_user
from app.platform.identity.security import InvalidInput
from tests.conftest import EXTRA, World

PASSWORD = "correct horse battery staple"


@dataclass
class Idp:
    client: TestClient
    outbox: SimulatedMessenger
    world: World

    def user(self, *, email: str | None = None, phone: str | None = None) -> str:
        org = self.world.org()
        email = email or (None if phone else f"u{uuid.uuid4().hex[:10]}@example.com")
        with tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
            create_user(
                db,
                org_id=org.id,
                full_name="Test User",
                password=PASSWORD,
                email=email,
                phone=phone,
            )
        return email or phone or ""

    def login(self, identifier: str, password: str = PASSWORD) -> TestClient:
        r = self.client.post(
            "/api/v1/auth/login", json={"identifier": identifier, "password": password}
        )
        assert r.status_code == 200, r.text
        return self.client

    def last_code(self) -> str:
        match = re.search(r"\b(\d{6})\b", self.outbox.sent[-1].body)
        assert match
        return match.group(1)


@pytest.fixture(scope="module")
def idp(world: World) -> Iterator[Idp]:
    outbox = SimulatedMessenger()
    app = create_app(extra_packages=EXTRA, messaging=Messaging(email=outbox, sms=outbox))
    with TestClient(app) as client:
        yield Idp(client, outbox, world)


@pytest.fixture(autouse=True)
def fresh_cookies(idp: Idp) -> None:
    idp.client.cookies.clear()


def otp(idp: Idp, destination: str, channel: str = "email") -> str:
    r = idp.client.post(
        "/api/v1/auth/otp/request", json={"channel": channel, "destination": destination}
    )
    assert r.status_code == 202, r.text
    return str(r.json()["challenge_id"])


# -- OTP ---------------------------------------------------------------------------------


def test_otp_email_flow_yields_single_use_ticket(idp: Idp) -> None:
    dest = f"new{uuid.uuid4().hex[:8]}@Example.com"
    challenge = otp(idp, dest)
    msg = idp.outbox.sent[-1]
    assert msg.simulated is True and msg.channel == "email" and msg.to == dest.lower()
    r = idp.client.post(
        "/api/v1/auth/otp/verify", json={"challenge_id": challenge, "code": idp.last_code()}
    )
    assert r.status_code == 200
    ticket = r.json()["signup_ticket"]
    org = idp.world.org()
    with tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
        contact = consume_signup_ticket(db, ticket)
        assert contact is not None and contact.destination == dest.lower()
        assert consume_signup_ticket(db, ticket) is None  # single use
    # a code cannot be verified twice
    r = idp.client.post(
        "/api/v1/auth/otp/verify", json={"challenge_id": challenge, "code": idp.last_code()}
    )
    assert r.status_code == 400


def test_otp_sms_flow(idp: Idp) -> None:
    challenge = otp(idp, "+91 98765-43210", channel="sms")
    assert idp.outbox.sent[-1].to == "+919876543210"
    r = idp.client.post(
        "/api/v1/auth/otp/verify", json={"challenge_id": challenge, "code": idp.last_code()}
    )
    assert r.status_code == 200


def test_otp_wrong_code_locks_after_five_attempts(idp: Idp) -> None:
    challenge = otp(idp, f"x{uuid.uuid4().hex[:8]}@example.com")
    real = idp.last_code()
    wrong = "000000" if real != "000000" else "111111"
    codes = [
        idp.client.post(
            "/api/v1/auth/otp/verify", json={"challenge_id": challenge, "code": wrong}
        ).status_code
        for _ in range(5)
    ]
    assert codes == [400, 400, 400, 400, 429]
    r = idp.client.post("/api/v1/auth/otp/verify", json={"challenge_id": challenge, "code": real})
    assert r.status_code == 429  # correct code no longer accepted


def test_otp_expired_code_refused(idp: Idp) -> None:
    challenge = otp(idp, f"e{uuid.uuid4().hex[:8]}@example.com")
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE otp_challenges SET expires_at = now() - interval '1 second' WHERE id = :id"
            ),
            {"id": challenge},
        )
    r = idp.client.post(
        "/api/v1/auth/otp/verify", json={"challenge_id": challenge, "code": idp.last_code()}
    )
    assert r.status_code == 400


def test_otp_request_rate_limited_per_destination(idp: Idp) -> None:
    dest = f"r{uuid.uuid4().hex[:8]}@example.com"
    for _ in range(5):
        otp(idp, dest)
    r = idp.client.post("/api/v1/auth/otp/request", json={"channel": "email", "destination": dest})
    assert r.status_code == 429


def test_expired_ticket_refused(idp: Idp) -> None:
    challenge = otp(idp, f"t{uuid.uuid4().hex[:8]}@example.com")
    ticket = idp.client.post(
        "/api/v1/auth/otp/verify", json={"challenge_id": challenge, "code": idp.last_code()}
    ).json()["signup_ticket"]
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE otp_challenges SET ticket_expires_at = now() - interval '1s' WHERE id = :id"
            ),
            {"id": challenge},
        )
    org = idp.world.org()
    with tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
        assert consume_signup_ticket(db, ticket) is None


def test_invalid_contacts_rejected(idp: Idp) -> None:
    for channel, dest in (("email", "not-an-email"), ("sms", "9876543210")):
        r = idp.client.post(
            "/api/v1/auth/otp/request", json={"channel": channel, "destination": dest}
        )
        assert r.status_code == 422


# -- login and sessions ------------------------------------------------------------------


def test_login_sets_session_that_authenticates(idp: Idp) -> None:
    email = idp.user()
    r = idp.client.post(
        "/api/v1/auth/login", json={"identifier": email.upper(), "password": PASSWORD}
    )
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert idp.client.get("/api/v1/auth/session").json()["org_kind"] == "buyer"
    token = r.json()["token"]
    idp.client.cookies.clear()
    s = idp.client.get("/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"})
    assert s.status_code == 200


def test_login_by_phone(idp: Idp) -> None:
    phone = f"+9198{uuid.uuid4().int % 10**8:08d}"
    idp.user(phone=phone)
    idp.login(phone)


def test_wrong_password_and_unknown_user_look_identical(idp: Idp) -> None:
    email = idp.user()
    a = idp.client.post(
        "/api/v1/auth/login", json={"identifier": email, "password": "wrong-pw-1234"}
    )
    b = idp.client.post(
        "/api/v1/auth/login", json={"identifier": "nobody@example.com", "password": "wrong-pw-1234"}
    )
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_lockout_after_ten_failures(idp: Idp) -> None:
    email = idp.user()
    for _ in range(10):
        idp.client.post(
            "/api/v1/auth/login", json={"identifier": email, "password": "nope-nope-nope"}
        )
    r = idp.client.post("/api/v1/auth/login", json={"identifier": email, "password": PASSWORD})
    assert r.status_code == 401  # correct password refused while locked


def test_disabled_user_cannot_login_or_use_session(idp: Idp) -> None:
    email = idp.user()
    idp.login(email)
    assert idp.client.get("/api/v1/auth/session").status_code == 200
    with owner_engine().begin() as conn:
        conn.execute(
            text("UPDATE users SET status = 'disabled' WHERE lower(email) = :e"), {"e": email}
        )
    assert idp.client.get("/api/v1/auth/session").status_code == 401
    r = idp.client.post("/api/v1/auth/login", json={"identifier": email, "password": PASSWORD})
    assert r.status_code == 401


def test_logout_revokes_session(idp: Idp) -> None:
    idp.login(idp.user())
    assert idp.client.post("/api/v1/auth/logout", headers={CSRF_HEADER: "1"}).status_code == 204
    assert idp.client.get("/api/v1/auth/session").status_code == 401


def test_cookie_requests_that_change_state_need_csrf_header(idp: Idp) -> None:
    idp.login(idp.user())
    assert idp.client.post("/api/v1/auth/logout").status_code == 403
    assert idp.client.get("/api/v1/auth/session").status_code == 200  # still logged in


def test_session_expiry(idp: Idp) -> None:
    email = idp.user()
    idp.login(email)
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE sessions SET expires_at = now() - interval '1s' WHERE user_id ="
                " (SELECT id FROM users WHERE lower(email) = :e)"
            ),
            {"e": email},
        )
    assert idp.client.get("/api/v1/auth/session").status_code == 401


# -- password reset ----------------------------------------------------------------------


def reset_token(idp: Idp, identifier: str) -> str:
    r = idp.client.post("/api/v1/auth/password-reset/request", json={"identifier": identifier})
    assert r.status_code == 202
    match = re.search(r"#token=([\w-]+)", idp.outbox.sent[-1].body)
    assert match
    return match.group(1)


def test_password_reset_revokes_sessions_and_is_single_use(idp: Idp) -> None:
    email = idp.user()
    idp.login(email)
    token = reset_token(idp, email)
    new = "a brand new long password"
    r = idp.client.post(
        "/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": new}
    )
    assert r.status_code == 204
    assert idp.client.get("/api/v1/auth/session").status_code == 401  # old session revoked
    again = idp.client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "another long password"},
    )
    assert again.status_code == 400
    idp.login(email, new)


def test_reset_for_unknown_account_is_indistinguishable(idp: Idp) -> None:
    before = len(idp.outbox.sent)
    r = idp.client.post(
        "/api/v1/auth/password-reset/request", json={"identifier": "ghost@example.com"}
    )
    assert r.status_code == 202 and len(idp.outbox.sent) == before


def test_reset_rejects_weak_password_without_consuming_token(idp: Idp) -> None:
    email = idp.user()
    token = reset_token(idp, email)
    weak = idp.client.post(
        "/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": "short"}
    )
    assert weak.status_code == 422
    ok = idp.client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "now a proper long password"},
    )
    assert ok.status_code == 204


# -- policy, secrecy, storage ------------------------------------------------------------


def test_password_policy(idp: Idp) -> None:
    org = idp.world.org()
    for bad in ("short", "x" * 129, "my-alice2026-password"):
        with (
            pytest.raises(InvalidInput),
            tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db,
        ):
            create_user(
                db, org_id=org.id, full_name="A", password=bad, email="alice2026@example.com"
            )


def test_duplicate_email_rejected(idp: Idp) -> None:
    email = idp.user()
    org = idp.world.org()
    with pytest.raises(DBAPIError), tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
        create_user(db, org_id=org.id, full_name="B", password=PASSWORD, email=email.upper())


def test_secrets_never_returned_or_stored_in_clear(idp: Idp) -> None:
    email = idp.user()
    login = idp.client.post("/api/v1/auth/login", json={"identifier": email, "password": PASSWORD})
    session = idp.client.get("/api/v1/auth/session")
    for body in (login.text, session.text):
        assert PASSWORD not in body and "argon2" not in body
    with owner_engine().connect() as conn:
        stored = conn.execute(
            text(
                "SELECT c.password_hash FROM user_credentials c JOIN users u ON u.id = c.user_id"
                " WHERE lower(u.email) = :e"
            ),
            {"e": email},
        ).scalar_one()
        tokens = conn.execute(
            text("SELECT count(*) FROM sessions WHERE token_hash = :t"),
            {"t": login.json()["token"].encode()},
        ).scalar_one()
    assert stored.startswith("$argon2id$") and PASSWORD not in stored
    assert tokens == 0  # only the hash is stored


def test_identity_tables_not_readable_without_or_across_tenant(idp: Idp) -> None:
    email = idp.user()
    with tenant_session(org_id=None, org_kind=None) as db:
        for table in ("users", "user_credentials", "sessions", "password_reset_tokens"):
            assert db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0  # noqa: S608
    with (
        pytest.raises(DBAPIError, match="permission denied"),
        tenant_session(org_id=None, org_kind=None) as db,
    ):
        db.execute(text("SELECT * FROM otp_challenges"))
    other = idp.world.org()
    with tenant_session(org_id=other.id, org_kind=OrgKind.BUYER) as db:
        assert (
            db.execute(
                text("SELECT count(*) FROM users WHERE lower(email) = :e"), {"e": email}
            ).scalar_one()
            == 0
        )


def test_production_refuses_simulated_providers_and_dev_secret() -> None:
    base = get_settings().model_dump()
    with pytest.raises(ConfigurationError, match="SECRET_KEY") as exc:
        create_app(settings=Settings(**{**base, "environment": Environment.PRODUCTION}))
    assert "simulated" in str(exc.value)
    strong = {**base, "environment": Environment.PRODUCTION, "secret_key": "k" * 40}
    with pytest.raises(ConfigurationError, match="simulated"):
        create_app(settings=Settings(**strong))
