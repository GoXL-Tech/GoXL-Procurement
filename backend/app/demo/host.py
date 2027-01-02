"""The demonstration as one web service: `python -m app.demo.host`.

It brings the database up to date, fills an empty one with the invented company, and then
serves the screens and the API at one address, which the sign-in cookie needs. The same
process carries news between the modules and runs what is due, so a small server is enough.
Data people add stays: a database that is already filled is left alone. With `fill` it stops
after the filling (deploy/demo/fill.sh keeps the filled database inside the image).

Only with GOXL_DEMO=true. A real company's system runs `app.asgi`, `relay` and
`run-scheduler` as separate programs behind a reverse proxy.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from app.core.config import get_settings
from app.main import create_app

BACKEND = Path(__file__).resolve().parents[2]
SCREENS = Path(os.environ.get("GOXL_SCREENS_DIR") or BACKEND.parent / "frontend")
FOLDERS = ("suite", "material-master", "notification-center", "prototype")
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "same-origin",
    "X-Robots-Tag": "noindex",
}


def build() -> FastAPI:
    app = create_app()

    @app.middleware("http")
    async def headers(
        request: Request, answer: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        reply = await answer(request)
        for name, value in HEADERS.items():
            reply.headers.setdefault(name, value)
        if request.url.path.startswith("/api/"):
            reply.headers.setdefault("Cache-Control", "private, no-store")  # nothing in between
        else:
            reply.headers["Cache-Control"] = "no-cache"  # ask again after a new version
        return reply

    for folder in FOLDERS:
        app.mount(f"/{folder}", StaticFiles(directory=SCREENS / folder, html=True), name=folder)

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/reset-password", methods=["GET", "HEAD"], include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(SCREENS / "suite" / "index.html")

    return app


def repeat(seconds: float, work: Callable[[], object]) -> None:
    """Do it for as long as the server runs. A failure is printed and tried again."""

    def loop() -> None:
        while True:
            try:
                work()
            except Exception as exc:
                print(f"{type(exc).__name__}: {exc}"[:500], file=sys.stderr, flush=True)
            time.sleep(seconds)

    threading.Thread(target=loop, daemon=True).start()


def main(only_fill: bool = False) -> int:
    import uvicorn
    from alembic import command
    from alembic.config import Config

    from app.cli import sync_registry
    from app.demo.seed import main as fill
    from app.main import build_registry
    from app.platform.jobs.public import run_due
    from app.platform.relay.public import run_once

    if not get_settings().demo:
        print("Only for a demonstration: set GOXL_DEMO=true.", file=sys.stderr)
        return 1
    config = Config(str(BACKEND / "alembic.ini"))
    command.upgrade(config, "heads")
    sync_registry(build_registry())
    if fill():
        return 1
    if only_fill:
        return 0
    app = build()
    repeat(3, run_once)
    repeat(60, run_due)
    # Render's own proxy is the only thing that can reach this port.
    uvicorn.run(
        app,
        host="0.0.0.0",  # noqa: S104
        port=int(os.environ.get("PORT", "8000")),
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_level="warning",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(only_fill=sys.argv[1:] == ["fill"]))
