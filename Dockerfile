# Stage 1: build the web app
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: API, MCP server and the built web app in one image
FROM python:3.13-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
RUN useradd --create-home --uid 10001 twiggy
COPY backend/pyproject.toml backend/
COPY backend/app backend/app
RUN pip install ./backend
COPY backend/alembic.ini backend/
COPY backend/alembic backend/alembic
COPY scripts scripts
COPY --from=web /web/dist frontend/dist
COPY docker/start.sh /srv/start.sh
RUN mkdir -p data/source && chown -R twiggy:twiggy /srv && chmod +x /srv/start.sh
USER twiggy
ENV STATIC_DIR=/srv/frontend/dist TWIGGY_DATA_DIR=/srv/data/source/original PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz',timeout=4)"
CMD ["/srv/start.sh"]
