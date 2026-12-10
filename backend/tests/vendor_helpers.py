"""Shared helpers for vendor tests: registration, invitations, the company's two-step
approval (ADR-0016), documents and bank accounts."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from app.core.db import owner_engine
from app.integrations.tax_identity import gstin_check_digit
from tests.access_harness import PW, Acx, Buyer

API = "/api/v1"
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
NUMBER = "001234567890"


@dataclass
class Vendor:
    org_id: uuid.UUID
    user_id: uuid.UUID
    gstin: str
    h: dict[str, str]


def random_gstin(entity: str = "1") -> tuple[str, str]:
    """A GSTIN with a correct check digit for a company PAN (4th character C). The 13th
    character is the entity number; the simulated provider treats 9 as cancelled and 8 as
    not found."""
    n = uuid.uuid4().int
    letters = "".join(chr(65 + (n >> (5 * i)) % 26) for i in range(5))
    pan = f"{letters[:3]}C{letters[4]}{n % 10000:04d}F"
    first14 = f"27{pan}{entity}Z"
    return first14 + gstin_check_digit(first14), pan


def ticket(acx: Acx) -> tuple[str, str]:
    email = f"vendor{uuid.uuid4().hex[:10]}@example.com"
    r = acx.client.post(f"{API}/auth/otp/request", json={"channel": "email", "destination": email})
    assert r.status_code == 202, r.text
    sent = acx.client.app.state.messaging.email.sent[-1].body  # type: ignore[attr-defined]
    code = re.search(r"\b(\d{6})\b", sent).group(1)  # type: ignore[union-attr]
    r = acx.client.post(
        f"{API}/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": code}
    )
    return r.json()["signup_ticket"], email


def vendor_form(**over: Any) -> dict[str, Any]:
    gstin, pan = random_gstin()
    return {
        "legal_name": "Shree Steel Traders",
        "gstin": gstin,
        "pan": pan,
        "vendor_kind": "material_supplier",
        "vendor_type": "stockist",
        "product_categories": ["Structural Steel", "  reinforcement_STEEL "],
        "city": "Pune",
        "state": "Maharashtra",
        "contact_name": "Mehul Shah",
        **over,
    }


def register(acx: Acx, **over: Any) -> Vendor:
    t, email = ticket(acx)
    form = vendor_form(**over)
    r = acx.client.post(
        f"{API}/vendors/register",
        json={"signup_ticket": t, "full_name": "Mehul Shah", "password": PW, "vendor": form},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    return Vendor(
        uuid.UUID(body["org_id"]), uuid.UUID(body["user_id"]), form["gstin"], acx.login(email)
    )


def buyer(acx: Acx) -> Buyer:
    """An active buyer company licensed for vendor management; its admin is Super Admin."""
    b = acx.buyer()
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organisation_entitlements (org_id, capability_id, source)"
                " VALUES (:o, 'vendors.management', 'test')"
            ),
            {"o": b.org_id},
        )
    return b


def staff(acx: Acx, b: Buyer, *permissions: str) -> dict[str, str]:
    """A company user who holds exactly `permissions`, granted by the Super Admin. Uses
    a role with no default rights in the vendor module (role-screen-access.md)."""
    uid, h = acx.member(b, "department_head")
    if permissions:
        r = acx.client.put(
            f"{API}/access/users/{uid}/overrides",
            json={"grant": list(permissions)},
            headers=b.admin,
        )
        assert r.status_code == 204, r.text
    return h


def checker(acx: Acx, b: Buyer) -> dict[str, str]:
    """A Procurement Manager: checks vendors by default (founder, V6)."""
    return acx.member(b, "procurement_manager")[1]


def act(acx: Acx, h: dict[str, str], path: str, **body: Any) -> tuple[int, Any]:
    r = acx.client.post(f"{API}/{path}", json=body, headers=h)
    return r.status_code, r.json() if r.content else None


def invite(acx: Acx, b: Buyer, v: Vendor, **over: Any) -> dict[str, Any]:
    r = acx.client.post(
        f"{API}/vendors/relationships", json={"gstin": v.gstin, **over}, headers=b.admin
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def upload_doc(acx: Acx, v: Vendor, doc_type: str, data: bytes = PDF, **form: Any) -> Any:
    files = {"file": (f"{doc_type}.pdf", data + uuid.uuid4().bytes, "application/pdf")}
    fields = {"doc_type": doc_type, **{k: str(val) for k, val in form.items()}}
    return acx.client.post(f"{API}/vendors/me/documents", data=fields, files=files, headers=v.h)


def review_doc(
    acx: Acx,
    h: dict[str, str],
    rel: str,
    doc_id: str,
    action: str = "accept",
    reason: str | None = None,
) -> int:
    return act(acx, h, f"vendors/relationships/{rel}/documents/{doc_id}/{action}", reason=reason)[0]


def ensure_docs(acx: Acx, v: Vendor) -> dict[str, str]:
    """The vendor's current GST certificate and PAN card ids, uploading what is missing."""
    have = {
        d["doc_type"]: d["id"]
        for d in acx.client.get(f"{API}/vendors/me/documents", headers=v.h).json()
        if not d["expired"]
    }
    for doc_type in ("gst_certificate", "pan_card"):
        if doc_type not in have:
            r = upload_doc(acx, v, doc_type)
            assert r.status_code == 201, r.text
            have[doc_type] = r.json()["id"]
    return have


