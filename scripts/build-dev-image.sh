#!/usr/bin/env bash
set -euo pipefail
image=$1
shift
if [[ ${TM_CI_PREBUILT:-0} == 1 ]]; then
    docker image inspect "$image" >/dev/null
else
    docker build -t "$image" "$@" >&2
fi
