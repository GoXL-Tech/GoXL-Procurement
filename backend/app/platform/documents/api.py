"""The only documents endpoint: download by a short-lived, user-bound signed link.
Uploads arrive through the owning module's own endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Response

from app.core.http import ContextDep
from app.platform.documents import service

router = APIRouter(tags=["documents"])


@router.get("/documents/download/{token}")
def download(token: Annotated[str, Path(max_length=1024)], ctx: ContextDep) -> Response:
    file = service.open_link(ctx.db, token, ctx.principal)
    return Response(
        content=file.data,
        media_type=file.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{file.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )
