# Development image for docker-shell.sh: Node with the exact dependencies from package-lock.json, installed
# as the image's node user where the script mounts this folder (/repo/containers/frontend in the repo at /repo).
FROM node:22-bookworm-slim AS dev
# Git, so an editor attached to the shell shows changes, diffs and history. docker-shell.sh mounts .git read-only,
# so commit from your computer. /repo is marked safe because Git refuses a repository owned by another user.
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* && \
    git config --system --add safe.directory /repo
# User ID of the node user. docker-shell.sh passes yours, so files created in the container belong to you.
ARG APP_UID=1000
RUN if [ "$APP_UID" != "1000" ]; then usermod -u "$APP_UID" node; fi && \
    mkdir -p /repo/containers/frontend && chown -R node:node /repo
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
