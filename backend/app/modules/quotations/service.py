"""Quotations and the comparative statement (screens 14b and 15).

A vendor quotes once against an open RFQ it was invited to. The buyer sees every quote on
one statement, ranked by landed rate, and awards one of them. The award is what the
`order` approval ladder approves, and the approved award is what purchase orders (Y11)
turns into a PO - which is the founder's rule that *final approval generates the purchase
order*, kept in one place.

Four founder rules live here:

- **A submitted quote is sealed** (BR-304). There is no edit path and no re-submission. A
  revised rate belongs to a negotiation round, and Negotiation is not built.
- **Ranking is by landed rate** (BR-305), basic plus freight plus other charges, ex-GST.
- **The minimum number of quotations** the company set must be met, or the award carries a
  written justification (BR-307).
- **Awarding anyone but L1 needs a reason** (BR-308), where the company asks for one.

What is deliberately not here: the AI recommendation and its weighting. It needs
`ai_gateway` and vendor performance figures, neither of which exists, and a scoring formula
invented here and labelled AI would be a made-up number inside a financial decision
(BR-905). The statement gives the figures; the person decides.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.money import to_paise
from app.core.principal import OrgKind, Principal
from app.modules.quotations import figures, negotiation, questions, sheet
from app.modules.rfq.public import get as get_rfq
from app.modules.rfq.public import (
    hold_award_or_negotiation,
    in_negotiation,
    invitations_for_vendor,
    rfqs_of_requisition,
)
from app.modules.rfq.public import listing as rfq_listing
from app.modules.vendors.public import approved_companies, party_refs
from app.platform.ai_gateway import public as ai
from app.platform.audit.public import record
from app.platform.organisations.public import sourcing_rules
from app.platform.projects.public import projects_of, sees_every_project
from app.platform.workflow.public import InvalidRequest, start

MODULE = "quotations"
CAPABILITY = "quotations.core"
LADDER = "order"
SUBJECT = "vendor_award"
VIEW_ALL = "quotations.view_all"
AWARD = "quotations.award"
COMPLIANCE = ("compliant", "deviation", "non_compliant")

_QUOTE_COLUMNS = (
    "id, rfq_id, vendor_org_id, status, basic_rate_paise, gst_bp, freight_paise,"
    " other_charges_paise, delivery_days, validity_days, advance_bp, credit_days,"
    " technical_compliance, make_brand, remarks, quantity, basic_value_paise,"
    " landed_value_paise, landed_rate_paise, gst_amount_paise, total_paise, submitted_at"
)

_OUTCOME_STATUS = {"approved": "approved", "rejected": "rejected"}


class NotFound(NotAvailable):
    """A quote or an award on an RFQ this person may not see reports 404, never 403, so
    another project's sourcing cannot be probed by guessing identifiers."""


# -- the reference-rate port ------------------------------------------------------------------
#
# The statement shows the tender, CAPEX and market rate beside each quote. Those live on
# Savitri's material and service project lines. This module never reads her tables: the
# composition root wires this port, the same arrangement as the project directory. Where
# nothing answers it, the rates come back as None and the statement says so.


class ReferenceRates(Protocol):
    def __call__(
        self, db: Session, actor: Principal, rfq: dict[str, Any]
    ) -> dict[str, int | None]: ...


_reference_rates: ReferenceRates | None = None


def register_reference_rates(fn: ReferenceRates) -> None:
    global _reference_rates
    _reference_rates = fn


def unregister_reference_rates() -> None:
    global _reference_rates
    _reference_rates = None


def reference_rates_available() -> bool:
    return _reference_rates is not None


class PurchaseChecks(Protocol):
    """What buying this from this vendor at this rate would break in the company's own rules
    (`breaks`), and what to remember when buying it (`notes`)."""

    def __call__(
        self, db: Session, actor: Principal, *, rfq: dict[str, Any], vendor: str, rate_paise: int
    ) -> dict[str, list[str]]: ...


_purchase_checks: PurchaseChecks | None = None


def register_purchase_checks(fn: PurchaseChecks) -> None:
    global _purchase_checks
    _purchase_checks = fn


def _exceptions(
    db: Session,
    actor: Principal,
    rfq: dict[str, Any],
    vendor: str,
    rate_paise: int,
    references: dict[str, int | None],
) -> dict[str, list[str]]:
    """Why an award at this rate needs a written reason: above the project's limit, or against
    a rule of the company. The approvers see both."""
    found: dict[str, list[str]] = {"breaks": [], "notes": []}
    limit = references["capex_rate_paise"]
    if limit is not None and rate_paise > limit:
        over = (rate_paise - limit) * 100 / limit if limit else 100
        found["breaks"].append(
            f"{over:.1f}% above the most the project can pay and keep its margin"
        )
    if _purchase_checks is not None:
        more = _purchase_checks(db, actor, rfq=rfq, vendor=vendor, rate_paise=rate_paise)
        found["breaks"] += more["breaks"]
        found["notes"] += more["notes"]
    return found


