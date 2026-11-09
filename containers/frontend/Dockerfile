# Development image for docker-shell.sh: Node with the exact dependencies from package-lock.json, installed
# as the image's node user where the script mounts this folder (/repo/containers/frontend in the repo at /repo).
FROM node:22-bookworm-slim AS dev
# Git and the GitHub CLI, so you can commit, push and open pull requests from the shell. gh is Git's login for
# github.com, and github.com SSH addresses (git@github.com:...) use HTTPS here, because the images have no SSH;
# your computer's .git/config is unchanged. docker-shell.sh gives the shell a home folder at /devhome in a Docker
# volume, so logins and settings are kept; tools installed there in ~/.local/bin are on the PATH, after the
# project's own. /repo is marked safe because Git refuses a repository owned by another user.
ARG GH_VERSION=2.103.3
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git && \
    arch="$(dpkg --print-architecture)" && \
    curl -fsSLo /tmp/gh.deb "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_linux_${arch}.deb" && \
    echo "$(curl -fsSL "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_checksums.txt" | \
        awk -v f="gh_${GH_VERSION}_linux_${arch}.deb" '$2 == f {print $1}')  /tmp/gh.deb" | sha256sum -c - && \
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

# Build stage: install exact dependencies from package-lock.json and build the static app.
FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

# Serve stage: nginx serves dist/ and forwards /api/ to the API container.
FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
