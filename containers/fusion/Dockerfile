# TrustMerge fusion container (team guide: python 3.12 + uv, course container pattern)
FROM python:3.12-slim-bookworm

# Pinned uv binary, copied from its official image.
COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /uvx /usr/local/bin/

# Unbuffered logs, no .pyc files, venv at /app/.venv and on PATH (so `fusion-run` works directly).
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

# Run as a non-root user.
RUN useradd -ms /bin/bash app && mkdir -p /app && chown app:app /app
WORKDIR /app
USER app

# dependencies first (cached layer), then the code
# --frozen: install exactly what uv.lock says; --no-dev: skip pytest/jsonschema
COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY --chown=app:app src ./src
COPY --chown=app:app tests ./tests
COPY --chown=app:app docker-entrypoint.sh ./
RUN uv sync --frozen --no-dev

# data/ is mounted at /data (docker-shell.sh / docker-compose.yml)
ENTRYPOINT ["/bin/bash", "./docker-entrypoint.sh"]
