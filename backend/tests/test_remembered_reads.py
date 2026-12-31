"""A GET request does not ask the same thing twice; a changing request always asks afresh."""

from __future__ import annotations

from typing import cast

from sqlalchemy.orm import Session

from app.core import db as core


class Bare:
    def __init__(self) -> None:
        self.info: dict[str, object] = {}

    def execute(self, *_: object) -> None: ...


def test_remembered_only_in_a_reading_request_and_only_for_one_company() -> None:
    session = cast(Session, Bare())
    asked: list[int] = []

    def find() -> int:
        asked.append(1)
        return len(asked)

    assert [core.remembered(session, ("k",), find) for _ in range(2)] == [1, 2]
    core.remember_reads(session)
    assert [core.remembered(session, ("k",), find) for _ in range(2)] == [3, 3]
    assert core.remembered(session, ("other",), find) == 4
    core.set_tenant_context(session, org_id=None, org_kind=None, user_id=None)
    assert core.remembered(session, ("k",), find) == 5
