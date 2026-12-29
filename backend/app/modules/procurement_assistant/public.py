"""Public interface of the AI Procurement Assistant.

    CAPABILITY                     the licence this module needs
    SOURCES                        what may be wired
    register(name, read, *, capability, permissions) / unregister(name)
                                   how `app.main` wires a source, with the licence and the
                                   permissions the owning module's own screen asks for
    wired()                        the sources wired in this installation

Nothing here writes to another module, and no module needs to call the assistant.
"""

from __future__ import annotations

from app.modules.procurement_assistant.service import CAPABILITY
from app.modules.procurement_assistant.sources import SOURCES, register, unregister, wired

__all__ = ["CAPABILITY", "SOURCES", "register", "unregister", "wired"]
