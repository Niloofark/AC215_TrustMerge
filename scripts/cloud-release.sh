#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

revision=${RELEASE_SHA:?Expected a tested merge commit}
if [[ ! "$revision" =~ ^[0-9a-f]{40}$ || "$(git rev-parse HEAD)" != "$revision" ]]; then
    echo "Check out the tested release commit before building or deploying." >&2
    exit 1
fi

registry=us-central1-docker.pkg.dev/trustmerge/trustmerge
services=(trustmerge-api trustmerge-app trustmerge-mcp-staging)

if [[ ${1:-} != deploy || -z ${TESTED_IMAGES:-} ]]; then
    echo "Deploy requires the image IDs from the tested pre-merge run." >&2
    exit 2
fi

check_main() {
    local current
    current=$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)
    if [[ "$current" != "$revision" ]]; then
        echo "::notice::A newer commit is on main. $1"
        exit 0
    fi
}

cloud_run() {
    gcloud run "$@" --project trustmerge --region us-central1 --quiet
}

get() {
    curl --fail --silent --show-error --retry 2 --retry-all-errors --max-time 45 "$1"
}

check_main "Skipping image publish."
gcloud auth configure-docker us-central1-docker.pkg.dev --quiet
declare -A digests platform_digests
for image in api frontend mcp ms4-worker; do
    tag="$registry/$image:$revision"
    tested=$(jq -er --arg image "$image" '.[$image]' <<< "$TESTED_IMAGES")
    [[ "$tested" =~ ^sha256:[a-f0-9]{64}$ ]]
    [[ "$(docker image inspect --platform linux/amd64 "$tag" --format '{{.Id}}')" == "$tested" ]]
    digest=$(gcloud artifacts docker tags list "$registry/$image" --project trustmerge \
        --filter="tag.basename()=$revision" --format='value(version.basename())')
    if [[ -z "$digest" ]]; then
        docker push "$tag"
        digest=$(gcloud artifacts docker images describe "$tag" --project trustmerge \
            --format='value(image_summary.digest)')
    fi
    if [[ ! "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Artifact Registry returned no digest for $image." >&2
        exit 1
    fi
    manifest=$(docker buildx imagetools inspect --raw "$registry/$image@$digest")
    platform=$digest
    if jq -e 'has("manifests")' <<< "$manifest" >/dev/null; then
        platform=$(jq -er '[.manifests[] | select(.platform.os == "linux" and .platform.architecture == "amd64")] | select(length == 1) | .[0].digest' <<< "$manifest")
        [[ "$platform" =~ ^sha256:[a-f0-9]{64}$ ]]
        manifest=$(docker buildx imagetools inspect --raw "$registry/$image@$platform")
    fi
    published=$(jq -er '.config.digest' <<< "$manifest")
    if [[ "$published" != "$tested" && "$platform" != "$tested" ]]; then
        echo "Registry tag $tag points to an image that did not pass this pre-merge run." >&2
        exit 1
    fi
    digests[$image]=$digest
    platform_digests[$image]=$platform
done
# The unused Cloud Run lines above stay until the phase 2 cleanup.

scratch=$(mktemp -d)
stack=(--cwd infra/gke/apps --stack production --non-interactive)
export PULUMI_BACKEND_URL=gs://trustmerge-pulumi-state-587577989771
deployments=(review-app review-api jobs-web mcp)
declare -A deployment_images=([review-app]=frontend [review-api]=api [jobs-web]="api frontend" [mcp]=mcp)
release_resources=(
    kubernetes:apps/v1:Deployment::review-app
    kubernetes:apps/v1:Deployment::review-api
    kubernetes:apps/v1:Deployment::jobs-web
    kubernetes:apps/v1:Deployment::mcp
    kubernetes:core/v1:ConfigMap::ms4-worker-job
)
release_urns=()
targets=()
restore=false

# Waits for a Deployment until a shared deadline in $SECONDS.
rollout() {
    local left=$(( $2 - SECONDS ))
    if (( left < 1 )); then left=1; fi
    kubectl rollout status "deployment/$1" -n trustmerge --timeout="${left}s"
}

cleanup() {
    local status=$? name deadline
    trap - EXIT
    set +e
    if (( status != 0 )) && [[ "$restore" == true ]]; then
        echo "The release failed. Restoring the previous apps config." >&2
        if pulumi up --refresh "${stack[@]}" "${targets[@]}" --config-file "$scratch/previous.yaml" --yes; then
            echo "Restored the previous apps config." >&2
        else
            echo "Could not restore the previous apps config." >&2
        fi
        deadline=$(( SECONDS + 180 ))
        for name in "${deployments[@]}"; do
            if rollout "$name" "$deadline"; then
                echo "$name finished rolling out after the restore." >&2
            else
                echo "Could not confirm the rollout of $name after the restore." >&2
            fi
        done
    fi
    rm -rf -- "$scratch"
    exit "$status"
}
trap cleanup EXIT

next_config="$scratch/release.yaml"
pulumi config refresh "${stack[@]}" --config-file "$next_config" --force
cp "$next_config" "$scratch/previous.yaml"
domain=$(pulumi config get "${stack[@]}" --config-file "$next_config" domain)
domain=${domain,,}

stack_config() {
    pulumi config --json "${stack[@]}" --config-file "$1" | jq -Sc 'map_values(.value)'
}

# The apps program defaults publicAccess to false.
public_access=$(stack_config "$next_config" | jq -r '
    (."trustmerge-gke-apps:publicAccess" // "false") | tostring | gsub("^\\s+|\\s+$"; "")')

# Names repeat across kinds, so match on type and name, possibly under a parent component.
state=$(pulumi stack export "${stack[@]}")
for resource in "${release_resources[@]}"; do
    urn=$(jq -r --arg resource "$resource" '
        [.deployment.resources[].urn | select(endswith("::" + $resource) or endswith("$" + $resource))]
        | select(length == 1) | .[0]' <<< "$state")
    if [[ -z "$urn" ]]; then
        echo "The apps stack must own exactly one $resource." >&2
        exit 1
    fi
    release_urns+=("$urn")
    targets+=(--target "$urn")
done

pulumi config set-all "${stack[@]}" --config-file "$next_config" \
    --plaintext "apiDigest=${digests[api]#sha256:}" \
    --plaintext "frontendDigest=${digests[frontend]#sha256:}" \
    --plaintext "mcpDigest=${digests[mcp]#sha256:}" \
    --plaintext "workerDigest=${digests[ms4-worker]#sha256:}"

case ${JEV_SECRET_VERSION:-} in
    '') ;;
    off) pulumi config set "${stack[@]}" --config-file "$next_config" --plaintext jevSecretVersion '' ;;
    *)
        if [[ ! "$JEV_SECRET_VERSION" =~ ^[1-9][0-9]*$ ]]; then
            echo "Set TRUSTMERGE_JEV_SECRET_VERSION to a numbered version or off." >&2
            exit 1
        fi
        secret_state=$(gcloud secrets versions describe "$JEV_SECRET_VERSION" --secret trustmerge-ms4-jev \
            --project trustmerge --format='value(state)')
        if [[ "$secret_state" != ENABLED ]]; then
            echo "The selected Jev secret version must be enabled." >&2
            exit 1
        fi
        pulumi config set "${stack[@]}" --config-file "$next_config" --plaintext jevSecretVersion "$JEV_SECRET_VERSION"
        ;;
esac

pulumi preview --refresh "${stack[@]}" --config-file "$next_config" --save-plan "$scratch/plan.json"
# Only the four Deployments and the worker Job template may change.
if ! jq -e --args '
    .resourcePlans | to_entries | length > 0 and all(.[];
        .key as $urn | any($ARGS.positional[]; . == $urn) as $target |
        all(.value.steps[]; . == "same" or ($target and . == "update")))
' "${release_urns[@]}" < "$scratch/plan.json" >/dev/null; then
    echo "The apps plan changes more than the release images and Jev setting." >&2
    exit 1
fi

previous_config=$(stack_config "$scratch/previous.yaml")
desired_config=$(stack_config "$next_config")
configured_jev=$(jq -er '."trustmerge-gke-apps:jevSecretVersion" // ""' <<< "$desired_config")

check_jobs() {
    local jobs_url=https://jobs.$domain capabilities
    if [[ "$public_access" == true ]]; then
        get "$jobs_url/jobs/new" >/dev/null
        capabilities=$(get "$jobs_url/api/capabilities")
        jq -e '.browser_jobs == true and .queue_reachable == true' <<< "$capabilities" >/dev/null
        if [[ -n "$configured_jev" ]]; then
            jq -e '.jev_demo == true and (.jobs_available == false or
                (.matching.jev.available == true and .fusion.jev.available == true))' <<< "$capabilities" >/dev/null
        fi
    fi
}

check_live() {
    local review_url=https://app.$domain
    get "$review_url/api/health" | jq -e '.status == "ok"' >/dev/null
    get "$review_url/api/runs" | jq -e 'type == "array" and length > 0' >/dev/null
    check_jobs
    get "https://mcp.$domain/healthz" >/dev/null
}

# The cluster can report either the published index or its selected Linux image.
at_digest() {
    [[ "$1" == "$registry/$2@${digests[$2]}" || "$1" == "$registry/$2@${platform_digests[$2]}" ]]
}

already_live=true
for name in "${deployments[@]}"; do
    running=$(kubectl get deployment "$name" -n trustmerge -o json | jq -r '
        select(.status.updatedReplicas == .spec.replicas and .status.availableReplicas == .spec.replicas)
        | .spec.template.spec.containers[].image')
    images=()
    while IFS= read -r ref; do
        image=${ref#"$registry/"}
        image=${image%%@*}
        if [[ -z "$image" || -z ${digests[$image]+set} ]] || ! at_digest "$ref" "$image"; then
            already_live=false
        fi
        images+=("$image")
    done <<< "$running"
    if [[ "$(printf '%s\n' "${images[@]}" | sort | xargs)" != "${deployment_images[$name]}" ]]; then
        already_live=false
    fi
done
job_image=$(kubectl get configmap ms4-worker-job -n trustmerge -o json |
    jq -r '.data["job.json"] | fromjson | .spec.template.spec.containers[0].image')
if ! at_digest "$job_image" ms4-worker; then
    already_live=false
fi

if [[ "$already_live" == true && "$previous_config" == "$desired_config" ]] &&
    jq -e 'all(.resourcePlans[].steps[]; . == "same")' "$scratch/plan.json" >/dev/null; then
    check_live
    echo "Already live and healthy at the tested image digests for $revision."
    exit 0
fi

check_main "Skipping the deploy."
restore=true
if [[ ${TM_RELEASE_TARGETED_UP:-} == 1 ]]; then
    # Fallback for when up --plan rejects Kubernetes plans.
    pulumi up --refresh "${stack[@]}" "${targets[@]}" --config-file "$next_config" --yes
    pulumi preview --refresh "${stack[@]}" --config-file "$next_config" --expect-no-changes
else
    pulumi up --refresh "${stack[@]}" --config-file "$next_config" --plan "$scratch/plan.json" --yes
fi

deadline=$(( SECONDS + 300 ))
for name in "${deployments[@]}"; do
    rollout "$name" "$deadline"
done

check_live
echo "Released $revision to GKE."
