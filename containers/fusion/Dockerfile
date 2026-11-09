# TrustMerge fusion container (team guide: python 3.12 + uv, course container pattern)
FROM python:3.12-slim-bookworm AS base

# Pinned uv binary, copied from its official image.
COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /uvx /usr/local/bin/

# Unbuffered logs, no .pyc files, venv at /home/app/.venv and on PATH (so `fusion-run` works directly).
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

# dependencies first (cached layer), then the code
# --frozen: install exactly what uv.lock says; --no-dev: skip pytest/jsonschema
COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# data/ is mounted at /data (docker-shell.sh / docker-compose.yml)
ENTRYPOINT ["/bin/bash", "./docker-entrypoint.sh"]

# Development image for docker-shell.sh. The dev dependency group (pytest, jsonschema) and the project's editable
# install, which points at /app/src, are set up before the code is copied, so a code change only repeats
# the copy: nothing is downloaded, and it works offline.
FROM base AS dev
# Git and the GitHub CLI, so you can commit, push and open pull requests from the shell; gh is also Git's login
# for github.com. curl installs optional tools such as Claude Code. docker-shell.sh gives the shell a home folder
# at /devhome in a Docker volume that every part's shell shares, so logins and settings are kept; tools installed
# there in ~/.local/bin are on the PATH. /repo is marked safe because Git refuses a repository owned by another user.
# So are the MaDI-Bench clones that tests/test_madi_vendored.py checks, which are separate repositories.
USER root
ARG GH_VERSION=2.103.3
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git && \
    curl -fsSLo /tmp/gh.deb "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_linux_${TARGETARCH}.deb" && \
    echo "$(curl -fsSL "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_checksums.txt" | \
        awk -v f="gh_${GH_VERSION}_linux_${TARGETARCH}.deb" '$2 == f {print $1}')  /tmp/gh.deb" | sha256sum -c - && \
    apt-get install -y --no-install-recommends /tmp/gh.deb && \
    rm -rf /var/lib/apt/lists/* /tmp/gh.deb && \
    git config --system --add safe.directory /repo && \
    git config --system --add safe.directory /repo/data/upstream/madi && \
    git config --system --add safe.directory /repo/data/raw/MaDI-Bench && \
    git config --system credential.https://github.com.helper '!gh auth git-credential' && \
    mkdir -p /devhome && chown app:app /devhome
ENV PATH="/devhome/.local/bin:$PATH"
USER app
RUN mkdir -p src/fusion_engine && touch src/fusion_engine/__init__.py && uv sync --frozen
COPY --chown=app:app src ./src
COPY --chown=app:app tests ./tests
COPY --chown=app:app docker-entrypoint.sh ./

# Runtime image. It is the last stage, so Compose builds it by default.
FROM base AS runtime
COPY --chown=app:app src ./src
COPY --chown=app:app tests ./tests
COPY --chown=app:app docker-entrypoint.sh ./
RUN uv sync --frozen --no-dev
