"""Negotiation & Reverse Auction (screen 16).

The flow, as the screen specification and the prototype have it:

1. **Propose** a shortlist of at least two quoting vendors on an RFQ (BR-310). The
   suggestion pre-selects technically compliant vendors within 8 % of L1 (prototype).
2. **Approve** it: Engineering gives the technical OK, Procurement the commercial OK, and
   they are two different people (as every two-step approval in the suite, W5). On the
   Simple rule preset both are skipped, as in the prototype's "Simple flow".
3. **Rounds**, one at a time (BR-312): a sealed re-quote or a reverse auction, a deadline
   of 1, 24, 48 or 72 hours, the vendors invited (at least two) and an internal target that
   no vendor ever sees (BR-311). A vendor's revised rate must be lower than its current one
   (prototype), by at least the company's minimum drop (default 0). In an auction a vendor
   sees only its own rank. A round closes at its deadline, or earlier by hand.
4. **Finalise**: the vendor, the final rate (its latest offer unless a lower one is typed
   in), the reduction from its first offer, and remarks. The negotiated rates are published
   (`negotiation.finalised`, `public.negotiated_rates`) so the comparison can be redone with
   them (BR-313) - that part is Quotations' (Ayush). Nothing is awarded here (BR-309).

Rates are ranked on the **landed** rate (BR-305): every revised basic rate is costed with the
vendor's own first-offer freight and other charges, in the database, so a vendor cannot
send a landed rate of its own.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import remembered, set_tenant_context
from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.events import publish
from app.core.money import to_paise
from app.core.principal import OrgKind, Principal
from app.modules.quotations.public import comparison
from app.modules.rfq.public import get as get_rfq
from app.modules.rfq.public import hold_award_or_negotiation
from app.modules.rfq.public import listing as rfq_listing
from app.modules.vendors.public import companies_of_vendor, party_refs
from app.platform.audit.public import record
from app.platform.entitlements.public import is_available
from app.platform.notifications.public import register_finished_reader
from app.platform.organisations.public import rule_preset

MODULE = "negotiation"
CAPABILITY = "negotiation.core"
VIEW = "negotiation.view"
PROPOSE = "negotiation.propose"
TECHNICAL = "negotiation.approve_technical"
COMMERCIAL = "negotiation.approve_commercial"
RUN = "negotiation.run"
SETTINGS = "negotiation.settings"
SHORTLIST_ALERT = "negotiation_shortlist_proposed"  # how the alert's key begins

DEADLINE_HOURS = (1, 24, 48, 72)  # the prototype's choices
KINDS = ("sealed", "auction")
SUGGEST_WITHIN_BP = 800  # prototype: compliant and less than 8 % above L1
LIVE_AWARD = ("pending_approval", "approved")
MIN_SHORTLIST = 2  # BR-310, and a round invites at least two (prototype)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _bp(part: int, whole: int) -> int | None:
    if not whole:
        return None
    return int((Decimal(part) * 10000 / Decimal(whole)).quantize(Decimal(1)))


def landed_rate(basic_rate_paise: int, quantity: Decimal, freight: int, other: int) -> int:
    """The same arithmetic as a quote (quotations.figures) and as the database's bid
    function: basic x quantity, plus freight and other charges, per unit."""
    basic_value = to_paise(Decimal(basic_rate_paise) * quantity)
    return to_paise(Decimal(basic_value + freight + other) / quantity)


# -- reading ---------------------------------------------------------------------------------


def _row(db: Session, negotiation_id: uuid.UUID) -> Any:
    row = db.execute(
        text("SELECT * FROM negotiations WHERE id = :i"), {"i": negotiation_id}
    ).first()
    if row is None:
        raise NotAvailable()
    return row


def _visible(db: Session, actor: Principal, negotiation_id: uuid.UUID) -> Any:
    """The negotiation, if this person may see its RFQ (project scope), else 404."""
    row = _row(db, negotiation_id)
    get_rfq(db, actor, row.rfq_id)  # raises NotAvailable outside the person's projects
    return row


# One fixed query per table for the rows of many negotiations at once.
_LOAD_SQL = {
    "vendors": "SELECT * FROM negotiation_vendors WHERE negotiation_id = ANY(CAST(:n AS uuid[]))"
    " ORDER BY first_landed_rate_paise, vendor_org_id",
    "rounds": "SELECT * FROM negotiation_rounds WHERE negotiation_id = ANY(CAST(:n AS uuid[]))"
    " ORDER BY round_no",
    "bids": "SELECT * FROM negotiation_bids WHERE negotiation_id = ANY(CAST(:n AS uuid[]))"
    " ORDER BY submitted_at, id",
}


def _load(db: Session, what: str, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Any]]:
    """The vendors, rounds or bids of many negotiations in one query, by negotiation."""
    out: dict[uuid.UUID, list[Any]] = {i: [] for i in ids}
    if ids:
        for r in db.execute(text(_LOAD_SQL[what]), {"n": ids}).all():
            out[r.negotiation_id].append(r)
    return out


def _vendors(db: Session, negotiation_id: uuid.UUID) -> list[Any]:
    return _load(db, "vendors", [negotiation_id])[negotiation_id]


def _rounds(db: Session, negotiation_id: uuid.UUID) -> list[Any]:
    return _load(db, "rounds", [negotiation_id])[negotiation_id]


def _bids(db: Session, negotiation_id: uuid.UUID) -> list[Any]:
    return _load(db, "bids", [negotiation_id])[negotiation_id]


def _current(vendors: list[Any], bids: list[Any]) -> dict[uuid.UUID, tuple[int, int]]:
    """Each vendor's current offer: its latest bid in any round, else its first offer."""
    out = {v.vendor_org_id: (v.first_basic_rate_paise, v.first_landed_rate_paise) for v in vendors}
    for b in bids:  # oldest first, so the last one wins
        out[b.vendor_org_id] = (b.basic_rate_paise, b.landed_rate_paise)
    return out


def _round_open(r: Any, now: dt.datetime) -> bool:
    return bool(r.closed_at is None and r.deadline_at > now)


