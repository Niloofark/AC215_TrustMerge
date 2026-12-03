#!/usr/bin/env bash
# Build, save or load a single image for this checkout. CI stores the archive between runners.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
operation=${1:?Expected build, save or load}
key=${2:?Expected image name}
revision=${3:?Expected candidate SHA}
folder=${4:-}
[[ "$revision" =~ ^[a-f0-9]{40}$ ]] || exit 2
part=${key#*-}
case "$key" in
    dev-ingestion|dev-fusion|dev-matching|dev-evaluation|dev-ml-workflow)
        alias="trustmerge-$part:dev" ;;
    runtime-api|runtime-frontend|runtime-mcp) alias="trustmerge-$part:latest" ;;
    runtime-ms4-worker) alias=trustmerge-worker:latest ;;
    *) echo "Unknown test image $key" >&2; exit 2 ;;
esac
tag="trustmerge-ci:$key-$revision"
case "$operation" in
    build)
        [[ $(git rev-parse HEAD) == "$revision" ]]
        case "$key" in
            dev-*) "containers/$part/docker-shell.sh" true ;;
            runtime-ms4-worker)
                infra/cloud-run/public-jobs/worker-image/build.sh "$revision"
                docker tag "trustmerge-ms4-worker:${revision:0:12}" "$alias" ;;
            runtime-api|runtime-frontend)
                if [[ ${TM_CI_BAKED:-0} != 1 ]]; then
                    git archive "$revision:containers/$part" |
                        docker build --platform linux/amd64 --target runtime -t "$alias" -
                fi ;;
            runtime-mcp)
                git archive "$revision:containers/$part" |
                    docker build --platform linux/amd64 --target runtime -t "$alias" - ;;
        esac
        docker tag "$alias" "$tag" ;;
    save)
        mkdir -p "${folder:?Expected archive folder}"
        docker image inspect --platform linux/amd64 "$tag" --format '{{.Id}}' > "$folder/image.id"
        docker save "$tag" | zstd -T2 -1 -q -o "$folder/image.tar.zst"
        ;;
    load)
        expected=$(cat "${folder:?Expected archive folder}/image.id")
        [[ "$expected" =~ ^sha256:[a-f0-9]{64}$ ]]
        zstd -qdc "$folder/image.tar.zst" | docker image load --platform linux/amd64
        actual=$(docker image inspect --platform linux/amd64 "$tag" --format '{{.Id}}')
        [[ "$actual" == "$expected" ]] || { echo "Image ID mismatch for $key" >&2; exit 1; }
        docker tag "$tag" "$alias"
        echo "$key $actual"
        ;;
    *) echo "Expected build, save or load" >&2; exit 2 ;;
esac
