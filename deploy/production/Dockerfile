# The back end for a real company: the API, the relay and the scheduler run from this one image
# (docker-compose.yml). Build from the repository root.
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32 && useradd --create-home goxl
ENV UV_NO_CACHE=1 PYTHONUNBUFFERED=1 PATH=/srv/backend/.venv/bin:$PATH GOXL_ENVIRONMENT=production
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/alembic.ini ./
COPY backend/app ./app
# The government price site leaves this public certificate out of its answer.
COPY deploy/demo/lets-encrypt-yr1.pem /srv/lets-encrypt-yr1.pem
ENV GOXL_WPI_EXTRA_CA_FILE=/srv/lets-encrypt-yr1.pem
RUN python -m compileall -q app
USER goxl
CMD ["uvicorn", "app.asgi:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--log-level", "warning"]
