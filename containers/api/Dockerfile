# TrustMerge API: FastAPI service behind the review application.
# Same base and uv setup as the course containers.
FROM python:3.12-slim-bookworm AS base

ARG DEBIAN_PACKAGES="curl"
# User ID of the app user. docker-shell.sh passes yours, so files created in the mounted /app belong to you.
ARG APP_UID=1000

ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/.venv
ENV PATH="/.venv/bin:$PATH"

RUN set -ex; \
    apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends $DEBIAN_PACKAGES && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir uv==0.12.23 && \
    useradd -ms /bin/bash app -d /home/app -u "$APP_UID" && \
    mkdir -p /app /.venv /data && \
    chown app:app /app /.venv /data

USER app
WORKDIR /app

# Dependencies first, so code changes do not reinstall them.
COPY --chown=app:app pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-dev --no-install-project

ENV TM_RUNS_DIR=/data/runs \
    TM_REVIEWS_DIR=/data/reviews \
    PORT=9000
EXPOSE 9000

ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]

# Development image for docker-shell.sh. The dev dependency group (pytest, ruff, httpx) and the project's editable
# install, which points at /app/src, are set up before the code is copied, so a code change only repeats
# the copy: nothing is downloaded, and it works offline.
FROM base AS dev
# Git, so an editor attached to the shell shows changes, diffs and history. docker-shell.sh mounts .git read-only,
# so commit from your computer. /repo is marked safe because Git refuses a repository owned by another user.
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* && \
    git config --system --add safe.directory /repo
USER app
RUN mkdir -p src/trustmerge_api && touch src/trustmerge_api/__init__.py && uv sync --frozen
COPY --chown=app:app . ./

# Runtime image. It is the last stage, so Compose builds it by default.
FROM base AS runtime
COPY --chown=app:app . ./
RUN uv sync --frozen --no-dev
