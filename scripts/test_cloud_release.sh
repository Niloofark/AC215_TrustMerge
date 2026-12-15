#!/usr/bin/env bash
# Run the release entry point against local stand-ins for the registry, Pulumi and Cloud Run.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
export fixture
RELEASE_SHA=$(git rev-parse HEAD)
export RELEASE_SHA GITHUB_REPOSITORY=owner/repo JEV_SECRET_VERSION=
fixture_digest=sha256:$(printf '%064d' 1)
fixture_config=sha256:$(printf '%064d' 2)
fixture_platform=sha256:$(printf '%064d' 3)
export fixture_digest fixture_config fixture_platform
TESTED_IMAGES=$(jq -cn --arg id "$fixture_config" '{api:$id, frontend:$id, mcp:$id, "ms4-worker":$id}')
export TESTED_IMAGES

unexpected() { echo "Unexpected test command: $*" >&2; return 2; }
gh() { [[ $1 == api ]] && echo "$RELEASE_SHA"; }

docker() {
    case "$1 $2" in
        'image inspect') echo "$fixture_config" ;;
        'buildx imagetools')
            if [[ $scenario == index-* && ${@: -1} == *"/mcp@$fixture_digest" ]]; then
                jq -cn --arg platform "$fixture_platform" '{manifests:[{platform:{os:"linux",architecture:"amd64"},digest:$platform}]}'
                return
            fi
            local id=$fixture_config
            if [[ $scenario == wrong-image ]]; then id=wrong; fi
            jq -cn --arg id "$id" '{config:{digest:$id}}' ;;
        'push '*) echo push >> "$fixture/writes" ;;
        *) unexpected docker "$@" ;;
    esac
}

gcloud() {
    case "$1 $2 $3" in
        'auth configure-docker '*) ;;
        'artifacts docker tags') if [[ $scenario != unpublished ]]; then echo "$fixture_digest"; fi ;;
        'artifacts docker images') echo "$fixture_digest" ;;
        'run services describe')
            jq -cn --arg rev "$4-r1" '{status:{conditions:[{type:"Ready",status:"True"}],traffic:[{revisionName:$rev,percent:100}]}}' ;;
        'run revisions describe')
            local image
            case "$4" in
                trustmerge-app-r1) image=frontend ;;
                trustmerge-api-r1) image=api ;;
                trustmerge-mcp-staging-r1) image=mcp ;;
                *) unexpected revision "$4"; return 2 ;;
            esac
            if [[ $image == mcp && $scenario == old-revision ]]; then image=older; fi
            local reported=$fixture_digest
            if [[ $image == mcp && $scenario == index-live ]]; then reported=$fixture_platform; fi
            if [[ $image == mcp && $scenario == index-drift ]]; then reported=$fixture_config; fi
            jq -cn --arg ref "us-central1-docker.pkg.dev/trustmerge/trustmerge/$image@$reported" '{spec:{containers:[{image:$ref}]}}' ;;
        'run services update')
            echo stage >> "$fixture/writes"
            jq -cn --arg tag "cd-${RELEASE_SHA:0:12}" '{status:{traffic:[{tag:$tag,revisionName:"candidate",url:"https://preview.invalid"}]}}' ;;
        'run services update-traffic') echo "traffic $*" >> "$fixture/writes" ;;
        *) unexpected gcloud "$@" ;;
    esac
}

pulumi() {
    case "$1 $2" in
        'config refresh') touch "${@: -2:1}" ;;
        'config get') echo true ;;
        'config set-all') ;;
        'config --json')
            if [[ $scenario == jev-* || ( $scenario == config-change && ${@: -1} == */release.yaml ) ]]; then
                echo '{"trustmerge-ms4-public-jobs:jevSecretVersion":{"value":"2"}}'
            else
                echo '{}'
            fi ;;
        'stack export') echo '{"deployment":{"resources":[{"urn":"urn::webService"},{"urn":"urn::workerJob"}]}}' ;;
        'preview '*)
            local op=same
            if [[ $scenario == jobs-drift || $scenario == failed-rollout ]]; then op=update; fi
            jq -cn --arg op "$op" '{resourcePlans:{"urn::webService":{steps:[$op]},"urn::workerJob":{steps:["same"]}}}' > "${@: -1}" ;;
        'up '*) echo "apply $*" >> "$fixture/writes" ;;
        *) unexpected pulumi "$@" ;;
    esac
}

curl() {
    case "${@: -1}" in
        */api/capabilities)
            jq -cn --arg scenario "$scenario" '{browser_jobs:true, queue_reachable:($scenario != "outage" and $scenario != "failed-rollout"), jobs_available:($scenario | startswith("jev-")), jev_demo:true, matching:{jev:{available:true}}, fusion:{jev:{available:($scenario != "jev-unavailable")}}}' ;;
        */api/health) echo '{"status":"ok"}' ;;
        */api/runs) echo '["sample"]' ;;
        */jobs/new) echo 'Jobs' ;;
        *) unexpected curl "$@" ;;
    esac
}

export -f gh gcloud docker pulumi curl unexpected
for scenario in healthy index-live index-drift jev-ready jev-unavailable wrong-image outage old-revision jobs-drift config-change unpublished failed-rollout; do
    export scenario
    : > "$fixture/writes"
    status=0
    bash scripts/cloud-release.sh deploy > "$fixture/log" 2>&1 || status=$?
    case "$scenario" in
        healthy|index-live|jev-ready) [[ $status == 0 && ! -s "$fixture/writes" ]] && grep -q 'Already live' "$fixture/log" ;;
        outage|jev-unavailable|wrong-image) [[ $status != 0 && ! -s "$fixture/writes" ]] ;;
        old-revision|index-drift|jobs-drift|config-change) [[ $status == 0 ]] && grep -q -- '--to-revisions candidate=100' "$fixture/writes" ;;
        unpublished) [[ $status == 0 && $(grep -c '^push$' "$fixture/writes") == 4 ]] ;;
        failed-rollout) [[ $status != 0 ]] && grep -q 'apply .*previous.yaml' "$fixture/writes" && ! grep -q -- '--to-revisions candidate=100' "$fixture/writes" ;;
    esac || { cat "$fixture/log" "$fixture/writes" >&2; echo "$scenario failed" >&2; exit 1; }
    echo "Release test passed: $scenario"
done