def _references(db: Session, actor: Principal, rfq: dict[str, Any]) -> dict[str, int | None]:
    if _reference_rates is None:
        return {"tender_rate_paise": None, "capex_rate_paise": None, "market_rate_paise": None}
    found = _reference_rates(db, actor, rfq)
    return {
        "tender_rate_paise": found.get("tender_rate_paise"),
        "capex_rate_paise": found.get("capex_rate_paise"),
        "market_rate_paise": found.get("market_rate_paise"),
    }


# -- the vendor's side ------------------------------------------------------------------------


def submit(
    db: Session,
    actor: Principal,
    rfq_id: uuid.UUID,
    *,
    basic_rate_paise: int,
    gst_bp: int,
    delivery_days: int,
    validity_days: int,
    technical_compliance: str,
    freight_paise: int = 0,
    other_charges_paise: int = 0,
    advance_bp: int = 0,
    credit_days: int = 0,
    make_brand: str | None = None,
    remarks: str | None = None,
) -> dict[str, Any]:
    """A vendor's one quote against an open RFQ.

    The vendor decides the commercial terms and nothing else. Whose RFQ this is, what
    quantity it is for, whether this vendor was invited and whether the RFQ is still open
    are all settled in the database function, from the RFQ itself, because the vendor is a
    different tenant and must not be trusted to supply any of them.

    Eligibility is re-checked here, not only at invitation: a vendor suspended between
    being invited and quoting must not get a quote onto the statement (contract X1).
    """
    if actor.org_kind is not OrgKind.VENDOR:
        raise Forbidden()
    if technical_compliance not in COMPLIANCE:
        raise Conflict(f"technical compliance is one of {', '.join(COMPLIANCE)}")

    # Ask RFQ Management, through its own vendor function, what this vendor was invited
    # to. Whose RFQ it is and what quantity it is for come from there - never from the
    # request body, and never by reading the `rfqs` table, which this module does not own.
    invitation = next((i for i in invitations_for_vendor(db) if str(i["id"]) == str(rfq_id)), None)
    if invitation is None:
        raise NotFound()
    if invitation["status"] != "open":
        raise Conflict("this RFQ is not open for quotes")

    buyer_org = uuid.UUID(str(invitation["company_org_id"]))
    quantity = Decimal(str(invitation["quantity"]))
    # Asked again at submission, not only at invitation: a vendor whose relationship was
    # suspended after the RFQ went out must not get a quote onto the statement (contract
    # X1). This is the vendor-side read of the same relationship - `is_eligible` asks from
    # the buyer's side and cannot be answered in a vendor tenant session.
    if buyer_org not in approved_companies(db):
        raise NotFound()

    if db.scalar(text("SELECT 1 FROM quotations_for_vendor() WHERE rfq_id = :r"), {"r": rfq_id}):
        raise Conflict("this RFQ already has your quote; a revision needs a negotiation round")

    computed = figures.compute(
        quantity=quantity,
        basic_rate_paise=basic_rate_paise,
        gst_bp=gst_bp,
        freight_paise=freight_paise,
        other_charges_paise=other_charges_paise,
    )
    quote_id = uuid.uuid4()
    db.execute(
        text(
            "SELECT quotation_submit("
            " :id, :org, :rfq, :quantity, :rate, :gst, :freight, :other, :delivery,"
            " :validity, :advance, :credit, :compliance, :make, :remarks, :basic,"
            " :landed, :landed_rate, :gst_amount, :total)"
        ),
        {
            "id": quote_id,
            "org": buyer_org,
            "rfq": rfq_id,
            "quantity": quantity,
            "rate": basic_rate_paise,
            "gst": gst_bp,
            "freight": freight_paise,
            "other": other_charges_paise,
            "delivery": delivery_days,
            "validity": validity_days,
            "advance": advance_bp,
            "credit": credit_days,
            "compliance": technical_compliance,
            "make": make_brand,
            "remarks": remarks,
            "basic": computed.basic_value_paise,
            "landed": computed.landed_value_paise,
            "landed_rate": computed.landed_rate_paise,
            "gst_amount": computed.gst_amount_paise,
            "total": computed.total_paise,
        },
    )

    # `quotations.quote_submitted` is published by `quotation_submit` itself, not here: the
    # event belongs to the *buying* company, and the outbox accepts only a row whose org is
    # the session's own, so a vendor's session cannot write one. The SQL function can,
    # through `outbox_publish_on_behalf` (core migration 0003), and it publishes in the same
    # transaction as the quotation. Its payload carries no commercial terms - BR-304 seals
    # those until the deadline, and a consumer knows nothing about deadlines.
    # Nothing consumes the event yet: who should be told that a quote has arrived, and
    # whether the vendor may be named before the deadline, is an open question (O-8).

    return {
        "id": str(quote_id),
        "rfq_id": str(rfq_id),
        "basic_value_paise": computed.basic_value_paise,
        "landed_value_paise": computed.landed_value_paise,
        "landed_rate_paise": computed.landed_rate_paise,
        "gst_amount_paise": computed.gst_amount_paise,
        "total_paise": computed.total_paise,
    }


