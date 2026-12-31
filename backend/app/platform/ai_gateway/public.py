"""Public interface of the AI Gateway. Every module may use it.

    catalogue()                                    -> the capabilities on offer
    submit(db, *, capability, org_id, requested_by, inputs, document_ids=()) -> AiRequestRef
    run(db, request_id)                            -> AiResult | None   (the worker step)
    result(db, request_id)                         -> AiResult | None
    ready()                                        -> is there an AI to ask at all
    ask(db, ...) / explain(db, ...)                -> submit and run in one step
    usage(db, org_id)                              -> what has been asked, and what it cost

A module calls `submit` inside its own route, **after** its own permission check: the
gateway checks only that the company has licensed the asking module's capability, not that
this person may use it. `submit` returns at once with status `queued`; `run` makes the
provider call and records the outcome.

`result(...).output` is `None` whenever nothing usable was produced - no provider, a
refusal, a schema failure - and `note` says why in words a screen can show. A caller must
handle that case, because with no provider configured it is the only case. Falling back to
manual entry is the required behaviour, not an error path.

Everything a result carries is a **suggestion**. The gateway writes no business record. A
module that acts on an output records a person's acceptance on its own record, against its
own business object; the gateway keeps only what the model said, so the two can be compared
later.
"""

from __future__ import annotations

from app.platform.ai_gateway.capabilities import REGISTRY, Capability, UnknownCapability
from app.platform.ai_gateway.capabilities import get as get_capability
from app.platform.ai_gateway.explain import ask, explain, figures, ready
from app.platform.ai_gateway.service import (
    METHOD,
    AiRequestRef,
    AiResult,
    InvalidRequest,
    catalogue,
    result,
    run,
    submit,
    usage,
)

__all__ = [
    "METHOD",
    "REGISTRY",
    "AiRequestRef",
    "AiResult",
    "Capability",
    "InvalidRequest",
    "UnknownCapability",
    "ask",
    "catalogue",
    "explain",
    "figures",
    "get_capability",
    "ready",
    "result",
    "run",
    "submit",
    "usage",
]
