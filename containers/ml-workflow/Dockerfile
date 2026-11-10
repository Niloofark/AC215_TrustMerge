# TrustMerge ML workflow container: compiles the Kubeflow pipelines and submits them to Agent Platform.
# Like the course's ml-workflow image (dlops-io/ml-workflow, src/workflow): Debian slim Python, the Google Cloud
# CLI, a uv-managed venv, a non-root user. Python 3.12 like the other parts.
FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/.venv
# On PATH as well, so `docker exec` and editor terminals, which skip the entrypoint, find the venv too.
ENV PATH="/.venv/bin:$PATH"

# User ID of the app user. docker-shell.sh passes yours, so files created in the mounted repo belong to you.
ARG APP_UID=1000

# https Debian mirrors (some networks block plain-http apt), then the basics
RUN find /etc/apt -type f \( -name '*.list' -o -name '*.sources' \) \
        -exec sed -i 's|http://deb.debian.org|https://deb.debian.org|g' {} + && \
    apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates gnupg git && \
    rm -rf /var/lib/apt/lists/*

# The Google Cloud CLI (gcloud), for uploading compiled pipelines and looking at runs
RUN echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
        > /etc/apt/sources.list.d/google-cloud-sdk.list && \
    curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg | \
        gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg && \
    apt-get update && \
    apt-get install -y --no-install-recommends google-cloud-cli && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv==0.13.6 && \
    useradd -ms /bin/bash app -d /home/app -u "$APP_UID" && \
    mkdir -p /app /.venv && \
    chown app:app /app /.venv

USER app
WORKDIR /app

# Dependencies first, for layer caching
COPY --chown=app:app pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen

COPY --chown=app:app . ./

ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
