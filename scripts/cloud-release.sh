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

scratch=$(mktemp -d)
tag="cd-${revision:0:12}"
stack=(--cwd infra/cloud-run/public-jobs --stack production --non-interactive)
export PULUMI_BACKEND_URL=gs://trustmerge-pulumi-state-587577989771
declare -A previous_traffic candidate_revision candidate_url
staged=()
promoted=()
jobs_update_started=false

cleanup() {
    local status=$? service
    trap - EXIT
    set +e
    if (( status != 0 )); then
        for service in "${promoted[@]}"; do
            cloud_run services update-traffic "$service" --to-revisions "${previous_traffic[$service]}" ||
                echo "Could not restore traffic for $service." >&2
        done
        if [[ "$jobs_update_started" == true ]]; then
            pulumi up "${stack[@]}" "${targets[@]}" --config-file "$scratch/previous.yaml" --yes ||
                echo "Could not restore the previous public jobs release." >&2
        fi
    fi
    for service in "${staged[@]}"; do
        cloud_run services update-traffic "$service" --remove-tags "$tag" ||
            echo "Could not remove the preview tag from $service." >&2
    done
    rm -rf -- "$scratch"
    exit "$status"
}
trap cleanup EXIT

next_config="$scratch/release.yaml"
pulumi config refresh "${stack[@]}" --config-file "$next_config" --force
cp "$next_config" "$scratch/previous.yaml"
public_access=$(pulumi config get "${stack[@]}" --config-file "$next_config" publicAccess)
pulumi config set-all "${stack[@]}" --config-file "$next_config" \
    --plaintext "apiDigest=${digests[api]#sha256:}" \
    --plaintext "frontendDigest=${digests[frontend]#sha256:}" \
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

targets=()
resource_urns=$(pulumi stack export "${stack[@]}" |
    jq -r '.deployment.resources[].urn | select(endswith("::webService") or endswith("::workerJob"))')
while IFS= read -r urn; do
    targets+=(--target "$urn")
done <<< "$resource_urns"
if [[ -z "$resource_urns" || ${#targets[@]} != 4 ]]; then
    echo "The public jobs stack must already own its web service and worker job." >&2
    exit 1
fi
pulumi preview --refresh "${stack[@]}" "${targets[@]}" --config-file "$next_config" --save-plan "$scratch/plan.json"
jq -e '
    .resourcePlans | to_entries | length > 0 and all(.[];
        (.key | endswith("::webService") or endswith("::workerJob")) as $target |
        all(.value.steps[]; . == "same" or ($target and . == "update")))
' "$scratch/plan.json" >/dev/null

stack_config() {
    pulumi config --json "${stack[@]}" --config-file "$1" | jq -Sc 'map_values(.value)'
}

previous_config=$(stack_config "$scratch/previous.yaml")
desired_config=$(stack_config "$next_config")
configured_jev=$(jq -er '."trustmerge-ms4-public-jobs:jevSecretVersion" // ""' <<< "$desired_config")

check_jobs() {
    local jobs_url capabilities
    if [[ "$public_access" == true ]]; then
        jobs_url=https://trustmerge-ms4-jobs-587577989771.us-central1.run.app
        get "$jobs_url/jobs/new" >/dev/null
        capabilities=$(get "$jobs_url/api/capabilities")
        jq -e '.browser_jobs == true and .queue_reachable == true' <<< "$capabilities" >/dev/null
        if [[ -n "$configured_jev" ]]; then
            jq -e '.jev_demo == true and (.jobs_available == false or
                (.matching.jev.available == true and .fusion.jev.available == true))' <<< "$capabilities" >/dev/null
        fi
    fi
}

check_review_app() {
    local review_url=https://trustmerge-app-587577989771.us-central1.run.app
    get "$review_url/api/health" | jq -e '.status == "ok"' >/dev/null
    get "$review_url/api/runs" | jq -e 'type == "array" and length > 0' >/dev/null
}

release_images=(api frontend mcp)
already_live=true
for index in "${!services[@]}"; do
    service=${services[$index]}
    image=${release_images[$index]}
    details=$(cloud_run services describe "$service" --format=json)
    active=$(jq -r --arg tag "$tag" '
        select(any(.status.conditions[]; .type == "Ready" and .status == "True"))
        | select(all(.status.traffic[]; .tag != $tag))
        | .status.traffic[] | select(.percent == 100) | .revisionName' <<< "$details")
    if [[ -z "$active" ]]; then
        already_live=false
        break
    fi
    running=$(cloud_run revisions describe "$active" --format=json | jq -er '.spec.containers[0].image')
    # Cloud Run can report either the published index or its selected Linux image.
    if [[ "$running" != "$registry/$image@${digests[$image]}" &&
          "$running" != "$registry/$image@${platform_digests[$image]}" ]]; then
        already_live=false
        break
    fi
done

if [[ "$already_live" == true && "$previous_config" == "$desired_config" ]] &&
    jq -e 'all(.resourcePlans[].steps[]; . == "same")' "$scratch/plan.json" >/dev/null; then
    check_jobs
    check_review_app
    echo "Already live and healthy at the tested image digests for $revision."
    exit 0
fi

for index in "${!services[@]}"; do
    service=${services[$index]}
    image=${release_images[$index]}
    previous_traffic[$service]=$(cloud_run services describe "$service" --format=json |
        jq -er '[.status.traffic[] | select(.percent > 0) | "\(.revisionName)=\(.percent)"] | join(",") | select(length > 0)')
    staged+=("$service")
    details=$(cloud_run services update "$service" --image "$registry/$image@${digests[$image]}" \
        --no-traffic --tag "$tag" --format=json)
    candidate_revision[$service]=$(jq -er --arg tag "$tag" '.status.traffic[] | select(.tag == $tag) | .revisionName' <<< "$details")
    candidate_url[$service]=$(jq -er --arg tag "$tag" '.status.traffic[] | select(.tag == $tag) | .url' <<< "$details")
done

get "${candidate_url[trustmerge-api]}/api/health" | jq -e '.status == "ok"' >/dev/null
# The preview frontend still points to the live API.
get "${candidate_url[trustmerge-app]}/api/runs" | jq -e 'type == "array" and length > 0' >/dev/null

check_main "Removing the preview tags."
jobs_update_started=true
pulumi up --refresh "${stack[@]}" "${targets[@]}" --config-file "$next_config" --plan "$scratch/plan.json" --yes

check_jobs

for service in "${services[@]}"; do
    promoted+=("$service")
    cloud_run services update-traffic "$service" --to-revisions "${candidate_revision[$service]}=100"
done

check_review_app
echo "Released $revision to Cloud Run."
