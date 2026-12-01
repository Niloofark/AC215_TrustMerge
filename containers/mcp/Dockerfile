FROM python:3.12-slim-bookworm AS base
ARG APP_UID=1000
ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/.venv PATH="/.venv/bin:$PATH"
RUN pip install --no-cache-dir uv==0.12.23 && useradd -ms /bin/bash app -u "$APP_UID" && mkdir /app /.venv && chown app:app /app /.venv
USER app
WORKDIR /app
COPY --chown=app:app pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-dev --no-install-project
FROM base AS dev
RUN uv sync --frozen
COPY --chown=app:app . .
FROM base AS runtime
COPY --chown=app:app . .
RUN uv sync --frozen --no-dev
ENTRYPOINT ["trustmerge-mcp"]
