# The demonstration as one service: screens, back end, relay and schedule (app/demo/host.py).
# Build from the repository root: docker build -f deploy/demo/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/alembic.ini ./
COPY backend/app ./app
COPY frontend/suite /srv/frontend/suite
COPY frontend/material-master /srv/frontend/material-master
COPY frontend/notification-center /srv/frontend/notification-center
COPY deploy/demo/lets-encrypt-yr1.pem /srv/lets-encrypt-yr1.pem
# The government's price site leaves this public certificate out of its answer.
ENV GOXL_WPI_EXTRA_CA_FILE=/srv/lets-encrypt-yr1.pem PATH=/srv/backend/.venv/bin:$PATH PYTHONUNBUFFERED=1
CMD ["python", "-W", "ignore", "-m", "app.demo.host"]
