"""Public interface of the AI Procurement Assistant.

    CAPABILITY                     the licence this module needs
    SOURCES                        what may be wired
    register(name, read, *, capability, permissions) / unregister(name)
                                   how `app.main` wires a source, with the licence and the
                                   permissions the owning module's own screen asks for
    wired()                        the sources wired in this installation
    register_action(name, run, *, capability, permissions) / doors()
                                   the same for the small tasks it may do once confirmed

No module needs to call the assistant.
"""

from __future__ import annotations

from app.modules.procurement_assistant.actions import doors, register_action
from app.modules.procurement_assistant.service import CAPABILITY
from app.modules.procurement_assistant.sources import SOURCES, register, unregister, wired

__all__ = [
    "CAPABILITY",
    "SOURCES",
    "doors",
    "register",
    "register_action",
    "unregister",
    "wired",
]