def submit_package(
    db: Session,
    actor: Principal,
    lines: list[dict[str, Any]],
    *,
    freight_paise: int = 0,
    other_charges_paise: int = 0,
    **terms: Any,
) -> list[dict[str, Any]]:
    """One vendor's rates for RFQs sent out together, on one form with the same terms. What
    it cannot supply is left out. Freight and other charges are for all of them, and each
    RFQ carries its share by value, so that the landed rates can be compared."""
    asked = {str(i["id"]): i for i in invitations_for_vendor(db)}
    invited = [asked.get(str(line["rfq_id"])) for line in lines]
    if None in invited:
        raise NotFound()
    if len({str(line["rfq_id"]) for line in lines}) != len(lines):
        raise Conflict("an item is there twice")
    packages = {i["package_id"] for i in invited if i}
    if len(packages) != 1 or None in packages:
        raise Conflict("only items that were asked for together are quoted together")
    worth = [
        int(line["basic_rate_paise"]) * Decimal(str(i["quantity"]))
        for line, i in zip(lines, invited, strict=True)
        if i
    ]
    freight, other = _shared(freight_paise, worth), _shared(other_charges_paise, worth)
    return [
        submit(db, actor, freight_paise=freight[n], other_charges_paise=other[n], **terms, **line)
        for n, line in enumerate(lines)
    ]


def _shared(total: int, worth: list[Decimal]) -> list[int]:
    """An amount shared out by value, adding up exactly; the last one takes what is left."""
    whole, given, out = sum(worth, Decimal(0)), 0, []
    reached = Decimal(0)
    for n, part in enumerate(worth, 1):
        reached += part if whole else Decimal(1)
        upto = to_paise(Decimal(total) * reached / (whole or Decimal(len(worth))))
        out.append((total if n == len(worth) else upto) - given)
        given = upto
    return out


def quotes_for_vendor(db: Session) -> list[dict[str, Any]]:
    """Vendor tenant context only: this vendor's own quotes, across the companies it works
    with. No other vendor's quote is ever returned."""
    rows = db.execute(text("SELECT * FROM quotations_for_vendor()")).mappings()
    return [dict(r) for r in rows]


# -- the buyer's side -------------------------------------------------------------------------


def _sees_all(db: Session, actor: Principal) -> bool:
    return VIEW_ALL in actor.permissions or sees_every_project(db, actor)


