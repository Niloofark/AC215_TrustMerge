# TrustMerge evaluation container (course pattern: python 3.12 slim + uv, non-root user)
FROM python:3.12-slim-bookworm AS base

# Pinned uv binary, copied from its official image.
COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /uvx /usr/local/bin/

# Unbuffered logs, no .pyc files, venv at /home/app/.venv and on PATH (so `tm-eval` works directly).
# The venv is outside /app, so docker-shell.sh can mount the code over /app without hiding it.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/home/app/.venv \
    UV_LINK_MODE=copy \
    PATH="/home/app/.venv/bin:$PATH"

# Run as a non-root user. docker-shell.sh passes your user ID, so files created in the mounted /app belong to you.
ARG APP_UID=1000
RUN useradd -ms /bin/bash -u "$APP_UID" app && mkdir -p /app && chown app:app /app
WORKDIR /app
USER app

# Dependencies first (cached layer), then the code.
# --frozen: install exactly what uv.lock says; --no-dev: no test tools in the image
COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# data/ is mounted at /data (docker-shell.sh / docker-compose.yml); results go to /data/eval
ENTRYPOINT ["/bin/bash", "./docker-entrypoint.sh"]

# Development image for docker-shell.sh. The dev dependency group (pytest) and the project's editable
# install, which points at /app/src, are set up before the code is copied, so a code change only repeats
# the copy: nothing is downloaded, and it works offline.
FROM base AS dev
# Git, so an editor attached to the shell shows changes, diffs and history. docker-shell.sh mounts .git read-only,
# so commit from your computer. /repo is marked safe because Git refuses a repository owned by another user.
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* && \
    git config --system --add safe.directory /repo
USER app
RUN mkdir -p src/trustmerge_eval && touch src/trustmerge_eval/__init__.py && uv sync --frozen
COPY --chown=app:app src ./src
COPY --chown=app:app docker-entrypoint.sh ./

# Runtime image. It is the last stage, so Compose builds it by default.
FROM base AS runtime
COPY --chown=app:app src ./src
COPY --chown=app:app docker-entrypoint.sh ./
RUN uv sync --frozen --no-dev
