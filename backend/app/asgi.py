"""ASGI entry point: `uvicorn app.asgi:app`.

Sessions come from the identity module. There are no demo logins; users are created by
registration (organisations / vendors) or by an organisation's Super Admin.
"""

from app.main import create_app

app = create_app()
