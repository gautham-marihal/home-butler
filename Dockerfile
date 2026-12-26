# syntax=docker/dockerfile:1

# The web page (React): built here, only its static files go into the final image.
FROM node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.14-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /build

# Packages first, from the lock file, so code changes do not reinstall them.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-install-project
COPY backend/src ./src
RUN uv sync --locked --no-editable

FROM python:3.14-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    APP_ENV=production \
    DATABASE_URL=sqlite:////app/data/home_butler.db \
    FRONTEND_DIST=/app/frontend/dist
WORKDIR /app

# Debian's security fixes reach the base image days later: install them now.
# ffmpeg takes still frames out of kitchen videos sent to the Telegram bot.
# The app runs from /opt/venv (built by uv), so the base image's pip is not needed.
# Removing it also drops the old setuptools code that pip carries inside it.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && apt-get install --yes --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes pip \
    && rm -rf /usr/local/lib/python3.*/ensurepip \
    && useradd --create-home --uid 1000 butler \
    && mkdir -p /app/data && chown butler:butler /app/data

COPY --from=build /opt/venv /opt/venv
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY --from=web /web/dist ./frontend/dist

USER butler
EXPOSE 8000
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

CMD ["sh", "-c", "alembic upgrade head && uvicorn home_butler.main:app --host 0.0.0.0 --port 8000 --no-access-log"]
