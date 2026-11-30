# TrustMerge worker: takes queued jobs from Redis and runs the ingestion, matching and fusion command-line tools.
# The build context is ./containers (Compose: dockerfile worker/Dockerfile), because the image holds the code of
# all three tools. The worker never imports their code; it runs their command-line tools, each in its own venv.
FROM python:3.12-slim-bookworm AS base

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/home/app/.venv \
    PATH="/home/app/.venv/bin:$PATH"

# User ID of the app user. docker-shell.sh passes yours, so files created in the mounted /app belong to you.
ARG APP_UID=1000

# /e2e is where scripts/check.sh e2e mounts a volume that the API and the worker share (both run as the app user).
RUN set -ex; \
    apt-get update && \
    apt-get upgrade -y && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir uv==0.13.6 && \
    useradd -ms /bin/bash app -d /home/app -u "$APP_UID" && \
    mkdir -p /app /data /e2e && \
    chown app:app /app /data /e2e

USER app
WORKDIR /app

# One venv per stage tool in /opt/venvs/<part>, built from that part's own pyproject.toml and uv.lock.
# git is needed to install PyDI from GitHub; build-essential compiles packages that have no wheel for this CPU.
FROM base AS stages
USER root
# No download cache in the layers: the venvs are all that is kept.
ENV UV_NO_CACHE=1
RUN apt-get update && apt-get install -y --no-install-recommends git build-essential && \
    apt-get clean && rm -rf /var/lib/apt/lists/*
# Dependencies first, so a code change does not reinstall them.
COPY ingestion/pyproject.toml ingestion/uv.lock /opt/ingestion/
COPY matching/pyproject.toml matching/uv.lock /opt/matching/
COPY fusion/pyproject.toml fusion/uv.lock /opt/fusion/
RUN set -e; for part in ingestion matching fusion; do \
        UV_PROJECT_ENVIRONMENT=/opt/venvs/$part uv sync --project /opt/$part --frozen --no-dev --no-install-project; \
    done
COPY ingestion/*.py /opt/ingestion/
COPY matching/*.py /opt/matching/
COPY fusion/src /opt/fusion/src
# Fusion is a package (its `fusion-run` command): install it, editable, from /opt/fusion/src.
RUN UV_PROJECT_ENVIRONMENT=/opt/venvs/fusion uv sync --project /opt/fusion --frozen --no-dev

# Development image for docker-shell.sh: the worker's dev tools, a real redis-server for its tests, and no stage
# venvs, so the check stays fast.
FROM base AS dev
# Git and the GitHub CLI, so you can commit, push and open pull requests from the shell. gh is Git's login for
# github.com, and github.com SSH addresses (git@github.com:...) use HTTPS here, because the images have no SSH;
# your computer's .git/config is unchanged. docker-shell.sh gives the shell a home folder at /devhome in a Docker
# volume, so logins and settings are kept; tools installed there in ~/.local/bin are on the PATH, after the
# project's own. /repo is marked safe because Git refuses a repository owned by another user.
USER root
# The SHA-256 of that version's .deb files is written here, so a download that differs fails the build. Every part's
# Dockerfile has this block; to change the gh version, change these three lines in every Dockerfile that has them.
ARG GH_VERSION=2.103.3
ARG GH_SHA256_AMD64=e3bafef96328d1a67de3a968bdfe1cc2ffd58cf6aba8b5e201356897ed06bb3d
ARG GH_SHA256_ARM64=cac3ff84b60b68e64cca69f31f303210c26320361cc3286b773655d4226b7b06
# redis-server is for the tests, which start their own.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git redis-server && \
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
COPY --chown=app:app worker/pyproject.toml worker/uv.lock ./
RUN mkdir -p src/tm_worker && touch src/tm_worker/__init__.py && uv sync --frozen
COPY --chown=app:app worker/src ./src
COPY --chown=app:app worker/docker-entrypoint.sh ./
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]

# Runtime image. It is the last stage, so Compose builds it by default.
FROM base AS runtime
COPY --from=stages /opt /opt
COPY worker/frozen /opt/tm_worker/frozen
COPY --chown=app:app worker/pyproject.toml worker/uv.lock ./
RUN mkdir -p src/tm_worker && touch src/tm_worker/__init__.py && uv sync --frozen --no-dev
COPY --chown=app:app worker/src ./src
COPY --chown=app:app worker/docker-entrypoint.sh ./
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
CMD ["tm-worker"]