def check(acx: Acx, h: dict[str, str], b: Buyer, v: Vendor, rel: str) -> int:
    """Step 1: accept GST and PAN for this company, then mark the vendor checked.
    Handed the Super Admin, a Procurement Manager does it instead (V6), so the Super
    Admin can still give the final approval: the checker and the approver are always
    two different people (founder, V12)."""
    if h == b.admin:
        h = checker(acx, b)
    docs = ensure_docs(acx, v)
    for doc_type in ("gst_certificate", "pan_card"):
        assert review_doc(acx, h, rel, docs[doc_type]) == 200
    return act(acx, h, f"vendors/relationships/{rel}/check/mark_checked")[0]


def approved_relationship(acx: Acx, b: Buyer | None = None) -> tuple[Buyer, Vendor, str]:
    """A vendor this company has fully approved: checked by a Procurement Manager (V6),
    approved by the Super Admin - always two different people (V12)."""
    b = b or buyer(acx)
    v = register(acx)
    rel = invite(acx, b, v)["id"]
    assert act(acx, v.h, f"vendors/me/relationships/{rel}/accept")[0] == 200
    assert check(acx, checker(acx, b), b, v, rel) == 200
    assert act(acx, b.admin, f"vendors/relationships/{rel}/approve")[0] == 200
    return b, v, rel


def add_account(acx: Acx, v: Vendor, **over: Any) -> tuple[int, Any]:
    body = {
        "account_holder": "Shree Steel Traders",
        "bank_name": "State Bank of India",
        "branch": "Pune Camp",
        "ifsc": "sbin0001234",
        "account_type": "current",
        "account_number": "0012 3456 7890",
        **over,
    }
    r = acx.client.post(f"{API}/vendors/me/bank-accounts", json=body, headers=v.h)
    return r.status_code, r.json() if r.content else None


def verify_account(
    acx: Acx, h: dict[str, str], v: Vendor, rel: str, acc: str, *, cheque: bool = True
) -> int:
    """This company verifies the account, first accepting a cancelled cheque for it."""
    if cheque:
        r = upload_doc(acx, v, "cancelled_cheque", bank_account_id=acc)
        assert r.status_code == 201, r.text
        assert review_doc(acx, h, rel, r.json()["id"]) == 200
    return act(acx, h, f"vendors/relationships/{rel}/bank-accounts/{acc}/verify")[0]
