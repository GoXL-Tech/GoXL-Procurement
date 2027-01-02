"""Our Rules: what a team has learnt, in its own words, applied once it is agreed.

Five kinds: `use` (an extra material per unit of work), `waste` (buy a percentage more),
`price` (the highest buying rate), `vendor` (only this vendor) and `note` (a reminder when
buying). Anybody who sees the page may write one and discuss it; a lead agrees or pauses it.
`use` and `waste` change planned costs and quantities; `price` and `vendor` are checked when
an award is made, and a purchase that breaks one goes to the approvers saying so.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotAvailable
from app.core.money import to_paise
from app.core.principal import Principal
from app.modules.costing import engine, norms, reader, service
from app.modules.costing.reference import pattern, unit_of, words_pattern
from app.platform.audit.public import record
from app.platform.projects.public import require_visible

CAPABILITY = "costing.rules"
DECIDE = "costing.rules.decide"
KINDS = {
    "use": "Material used per unit",
    "waste": "Extra wastage",
    "price": "Highest buying rate",
    "vendor": "Only this vendor",
    "note": "Instruction or note",
}
NEEDS = {
    "use": ("unit", "item", "amount", "item_unit"),
    "waste": ("amount",),
    "price": ("rate_paise", "unit"),
    "vendor": ("vendor",),
    "note": ("note",),
}
_FIELDS = ("words", "unit", "item", "item_unit", "amount", "rate_paise", "vendor", "note")
_NAMES = {
    "unit": "the unit",
    "item": "the extra material",
    "amount": "the quantity or percentage",
    "item_unit": "its unit",
    "rate_paise": "the highest rate",
    "vendor": "the vendor",
    "note": "what people should remember",
}


# -- a plain sentence -------------------------------------------------------------------------

_N = r"(\d+(?:\.\d+)?)"
_USE = re.compile(
    rf"^(?:for )?(?:every|each|per) (?:1 |one )?([a-z0-9.]+) (?:of )?(.+?),?"
    rf" (?:add|use|need|needs|require|requires|take) {_N} ?([a-z]+\.?) (?:of )?(.+?)"
    rf"(?: (?:at|@) ?(?:rs\.? ?)?{_N})?\.?$",
    re.I,
)
_WASTE = re.compile(
    rf"{_N} ?(?:%|percent) (?:extra )?(?:wastage|waste)(?: (?:on|for|in))? (.+?)\.?$", re.I
)
_WASTE_2 = re.compile(
    rf"(?:wastage|waste)(?: (?:on|for|in))? (.+?) (?:is |of )?{_N} ?(?:%|percent)", re.I
)
_PRICE = re.compile(
    r"^(?:do not |don'?t )?(?:buy )?(.+?) (?:should )?(?:(?:not (?:be )?)?(?:above|more than|over)"
    rf"|max(?:imum)?(?: rate)?|below|under|up ?to) (?:rs\.? ?)?{_N} ?(?:per|/) ?([a-z0-9.]+)\.?$",
    re.I,
)
_VENDOR = re.compile(
    r"^(?:buy |purchase )?(.+?) (?:should be bought |to be bought )?only from (.+?)\.?$", re.I
)
_ABOUT = re.compile(
    r"\b(tmt steel|reinforcement|concrete|cement|brick|block|tile|paint|shuttering|sand"
    r"|aggregate|cable|pipe|steel)",
    re.I,
)


def read_sentence(sentence: str) -> dict[str, Any]:
    """Turn what somebody would say into a rule to look over. Nothing is saved, and no AI is
    involved: a sentence it does not know becomes a note."""
    s = " ".join(re.sub(r"[₹,](?=\s?\d)", "", sentence.strip())[:500].split())
    if m := _USE.match(s):
        return {
            "kind": "use",
            "unit": unit_of(m[1]),
            "words": m[2],
            "amount": m[3],
            "item_unit": m[4],
            "item": m[5],
            "rate_paise": to_paise(Decimal(m[6]) * 100) if m[6] else None,
        }
    if m := _WASTE.search(s):
        return {"kind": "waste", "amount": m[1], "words": m[2]}
    if m := _WASTE_2.search(s):
        return {"kind": "waste", "amount": m[2], "words": m[1]}
    if m := _PRICE.match(s):
        rate = to_paise(Decimal(m[2]) * 100)
        return {"kind": "price", "words": m[1], "rate_paise": rate, "unit": unit_of(m[3])}
    if m := _VENDOR.match(s):
        return {"kind": "vendor", "words": m[1], "vendor": m[2]}
    about = _ABOUT.search(s)
    return {"kind": "note", "note": s, "words": about[1].lower() if about else ""}


def rupees(paise: int) -> str:
    return reader.rupees(Decimal(paise) / 100)


def sentence(rule: dict[str, Any]) -> str:
    words, amount = rule["words"], rule.get("amount")
    plain = f"{Decimal(str(amount)).normalize():f}" if amount is not None else ""
    if rule["kind"] == "use":
        at = f" at {rupees(rule['rate_paise'])}" if rule.get("rate_paise") else ""
        return (
            f"For every 1 {rule['unit']} of {words}, add {plain} {rule['item_unit']}"
            f" {rule['item']}{at}"
        )
    if rule["kind"] == "waste":
        return f"Add {plain}% wastage on {words}"
    if rule["kind"] == "price":
        return f"Do not buy {words} above {rupees(rule['rate_paise'])} per {rule['unit']}"
    if rule["kind"] == "vendor":
        return f"Buy {words} only from {rule['vendor']}"
    return f"When buying {words}: {rule['note']}"


# -- the list ---------------------------------------------------------------------------------


def _view(row: dict[str, Any], said: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        **{k: row[k] for k in ("kind", "status", "written_at", "decided_at", *_FIELDS)},
        "id": str(row["id"]),
        "amount": f"{row['amount'].normalize():f}" if row["amount"] is not None else None,
        "kind_name": KINDS[row["kind"]],
        "sentence": sentence(row),
        "written_by": str(row["written_by"]),
        "decided_by": str(row["decided_by"]) if row["decided_by"] else None,
        "comments": said,
    }


def listing(db: Session) -> list[dict[str, Any]]:
    said: dict[str, list[dict[str, Any]]] = {}
    for c in db.execute(text("SELECT * FROM costing_rule_comments ORDER BY said_at, id")):
        said.setdefault(str(c.rule_id), []).append(
            {"body": c.body, "said_by": str(c.said_by), "said_at": c.said_at}
        )
    rows = db.execute(
        text("SELECT * FROM costing_rules ORDER BY status = 'paused', written_at DESC, id")
    ).mappings()
    return [_view(dict(r), said.get(str(r["id"]), [])) for r in rows]


def _row(db: Session, rule_id: uuid.UUID) -> dict[str, Any]:
    row = (
        db.execute(text("SELECT * FROM costing_rules WHERE id = :id FOR UPDATE"), {"id": rule_id})
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise NotAvailable()
    return dict(row)


def _clean(kind: str, values: dict[str, Any]) -> dict[str, Any]:
    if kind not in KINDS:
        raise Conflict(f"a rule is one of {', '.join(KINDS)}")
    keep = {"words", *NEEDS[kind]} | ({"rate_paise"} if kind == "use" else set())
    out = {k: (values.get(k) if k in keep else None) for k in _FIELDS}
    for name, value in out.items():
        if isinstance(value, str):
            out[name] = value.strip() or None
    if not any(w.strip() for w in str(out["words"] or "").split(",")):
        raise Conflict("write which material or work the rule is about")
    missing = [_NAMES[n] for n in NEEDS[kind] if not out[n]]
    if missing:
        raise Conflict(f"fill in {' and '.join(missing)}")
    if out["unit"]:
        out["unit"] = unit_of(out["unit"])
    return out


def _applies(rule: dict[str, Any]) -> bool:
    return rule["status"] == "agreed" and rule["kind"] in ("use", "waste")


def _decides(actor: Principal) -> bool:
    return DECIDE in actor.permissions


def write(
    db: Session, actor: Principal, kind: str, values: dict[str, Any], *, agree: bool = False
) -> dict[str, Any]:
    if agree and not _decides(actor):
        raise Forbidden("a lead agrees a rule before it applies")
    clean = _clean(kind, values)
    rule_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO costing_rules (id, org_id, kind, words, unit, item, item_unit, amount,"
            " rate_paise, vendor, note, written_by, status, decided_by, decided_at)"
            " VALUES (:id, :o, :kind, :words, :unit, :item, :item_unit, :amount, :rate_paise,"
            " :vendor, :note, :by, :status, CASE WHEN :agree THEN CAST(:by AS uuid) END,"
            " CASE WHEN :agree THEN now() END)"
        ),
        {
            **clean,
            "id": rule_id,
            "o": actor.org_id,
            "kind": kind,
            "by": actor.user_id,
            "status": "agreed" if agree else "proposed",
            "agree": agree,
        },
    )
    return _done(db, actor, rule_id, "written", changed=agree and kind in ("use", "waste"))


def change(
    db: Session, actor: Principal, rule_id: uuid.UUID, kind: str, values: dict[str, Any]
) -> dict[str, Any]:
    """The writer or a lead. A rule its writer changes is discussed again before it applies."""
    before = _row(db, rule_id)
    _own_or_lead(actor, before)
    clean = _clean(kind, values)
    status = before["status"] if _decides(actor) else "proposed"
    db.execute(
        text(
            "UPDATE costing_rules SET kind = :kind, words = :words, unit = :unit, item = :item,"
            " item_unit = :item_unit, amount = :amount, rate_paise = :rate_paise,"
            " vendor = :vendor, note = :note, status = :status WHERE id = :id"
        ),
        {**clean, "id": rule_id, "kind": kind, "status": status},
    )
    after = {"kind": kind, "status": status}
    return _done(db, actor, rule_id, "changed", changed=_applies(before) or _applies(after))


def decide(db: Session, actor: Principal, rule_id: uuid.UUID, status: str) -> dict[str, Any]:
    if status not in ("agreed", "paused"):
        raise Conflict("a rule is agreed or paused")
    before = _row(db, rule_id)
    if before["status"] == status:
        raise Conflict(f"this rule is already {status}")
    db.execute(
        text(
            "UPDATE costing_rules SET status = :s, decided_by = :by, decided_at = now()"
            " WHERE id = :id"
        ),
        {"s": status, "by": actor.user_id, "id": rule_id},
    )
    said = "Agreed and applied." if status == "agreed" else "Paused this rule."
    _say(db, actor, rule_id, said)
    return _done(
        db,
        actor,
        rule_id,
        status,
        changed=_applies(before) or _applies({**before, "status": status}),
    )


def remove(db: Session, actor: Principal, rule_id: uuid.UUID) -> None:
    before = _row(db, rule_id)
    _own_or_lead(actor, before)
    db.execute(text("DELETE FROM costing_rules WHERE id = :id"), {"id": rule_id})
    _record(db, actor, rule_id, "deleted", sentence(before))
    if _applies(before):
        service.refresh_all(db, actor)


def comment(db: Session, actor: Principal, rule_id: uuid.UUID, body: str) -> dict[str, Any]:
    _row(db, rule_id)
    _say(db, actor, rule_id, body.strip())
    return next(r for r in listing(db) if r["id"] == str(rule_id))


def _say(db: Session, actor: Principal, rule_id: uuid.UUID, body: str) -> None:
    db.execute(
        text(
            "INSERT INTO costing_rule_comments (id, org_id, rule_id, body, said_by)"
            " VALUES (:id, :o, :r, :b, :by)"
        ),
        {"id": uuid.uuid4(), "o": actor.org_id, "r": rule_id, "b": body, "by": actor.user_id},
    )


def _own_or_lead(actor: Principal, rule: dict[str, Any]) -> None:
    if not _decides(actor) and rule["written_by"] != actor.user_id:
        raise Forbidden("only the person who wrote a rule, or a lead, can change it")


def _record(db: Session, actor: Principal, rule_id: uuid.UUID, what: str, words: str) -> None:
    record(
        db,
        org_id=actor.org_id,
        action=f"costing.rule_{what}",
        actor_user_id=actor.user_id,
        subject_type="costing_rule",
        subject_id=str(rule_id),
        data={"rule": words},
    )


def _done(
    db: Session, actor: Principal, rule_id: uuid.UUID, what: str, *, changed: bool
) -> dict[str, Any]:
    view = next(r for r in listing(db) if r["id"] == str(rule_id))
    _record(db, actor, rule_id, what, view["sentence"])
    if changed:
        service.refresh_all(db, actor)
    return view


# -- what a rule would do, and what a purchase breaks -----------------------------------------


def impact(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    kind: str,
    values: dict[str, Any],
    *,
    rule_id: str | None = None,
) -> dict[str, Any]:
    """Before it is saved: how many lines or items of a project the rule touches, and what it
    does to the planned cost."""
    require_visible(db, actor, project_id)
    clean = {**_clean(kind, values), "kind": kind, "id": None}
    if kind not in ("use", "waste"):
        words = pattern(words_pattern(clean["words"]))
        items = service.items_of(db, project_id)
        found = [i for i in items if words.search(f"{i['description']} {i['category']}")]
        return {"items": len(found), "lines": None, "cost_change_paise": None}
    lines = engine.counted(service.lines_of(db, project_id))
    settings = service._percents(service._boq(db, project_id))
    others = norms.applied(db, without=rule_id)
    mine = norms.as_norm(clean)
    before = engine.totals(lines, settings, others)["cost_paise"]
    after = engine.totals(lines, settings, [mine, *others])["cost_paise"]
    return {
        "items": None,
        "lines": sum(bool(engine.hits([mine], x)) for x in lines),
        "cost_change_paise": after - before,
    }


def check_purchase(
    db: Session, *, description: str, unit: str, rate_paise: int, vendor_name: str
) -> dict[str, list[str]]:
    """What buying this from this vendor at this rate would break, and what to remember."""
    breaks, notes = [], []
    rows = db.execute(
        text(
            "SELECT kind, words, unit, rate_paise, vendor, note FROM costing_rules"
            " WHERE status = 'agreed' AND kind IN ('price', 'vendor', 'note')"
            " ORDER BY written_at, id"
        )
    )
    for r in rows:
        if not pattern(words_pattern(r.words)).search(description):
            continue
        if r.kind == "price" and r.unit == unit_of(unit) and rate_paise > r.rate_paise:
            breaks.append(
                f"Our rate limit for {r.words} is {rupees(r.rate_paise)} per {r.unit};"
                f" this quote is {rupees(rate_paise)}"
            )
        elif r.kind == "vendor" and r.vendor.casefold() not in vendor_name.casefold():
            breaks.append(f"Our rule is to buy {r.words} only from {r.vendor}")
        elif r.kind == "note":
            notes.append(r.note)
    return {"breaks": breaks, "notes": notes}