def _settle_expired(db: Session, negotiation_ids: list[uuid.UUID]) -> int:
    """A round past its deadline is over; it is stamped closed at its deadline so the next
    round can start (BR-312 counts only rounds still taking bids). Each one is written to
    the audit trail as `negotiation.round_expired`, with the deadline it closed at."""
    if not negotiation_ids:
        return 0
    closed = db.execute(
        text(
            "UPDATE negotiation_rounds SET closed_at = deadline_at"
            " WHERE negotiation_id = ANY(CAST(:n AS uuid[])) AND closed_at IS NULL"
            " AND deadline_at <= now()"
            " RETURNING org_id, negotiation_id, round_no, deadline_at"
        ),
        {"n": negotiation_ids},
    ).all()
    for r in closed:
        record(
            db,
            org_id=r.org_id,
            action="negotiation.round_expired",
            subject_type="negotiation",
            subject_id=str(r.negotiation_id),
            data={"round": r.round_no, "closed_at": r.deadline_at.isoformat()},
        )
    return len(closed)


def _parties(db: Session, actor: Principal, ids: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
    """This company's record of each vendor: its name and whether it is approved now."""
    try:
        return dict(party_refs(db, actor.org_id, ids))
    except NotAvailable:
        return {}


def _names(db: Session, actor: Principal, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    return {k: v.name for k, v in _parties(db, actor, ids).items()}


def _sees_target(actor: Principal, rules: dict[str, Any]) -> bool:
    """The internal target is for the people the company chose (founder question 8:
    those who propose or run negotiations by default, only those who run them, or all who
    may see the screen); never for a vendor (BR-311)."""
    who = rules["target_visible_to"]
    if who == "all_viewers":
        return VIEW in actor.permissions
    if who == "run_only":
        return RUN in actor.permissions
    return PROPOSE in actor.permissions or RUN in actor.permissions


def _ranks(
    current: dict[uuid.UUID, tuple[int, int]], bids: list[Any], tie_rule: str = "first_reached"
) -> dict[uuid.UUID, int]:
    """Rank on the landed rate (BR-305). At the same rate, with the `first_reached` rule,
    the vendor that reached it first ranks higher (its latest bid's time; a first offer
    counts as before any bid), so vendors still on the same first offer share the rank;
    with `shared`, the same rate is the same rank. The vendor's own rank is worked out the
    same way in the database (`negotiation_requests_for_vendor`)."""
    reached: dict[uuid.UUID, dt.datetime] = {}
    if tie_rule == "first_reached":
        for b in bids:  # oldest first, so the latest bid's time is kept
            reached[b.vendor_org_id] = b.submitted_at
    never = dt.datetime.min.replace(tzinfo=dt.UTC)
    key = {vid: (rates[1], reached.get(vid, never)) for vid, rates in current.items()}
    order = sorted(key, key=lambda vid: key[vid])
    rank: dict[uuid.UUID, int] = {}
    for position, vid in enumerate(order, start=1):
        before = order[position - 2] if position > 1 else None
        rank[vid] = rank[before] if before is not None and key[before] == key[vid] else position
    return rank


def _view(
    db: Session, actor: Principal, row: Any, loaded: tuple[Any, ...] | None = None
) -> dict[str, Any]:
    """The screen's view of one negotiation. `loaded` is (vendors, rounds, bids, parties,
    rules) when the caller already read them for many negotiations at once (the list)."""
    if loaded is None:
        _settle_expired(db, [row.id])
        vendors, rounds, bids = _vendors(db, row.id), _rounds(db, row.id), _bids(db, row.id)
        parties = _parties(db, actor, [v.vendor_org_id for v in vendors])
        rules = settings(db)
    else:
        vendors, rounds, bids, parties, rules = loaded
    names = {k: p.name for k, p in parties.items()}
    current = _current(vendors, bids)
    now = _now()
    rank = _ranks(current, bids, rules["tie_rule"])

    def latest_in(round_id: uuid.UUID, vid: uuid.UUID) -> dict[str, Any] | None:
        mine = [b for b in bids if b.round_id == round_id and b.vendor_org_id == vid]
        if not mine:
            return None
        b = mine[-1]
        return {"basic_rate_paise": b.basic_rate_paise, "landed_rate_paise": b.landed_rate_paise}

    shortlist = []
    for v in vendors:
        basic, landed = current[v.vendor_org_id]
        shortlist.append(
            {
                "vendor_org_id": str(v.vendor_org_id),
                "vendor_name": names.get(v.vendor_org_id, ""),
                # this company's relationship now: only an approved vendor is invited,
                # bids, or is finalised (as the award, founder PO-3)
                "vendor_status": getattr(parties.get(v.vendor_org_id), "status", None),
                "quotation_id": str(v.quotation_id),
                "first_basic_rate_paise": v.first_basic_rate_paise,
                "first_landed_rate_paise": v.first_landed_rate_paise,
                "rounds": [
                    {
                        "round_no": r.round_no,
                        "invited": v.vendor_org_id in r.invited,
                        "bid": latest_in(r.id, v.vendor_org_id),
                    }
                    for r in rounds
                ],
                "current_basic_rate_paise": basic,
                "current_landed_rate_paise": landed,
                # prototype "Reduction from first offer", on the landed rate
                "reduction_bp": _bp(v.first_landed_rate_paise - landed, v.first_landed_rate_paise),
                "rank": rank[v.vendor_org_id],
            }
        )
    shortlist.sort(key=lambda s: (s["rank"], s["vendor_name"]))

    target = _sees_target(actor, rules)
    out_rounds = [
        {
            "id": str(r.id),
            "round_no": r.round_no,
            "kind": r.kind,
            "invited": [str(i) for i in r.invited],
            "deadline_at": r.deadline_at.isoformat(),
            "open": _round_open(r, now) and row.status == "open",
            "started_at": r.started_at.isoformat(),
            "closed_at": r.closed_at.isoformat() if r.closed_at else None,
            "bids": sum(1 for b in bids if b.round_id == r.id),
            "target_note": r.target_note if target else None,
        }
        for r in rounds
    ]
    final = None
    saving = None
    if row.status == "finalised":
        first = next(v for v in vendors if v.vendor_org_id == row.final_vendor_org_id)
        saving = to_paise(
            Decimal(first.first_landed_rate_paise - row.final_landed_rate_paise) * row.quantity
        )
        final = {
            "vendor_org_id": str(row.final_vendor_org_id),
            "vendor_name": names.get(row.final_vendor_org_id, ""),
            "basic_rate_paise": row.final_basic_rate_paise,
            "landed_rate_paise": row.final_landed_rate_paise,
            "first_landed_rate_paise": first.first_landed_rate_paise,
            "reduction_bp": _bp(
                first.first_landed_rate_paise - row.final_landed_rate_paise,
                first.first_landed_rate_paise,
            ),
            "saving_paise": saving,
            "remarks": row.remarks,
            "finalised_at": row.finalised_at.isoformat(),
        }
    pending = row.status == "shortlist_pending"
    return {
        "id": str(row.id),
        "rfq_id": str(row.rfq_id),
        "rfq_number": row.rfq_number,
        "description": row.description,
        "uom": row.uom,
        "quantity": str(row.quantity),
        "status": row.status,
        "approvals": {
            "skipped": row.approvals_skipped,
            "technical_by": str(row.technical_ok_by) if row.technical_ok_by else None,
            "technical_at": row.technical_ok_at.isoformat() if row.technical_ok_at else None,
            "commercial_by": str(row.commercial_ok_by) if row.commercial_ok_by else None,
            "commercial_at": row.commercial_ok_at.isoformat() if row.commercial_ok_at else None,
        },
        "shortlist": shortlist,
        "rounds": out_rounds,
        "final": final,
        "proposed_at": row.proposed_at.isoformat(),
        "cancel_reason": row.cancel_reason,
        "can": {
            "approve_technical": pending
            and TECHNICAL in actor.permissions
            and row.technical_ok_by is None,
            "approve_commercial": pending
            and COMMERCIAL in actor.permissions
            and row.commercial_ok_by is None,
            "start_round": row.status == "open"
            and RUN in actor.permissions
            and not any(r["open"] for r in out_rounds),
            "close_round": row.status == "open"
            and RUN in actor.permissions
            and any(r["open"] for r in out_rounds),
            "finalise": row.status == "open" and RUN in actor.permissions,
        },
    }


def get(db: Session, actor: Principal, negotiation_id: uuid.UUID) -> dict[str, Any]:
    return _view(db, actor, _visible(db, actor, negotiation_id))


def listing(
    db: Session,
    actor: Principal,
    *,
    status: str | None = None,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Every negotiation on an RFQ this person may see, newest first, and the screen's
    counts (open, waiting for shortlist approval, finalised, negotiated saving)."""
    visible = {r["id"] for r in rfq_listing(db, actor, project_id=project_id)}
    rows = [
        r
        for r in db.execute(text("SELECT * FROM negotiations ORDER BY proposed_at DESC")).all()
        if str(r.rfq_id) in visible
    ]
    ids = [r.id for r in rows]
    # A fixed number of queries however many negotiations there are (QA, 2 Jan 2027).
    _settle_expired(db, ids)
    vendors = _load(db, "vendors", ids)
    rounds = _load(db, "rounds", ids)
    bids = _load(db, "bids", ids)
    parties = _parties(db, actor, list({v.vendor_org_id for vs in vendors.values() for v in vs}))
    rules = settings(db)
    items = []
    saving_total = 0
    counts = {"shortlist_pending": 0, "open": 0, "finalised": 0, "cancelled": 0}
    for r in rows:
        view = _view(db, actor, r, (vendors[r.id], rounds[r.id], bids[r.id], parties, rules))
        counts[r.status] += 1
        if view["final"]:
            saving_total += view["final"]["saving_paise"]
        if status is None or r.status == status:
            items.append(
                {
                    k: view[k]
                    for k in (
                        "id",
                        "rfq_id",
                        "rfq_number",
                        "description",
                        "uom",
                        "quantity",
                        "status",
                        "final",
                        "proposed_at",
                    )
                }
                | {
                    "vendors": len(view["shortlist"]),
                    "rounds": len(view["rounds"]),
                    "round_open": any(x["open"] for x in view["rounds"]),
                }
            )
    return {
        "counts": counts | {"negotiated_saving_paise": saving_total},
        "negotiations": items,
    }


def suggestion(db: Session, actor: Principal, rfq_id: uuid.UUID) -> dict[str, Any]:
    """Step 1 of the screen: the RFQ's ranked quotes, with the prototype's pre-selection
    (technically compliant and less than 8 % above L1) and whether a negotiation can start."""
    cmp = comparison(db, actor, rfq_id)
    ranked = sorted((q for q in cmp["quotes"] if q["rank"]), key=lambda q: q["rank"])
    l1 = int(ranked[0]["landed_rate_paise"]) if ranked else None
    names = _names(db, actor, [uuid.UUID(str(q["vendor_org_id"])) for q in ranked])
    award = cmp["award"]
    live = db.execute(
        text("SELECT id FROM negotiations WHERE rfq_id = :r AND status <> 'cancelled'"),
        {"r": rfq_id},
    ).first()
    blocked = None
    if live is not None:
        blocked = "a negotiation is already running for this RFQ"
    elif award is not None and award["status"] in LIVE_AWARD:
        blocked = "this RFQ has already been awarded"
    elif len(ranked) < MIN_SHORTLIST:
        blocked = "a negotiation needs at least two quotes"
    quotes = []
    for q in ranked:
        rate = int(q["landed_rate_paise"])
        above = _bp(rate - l1, l1) if l1 else None
        quotes.append(
            {
                "quotation_id": str(q["id"]),
                "vendor_org_id": str(q["vendor_org_id"]),
                "vendor_name": names.get(uuid.UUID(str(q["vendor_org_id"])), ""),
                "rank": q["rank"],
                "basic_rate_paise": int(q["basic_rate_paise"]),
                "landed_rate_paise": rate,
                "above_l1_bp": above,
                "technical_compliance": q["technical_compliance"],
                "suggested": q["technical_compliance"] == "compliant"
                and above is not None
                and above < SUGGEST_WITHIN_BP,
            }
        )
    return {
        "rfq": cmp["rfq"],
        "quotes": quotes,
        "negotiation_id": str(live.id) if live else None,
        "can_start": blocked is None,
        "blocked_reason": blocked,
    }


# -- writing ---------------------------------------------------------------------------------


def _audit(db: Session, actor: Principal, action: str, row_id: uuid.UUID, **data: Any) -> None:
    record(
        db,
        org_id=actor.org_id,
        action=f"negotiation.{action}",
        actor_user_id=actor.user_id,
        subject_type="negotiation",
        subject_id=str(row_id),
        data={
            "ref": db.scalar(
                text("SELECT rfq_number FROM negotiations WHERE id = :i"), {"i": row_id}
            ),
            **data,
        },
    )


def propose(
    db: Session, actor: Principal, rfq_id: uuid.UUID, vendor_org_ids: list[uuid.UUID]
) -> dict[str, Any]:
    get_rfq(db, actor, rfq_id)  # 404 outside the person's projects, before any lock
    hold_award_or_negotiation(db, rfq_id)  # an award clicked at the same moment waits
    found = suggestion(db, actor, rfq_id)
    if not found["can_start"]:
        raise Conflict(found["blocked_reason"])
    chosen = list(dict.fromkeys(vendor_org_ids))
    if len(chosen) < MIN_SHORTLIST:
        raise Conflict("the shortlist needs at least two vendors")
    cmp = comparison(db, actor, rfq_id)
    by_vendor = {uuid.UUID(str(q["vendor_org_id"])): q for q in cmp["quotes"] if q["rank"]}
    missing = [v for v in chosen if v not in by_vendor]
    if missing:
        raise Conflict("every shortlisted vendor must have a quote on this RFQ")
    # Founder question 6: whether the Simple preset skips the two approvals is the
    # company's rule (it does by default, as the prototype's "Simple flow").
    simple = rule_preset(db, actor.org_id) == "simple" and bool(
        settings(db)["simple_skips_approvals"]
    )
    neg_id = uuid.uuid4()
    rfq = cmp["rfq"]
    db.execute(
        text(
            "INSERT INTO negotiations (id, org_id, rfq_id, rfq_number, description, uom,"
            " quantity, status, proposed_by, approvals_skipped)"
            " VALUES (:i, :o, :r, :no, :d, :u, :q, :s, :by, :skip)"
        ),
        {
            "i": neg_id,
            "o": actor.org_id,
            "r": rfq_id,
            "no": rfq["number"],
            "d": rfq["description"][:500],
            "u": rfq["uom"],
            "q": Decimal(rfq["quantity"]),
            "s": "open" if simple else "shortlist_pending",
            "by": actor.user_id,
            "skip": simple,
        },
    )
    db.execute(
        text(
            "INSERT INTO negotiation_vendors (negotiation_id, org_id, vendor_org_id,"
            " quotation_id, first_basic_rate_paise, first_landed_rate_paise, freight_paise,"
            " other_charges_paise, quantity) VALUES (:n, :o, :v, :q, :b, :l, :f, :x, :qty)"
        ),
        [
            {
                "n": neg_id,
                "o": actor.org_id,
                "v": vid,
                "q": by_vendor[vid]["id"],
                "b": int(by_vendor[vid]["basic_rate_paise"]),
                "l": int(by_vendor[vid]["landed_rate_paise"]),
                "f": int(by_vendor[vid]["freight_paise"]),
                "x": int(by_vendor[vid]["other_charges_paise"]),
                "qty": Decimal(str(by_vendor[vid]["quantity"])),
            }
            for vid in chosen
        ],
    )
    _audit(db, actor, "proposed", neg_id, rfq=rfq["number"], vendors=len(chosen), simple=simple)
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="negotiation.shortlist_proposed",
        version=1,
        payload={
            "negotiation_id": str(neg_id),
            "rfq_id": str(rfq_id),
            "rfq_number": rfq["number"],
            "vendors": len(chosen),
            # nothing to approve on the Simple preset
            "awaiting_approval": not simple,
        },
    )
    return get(db, actor, neg_id)


# Each approval is saved only if, at that very moment, the negotiation is still waiting,
# this approval is still empty and the other one was not given by the same person. The
# database re-reads the row after any approval saved at the same moment, so two clicks at
# once can neither let one person give both (W5) nor let a second approver overwrite the
# first.
_APPROVE_SQL = {
    "technical": (
        "UPDATE negotiations SET technical_ok_by = :u, technical_ok_at = now(),"
        " status = CASE WHEN commercial_ok_by IS NOT NULL THEN 'open' ELSE status END"
        " WHERE id = :i AND status = 'shortlist_pending' AND technical_ok_by IS NULL"
        " AND commercial_ok_by IS DISTINCT FROM :u"
    ),
    "commercial": (
        "UPDATE negotiations SET commercial_ok_by = :u, commercial_ok_at = now(),"
        " status = CASE WHEN technical_ok_by IS NOT NULL THEN 'open' ELSE status END"
        " WHERE id = :i AND status = 'shortlist_pending' AND commercial_ok_by IS NULL"
        " AND technical_ok_by IS DISTINCT FROM :u"
    ),
}


def approve(db: Session, actor: Principal, negotiation_id: uuid.UUID, which: str) -> dict[str, Any]:
    """`which`: "technical" (Engineering) or "commercial" (Procurement). One person gives at
    most one of the two (W5), and the negotiation opens when both are in."""
    row = _locked(db, actor, negotiation_id)
    if row.status != "shortlist_pending":
        raise Conflict("this shortlist is not waiting for approval")
    mine, other = (
        ("technical_ok", "commercial_ok_by")
        if which == "technical"
        else ("commercial_ok", "technical_ok_by")
    )
    if getattr(row, f"{mine}_by") is not None:
        raise Conflict("this approval has already been given")
    if getattr(row, other) == actor.user_id:
        raise Conflict("the same person cannot give both approvals of a shortlist")
    saved = db.execute(text(_APPROVE_SQL[which]), {"u": actor.user_id, "i": negotiation_id})
    if saved.rowcount != 1:  # type: ignore[attr-defined]
        # Someone approved at the same moment: say why, from what is there now.
        now_row = _row(db, negotiation_id)
        if getattr(now_row, other) == actor.user_id:
            raise Conflict("the same person cannot give both approvals of a shortlist")
        raise Conflict("this approval has already been given")
    _audit(db, actor, f"{which}_approved", negotiation_id)
    return get(db, actor, negotiation_id)


def _locked(db: Session, actor: Principal, negotiation_id: uuid.UUID) -> Any:
    """The negotiation, held until this transaction ends, read fresh after the hold. Every
    change on the buying side takes it first, so two people acting at the same moment are
    taken one after the other and the second sees what the first did: a clear refusal,
    never a server error (QA, 2 Jan 2027)."""
    _visible(db, actor, negotiation_id)
    return db.execute(
        text("SELECT * FROM negotiations WHERE id = :i FOR UPDATE"), {"i": negotiation_id}
    ).one()


def _open_round(db: Session, negotiation_id: uuid.UUID) -> Any:
    return db.execute(
        text(
            "SELECT * FROM negotiation_rounds WHERE negotiation_id = :n AND closed_at IS NULL"
            " FOR UPDATE"
        ),
        {"n": negotiation_id},
    ).first()


def start_round(
    db: Session,
    actor: Principal,
    negotiation_id: uuid.UUID,
    *,
    kind: str,
    deadline_hours: int,
    vendor_org_ids: list[uuid.UUID],
    target_note: str | None,
) -> dict[str, Any]:
    row = _locked(db, actor, negotiation_id)
    if row.status != "open":
        raise Conflict(
            "the shortlist must be approved by Engineering and Procurement first"
            if row.status == "shortlist_pending"
            else "this negotiation is closed"
        )
    if kind not in KINDS or deadline_hours not in DEADLINE_HOURS:
        raise Conflict("a round is a sealed re-quote or an auction, for 1, 24, 48 or 72 hours")
    _settle_expired(db, [negotiation_id])
    if _open_round(db, negotiation_id) is not None:
        raise Conflict("close the active round before starting a new one")  # BR-312
    shortlist = {v.vendor_org_id for v in _vendors(db, negotiation_id)}
    invited = list(dict.fromkeys(vendor_org_ids))
    if len(invited) < MIN_SHORTLIST:
        raise Conflict("invite at least two vendors")
    if not set(invited) <= shortlist:
        raise Conflict("only shortlisted vendors can be invited")
    parties = _parties(db, actor, invited)
    held = [v for v in invited if getattr(parties.get(v), "status", None) != "approved"]
    if held:
        names = ", ".join(getattr(parties.get(v), "name", str(v)) for v in held)
        raise Conflict(f"only vendors your company approves now can be invited; not {names}")
    number = (
        int(
            db.scalar(
                text(
                    "SELECT coalesce(max(round_no), 0) FROM negotiation_rounds"
                    " WHERE negotiation_id = :n"
                ),
                {"n": negotiation_id},
            )
        )
        + 1
    )
    most = int(settings(db)["max_rounds"])  # founder question 5; 0 is no limit
    if most and number > most:
        raise Conflict(f"your company allows at most {most} rounds in a negotiation")
    round_id = uuid.uuid4()
    deadline = _now() + dt.timedelta(hours=deadline_hours)
    db.execute(
        text(
            "INSERT INTO negotiation_rounds (id, org_id, negotiation_id, round_no, kind,"
            " invited, deadline_at, target_note, started_by)"
            " VALUES (:i, :o, :n, :no, :k, :inv, :d, :t, :u)"
        ),
        {
            "i": round_id,
            "o": actor.org_id,
            "n": negotiation_id,
            "no": number,
            "k": kind,
            "inv": invited,
            "d": deadline,
            "t": (target_note or "").strip()[:1000] or None,
            "u": actor.user_id,
        },
    )
    _audit(
        db,
        actor,
        "round_started",
        negotiation_id,
        note=("Live auction" if kind == "auction" else "Sealed re-quote")
        + f", {len(invited)} vendors",
        round=number,
        kind=kind,
        vendors=len(invited),
    )
    # For the Notification Center (Savitri): tell the invited vendors a revised rate is
    # asked for. No rate and no target is in the payload.
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="negotiation.round_started",
        version=1,
        payload={
            "negotiation_id": str(negotiation_id),
            "round_id": str(round_id),
            "rfq_id": str(row.rfq_id),
            "rfq_number": row.rfq_number,
            "round_no": number,
            "kind": kind,
            "deadline_at": deadline.isoformat(),
            "vendor_org_ids": [str(v) for v in invited],
        },
    )
    return get(db, actor, negotiation_id)


def close_round(db: Session, actor: Principal, negotiation_id: uuid.UUID) -> dict[str, Any]:
    """Close the active round now ("Close round", or "End auction now")."""
    row = _locked(db, actor, negotiation_id)
    _settle_expired(db, [negotiation_id])
    current = _open_round(db, negotiation_id)
    if row.status != "open" or current is None:
        raise Conflict("there is no active round")
    db.execute(
        text(
            "UPDATE negotiation_rounds SET closed_at = clock_timestamp(), closed_by = :u"
            " WHERE id = :i"
        ),
        {"u": actor.user_id, "i": current.id},
    )
    _audit(db, actor, "round_closed", negotiation_id, note=f"Round {current.round_no} closed",
           round=current.round_no)  # fmt: skip
    return get(db, actor, negotiation_id)


def _close_any(db: Session, actor: Principal, negotiation_id: uuid.UUID) -> None:
    _settle_expired(db, [negotiation_id])
    db.execute(
        text(
            "UPDATE negotiation_rounds SET closed_at = clock_timestamp(), closed_by = :u"
            " WHERE negotiation_id = :n AND closed_at IS NULL"
        ),
        {"u": actor.user_id, "n": negotiation_id},
    )


def finalise(
    db: Session,
    actor: Principal,
    negotiation_id: uuid.UUID,
    *,
    vendor_org_id: uuid.UUID,
    basic_rate_paise: int | None,
    remarks: str | None,
) -> dict[str, Any]:
    """ "Close negotiation & submit negotiated rate". The active round, if any, is closed.
    The final rate is the vendor's latest offer, or a lower one agreed and typed in."""
    row = _locked(db, actor, negotiation_id)
    if row.status != "open":
        raise Conflict("only an open negotiation can be finalised")
    vendors = _vendors(db, negotiation_id)
    mine = next((v for v in vendors if v.vendor_org_id == vendor_org_id), None)
    if mine is None:
        raise Conflict("the vendor must be on the shortlist")
    ref = _parties(db, actor, [vendor_org_id]).get(vendor_org_id)
    if ref is None or ref.status != "approved":
        # Founder, PO-3: the award refuses a vendor the company does not approve, so a
        # result with one could never be used; say so now rather than at the award.
        raise Conflict(
            "this vendor is not approved by your company at the moment, so the negotiation"
            " cannot be finalised with it; choose another vendor"
        )
    _close_any(db, actor, negotiation_id)
    current = _current(vendors, _bids(db, negotiation_id))
    latest_basic, latest_landed = current[vendor_org_id]
    if basic_rate_paise is None:
        basic, landed = latest_basic, latest_landed
    else:
        if basic_rate_paise < 1 or basic_rate_paise > latest_basic:
            raise Conflict("the final rate cannot be above the vendor's latest offer")
        basic = basic_rate_paise
        landed = landed_rate(basic, mine.quantity, mine.freight_paise, mine.other_charges_paise)
    db.execute(
        text(
            "UPDATE negotiations SET status = 'finalised', final_vendor_org_id = :v,"
            " final_basic_rate_paise = :b, final_landed_rate_paise = :l, remarks = :r,"
            " finalised_by = :u, finalised_at = now() WHERE id = :i"
        ),
        {
            "v": vendor_org_id,
            "b": basic,
            "l": landed,
            "r": (remarks or "").strip()[:1000] or None,
            "u": actor.user_id,
            "i": negotiation_id,
        },
    )
    current[vendor_org_id] = (basic, landed)
    rates = {
        str(v.vendor_org_id): {
            "quotation_id": str(v.quotation_id),
            "first_basic_rate_paise": v.first_basic_rate_paise,
            "basic_rate_paise": current[v.vendor_org_id][0],
            "landed_rate_paise": current[v.vendor_org_id][1],
        }
        for v in vendors
    }
    _audit(
        db,
        actor,
        "finalised",
        negotiation_id,
        note=f"Final rate: {_names(db, actor, [vendor_org_id]).get(vendor_org_id, 'the vendor')}",
        vendor=str(vendor_org_id),
        basic_rate_paise=basic,
        landed_rate_paise=landed,
        first_landed_rate_paise=mine.first_landed_rate_paise,
    )
    # BR-313: Quotations (Ayush) redoes the comparison with these rates. Every shortlisted
    # vendor's negotiated rate is here, not only the chosen one's, because the statement
    # ranks them all. Nothing is awarded by this event (BR-309).
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type="negotiation.finalised",
        version=1,
        payload={
            "negotiation_id": str(negotiation_id),
            "rfq_id": str(row.rfq_id),
            "rfq_number": row.rfq_number,
            "vendor_org_id": str(vendor_org_id),
            "quotation_id": str(mine.quotation_id),
            "basic_rate_paise": basic,
            "landed_rate_paise": landed,
            "rates": rates,
        },
    )
    return get(db, actor, negotiation_id)


def cancel(db: Session, actor: Principal, negotiation_id: uuid.UUID, reason: str) -> dict[str, Any]:
    row = _locked(db, actor, negotiation_id)
    if row.status not in ("shortlist_pending", "open"):
        raise Conflict("this negotiation is already closed")
    if len(reason.strip()) < 5:
        raise Conflict("give a reason")
    _close_any(db, actor, negotiation_id)
    db.execute(
        text(
            "UPDATE negotiations SET status = 'cancelled', cancel_reason = :r,"
            " cancelled_by = :u, cancelled_at = now() WHERE id = :i"
        ),
        {"r": reason.strip()[:500], "u": actor.user_id, "i": negotiation_id},
    )
    _audit(db, actor, "cancelled", negotiation_id, reason=reason.strip()[:500])
    return get(db, actor, negotiation_id)


# -- company settings ------------------------------------------------------------------------

# The founder questions each buying company answers for itself (negotiation.md). These
# are the defaults a company starts with; the Super Admin changes them in "Auction rules".
DEFAULT_RULES: dict[str, Any] = {
    "min_drop_bp": 0,  # Q1: any lower bid
    "extend_minutes": 0,  # Q2: no last-minute extension
    "extend_window_minutes": 0,
    "vendor_sees": "rank",  # Q3: in an auction, its own rank only
    "max_rounds": 0,  # Q5: no limit (one open at a time, BR-312)
    "simple_skips_approvals": True,  # Q6: as the prototype's "Simple flow"
    "target_visible_to": "propose_or_run",  # Q8
    "confirm_drop_bp": 2000,  # Q9: a drop of more than 20 % is asked about again
    "tie_rule": "first_reached",  # Q10
}
VENDOR_SEES = ("rank", "rank_and_lowest", "nothing")
TARGET_VISIBLE_TO = ("propose_or_run", "run_only", "all_viewers")
TIE_RULES = ("first_reached", "shared")


def settings(db: Session) -> dict[str, Any]:
    """The company's auction rules (its own context): its row, else the defaults."""
    row = db.execute(text("SELECT * FROM negotiation_settings")).first()
    if row is None:
        return dict(DEFAULT_RULES) | {"updated_at": None}
    return {k: getattr(row, k) for k in DEFAULT_RULES} | {"updated_at": row.updated_at.isoformat()}


def set_settings(db: Session, actor: Principal, **rules: Any) -> dict[str, Any]:
    """Save the company's auction rules. A rule not given keeps its present value."""
    merged = {k: v for k, v in settings(db).items() if k in DEFAULT_RULES}
    merged |= {k: v for k, v in rules.items() if k in DEFAULT_RULES and v is not None}
    if (merged["extend_minutes"] == 0) != (merged["extend_window_minutes"] == 0):
        raise Conflict("set both the extension and the last-minutes window, or neither")
    if merged["vendor_sees"] not in VENDOR_SEES:
        raise Conflict("what a vendor sees is rank, rank_and_lowest or nothing")
    if merged["target_visible_to"] not in TARGET_VISIBLE_TO:
        raise Conflict("the target is seen by propose_or_run, run_only or all_viewers")
    if merged["tie_rule"] not in TIE_RULES:
        raise Conflict("the tie rule is first_reached or shared")
    db.execute(
        text(
            "INSERT INTO negotiation_settings (org_id, updated_by, min_drop_bp, extend_minutes,"
            " extend_window_minutes, vendor_sees, max_rounds, simple_skips_approvals,"
            " target_visible_to, confirm_drop_bp, tie_rule)"
            " VALUES (:org_id, :updated_by, :min_drop_bp, :extend_minutes,"
            " :extend_window_minutes, :vendor_sees, :max_rounds, :simple_skips_approvals,"
            " :target_visible_to, :confirm_drop_bp, :tie_rule)"
            " ON CONFLICT (org_id) DO UPDATE SET updated_by = :updated_by, updated_at = now(),"
            " min_drop_bp = :min_drop_bp, extend_minutes = :extend_minutes,"
            " extend_window_minutes = :extend_window_minutes, vendor_sees = :vendor_sees,"
            " max_rounds = :max_rounds, simple_skips_approvals = :simple_skips_approvals,"
            " target_visible_to = :target_visible_to, confirm_drop_bp = :confirm_drop_bp,"
            " tie_rule = :tie_rule"
        ),
        merged | {"org_id": actor.org_id, "updated_by": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="negotiation.settings_set",
        actor_user_id=actor.user_id,
        subject_type="negotiation_settings",
        subject_id=str(actor.org_id),
        data=merged,
    )
    return settings(db)


# -- the vendor's side -----------------------------------------------------------------------


@contextmanager
def _as_company(db: Session, company: uuid.UUID) -> Iterator[None]:
    """For a moment, the buying company's own context, then the one we were in again. A
    vendor's context cannot see a company's licence, its rules or how it rates the vendor,
    nor write to its audit log; those things, and nothing else, are done there (the same
    path the Notification Center takes the other way)."""
    was = db.execute(
        text(
            "SELECT current_setting('app.org_id', true) AS o,"
            " current_setting('app.org_kind', true) AS k,"
            " current_setting('app.user_id', true) AS u"
        )
    ).one()
    set_tenant_context(db, org_id=company, org_kind=OrgKind.BUYER, user_id=None)
    try:
        yield
    finally:
        set_tenant_context(
            db,
            org_id=uuid.UUID(was.o) if was.o else None,
            org_kind=OrgKind(was.k) if was.k else None,
            user_id=uuid.UUID(was.u) if was.u else None,
        )


def _terms(db: Session, company: uuid.UUID, vendor: uuid.UUID) -> dict[str, Any]:
    """How the buying company stands towards this vendor's bids, read in its context:
    whether it runs negotiations at all (licence), whether the vendor is approved by it
    now, and its rules."""
    with _as_company(db, company):
        running = is_available(db, company, CAPABILITY)
        approved = False
        if running:
            try:
                ref = party_refs(db, company, [vendor]).get(vendor)
            except NotAvailable:
                ref = None
            approved = ref is not None and ref.status == "approved"
        return {"running": running, "approved": approved, "rules": settings(db)}


def _buyer_trail(
    db: Session, actor: Principal, company: uuid.UUID, bid_id: uuid.UUID, round_no: int
) -> None:
    """The buying company's audit log: the bid, and the extension it caused, if any. Read
    back from this module's own tables, in the company's context, so what is logged is
    exactly what was stored."""
    with _as_company(db, company):
        bid = db.execute(text("SELECT * FROM negotiation_bids WHERE id = :i"), {"i": bid_id}).one()
        record(
            db,
            org_id=company,
            action="negotiation.bid_submitted",
            actor_user_id=actor.user_id,
            actor_org_id=actor.org_id,
            subject_type="negotiation",
            subject_id=str(bid.negotiation_id),
            data={
                "round": round_no,
                "round_id": str(bid.round_id),
                "bid_id": str(bid_id),
                "basic_rate_paise": bid.basic_rate_paise,
                "landed_rate_paise": bid.landed_rate_paise,
            },
        )
        ext = db.execute(
            text("SELECT * FROM negotiation_round_extensions WHERE bid_id = :i"), {"i": bid_id}
        ).first()
        if ext is not None:
            record(
                db,
                org_id=company,
                action="negotiation.round_extended",
                actor_user_id=actor.user_id,
                actor_org_id=actor.org_id,
                subject_type="negotiation",
                subject_id=str(bid.negotiation_id),
                data={
                    "round": round_no,
                    "round_id": str(bid.round_id),
                    "bid_id": str(bid_id),
                    "from": ext.from_deadline.isoformat(),
                    "to": ext.to_deadline.isoformat(),
                },
            )


def requests_for_vendor(db: Session, actor: Principal) -> dict[str, Any]:
    """Vendor context: the prototype's "Negotiation requests" (rounds awaiting its bid) and
    every round it was invited to, with "My position" in an auction (its own rank only)."""
    if actor.org_kind.value != "vendor":
        raise Forbidden()
    out = vendor_requests(db)
    return {
        "awaiting_my_bid": sum(1 for r in out if r["open"]),
        "requests": out,
    }


CLOSED_REASONS = {
    "company_closed": "this round is closed",
    "not_approved": (
        "this company has not approved you as a vendor at the moment, so you cannot bid"
    ),
}


def vendor_requests(db: Session) -> list[dict[str, Any]]:
    """Vendor tenant context only (the database function refuses any other). A round is
    shown closed - with `closed_reason` - when the buying company no longer runs
    negotiations (`company_closed`) or no longer approves this vendor (`not_approved`),
    so every screen and count that reads this (the portal's dashboard too) agrees."""
    companies = companies_of_vendor(db)
    rows = db.execute(text("SELECT * FROM negotiation_requests_for_vendor()")).mappings().all()
    me = db.scalar(text("SELECT app_current_org()"))
    terms = {c: _terms(db, c, me) for c in {r["company_org_id"] for r in rows}}
    out = []
    for r in rows:
        t = terms[r["company_org_id"]]
        reason = "company_closed" if not t["running"] else None if t["approved"] else "not_approved"
        out.append(
            {
                "round_id": str(r["round_id"]),
                "company_org_id": str(r["company_org_id"]),
                "company_name": companies.get(r["company_org_id"]),
                "rfq_number": r["rfq_number"],
                "description": r["description"],
                "uom": r["uom"],
                "quantity": str(r["quantity"]),
                "round_no": r["round_no"],
                "kind": r["kind"],
                "deadline_at": r["deadline_at"].isoformat(),
                "open": bool(r["open"]) and reason is None,
                "closed_reason": reason if r["open"] else None,
                "first_basic_rate_paise": r["first_basic_rate_paise"],
                "my_current_basic_rate_paise": r["current_basic_rate_paise"],
                "my_current_landed_rate_paise": r["current_landed_rate_paise"],
                # "L2 of 3" in an auction, unless the company shows vendors nothing;
                # a sealed round shows no position
                "my_rank": r["my_rank"],
                # only where the company shows vendors the lowest rate (never whose)
                "lowest_landed_rate_paise": r["lowest_landed_rate_paise"],
                "invited": r["invited_count"],
                "my_bids_in_round": r["bids_in_round"],
                "confirm_drop_bp": t["rules"]["confirm_drop_bp"],
            }
        )
    return out


def _rupees(paise: int) -> str:
    return f"Rs {Decimal(paise) / 100:,.2f}"


def _already_taken(row: dict[str, Any] | None, rate: int) -> bool:
    """The vendor's latest bid in this round is this very rate: a repeat of a bid already
    taken (a second click, or a retry after the reply was lost on a bad connection)."""
    return bool(row and row["my_bids_in_round"] > 0 and row["my_current_basic_rate_paise"] == rate)


def submit_bid(
    db: Session,
    actor: Principal,
    round_id: uuid.UUID,
    *,
    basic_rate_paise: int,
    remarks: str | None,
    confirm_big_drop: bool = False,
) -> dict[str, Any]:
    """A revised rate. Returns the round as the vendor sees it, with `already_received`
    true when this exact bid had already been taken (nothing new is stored)."""
    if actor.org_kind.value != "vendor":
        raise Forbidden()

    def mine() -> dict[str, Any] | None:
        return next((r for r in vendor_requests(db) if r["round_id"] == str(round_id)), None)

    def answer(already: bool) -> dict[str, Any]:
        row = mine()
        assert row is not None
        return {**row, "already_received": already}

    mine_now = mine()
    if mine_now is None:
        raise NotAvailable()
    company = uuid.UUID(mine_now["company_org_id"])
    if mine_now["closed_reason"]:
        raise Conflict(CLOSED_REASONS[mine_now["closed_reason"]])
    if _already_taken(mine_now, basic_rate_paise):
        return answer(True)
    current = int(mine_now["my_current_basic_rate_paise"])
    drop = _bp(current - basic_rate_paise, current) or 0
    ask_over = int(mine_now["confirm_drop_bp"])
    if ask_over and drop > ask_over and not confirm_big_drop:
        raise Conflict(
            f"{_rupees(basic_rate_paise)} is {drop / 100:.1f}% below your current rate of"
            f" {_rupees(current)}. A bid cannot be taken back: if this is right, confirm the"
            " big drop and send it again"
        )
    bid_id = uuid.uuid4()
    problem = db.scalar(
        text("SELECT negotiation_bid_submit(:i, :r, :p, :m)"),
        {"i": bid_id, "r": round_id, "p": basic_rate_paise, "m": (remarks or None)},
    )
    if problem == "not_found":
        raise NotAvailable()
    if problem:
        # Sent twice at the same moment: the other copy was taken just before this one.
        if _already_taken(mine(), basic_rate_paise):
            return answer(True)
        raise Conflict(str(problem))
    _buyer_trail(db, actor, company, bid_id, int(mine_now["round_no"]))
    # ... and the vendor's own trail.
    record(
        db,
        org_id=actor.org_id,
        action="negotiation.bid_submitted",
        actor_user_id=actor.user_id,
        subject_type="negotiation_round",
        subject_id=str(round_id),
        data={
            "bid_id": str(bid_id),
            "company_org_id": str(company),
            "rfq_number": mine_now["rfq_number"],
            "round": mine_now["round_no"],
            "basic_rate_paise": basic_rate_paise,
        },
    )
    return answer(False)


# -- for other modules -----------------------------------------------------------------------


def negotiated_rates(db: Session, rfq_id: uuid.UUID) -> dict[str, Any] | None:
    """Buyer context (own company): the result of a finalised negotiation on an RFQ, for
    the comparison and the award (BR-313), or None. Rates per shortlisted vendor."""
    row = db.execute(
        text("SELECT * FROM negotiations WHERE rfq_id = :r AND status = 'finalised'"),
        {"r": rfq_id},
    ).first()
    if row is None:
        return None
    vendors = _vendors(db, row.id)
    current = _current(vendors, _bids(db, row.id))
    current[row.final_vendor_org_id] = (row.final_basic_rate_paise, row.final_landed_rate_paise)
    return {
        "negotiation_id": str(row.id),
        "vendor_org_id": str(row.final_vendor_org_id),
        "basic_rate_paise": row.final_basic_rate_paise,
        "landed_rate_paise": row.final_landed_rate_paise,
        "rates": {
            str(v.vendor_org_id): {
                "quotation_id": str(v.quotation_id),
                "basic_rate_paise": current[v.vendor_org_id][0],
                "landed_rate_paise": current[v.vendor_org_id][1],
            }
            for v in vendors
        },
    }


def dates(db: Session) -> dict[str, tuple[dt.datetime, dt.datetime | None]]:
    """RFQ id -> when its negotiation was proposed and when it was finalised, own company.
    A cancelled one is left out: it settled nothing."""
    rows = db.execute(
        text("SELECT rfq_id, proposed_at, finalised_at FROM negotiations WHERE status <> :s"),
        {"s": "cancelled"},
    ).all()
    return {str(r.rfq_id): (r.proposed_at, r.finalised_at) for r in rows}


def in_negotiation(db: Session, rfq_id: uuid.UUID) -> bool:
    """Buyer context: whether the RFQ has a negotiation not yet finalised or cancelled (the
    RFQ's "Negotiation" stage)."""
    return remembered(db, ("in negotiation", rfq_id), lambda: _in_negotiation(db, rfq_id))


def _in_negotiation(db: Session, rfq_id: uuid.UUID) -> bool:
    return (
        db.execute(
            text(
                "SELECT 1 FROM negotiations WHERE rfq_id = :r"
                " AND status IN ('shortlist_pending', 'open')"
            ),
            {"r": rfq_id},
        ).first()
        is not None
    )


def shortlists_decided(db: Session, keys: list[str]) -> set[str]:
    """Of the "shortlist awaiting approval" alerts, those whose shortlist is not waiting."""
    asked = {k.partition(":")[2]: k for k in keys if k.startswith(SHORTLIST_ALERT + ":")}
    rows = db.execute(
        text(
            "SELECT id FROM negotiations WHERE id = ANY(CAST(:ids AS uuid[]))"
            " AND status <> 'shortlist_pending'"
        ),
        {"ids": list(asked)},
    )
    return {asked[str(r.id)] for r in rows}


register_finished_reader("notifications", shortlists_decided)
