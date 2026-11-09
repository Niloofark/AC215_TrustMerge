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
# Git and the GitHub CLI, so you can commit, push and open pull requests from the shell; gh is also Git's login
# for github.com. curl installs optional tools such as Claude Code. docker-shell.sh gives the shell a home folder
# at /devhome in a Docker volume that every part's shell shares, so logins and settings are kept; tools installed
# there in ~/.local/bin are on the PATH. /repo is marked safe because Git refuses a repository owned by another user.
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
    git config --system credential.https://github.com.helper '!gh auth git-credential' && \
    mkdir -p /devhome && chown app:app /devhome
ENV PATH="/devhome/.local/bin:$PATH"
USER app
RUN mkdir -p src/trustmerge_api && touch src/trustmerge_api/__init__.py && uv sync --frozen
COPY --chown=app:app . ./

# Runtime image. It is the last stage, so Compose builds it by default.
FROM base AS runtime
COPY --chown=app:app . ./
RUN uv sync --frozen --no-dev
