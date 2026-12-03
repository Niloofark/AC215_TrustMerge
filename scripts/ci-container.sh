#!/usr/bin/env bash
# Add test tools to a throwaway container. The saved image stays byte-for-byte the same.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
part=$1
shift
if [[ ${TM_CI_PREBUILT:-0} != 1 ]]; then
    exec "$root/containers/$part/docker-shell.sh" "$@"
fi
case "$part" in
    api|worker|mcp|frontend) ;;
    *) exec "$root/containers/$part/docker-shell.sh" "$@" ;;
esac

network=bridge
if [[ ${TM_CI_NETWORK:-} == trustmerge-dev ]]; then network=trustmerge-dev; fi
scratch=$(mktemp -d)
reports="$scratch/reports"
tools="$scratch/tools"
mkdir -p "$reports" "$tools/bin"
chmod 1777 "$reports"
tools_container=
cleanup() {
    if [[ -n "$tools_container" ]]; then docker rm "$tools_container" >/dev/null; fi
    rm -rf -- "$scratch"
}
trap cleanup EXIT
suite=${TM_CI_SUITE:-}
if [[ $part == frontend || ( $part == mcp && ( $suite == unit || $suite == full ) ) ]]; then
    node_image=$(sed -n 's/^ARG FRONTEND_NODE_IMAGE=//p' "$root/containers/frontend/Dockerfile")
    tools_container=$(docker create "$node_image")
    docker cp "$tools_container:/usr/local/bin/node" "$tools/bin/node"
    if [[ $part == frontend ]]; then
        mkdir -p "$tools/lib/node_modules"
        docker cp "$tools_container:/usr/local/lib/node_modules/npm" "$tools/lib/node_modules/npm"
        ln -s ../lib/node_modules/npm/bin/npm-cli.js "$tools/bin/npm"
    fi
elif [[ ( $suite == integration || $suite == full ) && ( $part == api || $part == worker ) ]]; then
    redis_image=redis:7.4.2-bookworm@sha256:fbdbaea47b9ae4ecc2082ecdb4e1cea81e32176ffb1dcf643d422ad07427e5d9
    tools_container=$(docker create "$redis_image")
    docker cp -L "$tools_container:/usr/local/bin/redis-server" "$tools/bin/redis-server"
fi
status=0
docker run --rm --user 0 --entrypoint /bin/sh --network "$network" \
    --mount "type=bind,src=$root,dst=/checkout,readonly" \
    --mount "type=bind,src=$reports,dst=/reports" \
    --mount "type=bind,src=$tools,dst=/ci-tools,readonly" \
    -e "CI=${CI:-}" -e "TM_CI_PART=$part" -e "TM_CI_SUITE=${TM_CI_SUITE:-}" \
    "trustmerge-$part:latest" -eu -c '
        export PATH="/ci-tools/bin:$PATH"
        mkdir -p /repo/containers
        cp -R /checkout/containers/"$TM_CI_PART" /repo/containers/
        for name in api frontend; do
            if [ "$name" != "$TM_CI_PART" ]; then
                ln -s /checkout/containers/"$name" /repo/containers/"$name"
            fi
        done
        ln -s /checkout/data /repo/data
        ln -s /checkout/docs /repo/docs
        ln -s /checkout/docker-compose.yml /repo/docker-compose.yml
        cd /repo/containers/"$TM_CI_PART"
        rm -rf report.xml coverage.xml htmlcov .coverage system-report.xml test-results
        if [ "$TM_CI_PART" = frontend ]; then
            npm ci --no-audit --no-fund
        else
            chown -R app:app .
            runuser -u app -- uv sync --frozen
        fi
        trap '\''code=$?; for f in report.xml coverage.xml htmlcov system-report.xml test-results; do
            if [ -e "$f" ]; then cp -R "$f" /reports/; fi
        done; chmod -R a+rwX /reports; exit "$code"'\'' EXIT
        if [ "$TM_CI_PART" = frontend ]; then "$@"; else runuser -u app -- "$@"; fi
    ' sh "$@" || status=$?
cp -R "$reports/." "$root/containers/$part/"
exit "$status"
