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
# Git and the GitHub CLI, so you can commit, push and open pull requests from the shell. gh is Git's login for
# github.com, and github.com SSH addresses (git@github.com:...) use HTTPS here, because the images have no SSH;
# your computer's .git/config is unchanged. docker-shell.sh gives the shell a home folder at /devhome in a Docker
# volume, so logins and settings are kept; tools installed there in ~/.local/bin are on the PATH, after the
# project's own. /repo is marked safe because Git refuses a repository owned by another user.
# So are the MaDI-Bench clones that tests/integration/test_madi_vendored.py checks, which are separate repositories.
USER root
# The SHA-256 of that version's .deb files is written here, so a download that differs fails the build. Every part's
# Dockerfile has this block; to change the gh version, change these three lines in all six.
ARG GH_VERSION=2.103.3
ARG GH_SHA256_AMD64=e3bafef96328d1a67de3a968bdfe1cc2ffd58cf6aba8b5e201356897ed06bb3d
ARG GH_SHA256_ARM64=cac3ff84b60b68e64cca69f31f303210c26320361cc3286b773655d4226b7b06
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git && \
    arch="$(dpkg --print-architecture)" && \
    case "$arch" in amd64) sum="$GH_SHA256_AMD64" ;; arm64) sum="$GH_SHA256_ARM64" ;; \
        *) echo "No gh checksum for $arch" >&2; exit 1 ;; esac && \
    curl -fsSLo /tmp/gh.deb "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_linux_${arch}.deb" && \
    echo "$sum  /tmp/gh.deb" | sha256sum -c - && \
    apt-get install -y --no-install-recommends /tmp/gh.deb && \
    rm -rf /var/lib/apt/lists/* /tmp/gh.deb && \
    git config --system --add safe.directory /repo && \
    git config --system --add safe.directory /repo/data/upstream/madi && \
    git config --system --add safe.directory /repo/data/raw/MaDI-Bench && \
    git config --system credential.https://github.com.helper '!gh auth git-credential' && \
    git config --system url.https://github.com/.insteadOf git@github.com: && \
    git config --system --add url.https://github.com/.insteadOf ssh://git@github.com/ && \
    mkdir -p /devhome && chown app:app /devhome
ENV PATH="$PATH:/devhome/.local/bin"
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
