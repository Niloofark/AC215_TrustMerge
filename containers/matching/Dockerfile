# TrustMerge matching container.
# Debian slim Python, uv-managed venv outside /app, non-root user (same setup as ingestion)
# Python 3.12 because PyDI pins numpy<2.2.
FROM python:3.12-slim-bookworm AS base

# git is needed to install PyDI from GitHub; build-essential (gcc) compiles packages with no ARM wheel, like pyxdameraulevenshtein
ARG DEBIAN_PACKAGES="git build-essential"

# Prevent apt from showing prompts
ENV DEBIAN_FRONTEND=noninteractive

# Python wants UTF-8 locale
ENV LANG=C.UTF-8

# Tell Python to disable buffering so we don't lose any logs.
ENV PYTHONUNBUFFERED=1

# Tell uv to copy packages from the wheel into the site-packages
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/home/app/.venv
# On PATH as well, so `docker exec` and editor terminals, which skip the entrypoint, find the venv too.
ENV PATH="/home/app/.venv/bin:$PATH"

# User ID of the app user. docker-shell.sh passes yours, so files created in the mounted /app belong to you.
ARG APP_UID=1000

# Ensure we have an up to date baseline, install dependencies and
# create a user so we don't run the app as root
RUN set -ex; \
    for i in $(seq 1 8); do mkdir -p "/usr/share/man/man${i}"; done && \
    apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends $DEBIAN_PACKAGES && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir uv==0.13.6 && \
    useradd -ms /bin/bash app -d /home/app -u "$APP_UID" && \
    mkdir -p /app /data && \
    chown app:app /app /data

# Switch to the new user
USER app
WORKDIR /app

# Copy dependency files first for better layer caching
COPY --chown=app:app pyproject.toml uv.lock ./

# Install dependencies in a separate layer (re-runs only when pyproject/uv.lock change)
RUN uv sync --frozen --no-install-project

# Entry point: runs the CLI, or opens a shell with no arguments
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
# No default command: with no arguments the entrypoint opens a shell

# Development image for docker-shell.sh. Its tools come before the code, so a code change only repeats the copy.
FROM base AS dev
# Git and the GitHub CLI, so you can commit, push and open pull requests from the shell. gh is Git's login for
# github.com, and github.com SSH addresses (git@github.com:...) use HTTPS here, because the images have no SSH;
# your computer's .git/config is unchanged. docker-shell.sh gives the shell a home folder at /devhome in a Docker
# volume, so logins and settings are kept; tools installed there in ~/.local/bin are on the PATH, after the
# project's own. /repo is marked safe because Git refuses a repository owned by another user.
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
    git config --system credential.https://github.com.helper '!gh auth git-credential' && \
    git config --system url.https://github.com/.insteadOf git@github.com: && \
    git config --system --add url.https://github.com/.insteadOf ssh://git@github.com/ && \
    mkdir -p /devhome && chown app:app /devhome
ENV PATH="$PATH:/devhome/.local/bin"
USER app
COPY --chown=app:app . ./

# Runtime image. It is the last stage, so Compose builds it by default, without the dev stage's tools.
FROM base AS runtime
COPY --chown=app:app . ./
