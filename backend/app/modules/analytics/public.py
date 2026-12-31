"""Public interface of the roll-up.

    CAPABILITY                             the licence this module needs
    dashboard(db, actor, view=None, ...)   one of the four dashboards (screen 2)
    views_for(db, actor)                   which of them this person may open
    ceo_summary(db, actor)                 one page for the whole company (screen 3)
    register(name, reader) / unregister    how `app.main` wires the owning modules
    READERS / ABSENT                       what may be wired, and what cannot be shown

Nothing in this module is a source of truth. Every figure belongs to the module that
records it; this one only arranges them, and says plainly which of the reference screens'
figures nobody publishes yet.
"""

from __future__ import annotations

from app.modules.analytics.service import (
    CAPABILITY,
    METHOD,
    ROLE_VIEW,
    VIEWS,
    ceo_summary,
    dashboard,
    default_view,
    views_for,
)
from app.modules.analytics.sources import ABSENT, READERS, register, unregister, wired

__all__ = [
    "ABSENT",
    "CAPABILITY",
    "METHOD",
    "READERS",
    "ROLE_VIEW",
    "VIEWS",
    "ceo_summary",
    "dashboard",
    "default_view",
    "register",
    "unregister",
    "views_for",
    "wired",
]
