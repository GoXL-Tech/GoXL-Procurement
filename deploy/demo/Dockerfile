# The demonstration as one service: screens, back end, relay and schedule (app/demo/host.py),
# with a filled database inside for when no other is named (start.sh).
# Build from the repository root: docker build -f deploy/demo/Dockerfile .
FROM python:3.12-slim AS tools
RUN pip install --no-cache-dir uv==0.11.32
FROM postgres:16
COPY --from=tools /usr/local/bin/uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python UV_PYTHON=3.12 UV_NO_CACHE=1
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/alembic.ini ./
COPY backend/app ./app
COPY frontend/suite /srv/frontend/suite
COPY frontend/material-master /srv/frontend/material-master
COPY frontend/notification-center /srv/frontend/notification-center
COPY frontend/prototype /srv/frontend/prototype
COPY deploy/demo /srv/deploy
# The government's price site leaves this public certificate out of its answer.
COPY --from=tools /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
ENV GOXL_WPI_EXTRA_CA_FILE=/srv/deploy/lets-encrypt-yr1.pem PATH=/srv/backend/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 GOXL_DEMO=true GOXL_ENVIRONMENT=staging GOXL_AI_PROVIDER=none
RUN python -m compileall -q app && useradd goxl && install -d -o goxl /srv/data
USER goxl
RUN sh /srv/deploy/fill.sh
ENTRYPOINT []
CMD ["sh", "/srv/deploy/start.sh"]
