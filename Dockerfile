
FROM ghcr.io/astral-sh/uv:0.13.13 AS uv
FROM node:24-alpine AS frontend

WORKDIR /fe
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/tsconfig.json frontend/tsconfig.app.json frontend/tsconfig.node.json frontend/vite.config.ts frontend/index.html ./
COPY frontend/public ./public
COPY frontend/src ./src
RUN npm run build


FROM python:3.12-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install --yes --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /app

FROM base AS dependencies

COPY api/pyproject.toml api/uv.lock api/.python-version ./api/
RUN uv sync --project api --locked --no-dev --no-install-project

COPY api/src/autozakaz ./api/src/autozakaz
RUN uv sync --project api --locked --no-dev

COPY --from=frontend /fe/dist ./frontend/dist

FROM dependencies AS demo-builder

ARG DEMO_STORES=150
RUN mkdir -p /app/data /app/artifacts /app/reports \
    && python -m autozakaz all --stores "$DEMO_STORES"

FROM dependencies AS runtime

RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-log-init --home-dir /app --shell /usr/sbin/nologin app \
    && mkdir -p /app/data /app/artifacts /app/reports \
    && chown -R 10001:10001 /app/data /app/artifacts /app/reports

ENV DATA_DIR=/app/data \
    ARTIFACTS_DIR=/app/artifacts \
    REPORTS_DIR=/app/reports \
    AUTOZAKAZ_HOST=0.0.0.0 \
    AUTOZAKAZ_PORT=8000

USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import json,os,urllib.request; port=os.environ.get('AUTOZAKAZ_PORT','8000'); response=urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health',timeout=3); assert json.load(response)['status']=='ok'"]

CMD ["sh", "-c", "exec python -m uvicorn autozakaz.api:app --host \"$AUTOZAKAZ_HOST\" --port \"$AUTOZAKAZ_PORT\" --workers 1"]

FROM runtime AS production

FROM production AS demo

COPY --from=demo-builder --chown=10001:10001 /app/data/daily.parquet /app/data/daily.parquet
COPY --from=demo-builder --chown=10001:10001 /app/data/metadata.json /app/data/metadata.json
COPY --from=demo-builder --chown=10001:10001 /app/artifacts/ /app/artifacts/
COPY --from=demo-builder --chown=10001:10001 /app/reports/ /app/reports/

FROM production AS development

USER root
COPY tests ./tests
COPY pytest.ini ruff.toml ./
COPY frontend ./frontend
RUN uv sync --project api --locked \
    && chown -R 10001:10001 /app/tests
USER 10001:10001

CMD ["sh", "-c", "exec python -m uvicorn autozakaz.api:app --host \"$AUTOZAKAZ_HOST\" --port \"$AUTOZAKAZ_PORT\" --workers 1 --reload"]
