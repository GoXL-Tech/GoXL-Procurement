"""Public interface of payables (part 1). Bills (later) will post to the same ledger.

CAPABILITY
"""

from __future__ import annotations

from app.modules.payables.service import CAPABILITY

__all__ = ["CAPABILITY"]
