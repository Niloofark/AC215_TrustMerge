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
reports=$(mktemp -d)
chmod 1777 "$reports"
trap 'rm -rf -- "$reports"' EXIT
status=0
docker run --rm --user 0 --entrypoint /bin/sh --network "$network" \
    --mount "type=bind,src=$root,dst=/checkout,readonly" \
    --mount "type=bind,src=$reports,dst=/reports" \
    -e "CI=${CI:-}" -e "TM_CI_PART=$part" -e "TM_CI_SUITE=${TM_CI_SUITE:-}" \
    "trustmerge-$part:latest" -eu -c '
        if [ "$TM_CI_PART" = frontend ]; then
            apk add --no-cache bash nodejs npm
        elif [ "$TM_CI_SUITE" = integration ] && { [ "$TM_CI_PART" = api ] || [ "$TM_CI_PART" = worker ]; }; then
            apt-get update
            apt-get install -y --no-install-recommends redis-server
        fi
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
        rm -rf report.xml coverage.xml .coverage system-report.xml test-results
        if [ "$TM_CI_PART" = frontend ]; then
            npm ci --no-audit --no-fund
        else
            chown -R app:app .
            runuser -u app -- uv sync --frozen
        fi
        trap '\''code=$?; for f in report.xml coverage.xml .coverage system-report.xml test-results; do
            if [ -e "$f" ]; then cp -R "$f" /reports/; fi
        done; chmod -R a+rwX /reports; exit "$code"'\'' EXIT
        if [ "$TM_CI_PART" = frontend ]; then "$@"; else runuser -u app -- "$@"; fi
    ' sh "$@" || status=$?
cp -R "$reports/." "$root/containers/$part/"
exit "$status"