def _rfq_or_refuse(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    if actor.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    try:
        rfq = get_rfq(db, actor, rfq_id)
    except NotAvailable as exc:
        raise NotFound() from exc
    project_id = uuid.UUID(str(rfq["project_id"]))
    if not _sees_all(db, actor) and project_id not in set(projects_of(db, actor.user_id)):
        raise NotFound()
    return rfq


def _quotes(db: Session, rfq_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text(f"SELECT {_QUOTE_COLUMNS} FROM quotations WHERE rfq_id = :r"),  # noqa: S608
        {"r": rfq_id},
    ).mappings()
    return [dict(r) for r in rows]


def _negotiated(db: Session, rfq_id: uuid.UUID, quotes: list[dict[str, Any]]) -> bool:
    """BR-313: refresh the quotes with the rates a finalised negotiation settled.

    Every row gains `negotiated`, true or false, because a statement that silently mixes
    negotiated and submitted rates is unreadable: the figure changed and nothing on the
    page says why. A vendor who was not shortlisted keeps the rate they quoted - nothing
    was negotiated with them, and that is a fact about their offer, not a gap.

    The rates are taken as Negotiation settled them and are not re-derived here; what
    follows from a rate - the values, the GST, the total - is recomputed so the row adds
    up. Returns whether anything was refreshed at all.
    """
    result = negotiation.negotiated(db, rfq_id)
    rates = (result or {}).get("rates") or {}
    for quote in quotes:
        agreed = rates.get(str(quote["vendor_org_id"]))
        quote["negotiated"] = agreed is not None
        if agreed is None:
            continue
        quantity = Decimal(str(quote["quantity"]))
        landed_rate = int(agreed["landed_rate_paise"])
        landed_value = to_paise(Decimal(landed_rate) * quantity)
        gst_amount = to_paise(Decimal(landed_value) * Decimal(int(quote["gst_bp"])) / figures.BP)
        quote["basic_rate_paise"] = int(agreed["basic_rate_paise"])
        quote["basic_value_paise"] = to_paise(Decimal(agreed["basic_rate_paise"]) * quantity)
        quote["landed_rate_paise"] = landed_rate
        quote["landed_value_paise"] = landed_value
        quote["gst_amount_paise"] = gst_amount
        quote["total_paise"] = landed_value + gst_amount
    return bool(rates)


def _expired(quote: dict[str, Any], today: dt.date) -> bool:
    """Whether the quote has outlived its validity, reported as a fact.

    What should happen then - refuse the award, warn, ask the vendor to reconfirm - is an
    open founder question (`business-rules.md`, missing rules). Nothing here acts on it.
    """
    submitted: dt.datetime = quote["submitted_at"]
    return submitted.date() + dt.timedelta(days=int(quote["validity_days"])) < today


def advice(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    """What to weigh in the statement, in words by AI. Vendors go out by rank, not by name,
    and nothing is chosen: the ranking and the award stay with the rules and the person."""
    found = comparison(db, actor, rfq_id)
    if not found["quotes"]:
        raise Conflict("no vendor has quoted yet, so there is nothing to compare")
    quotes = sorted(found["quotes"], key=lambda q: q["rank"] or 999)
    keep = {**found, "quotes": [{k: v for k, v in q.items() if k != "remarks"} for q in quotes]}
    keep.pop("award", None)
    return ai.explain(
        db,
        capability="comparison.advise.v1",
        org_id=actor.org_id,
        user_id=actor.user_id,
        data=keep,
        rfq_id=str(rfq_id),
    )


def to_compare(db: Session, actor: Principal) -> list[dict[str, Any]]:
    keep = (
        "id",
        "number",
        "description",
        "project_id",
        "quotation_deadline",
        "status",
        "package_id",
    )
    rows = [
        {k: r[k] for k in keep} for r in rfq_listing(db, actor) if r["status"] in ("open", "closed")
    ]
    counts = quote_counts(db, [uuid.UUID(str(r["id"])) for r in rows])
    return [{**r, "quotes": counts.get(str(r["id"]), 0)} for r in rows]


def comparison(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    """The comparative statement: every quote, its rank, its flags, and the counts.

    Figures are read back as they were stored at submission, never recomputed, so a
    statement someone approved reads the same afterwards.
    """
    rfq = _rfq_or_refuse(db, actor, rfq_id)
    references = _references(db, actor, rfq)
    today = dt.date.today()
    quotes = _quotes(db, rfq_id)
    refreshed = _negotiated(db, rfq_id, quotes)
    # Ranked after the refresh, never before: L1 is the lowest rate the company can
    # actually buy at, which after a negotiation is the negotiated one (BR-305, BR-313).
    rows = figures.ranked(quotes)

    tender = references["tender_rate_paise"]
    capex = references["capex_rate_paise"]
    vendors = {uuid.UUID(str(r["vendor_org_id"])) for r in rows}
    parties = party_refs(db, actor.org_id, list(vendors))
    for row in rows:
        rate = int(row["landed_rate_paise"])
        party = parties.get(uuid.UUID(str(row["vendor_org_id"])))
        row["exceptions"] = _exceptions(
            db, actor, rfq, party.name if party else "", rate, references
        )
        above = []
        if tender is not None and rate > tender:
            above.append("tender")
        if capex is not None and rate > capex:
            above.append("capex")
        row["above_reference"] = above  # BR-306
        row["expired"] = _expired(row, today)
        row["quantity"] = str(row["quantity"])

    live = [r for r in rows if r["status"] == "submitted"]
    counts: dict[str, Any] = {
        "quotes": len(live),
        "lowest_landed_rate_paise": None,
        "highest_landed_rate_paise": None,
        "spread_over_l1_bp": None,
        "average_landed_rate_paise": None,
        "saving_against_tender_paise": None,
    }
    if live:
        rates = [int(r["landed_rate_paise"]) for r in live]
        lowest, highest = min(rates), max(rates)
        counts["lowest_landed_rate_paise"] = lowest
        counts["highest_landed_rate_paise"] = highest
        counts["spread_over_l1_bp"] = figures.spread_bp(highest, lowest)
        counts["average_landed_rate_paise"] = sum(rates) // len(rates)
        if tender is not None:
            quantity = Decimal(str(rfq["quantity"]))
            counts["saving_against_tender_paise"] = figures.saving_against_tender_paise(
                tender_rate_paise=tender, landed_rate_paise=lowest, quantity=quantity
            )

    missing = [name for name, value in references.items() if value is None]
    rules = sourcing_rules(db, actor.org_id)
    return {
        "rfq": {
            "id": str(rfq["id"]),
            "number": rfq["number"],
            "description": rfq["description"],
            "uom": rfq["uom"],
            "quantity": str(rfq["quantity"]),
            "status": rfq["status"],
            "package_id": rfq["package_id"],
            "project_id": str(rfq["project_id"]),
            "bulk": rfq["bulk"] is not None,
        },
        "quotes": rows,
        "counts": counts,
        # BR-313: true when a finalised negotiation refreshed one or more of these rates.
        # Each quote carries its own `negotiated` flag, because a statement can mix a
        # negotiated rate with the rate a vendor who was not shortlisted quoted.
        "negotiated": refreshed,
        "references": references,
        "not_available": missing,
        "minimum_quotations": rules.min_quotations,
        "non_l1_reason_required": rules.non_l1_reason_required,
        "award": _award_row(db, rfq_id),
        "questions": questions.asked(db, rfq_id),
        # The AI recommendation needs `ai_gateway` and vendor performance figures; neither
        # exists, and this module will not invent a score (BR-905).
        "recommendation": None,
    }


def package(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    """Every item that went out with this RFQ beside every vendor: its rate for each, whose
    is the lowest, and what each vendor asks for all that it quoted."""
    rfq = _rfq_or_refuse(db, actor, rfq_id)
    together = [uuid.UUID(r["id"]) for r in rfq["package"]] or [rfq_id]
    items = [comparison(db, actor, r) for r in together]
    vendors: dict[str, dict[str, Any]] = {}
    for item in items:
        for quote in item["quotes"]:
            if quote["status"] != "submitted":
                continue
            row = vendors.setdefault(
                str(quote["vendor_org_id"]), {"items": 0, "landed_value_paise": 0, "lowest": 0}
            )
            row["items"] += 1
            row["landed_value_paise"] += int(quote["landed_value_paise"])
            row["lowest"] += quote["rank"] == 1
    lowest = [q for item in items for q in item["quotes"] if q["rank"] == 1]
    return {
        "items": items,
        "vendors": sorted(
            ({"vendor_org_id": v, **row} for v, row in vendors.items()),
            key=lambda r: (-r["items"], r["landed_value_paise"]),
        ),
        # Each item from whoever is cheapest for it.
        "lowest_value_paise": sum(int(q["landed_value_paise"]) for q in lowest),
    }


def statement_sheet(db: Session, actor: Principal, rfq_id: uuid.UUID) -> tuple[str, bytes]:
    """The statement as an Excel file, with everything that went out with this RFQ."""
    items = package(db, actor, rfq_id)["items"]
    vendors = {uuid.UUID(str(q["vendor_org_id"])) for c in items for q in c["quotes"]}
    names = {str(k): v.name for k, v in party_refs(db, actor.org_id, list(vendors)).items()}
    number = next(c["rfq"]["number"] for c in items if c["rfq"]["id"] == str(rfq_id))
    return f"comparison-{number}.xlsx", sheet.workbook(items, names)


def ask_vendor(
    db: Session, actor: Principal, rfq_id: uuid.UUID, quotation_id: uuid.UUID, question: str
) -> dict[str, Any]:
    return questions.ask(db, actor, _rfq_or_refuse(db, actor, rfq_id), quotation_id, question)


def quote_counts(db: Session, rfq_ids: list[uuid.UUID]) -> dict[str, int]:
    """How many live quotes each RFQ has, for the RFQ queue's counts."""
    if not rfq_ids:
        return {}
    rows = db.execute(
        text(
            "SELECT rfq_id, count(*) AS n FROM quotations"
            " WHERE rfq_id = ANY(:ids) AND status = 'submitted' GROUP BY rfq_id"
        ),
        {"ids": rfq_ids},
    ).mappings()
    return {str(r["rfq_id"]): int(r["n"]) for r in rows}


def quoted_vendors(db: Session, rfq_ids: list[uuid.UUID]) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Which vendors have a live quote on which of these RFQs."""
    rows = db.execute(
        text(
            "SELECT rfq_id, vendor_org_id FROM quotations"
            " WHERE rfq_id = ANY(:ids) AND status = 'submitted'"
        ),
        {"ids": rfq_ids},
    )
    return {(r.rfq_id, r.vendor_org_id) for r in rows}


# -- the award --------------------------------------------------------------------------------


def _award_row(db: Session, rfq_id: uuid.UUID) -> dict[str, Any] | None:
    row = (
        db.execute(
            text(
                "SELECT id, rfq_id, quotation_id, awarded_rank, quotes_compared, reason,"
                " below_min_quotes_reason, exception, status, approval_id, decided_by, decided_at,"
                " settled_at, coalesce(package_approval_id, approval_id) AS approval_request_id"
                " FROM quotation_awards WHERE rfq_id = :r"
            ),
            {"r": rfq_id},
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


@dataclass(frozen=True)
class Choice:
    """One RFQ with the quote chosen on it, after the founder's award rules."""

    rfq: dict[str, Any]
    quote: dict[str, Any]
    compared: int
    warning: str | None


def _choose(
    db: Session,
    actor: Principal,
    rfq_id: uuid.UUID,
    quotation_id: uuid.UUID,
    *,
    reason: str | None,
    below_min_quotes_reason: str | None,
    exception_reason: str | None,
) -> Choice:
    """This is where the founder's three award rules are enforced together, because they only
    make sense together: you cannot tell whether a reason is needed without knowing the
    rank, and you cannot know the rank without the whole statement."""
    rfq = _rfq_or_refuse(db, actor, rfq_id)
    if AWARD not in actor.permissions:
        raise Forbidden()

    hold_award_or_negotiation(db, rfq_id)  # a proposal clicked at the same moment waits
    if in_negotiation(db, rfq_id):
        # BR-313: the award is made at the negotiated rate, so not while vendors still bid.
        raise Conflict(
            "this RFQ is being negotiated; finalise or cancel the negotiation before the award"
        )
    existing = _award_row(db, rfq_id)
    if existing and existing["status"] in ("pending_approval", "approved"):
        raise Conflict(f"this RFQ already has an award that is {existing['status']}")
    requisition_id = rfq["requisition_id"]  # a bulk RFQ has none
    if requisition_id and standing_awards(
        db, rfqs_of_requisition(db, uuid.UUID(str(requisition_id)))
    ):
        raise Conflict("this requisition is already awarded on another RFQ")

    quotes = _quotes(db, rfq_id)
    _negotiated(db, rfq_id, quotes)  # BR-313: award at the rate the negotiation settled
    rows = figures.ranked(quotes)
    chosen = next((r for r in rows if str(r["id"]) == str(quotation_id)), None)
    if chosen is None:
        raise NotFound()
    if chosen["status"] != "submitted":
        raise Conflict("a withdrawn quote cannot be awarded")
    vendor_id = uuid.UUID(str(chosen["vendor_org_id"]))
    vendor = party_refs(db, actor.org_id, [vendor_id]).get(vendor_id)
    if vendor is None or vendor.status != "approved":
        # Founder, PO-3: nothing may be issued to a vendor who is not approved, so the
        # approvers are not asked about one.
        raise Conflict(
            "this vendor is not approved by your company at the moment, so it cannot be"
            " awarded; choose another vendor"
        )

    live = [r for r in rows if r["status"] == "submitted"]
    rules = sourcing_rules(db, actor.org_id)
    minimum = rules.min_quotations
    if len(live) < minimum and not (below_min_quotes_reason or "").strip():
        raise Conflict(
            f"this company compares at least {minimum} quotations before an award;"
            f" there are {len(live)}, so a written justification is needed"
        )
    if chosen["rank"] != 1 and rules.non_l1_reason_required and not (reason or "").strip():
        raise Conflict("awarding anyone other than L1 needs a reason")
    breaks = _exceptions(
        db,
        actor,
        rfq,
        vendor.name,
        int(chosen["landed_rate_paise"]),
        _references(db, actor, rfq),
    )["breaks"]
    why = (exception_reason or "").strip()
    if breaks and not why:
        raise Conflict(f"this award needs a written reason: {'; '.join(breaks)}")
    warning = f"{'. '.join(breaks)}. Reason given: {why}" if breaks else None

    return Choice(rfq, chosen, len(live), warning)


def award(
    db: Session,
    actor: Principal,
    rfq_id: uuid.UUID,
    quotation_id: uuid.UUID,
    *,
    reason: str | None = None,
    below_min_quotes_reason: str | None = None,
    exception_reason: str | None = None,
) -> dict[str, Any]:
    """Choose the vendor and send the award for approval."""
    reasons = {
        "reason": reason,
        "below_min_quotes_reason": below_min_quotes_reason,
        "exception_reason": exception_reason,
    }
    choice = _choose(db, actor, rfq_id, quotation_id, **reasons)
    _send_for_approval(db, actor, [choice], reasons)
    return _award_row(db, rfq_id) or {}


def award_package(
    db: Session,
    actor: Principal,
    picks: dict[uuid.UUID, uuid.UUID],
    *,
    reason: str | None = None,
    below_min_quotes_reason: str | None = None,
    exception_reason: str | None = None,
) -> list[dict[str, Any]]:
    """Choose a quote on each of several RFQs that went out together, and send the lot for
    approval as one request worth all of it. Each becomes an order of its own. The vendors
    may differ, and what is left out can be awarded later."""
    reasons = {
        "reason": reason,
        "below_min_quotes_reason": below_min_quotes_reason,
        "exception_reason": exception_reason,
    }
    choices = []
    for rfq_id, quotation_id in picks.items():
        try:
            choices.append(_choose(db, actor, rfq_id, quotation_id, **reasons))
        except Conflict as exc:
            number = _rfq_or_refuse(db, actor, rfq_id)["number"]
            raise Conflict(f"{number}: {exc}") from exc
    packages = {c.rfq["package_id"] for c in choices}
    if len(packages) != 1 or None in packages:
        raise Conflict("only RFQs that were sent out together can be awarded together")
    _send_for_approval(db, actor, choices, reasons)
    return [_award_row(db, rfq_id) or {} for rfq_id in picks]


def _send_for_approval(
    db: Session, actor: Principal, choices: list[Choice], reasons: dict[str, str | None]
) -> None:
    first = choices[0].rfq
    several = len(choices) > 1
    warnings = [
        f"{c.rfq['description']}: {c.warning}" if several else c.warning
        for c in choices
        if c.warning
    ]
    more = f" and {len(choices) - 1} more" if several else ""
    try:
        request = start(
            db,
            actor,
            ladder=LADDER,
            owner_module=MODULE,
            subject_type=SUBJECT,
            subject_id=str(first["id"]),
            amount_paise=sum(int(c.quote["landed_value_paise"]) for c in choices),
            project_id=uuid.UUID(str(first["project_id"])),
            title=f"{first['number']} — {first['description']}{more}",
            warning=" ".join(warnings) or None,
        )
    except InvalidRequest as exc:
        raise Conflict(str(exc)) from exc
    for choice in choices:
        _store_award(db, actor, choice, request, reasons, together=several)


def _store_award(
    db: Session,
    actor: Principal,
    choice: Choice,
    request: dict[str, Any],
    reasons: dict[str, str | None],
    *,
    together: bool,
) -> None:
    rfq, chosen = choice.rfq, choice.quote
    rfq_id, quotation_id = uuid.UUID(str(rfq["id"])), uuid.UUID(str(chosen["id"]))
    reason = reasons["reason"]
    request_id = uuid.UUID(str(request["id"]))
    decided = str(request.get("status")) in ("approved", "rejected")
    status = str(request["status"]) if decided else "pending_approval"
    award_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO quotation_awards (id, org_id, rfq_id, quotation_id, awarded_rank,"
            " quotes_compared, reason, below_min_quotes_reason, exception, status, approval_id,"
            " package_approval_id, decided_by, settled_at)"
            " VALUES (:id, :org, :rfq, :q, :rank, :compared, :reason, :below, :exc, :status, :a,"
            " :package, :by, CASE WHEN :decided THEN now() ELSE NULL END)"
            " ON CONFLICT (rfq_id) DO UPDATE SET quotation_id = EXCLUDED.quotation_id,"
            " awarded_rank = EXCLUDED.awarded_rank, quotes_compared = EXCLUDED.quotes_compared,"
            " reason = EXCLUDED.reason,"
            " below_min_quotes_reason = EXCLUDED.below_min_quotes_reason,"
            " exception = EXCLUDED.exception,"
            " status = EXCLUDED.status, approval_id = EXCLUDED.approval_id,"
            " package_approval_id = EXCLUDED.package_approval_id,"
            " decided_by = EXCLUDED.decided_by, decided_at = now(),"
            " settled_at = EXCLUDED.settled_at"
        ),
        {
            "id": award_id,
            "org": actor.org_id,
            "rfq": rfq_id,
            "q": quotation_id,
            "rank": int(chosen["rank"]),
            "compared": choice.compared,
            "reason": reason,
            "below": reasons["below_min_quotes_reason"],
            "exc": choice.warning,
            "status": status,
            # Orders are made by this one, so each award has its own even where the approvers
            # decided on several at once.
            "a": uuid.uuid5(request_id, str(rfq_id)) if together else request_id,
            "package": request_id if together else None,
            "by": actor.user_id,
            "decided": decided,
        },
    )
    record(
        db,
        org_id=actor.org_id,
        action="quotations.awarded",
        actor_user_id=actor.user_id,
        subject_type=SUBJECT,
        subject_id=str(rfq_id),
        data={
            "ref": rfq["number"],
            "note": f"L{int(chosen['rank'])} of {choice.compared} quotes chosen",
            "quotation_id": str(quotation_id),
            "rank": int(chosen["rank"]),
            "quotes_compared": choice.compared,
            "reason_given": bool((reason or "").strip()),
        },
    )
    publish(
        db,
        module=MODULE,
        org_id=actor.org_id,
        event_type="quotations.award_recorded",
        version=1,
        payload={
            "rfq_id": str(rfq_id),
            "quotation_id": str(quotation_id),
            "vendor_org_id": str(chosen["vendor_org_id"]),
            "awarded_rank": int(chosen["rank"]),
            "landed_value_paise": int(chosen["landed_value_paise"]),
            "approval_request_id": str(request_id),
        },
    )


def award_of(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any] | None:
    _rfq_or_refuse(db, actor, rfq_id)
    return _award_row(db, rfq_id)


def approved_award(db: Session, approval_id: uuid.UUID) -> dict[str, Any] | None:
    """Everything purchase orders needs to raise the PO, for an award that was approved.

    Y11 is woken by `workflow.approval_decided` on the `order` ladder and calls this. It
    gets the commercial terms as the vendor quoted them - or, where a negotiation was
    finalised on this RFQ, as the negotiation settled them (BR-313) - so the purchase
    order is made from the offer that was actually approved and not from anything
    re-entered by hand.
    """
    row = (
        db.execute(
            text(
                "SELECT a.id AS award_id, a.rfq_id, a.quotation_id, a.awarded_rank,"
                " a.status, a.decided_by, a.decided_at,"
                " q.vendor_org_id, q.basic_rate_paise, q.gst_bp, q.freight_paise,"
                " q.other_charges_paise, q.delivery_days, q.validity_days, q.advance_bp,"
                " q.credit_days, q.make_brand, q.quantity, q.basic_value_paise,"
                " q.landed_value_paise, q.landed_rate_paise, q.gst_amount_paise, q.total_paise"
                " FROM quotation_awards a JOIN quotations q ON q.id = a.quotation_id"
                " WHERE a.approval_id = :a AND a.status = 'approved'"
            ),
            {"a": approval_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    out = dict(row)
    # BR-313 again, and this is the one that reaches the vendor: the purchase order must
    # carry the rate the negotiation settled, not the rate first quoted.
    _negotiated(db, uuid.UUID(str(out["rfq_id"])), [out])
    out["quantity"] = str(out["quantity"])
    return out


def apply_decision(db: Session, *, request_id: uuid.UUID, outcome: str) -> bool:
    """Settle the award this approval was about. Called by the relay handler, and safe to
    call twice: a decision already applied changes nothing, and an award withdrawn since
    (its order was cancelled or could not be issued) stays withdrawn."""
    status = _OUTCOME_STATUS.get(outcome)
    if status is None:
        return False
    moved = db.scalar(
        text(
            "UPDATE quotation_awards SET status = :s, settled_at = now()"
            " WHERE (approval_id = :a OR package_approval_id = :a)"
            " AND status <> :s AND status <> 'withdrawn' RETURNING id"
        ),
        {"s": status, "a": request_id},
    )
    return moved is not None


def awards_approved_by(db: Session, request_id: uuid.UUID) -> list[uuid.UUID]:
    """The awards one approval decided, each by its own `approval_id`. Usually that is the
    approval itself; awards sent for approval together have one each."""
    rows = db.scalars(
        text(
            "SELECT a.approval_id FROM quotation_awards a JOIN quotations q"
            " ON q.id = a.quotation_id WHERE a.approval_id = :a OR a.package_approval_id = :a"
            " ORDER BY q.submitted_at, a.rfq_id"
        ),
        {"a": request_id},
    )
    return [uuid.UUID(str(i)) for i in rows]


def approval_request_of(db: Session, approval_id: uuid.UUID) -> uuid.UUID:
    """The approval the approvers saw, for an award known by its own `approval_id`."""
    found = db.scalar(
        text("SELECT package_approval_id FROM quotation_awards WHERE approval_id = :a"),
        {"a": approval_id},
    )
    return uuid.UUID(str(found)) if found else approval_id


def standing_awards(db: Session, rfq_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Which of these RFQs have an award that is waiting for approval or approved. An RFQ
    with one is already buying what its requisition asked for."""
    if not rfq_ids:
        return set()
    rows = db.scalars(
        text(
            "SELECT rfq_id FROM quotation_awards WHERE rfq_id = ANY(CAST(:ids AS uuid[]))"
            " AND status IN ('pending_approval', 'approved')"
        ),
        {"ids": [str(i) for i in rfq_ids]},
    )
    return {uuid.UUID(str(i)) for i in rows}


def award_statuses(db: Session, rfq_ids: list[uuid.UUID]) -> dict[str, str]:
    """RFQ id -> `pending_approval` or `approved`, for those with an award that stands."""
    if not rfq_ids:
        return {}
    rows = db.execute(
        text(
            "SELECT rfq_id, status FROM quotation_awards"
            " WHERE rfq_id = ANY(CAST(:ids AS uuid[]))"
            " AND status IN ('pending_approval', 'approved')"
        ),
        {"ids": [str(i) for i in rfq_ids]},
    ).all()
    return {str(r.rfq_id): str(r.status) for r in rows}


def withdraw_award(
    db: Session, *, org_id: uuid.UUID, approval_id: uuid.UUID, by: uuid.UUID, reason: str
) -> bool:
    """The order this award led to was cancelled, or could not be issued. The award no
    longer stands: the RFQ can be awarded to another vendor, or closed and sent out again."""
    rfq_id = db.scalar(
        text(
            "UPDATE quotation_awards SET status = 'withdrawn', settled_at = now()"
            " WHERE approval_id = :a AND status = 'approved' RETURNING rfq_id"
        ),
        {"a": approval_id},
    )
    if rfq_id is None:
        return False
    record(
        db,
        org_id=org_id,
        action="quotations.award_withdrawn",
        actor_user_id=by,
        subject_type=SUBJECT,
        subject_id=str(rfq_id),
        data={"approval_id": str(approval_id), "reason": reason[:500]},
    )
    return True
