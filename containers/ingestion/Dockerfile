# TrustMerge ingestion container.
# Debian slim Python, uv-managed venv outside /app, non-root user
# Python 3.12 because PyDI pins numpy<2.2.
FROM python:3.12-slim-bookworm

# git is needed to install PyDI from GitHub
ARG DEBIAN_PACKAGES="git"

# Prevent apt from showing prompts
ENV DEBIAN_FRONTEND=noninteractive

# Python wants UTF-8 locale
ENV LANG=C.UTF-8

# Tell Python to disable buffering so we don't lose any logs.
ENV PYTHONUNBUFFERED=1

# Tell uv to copy packages from the wheel into the site-packages
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/home/app/.venv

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
    pip install --no-cache-dir uv && \
    useradd -ms /bin/bash app -d /home/app -u 1000 && \
    mkdir -p /app /output && \
    chown app:app /app /output

# Switch to the new user
USER app
WORKDIR /app

# Copy dependency files first for better layer caching
COPY --chown=app:app pyproject.toml uv.lock ./

# Install dependencies in a separate layer (re-runs only when pyproject/uv.lock change)
RUN uv sync --frozen --no-install-project

# Copy the rest of the source code (src/companies is excluded by .dockerignore)
COPY --chown=app:app . ./

# The companies data is mounted read-only at /companies; outputs go to /output
ENV COMPANIES_DIR=/companies \
    OUTPUT_DIR=/output

# Entry point: runs the CLI, or opens a shell with `shell`
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
CMD ["--all"]
