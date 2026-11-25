"""Vendor bank accounts: add, check per company, and controlled viewing (ADR-0016, D15).

Rules
- A vendor adds accounts. Details never change: a changed account is a new account, so a
  switch of bank account always needs each company to check it again (D15).
- Each company checks the account for itself: a step-1 checker
  (`vendors.relationship.check`) verifies or rejects it, and can verify only after that
  company has accepted a cancelled cheque for the account.
- A company's finance users (`vendors.bank.view`) see only accounts THEIR company has
  verified, of a vendor it has APPROVED; the full number is shown only on an explicit,
  audited request, never in lists. Payments go only to such an account.
- Every full-number view and every use for payment is in the audit log.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.crypto import field_cipher
from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.vendors import compliance
from app.platform.audit.public import record

IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
ACCOUNT_NUMBER = re.compile(r"^[0-9]{9,18}$")
ACCOUNT_TYPES = ("savings", "current", "cash_credit", "overdraft")
FINGERPRINT = "bank_account"

MASKED = (
    "id, account_holder, bank_name, branch, ifsc, account_type, account_last4, status,"
    " is_primary, created_at"
)


class InvalidBankDetails(ValueError):
    pass


@dataclass(frozen=True)
class NewBankAccount:
    account_holder: str
    bank_name: str
    ifsc: str
    account_type: str
    account_number: str
    branch: str | None = None
    make_primary: bool = False


def _aad(vendor_org_id: uuid.UUID, account_id: uuid.UUID) -> bytes:
    return f"vendor_bank_account:{vendor_org_id}:{account_id}".encode()


def _masked(row: Any) -> dict[str, Any]:
    out = dict(row)
    out["account_number_masked"] = "XXXX" + str(out["account_last4"])
    return out


def _decrypt(vendor_org_id: uuid.UUID, account_id: uuid.UUID, blob: bytes) -> str:
    return field_cipher().decrypt(bytes(blob), _aad(vendor_org_id, account_id))


def normalise(new: NewBankAccount) -> NewBankAccount:
    number = re.sub(r"[\s-]", "", new.account_number)
    ifsc = new.ifsc.strip().upper()
    if not ACCOUNT_NUMBER.match(number):
        raise InvalidBankDetails("account number must be 9 to 18 digits")
    if not IFSC.match(ifsc):
        raise InvalidBankDetails("IFSC must look like ABCD0123456")
    if new.account_type not in ACCOUNT_TYPES:
        raise InvalidBankDetails(f"account type must be one of {', '.join(ACCOUNT_TYPES)}")
    holder = " ".join(new.account_holder.split())
    bank = " ".join(new.bank_name.split())
    if len(holder) < 2 or len(bank) < 2:
        raise InvalidBankDetails("account holder and bank name are required")
    return NewBankAccount(
        account_holder=holder,
        bank_name=bank,
        ifsc=ifsc,
        account_type=new.account_type,
        account_number=number,
        branch=" ".join(new.branch.split()) if new.branch else None,
        make_primary=new.make_primary,
    )


# -- vendor -------------------------------------------------------------------------------


def own_accounts(db: Session, principal: Principal) -> list[dict[str, Any]]:
    """The vendor's accounts, masked, each with every company's check of it."""
    rows = db.execute(
        text(
            f"SELECT {MASKED} FROM vendor_bank_accounts WHERE org_id = :o"  # noqa: S608
            " ORDER BY is_primary DESC, created_at"
        ),
        {"o": principal.org_id},
    ).mappings()
    accounts = [_masked(r) for r in rows]
    checks: dict[Any, list[dict[str, Any]]] = {}
    for c in db.execute(
        text(
            "SELECT c.bank_account_id, r.buyer_name, c.decision, c.reason, c.checked_at"
            " FROM vendor_bank_account_checks c JOIN buyer_vendor_relationships r"
            "   ON r.org_id = c.org_id AND r.vendor_org_id = c.vendor_org_id"
            " WHERE c.vendor_org_id = :o ORDER BY c.checked_at"
        ),
        {"o": principal.org_id},
    ).mappings():
        checks.setdefault(c["bank_account_id"], []).append(
            {k: c[k] for k in ("buyer_name", "decision", "reason", "checked_at")}
        )
    for a in accounts:
        a["checks"] = checks.get(a["id"], [])
    return accounts


def _own_account(db: Session, principal: Principal, account_id: uuid.UUID) -> Any:
    row = db.execute(
        text(
            "SELECT id, status, is_primary FROM vendor_bank_accounts"
            " WHERE id = :id AND org_id = :o FOR UPDATE"
        ),
        {"id": account_id, "o": principal.org_id},
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def _clear_primary(db: Session, vendor_org_id: uuid.UUID) -> None:
    db.execute(
        text(
            "UPDATE vendor_bank_accounts SET is_primary = false, updated_at = now()"
            " WHERE org_id = :o AND is_primary"
        ),
        {"o": vendor_org_id},
    )


def add_account(db: Session, principal: Principal, new: NewBankAccount) -> dict[str, Any]:
    new = normalise(new)
    cipher = field_cipher()
    account_id = uuid.uuid4()
    vendor = principal.org_id
    has_primary = db.scalar(
        text("SELECT EXISTS (SELECT 1 FROM vendor_bank_accounts WHERE org_id = :o AND is_primary)"),
        {"o": vendor},
    )
    primary = new.make_primary or not has_primary  # the first account is primary
    try:
        with db.begin_nested():
            if primary:
                _clear_primary(db, vendor)
            db.execute(
                text(
                    "INSERT INTO vendor_bank_accounts (id, org_id, account_holder, bank_name,"
                    " branch, ifsc, account_type, account_number_enc, account_last4,"
                    " account_fingerprint, is_primary, created_by) VALUES (:id, :o, :h, :b,"
                    " :br, :ifsc, :t, :enc, :last4, :fp, :p, :u)"
                ),
                {
                    "id": account_id,
                    "o": vendor,
                    "h": new.account_holder,
                    "b": new.bank_name,
                    "br": new.branch,
                    "ifsc": new.ifsc,
                    "t": new.account_type,
                    "enc": cipher.encrypt(new.account_number, _aad(vendor, account_id)),
                    "last4": new.account_number[-4:],
                    "fp": cipher.fingerprint(f"{new.ifsc}:{new.account_number}", FINGERPRINT),
                    "p": primary,
                    "u": principal.user_id,
                },
            )
    except IntegrityError as exc:
        constraint = str(getattr(getattr(exc.orig, "diag", None), "constraint_name", "") or "")
        if "fingerprint" in constraint:
            raise Conflict("this bank account is already on your profile") from exc
        raise
    record(
        db,
        org_id=vendor,
        action="vendors.bank_account_added",
        actor_user_id=principal.user_id,
        actor_org_id=vendor,
        subject_type="vendor_bank_account",
        subject_id=str(account_id),
        data={"ifsc": new.ifsc, "last4": new.account_number[-4:], "primary": primary},
    )
    return next(a for a in own_accounts(db, principal) if a["id"] == account_id)


def make_primary(db: Session, principal: Principal, account_id: uuid.UUID) -> None:
    row = _own_account(db, principal, account_id)
    if row.status == "inactive":
        raise Conflict("an inactive account cannot be the primary account")
    if row.is_primary:
        return
    _clear_primary(db, principal.org_id)
    db.execute(
        text(
            "UPDATE vendor_bank_accounts SET is_primary = true, updated_at = now() WHERE id = :id"
        ),
        {"id": account_id},
    )
    record(
        db,
        org_id=principal.org_id,
        action="vendors.bank_account_primary_changed",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="vendor_bank_account",
        subject_id=str(account_id),
    )


def deactivate(db: Session, principal: Principal, account_id: uuid.UUID) -> None:
    row = _own_account(db, principal, account_id)
    if row.status == "inactive":
        return
    db.execute(
        text(
            "UPDATE vendor_bank_accounts SET status = 'inactive', is_primary = false,"
            " updated_at = now() WHERE id = :id"
        ),
        {"id": account_id},
    )
    record(
        db,
        org_id=principal.org_id,
        action="vendors.bank_account_deactivated",
        actor_user_id=principal.user_id,
        actor_org_id=principal.org_id,
        subject_type="vendor_bank_account",
        subject_id=str(account_id),
        data={"was_primary": row.is_primary, "from": row.status},
    )


# -- buyer ------------------------------------------------------------------------------------


def _relationship_vendor(db: Session, relationship_id: uuid.UUID) -> uuid.UUID:
    vendor = db.scalar(
        text("SELECT vendor_org_id FROM buyer_vendor_relationships WHERE id = :id"),
        {"id": relationship_id},
    )
    if vendor is None:
        raise NotAvailable()
    return uuid.UUID(str(vendor))


def _buyer_rows(db: Session, vendor_org_id: uuid.UUID) -> list[Any]:
    return list(
        db.execute(
            text("SELECT * FROM vendors_bank_accounts_for_buyer(:v)"), {"v": vendor_org_id}
        ).mappings()
    )


def accounts_to_check(db: Session, relationship_id: uuid.UUID) -> list[dict[str, Any]]:
    """Step-1 checker's list: the vendor's active accounts, masked, with this company's
    decision, whether this company accepted a cheque for each, and how many other vendors
    of this company use the same account (fraud signal)."""
    vendor = _relationship_vendor(db, relationship_id)
    out = []
    for r in db.execute(
        text("SELECT * FROM vendors_bank_accounts_to_check(:v)"), {"v": vendor}
    ).mappings():
        item = _masked(r)
        item["cheque_accepted"] = compliance.has_accepted_cheque(db, vendor, r["id"])
        out.append(item)
    return out


def check_account(
    db: Session,
    actor: Principal,
    relationship_id: uuid.UUID,
    account_id: uuid.UUID,
    *,
    action: str,
    reason: str | None,
) -> str:
    decision = {"verify": "verified", "reject": "rejected"}[action]
    if decision == "rejected" and not (reason and reason.strip()):
        raise Conflict("a reason is required")
    vendor = _relationship_vendor(db, relationship_id)
    listed = db.execute(
        text("SELECT id FROM vendors_bank_accounts_to_check(:v) WHERE id = :a"),
        {"v": vendor, "a": account_id},
    ).first()
    if listed is None:
        raise NotAvailable()
    if decision == "verified" and not compliance.has_accepted_cheque(db, vendor, account_id):
        raise Conflict("accept a cancelled cheque for this account first")
    db.execute(
        text(
            "INSERT INTO vendor_bank_account_checks (org_id, bank_account_id, vendor_org_id,"
            " decision, reason, checked_by) VALUES (:o, :a, :v, :d, :r, :u)"
            " ON CONFLICT (org_id, bank_account_id) DO UPDATE SET decision = :d, reason = :r,"
            " checked_by = :u, checked_at = now()"
        ),
        {
            "o": actor.org_id,
            "a": account_id,
            "v": vendor,
            "d": decision,
            "r": reason,
            "u": actor.user_id,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action=f"vendors.bank_account_{decision}",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_bank_account",
        subject_id=str(account_id),
        data={"vendor_org_id": str(vendor), "reason": reason},
    )
    return decision


def buyer_accounts(db: Session, relationship_id: uuid.UUID) -> list[dict[str, Any]]:
    """Finance view: accounts this company verified, masked; empty unless approved."""
    vendor = _relationship_vendor(db, relationship_id)
    out = []
    for r in _buyer_rows(db, vendor):
        item = {k: v for k, v in r.items() if k != "account_number_enc"}
        out.append(_masked(item))
    return out


def buyer_reveal(
    db: Session, actor: Principal, relationship_id: uuid.UUID, account_id: uuid.UUID, reason: str
) -> dict[str, Any]:
    vendor = _relationship_vendor(db, relationship_id)
    row = next((r for r in _buyer_rows(db, vendor) if r["id"] == account_id), None)
    if row is None:
        raise NotAvailable()
    number = _decrypt(vendor, account_id, row["account_number_enc"])
    record(
        db,
        org_id=actor.org_id,
        action="vendors.bank_details_viewed",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="vendor_bank_account",
        subject_id=str(account_id),
        data={
            "vendor_org_id": str(vendor),
            "relationship_id": str(relationship_id),
            "reason": reason,
        },
    )
    return {
        "id": account_id,
        "account_holder": row["account_holder"],
        "bank_name": row["bank_name"],
        "ifsc": row["ifsc"],
        "account_number": number,
    }


@dataclass(frozen=True)
class PaymentAccount:
    account_id: uuid.UUID
    account_holder: str
    bank_name: str
    ifsc: str
    account_number: str


def payment_account(
    db: Session,
    *,
    buyer_org_id: uuid.UUID,
    vendor_org_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    purpose: str,
) -> PaymentAccount | None:
    """The vendor's verified primary account, for recording or making a payment, or None
    (payment must be held). Audited. Called by payables in the buyer's tenant context."""
    row = next((r for r in _buyer_rows(db, vendor_org_id) if r["is_primary"]), None)
    if row is None:
        return None
    number = _decrypt(vendor_org_id, row["id"], row["account_number_enc"])
    record(
        db,
        org_id=buyer_org_id,
        action="vendors.bank_details_used",
        actor_user_id=actor_user_id,
        actor_org_id=buyer_org_id,
        subject_type="vendor_bank_account",
        subject_id=str(row["id"]),
        data={"vendor_org_id": str(vendor_org_id), "purpose": purpose},
    )
    return PaymentAccount(row["id"], row["account_holder"], row["bank_name"], row["ifsc"], number)
