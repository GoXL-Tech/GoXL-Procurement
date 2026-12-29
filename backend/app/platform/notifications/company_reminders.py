"""One company's automatic reminders: what pressing Send does, with nobody pressing it.

`remind_company` is a **company task** for the suite's scheduler (`jobs.public.company_task`):
it is called once per active buying company, inside that company's own tenant context, and
sends that company's due reminders through the ordinary pipeline (`delivery`).

It is deliberately **not scheduled yet**. No time of day has been approved for a company's
general reminders, and one is not invented here. Once it is, this line at the end of this
module, and an import of the module in `api.py`, switch it on:

    company_task("notifications.company_reminders", Daily(at="HH:MM"), remind_company)

What it holds to:

* `auto_scan` off in the company's Rules: nothing is read and nothing is sent.
* The company's own rules decide the event types, channels and lead times, as for a person.
* A source is asked only when the company is licensed for the module that owns it. Some
  sources do not check this themselves, because the screens in front of them do.
* It acts as the system (`SystemPrincipal`), which has no user id and no permissions. The
  Sent Log and the audit history therefore name no person.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.principal import OrgKind, SystemPrincipal
from app.core.registry_state import get_registry
from app.platform.entitlements.public import available_capabilities
from app.platform.notifications import delivery, rules
from app.platform.organisations.public import OrgStatus, get_kind, get_status


def _licensed_sources(db: Session, org_id: uuid.UUID) -> set[str]:
    """The modules whose reminders this company may receive: every platform module, and
    each optional module it has at least one capability of."""
    registry = get_registry()
    available = available_capabilities(db, org_id)
    return {
        module_id
        for module_id in registry.modules
        if registry.is_platform(module_id)
        or any(c.id in available for c in registry.caps_of(module_id))
    }


def remind_company(db: Session, org_id: uuid.UUID) -> None:
    """Send this company's due reminders. Must run in the company's own tenant context;
    any other company is invisible there and is left alone."""
    if get_kind(db, org_id) != OrgKind.BUYER or get_status(db, org_id) is not OrgStatus.ACTIVE:
        return
    if not rules.effective(db, org_id)["auto_scan"]:
        return
    delivery.send_automatically(
        db,
        SystemPrincipal(org_id=org_id, org_kind=OrgKind.BUYER),
        modules=_licensed_sources(db, org_id),
    )
