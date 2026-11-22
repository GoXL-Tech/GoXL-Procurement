"""Buyer self-registration: one transaction, all or nothing."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError

from app.core.db import tenant_session
from app.platform.audit.public import record
from app.platform.identity.public import consume_signup_ticket, create_user
from app.platform.organisations.public import CompanyProfile, create_registered_organisation


class TicketInvalid(Exception):
    pass


class Duplicate(Exception):
    pass


@dataclass(frozen=True)
class Registered:
    org_id: uuid.UUID
    user_id: uuid.UUID


def register_buyer(
    *, ticket: str, full_name: str, password: str, company: CompanyProfile
) -> Registered:
    """Consume the signup ticket, create the buyer organisation (pending GoXL activation),
    its profile and settings, and the registering user. Any failure rolls everything back,
    including the ticket, so the registrant can correct the form and retry.
    """
    try:
        with tenant_session(org_id=None, org_kind=None) as db:
            contact = consume_signup_ticket(db, ticket)
            if contact is None:
                raise TicketInvalid()
            org_id = create_registered_organisation(db, kind="buyer", profile=company)
            user_id = create_user(
                db, org_id=org_id, full_name=full_name, password=password, verified=contact
            )
            record(
                db,
                org_id=org_id,
                action="organisation.registered",
                actor_user_id=user_id,
                actor_org_id=org_id,
                subject_type="organisation",
                subject_id=str(org_id),
                data={"kind": "buyer", "business_model": company.business_model},
            )
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", "") or ""
        if "gstin" in constraint:
            raise Duplicate("a buyer organisation with this GSTIN is already registered") from exc
        if "email" in constraint or "phone" in constraint:
            raise Duplicate("an account with this email or phone already exists") from exc
        raise
    return Registered(org_id, user_id)
