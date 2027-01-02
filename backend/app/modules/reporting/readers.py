"""Figures Analytics & Reports reads from modules this one does not depend on.

`reporting` depends on the buying chain (requisitions, RFQ, quotations, purchase orders),
which every company with purchase orders already has. CAPEX, Material Master and Receive
Material are separate, optional purchases: depending on them would make a licence for
reports a licence for all three. So `app.main.wire_reports` registers their public
functions here at start-up, each wrapped in the company's licence check. A reader that is
not wired, or whose module the company has not licensed, returns None, and the report or
figure that needs it says it is not available instead of showing a zero.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal

READERS = (
    "capex_plans",  # capex: tender value, approved CAPEX per project -> list | None
    "openings",  # capex: what each project had bought before this system, by project id
    "items",  # materials: code and category of every catalogue item, by item id
    "material_openings",  # materials: quantity and value ordered before this system, by line id
    "project_services",  # services: a project's service lines, with their awarded quantity
    "called_off",  # bulk_orders: requisition id -> its order ("" until issued)
    "project_materials",  # materials: a project's lines with tender rate, approved qty
    "received",  # receiving: accepted quantity per "<po_id>:<line_ref>"
    "deliveries",  # receiving: received / accepted per order and receipt date
    "bulk_utilisation",  # bulk_orders: one row per bulk order site -> list | None
    "service_committed",  # service_orders: value of released orders ex-GST per project id
    "negotiation_dates",  # negotiation: when each RFQ's negotiation began and ended
    "in_negotiation",  # negotiation: whether an RFQ is in its Negotiation stage -> bool | None
)

Reader = Callable[..., Any]
_registered: dict[str, Reader] = {}


def register(name: str, reader: Reader | None) -> None:
    if name not in READERS:
        raise ValueError(f"unknown reports reader {name!r}")
    if reader is None:
        _registered.pop(name, None)
    else:
        _registered[name] = reader


def capex_plans(db: Session, actor: Principal) -> list[dict[str, Any]] | None:
    fn = _registered.get("capex_plans")
    return None if fn is None else fn(db, actor)


def project_materials(
    db: Session, actor: Principal, project_id: Any
) -> list[dict[str, Any]] | None:
    fn = _registered.get("project_materials")
    return None if fn is None else fn(db, actor, project_id)


def openings(db: Session, actor: Principal) -> dict[str, dict[str, Any]]:
    fn = _registered.get("openings")
    return {} if fn is None else fn(db, actor) or {}


def items(db: Session, actor: Principal) -> dict[str, dict[str, str | None]]:
    fn = _registered.get("items")
    return {} if fn is None else fn(db, actor) or {}


def material_openings(db: Session, actor: Principal) -> dict[str, dict[str, Any]]:
    fn = _registered.get("material_openings")
    return {} if fn is None else fn(db, actor) or {}


def project_services(db: Session, actor: Principal, project_id: Any) -> list[dict[str, Any]]:
    fn = _registered.get("project_services")
    return [] if fn is None else fn(db, actor, project_id) or []


def called_off(db: Session, actor: Principal, requisition_ids: list[Any]) -> dict[str, str]:
    fn = _registered.get("called_off")
    return {} if fn is None else fn(db, actor, requisition_ids) or {}


def received(db: Session, actor: Principal) -> dict[str, str] | None:
    fn = _registered.get("received")
    return None if fn is None else fn(db, actor)


def deliveries(db: Session, actor: Principal) -> dict[str, list[dict[str, str]]] | None:
    fn = _registered.get("deliveries")
    return None if fn is None else fn(db, actor)


def bulk_utilisation(db: Session, actor: Principal) -> list[dict[str, Any]] | None:
    fn = _registered.get("bulk_utilisation")
    return None if fn is None else fn(db, actor)


def service_committed(db: Session, actor: Principal) -> dict[str, int] | None:
    fn = _registered.get("service_committed")
    return None if fn is None else fn(db, actor)


def in_negotiation(db: Session, actor: Principal, rfq_id: Any) -> bool | None:
    fn = _registered.get("in_negotiation")
    return None if fn is None else fn(db, actor, rfq_id)


def negotiation_dates(db: Session, actor: Principal) -> dict[str, tuple[Any, Any]]:
    fn = _registered.get("negotiation_dates")
    return {} if fn is None else fn(db, actor) or {}


def negotiation_wired(db: Session, actor: Principal) -> bool:
    """Whether the Negotiation stage can be counted for this company at all."""
    fn = _registered.get("in_negotiation")
    return fn is not None and fn(db, actor, None) is not None
