"""ASGI entry point: `uvicorn app.asgi:app`.

Until core.identity lands (Phase 1, PR 3) no authenticator is installed, so every
protected route answers 401. This is intentional: there is no demo login.
"""

from app.main import create_app

app = create_app()
