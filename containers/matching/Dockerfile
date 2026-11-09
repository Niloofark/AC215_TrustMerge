# TrustMerge matching container.
# Debian slim Python, uv-managed venv outside /app, non-root user (same setup as ingestion)
# Python 3.12 because PyDI pins numpy<2.2.
FROM python:3.12-slim-bookworm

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

# docker-shell.sh mounts the repo at /repo with .git read-only, so an attached editor shows changes, diffs and
# history (commit from your computer). Git refuses a repository owned by another user unless it is marked safe.
RUN git config --system --add safe.directory /repo

# Switch to the new user
USER app
WORKDIR /app

# Copy dependency files first for better layer caching
COPY --chown=app:app pyproject.toml uv.lock ./

# Install dependencies in a separate layer (re-runs only when pyproject/uv.lock change)
RUN uv sync --frozen --no-install-project

# Copy the rest of the source code
COPY --chown=app:app . ./

# Entry point: runs the CLI, or opens a shell with no arguments
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
# No default command: with no arguments the entrypoint opens a shell
