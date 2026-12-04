# Single-service image: the dashboard, the API and an embedded worker in one container.
# Used for free hosting (docs/DEPLOY.md) and VPS installs (docs/VPS.md, published to ghcr.io by
# .github/workflows/image.yml). docker-compose.yml runs them as separate services instead.

# The dashboard is plain files, so build it on the build machine's own platform (fast) for every target platform.
FROM --platform=$BUILDPLATFORM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
COPY --from=web /web/dist /app/static

RUN useradd --create-home --uid 10001 acos
USER acos
ENV STATIC_DIR=/app/static \
    RUN_WORKER_IN_API=true \
    ENVIRONMENT=production
EXPOSE 8000

# Migrations run on start; the worker runs inside the API process.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
