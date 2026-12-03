# check=skip=SecretsUsedInArgOrEnv
# (Docker's lint would flag the runtime stage's ENV API_KEY: it is an empty default, not a secret. Cloud Run sets the
# real key, from Secret Manager, when the container starts, so it is never in the image.)
# Development image for docker-shell.sh: Node with the exact dependencies from package-lock.json, installed
# as the image's node user where the script mounts this folder (/repo/containers/frontend in the repo at /repo).
# CI reads this default to run the same Node tools inside the runtime image.
ARG FRONTEND_NODE_IMAGE=node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb
FROM ${FRONTEND_NODE_IMAGE} AS dev
# Git and the GitHub CLI, so you can commit, push and open pull requests from the shell. gh is Git's login for
# github.com, and github.com SSH addresses (git@github.com:...) use HTTPS here, because the images have no SSH;
# your computer's .git/config is unchanged. docker-shell.sh gives the shell a home folder at /devhome in a Docker
# volume, so logins and settings are kept; tools installed there in ~/.local/bin are on the PATH, after the
# project's own. /repo is marked safe because Git refuses a repository owned by another user.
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
    git config --system --add url.https://github.com/.insteadOf ssh://git@github.com/
ENV PATH="$PATH:/devhome/.local/bin"
# User ID of the node user. docker-shell.sh passes yours, so files created in the container belong to you.
ARG APP_UID=1000
RUN if [ "$APP_UID" != "1000" ]; then usermod -u "$APP_UID" node; fi && \
    mkdir -p /repo/containers/frontend /devhome && chown -R node:node /repo /devhome
USER node
WORKDIR /repo/containers/frontend
COPY --chown=node:node package.json package-lock.json ./
RUN npm ci
CMD ["bash"]

# Build stage: install exact dependencies from package-lock.json and build the static app. The output is static
# files, so the stage runs on the machine's own platform even when the image is built for another one
# (`--platform linux/amd64` on an Apple chip): no emulation.
FROM --platform=$BUILDPLATFORM ${FRONTEND_NODE_IMAGE} AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

# Serve stage: nginx serves dist/ and forwards /api/ to the API. The image's start-up script renders every file in
# /etc/nginx/templates/*.template into /etc/nginx/conf.d/ (envsubst, with the environment's variables), so this one
# replaces the packaged default.conf: the template has the same name, and the script runs after the one that edits
# that file. API_UPSTREAM is where /api/ goes: the Compose service by default, the API's https URL on Cloud Run
# (scripts/deploy.sh app). API_KEY is the API's key, which nginx adds to every call: empty by default (Compose, where
# the API has no key; nginx then sends no header), and Cloud Run sets it from Secret Manager. It has to be set, even
# empty: the script leaves the placeholder of an unset name as it is, and nginx rejects that.
# NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 makes the script put the DNS servers from /etc/resolv.conf in
# NGINX_LOCAL_RESOLVERS, which the template uses to look the API up at request time.
# NGINX_ENVSUBST_FILTER limits the script's substitution to those three names (the script exports NGINX_LOCAL_RESOLVERS
# itself): by default it replaces every variable of the environment that the template spells as $name or ${name}.
FROM nginx:1.27-bookworm@sha256:6784fb0834aa7dbbe12e3d7471e69c290df3e6ba810dc38b34ae33d3c1c05f7d AS runtime
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
ENV API_UPSTREAM=http://api:9000 \
    API_KEY="" \
    NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 \
    NGINX_ENVSUBST_FILTER='^(API_UPSTREAM|API_KEY|NGINX_LOCAL_RESOLVERS)$'
EXPOSE 80
