"""AI Procurement Assistant: questions, their history, and small tasks to confirm.

`procurement_assistant.use` opens the screen. It opens nothing behind it: each answer is
checked again against the module it comes from (`sources.py`).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from pydantic import (
    BaseModel,
    ConfigDict,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from app.core.errors import Forbidden
from app.core.http import RequestContext
from app.core.principal import OrgKind
from app.modules.procurement_assistant import actions, service
from app.modules.procurement_assistant.questions import BY_ID
from app.platform.entitlements.public import requires

router = APIRouter(prefix="/assistant", tags=["assistant"])


def _user(
    ctx: Annotated[RequestContext, Depends(requires(service.CAPABILITY, service.USE))],
) -> RequestContext:
    """A company's own people only: a vendor has no questions to ask of its customer."""
    if ctx.principal.org_kind is not OrgKind.BUYER:
        raise Forbidden()
    return ctx


Ctx = Annotated[RequestContext, Depends(_user)]


class AskIn(BaseModel):
    """Either a question in words, or one of the suggested questions by its id."""

    model_config = ConfigDict(extra="forbid")

    text: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
        | None
    ) = None
    question_id: str | None = None
    project_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None

    @field_validator("text")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("the question contains a character that cannot be stored")
        return value

    @field_validator("question_id")
    @classmethod
    def _known(cls, value: str | None) -> str | None:
        if value is not None and value not in BY_ID:
            raise ValueError("unknown question")
        return value

    @model_validator(mode="after")
    def _one_of(self) -> AskIn:
        if (self.text is None) == (self.question_id is None):
            raise ValueError("send either text or question_id")
        return self


@router.get("/questions")
def questions(ctx: Ctx) -> dict[str, Any]:
    """The questions this person can ask today."""
    return service.questions(ctx.db, ctx.principal)


@router.post("/ask")
def ask(body: AskIn, ctx: Ctx) -> dict[str, Any]:
    return service.ask(
        ctx.db,
        ctx.principal,
        asked=body.text,
        question_id=body.question_id,
        project_id=body.project_id,
        conversation_id=body.conversation_id,
    )


@router.get("/conversations")
def conversations(ctx: Ctx) -> list[dict[str, Any]]:
    return service.conversations(ctx.db)


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    return service.conversation(ctx.db, conversation_id)


@router.delete("/conversations/{conversation_id}", status_code=204)
def forget(conversation_id: uuid.UUID, ctx: Ctx) -> None:
    service.forget(ctx.db, conversation_id)


@router.get("/messages/{message_id}/answer")
def answer_again(message_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    """An earlier question, answered as things stand now."""
    return service.answer_again(ctx.db, ctx.principal, message_id)


# -- small tasks: shown first, done only on a yes ---------------------------------------------


@router.get("/actions")
def settled_and_waiting(ctx: Ctx) -> list[dict[str, Any]]:
    return actions.listing(ctx.db)


@router.post("/actions/{action_id}/prepare", status_code=201)
def prepare(action_id: str, body: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    """What a yes would do. Nothing is done yet."""
    try:
        return actions.prepare(ctx.db, ctx.principal, action_id, body)
    except ValidationError as exc:
        raise RequestValidationError(
            [{**e, "loc": ("body", *e["loc"])} for e in exc.errors(include_url=False)]
        ) from exc


@router.post("/actions/{proposal_id}/confirm")
def confirm(proposal_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    """The person's yes: done once, as them."""
    return actions.confirm(ctx.db, ctx.principal, proposal_id)


@router.post("/actions/{proposal_id}/decline")
def decline(proposal_id: uuid.UUID, ctx: Ctx) -> dict[str, Any]:
    return actions.decline(ctx.db, proposal_id)
