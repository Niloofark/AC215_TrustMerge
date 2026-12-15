#!/usr/bin/env bash
# Run the release entry point against local stand-ins for the registry, Pulumi and the GKE cluster.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
export fixture
RELEASE_SHA=$(git rev-parse HEAD)
export RELEASE_SHA GITHUB_REPOSITORY=owner/repo JEV_SECRET_VERSION=
fixture_config=sha256:$(printf '%064d' 2)
fixture_platform=sha256:$(printf '%064d' 3)
export fixture_config fixture_platform
TESTED_IMAGES=$(jq -cn --arg id "$fixture_config" '{api:$id, frontend:$id, mcp:$id, "ms4-worker":$id}')
export TESTED_IMAGES
# Apps stack resources, including same-name decoys of other kinds.
urn_prefix=urn:pulumi:production::trustmerge-gke-apps::
stack_resources="kubernetes:apps/v1:Deployment::review-app kubernetes:apps/v1:Deployment::review-api
    kubernetes:apps/v1:Deployment::jobs-web kubernetes:apps/v1:Deployment::mcp kubernetes:core/v1:ConfigMap::ms4-worker-job
    kubernetes:core/v1:Service::review-app kubernetes:cloud.google.com/v1:BackendConfig::review-app
    kubernetes:policy/v1:PodDisruptionBudget::review-app kubernetes:networking.k8s.io/v1:NetworkPolicy::review-api
    kubernetes:core/v1:Service::mcp kubernetes:apps/v1:Deployment::evil-review-app
    kubernetes:networking.k8s.io/v1:Ingress::trustmerge
    pulumi:pulumi:Stack::trustmerge-gke-apps-production pulumi:providers:kubernetes::gke"
export urn_prefix stack_resources

unexpected() { echo "Unexpected test command: $*" >&2; return 2; }
gh() { [[ $1 == api ]] && echo "$RELEASE_SHA"; }

registry_digest() {
    local image=${1##*/} number
    case "${image%%:*}" in
        api) number=4 ;;
        frontend) number=5 ;;
        mcp) number=6 ;;
        ms4-worker) number=7 ;;
        *) unexpected registry_digest "$@"; return 2 ;;
    esac
    printf 'sha256:%064x\n' "$number"
}

docker() {
    case "$1 $2" in
        'image inspect') echo "$fixture_config" ;;
        'buildx imagetools')
            if [[ $scenario == index-* && ${@: -1} == *"/mcp@$(registry_digest mcp)" ]]; then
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

# Any Cloud Run call is unexpected.
gcloud() {
    case "$1 $2 $3" in
        'auth configure-docker '*) ;;
        'artifacts docker tags') if [[ $scenario != unpublished ]]; then registry_digest "$5"; fi ;;
        'artifacts docker images') registry_digest "$5" ;;
        'secrets versions describe')
            [[ $scenario == jev-number && $4 == 2 && $5 == --secret && $6 == trustmerge-ms4-jev ]] ||
                { unexpected gcloud "$@"; return 2; }
            echo "secret version $4" >> "$fixture/writes"
            echo ENABLED ;;
        *) unexpected gcloud "$@" ;;
    esac
}

image_ref() {
    local image=$1 reported
    reported=$(registry_digest "$image")
    if [[ $image == mcp && $scenario == old-revision ]]; then image=older; fi
    if [[ $image == mcp && $scenario == index-live ]]; then reported=$fixture_platform; fi
    if [[ $image == mcp && $scenario == index-drift ]]; then reported=$fixture_config; fi
    if [[ $image == ms4-worker && $scenario == worker-drift ]]; then reported=$fixture_config; fi
    echo "us-central1-docker.pkg.dev/trustmerge/trustmerge/$image@$reported"
}

kubectl() {
    case "$1 $2" in
        'get deployment')
            local images
            case "$3" in
                review-app) images=(frontend) ;;
                review-api) images=(api) ;;
                jobs-web) images=(frontend api) ;;
                mcp) images=(mcp) ;;
                *) unexpected kubectl "$@"; return 2 ;;
            esac
            local refs=() updated=2
            for image in "${images[@]}"; do refs+=("$(image_ref "$image")"); done
            if [[ $scenario == not-ready && $3 == review-app ]]; then updated=1; fi
            jq -cn --argjson updated "$updated" '{spec:{replicas:2, template:{spec:{containers:[$ARGS.positional[] | {image:.}]}}}, status:{updatedReplicas:$updated, availableReplicas:2}}' --args "${refs[@]}" ;;
        'get configmap')
            [[ $3 == ms4-worker-job ]] || { unexpected kubectl "$@"; return 2; }
            jq -cn --arg ref "$(image_ref ms4-worker)" '{data:{"job.json":({spec:{template:{spec:{containers:[{image:$ref}]}}}} | tojson)}}' ;;
        'rollout status')
            echo "rollout $*" >> "$fixture/writes"
            SECONDS=$(( SECONDS + 1 ))
            if [[ $scenario == rbac-denied ]]; then
                echo 'Error from server (Forbidden): deployments.apps is forbidden' >&2
                return 1
            fi ;;
        *) unexpected kubectl "$@" ;;
    esac
}

resource_list() {
    local deployment=kubernetes:apps/v1:Deployment::review-app
    case $scenario in
        missing-resource) echo "${stack_resources/kubernetes:core\/v1:ConfigMap::ms4-worker-job/}" ;;
        duplicate-resource) printf '%s %s\n' "$stack_resources" "pkg:index:Comp\$$deployment" ;;
        child-targeted) echo "${stack_resources/$deployment/pkg:index:Comp\$$deployment}" ;;
        *) echo "$stack_resources" ;;
    esac
}

pulumi() {
    case "$1 $2" in
        'config refresh') touch "${@: -2:1}" ;;
        'config get')
            [[ ${@: -1} == domain ]] || { unexpected pulumi "$@"; return 2; }
            echo TrustMerge.Example ;;
        'config set-all') printf '%s\n' "$*" >> "$fixture/writes" ;;
        'config set')
            [[ ${@: -3:1} == --plaintext && ${@: -2:1} == jevSecretVersion ]] ||
                { unexpected pulumi "$@"; return 2; }
            printf 'config set %q %q %q\n' "${@: -3}" >> "$fixture/writes"
            printf '%s' "${@: -1}" > "$fixture/jev" ;;
        'config --json')
            local jev=null public='" true "'
            if [[ $scenario == jev-ready || $scenario == jev-unavailable || $scenario == jev-off ||
                ( $scenario == config-change && ${@: -1} == */release.yaml ) ]]; then jev='"2"'; fi
            if [[ ${@: -1} == */release.yaml && -f "$fixture/jev" ]]; then
                jev=$(jq -Rs . "$fixture/jev")
            fi
            if [[ $scenario == public-off ]]; then public='" false "'; fi
            if [[ $scenario == public-unset ]]; then public=null; fi
            jq -cn --argjson jev "$jev" --argjson public "$public" '{
                "trustmerge-gke-apps:jevSecretVersion":{value:$jev}, "trustmerge-gke-apps:publicAccess":{value:$public}}
                | with_entries(select(.value.value != null))' ;;
        'stack export')
            jq -cn --arg prefix "$urn_prefix" '{deployment:{resources:[$ARGS.positional[] | {urn:($prefix + .)}]}}' \
                --args $(resource_list) ;;
        'preview '*)
            if [[ " $* " == *' --expect-no-changes '* ]]; then
                echo "check $*" >> "$fixture/writes"
                return
            fi
            if [[ $scenario == failed-preview ]]; then echo 'preview failed' >&2; return 1; fi
            local changed=() step=update
            case $scenario in
                jobs-drift|failed-rollout|rbac-denied|failed-up|targeted|mcp-down) changed=(kubernetes:apps/v1:Deployment::jobs-web) ;;
                child-targeted) changed=('pkg:index:Comp$kubernetes:apps/v1:Deployment::review-app') ;;
                disallowed-create) changed=(kubernetes:networking.k8s.io/v1:Ingress::trustmerge); step=create ;;
                disallowed-update) changed=(kubernetes:networking.k8s.io/v1:Ingress::trustmerge) ;;
                service-decoy) changed=(kubernetes:core/v1:Service::review-app) ;;
                evil-decoy) changed=(kubernetes:apps/v1:Deployment::evil-review-app) ;;
                provider-update) changed=(pulumi:providers:kubernetes::gke) ;;
            esac
            jq -cn --arg prefix "$urn_prefix" --arg step "$step" --argjson changed "$(jq -cn '$ARGS.positional' --args "${changed[@]}")" '
                {resourcePlans:([$ARGS.positional[] | {key:($prefix + .), value:{steps:[if IN($changed[]) then $step else "same" end]}}] | from_entries)}
            ' --args $(resource_list) > "${@: -1}" ;;
        'up '*)
            echo "apply $*" >> "$fixture/writes"
            if [[ $scenario == failed-up && " $* " == *' --plan '* ]]; then echo 'resource violates plan' >&2; return 1; fi ;;
        *) unexpected pulumi "$@" ;;
    esac
}

curl() {
    case "${@: -1}" in
        https://jobs.trustmerge.example/*) if [[ $scenario == public-off || $scenario == public-unset ]]; then unexpected curl "$@"; return 2; fi ;;&
        https://jobs.trustmerge.example/api/capabilities)
            jq -cn --arg scenario "$scenario" '{browser_jobs:true, queue_reachable:($scenario != "outage" and $scenario != "failed-rollout"), jobs_available:($scenario | startswith("jev-")), jev_demo:($scenario != "jev-off"), matching:{jev:{available:true}}, fusion:{jev:{available:($scenario != "jev-unavailable")}}}' ;;
        https://app.trustmerge.example/api/health) echo '{"status":"ok"}' ;;
        https://app.trustmerge.example/api/runs) echo '["sample"]' ;;
        https://jobs.trustmerge.example/jobs/new) echo 'Jobs' ;;
        https://mcp.trustmerge.example/healthz)
            if [[ $scenario == mcp-down ]]; then echo 'curl: (22) The requested URL returned error: 503' >&2; return 22; fi
            echo 'ok' ;;
        *) unexpected curl "$@" ;;
    esac
}

released() { [[ $status == 0 ]] && grep -q "Released $RELEASE_SHA to GKE" "$fixture/log"; }
applied_plan() { grep -q 'apply .*release.yaml .*--plan' "$fixture/writes" && [[ $(grep -c '^rollout ' "$fixture/writes") == 4 ]]; }
restored() {
    [[ $status != 0 ]] && grep -q 'apply .*--target [^ ]*ConfigMap::ms4-worker-job .*previous.yaml' "$fixture/writes" &&
        grep -q 'Restored the previous apps config' "$fixture/log" && ! grep -q 'Released' "$fixture/log"
}
refused() { [[ $status != 0 ]] && ! grep -q '^apply ' "$fixture/writes" && ! grep -q 'Released' "$fixture/log"; }
# The five release resources, matched by type and name, and nothing else.
targeted_five() {
    local line review_app=kubernetes:apps/v1:Deployment::review-app
    if [[ $scenario == child-targeted ]]; then review_app="pkg:index:Comp\$$review_app"; fi
    line=$(grep 'apply .*release.yaml' "$fixture/writes") && [[ $(grep -o -- '--target ' <<< "$line" | wc -l) == 5 ]] &&
        grep -Fq -- "--target ${urn_prefix}${review_app} " <<< "$line" &&
        grep -Fq -- "--target ${urn_prefix}kubernetes:core/v1:ConfigMap::ms4-worker-job " <<< "$line" &&
        ! grep -qE 'Service::|BackendConfig::|PodDisruptionBudget::|NetworkPolicy::|evil-review-app|Ingress::' <<< "$line"
}

check_digest_config() {
    local api frontend mcp worker
    api=$(registry_digest api)
    frontend=$(registry_digest frontend)
    mcp=$(registry_digest mcp)
    worker=$(registry_digest ms4-worker)
    grep -Eq "^config set-all .* --config-file [^ ]*/release\.yaml --plaintext apiDigest=${api#sha256:} --plaintext frontendDigest=${frontend#sha256:} --plaintext mcpDigest=${mcp#sha256:} --plaintext workerDigest=${worker#sha256:}$" "$fixture/writes"
}

check_rollout_timeouts() {
    awk '
        /^apply .*previous\.yaml/ { limit = 180; previous = 0 }
        /^rollout / {
            if ($NF !~ /^--timeout=[0-9]+s$/) exit 1
            seconds = substr($NF, 11, length($NF) - 11) + 0
            if (seconds < 1 || seconds > (limit ? limit : 300)) exit 1
            if (previous && seconds >= previous) exit 1
            previous = seconds
        }
    ' "$fixture/writes"
}

fail() { cat "$fixture/log" "$fixture/writes" >&2; echo "$scenario failed" >&2; exit 1; }

# The deploy job installs Node 22 and the apps stack before credentials and the release, in that order.
check_workflow() {
    awk '
        /^  deploy:$/ { job = 1; next }
        job && /^  [^ ]/ { job = 0 }
        !job { next }
        { n++ }
        /^    timeout-minutes: 60$/ { timeout = 1 }
        /^      - uses: actions\/checkout@/ { checkout = n }
        /^      - uses: actions\/setup-node@/ { node = n }
        /^          node-version: .22.$/ { version = n }
        /^        run: npm --prefix infra\/gke\/apps ci --ignore-scripts --no-audit$/ { install = n; installs++ }
        /^      - uses: google-github-actions\/auth@/ { auth = n }
        /^      - uses: google-github-actions\/setup-gcloud@/ { setup = n }
        /^          install_components: gke-gcloud-auth-plugin,kubectl$/ { plugin = n }
        /^          export KUBECONFIG="\$RUNNER_TEMP\/trustmerge-kubeconfig"$/ { isolated = n }
        /^          gcloud container clusters get-credentials trustmerge --zone us-central1-a --project trustmerge$/ { credentials = n }
        /^          \[\[ "\$\(kubectl config view --minify .*exec\.command.* == gke-gcloud-auth-plugin \]\]$/ { exec_check = n }
        /^          echo "KUBECONFIG=\$KUBECONFIG" >> "\$GITHUB_ENV"$/ { persist = n }
        /^          \[\[ "\$\(kubectl config current-context\)" == gke_trustmerge_us-central1-a_trustmerge \]\]$/ { context = n }
        /use_auth_provider: true|google-github-actions\/get-gke-credentials@/ { legacy = 1 }
        /kubectl -n trustmerge get deployment\/review-app deployment\/review-api deployment\/jobs-web deployment\/mcp -o name/ { apps = n }
        /kubectl -n trustmerge get configmap\/ms4-worker-job -o name/ { worker = n }
        /^      - name: Release and verify on GKE$/ { release = n }
        /^          TM_RELEASE_TARGETED_UP: \$\{\{ vars\.TM_RELEASE_TARGETED_UP \}\}$/ { targeted = n; targets++ }
        /^        run: bash scripts\/cloud-release\.sh deploy$/ { deploy = n }
        END {
            exit !(timeout && installs == 1 && targets == 1 && checkout && checkout < node && node < version &&
                version < install && install < auth && auth < setup && setup < plugin && plugin < isolated &&
                isolated < credentials && credentials < exec_check && exec_check < persist && !legacy &&
                persist < context && context < apps && apps < worker &&
                worker < release && release < targeted && targeted < deploy)
        }
    ' .github/workflows/cloud-run-release.yml
}
check_workflow || { echo 'Release workflow order or settings changed' >&2; exit 1; }
echo 'Release test passed: workflow'

export -f gh gcloud docker kubectl pulumi curl unexpected image_ref registry_digest resource_list
for scenario in healthy index-live index-drift jev-ready jev-unavailable wrong-image outage old-revision worker-drift \
    jobs-drift config-change unpublished failed-rollout failed-preview rbac-denied failed-up disallowed-create \
    disallowed-update targeted service-decoy evil-decoy not-ready public-off mcp-down \
    duplicate-resource missing-resource child-targeted jev-number jev-off public-unset provider-update; do
    export scenario
    : > "$fixture/writes"
    rm -f "$fixture/jev"
    status=0
    targeted_up=0
    JEV_SECRET_VERSION=
    case "$scenario" in
        targeted|child-targeted) targeted_up=1 ;;
        jev-number) JEV_SECRET_VERSION=2 ;;
        jev-off) JEV_SECRET_VERSION=off ;;
    esac
    TM_RELEASE_TARGETED_UP="$targeted_up" bash scripts/cloud-release.sh deploy > "$fixture/log" 2>&1 || status=$?
    case "$scenario" in
        healthy|index-live|jev-ready|public-off|public-unset)
            [[ $status == 0 ]] && ! grep -Eq '^(apply|rollout|push|secret version|config set) ' "$fixture/writes" &&
                grep -q 'Already live' "$fixture/log" ;;
        outage|jev-unavailable) refused && ! grep -q '^rollout ' "$fixture/writes" ;;
        wrong-image) [[ $status != 0 && ! -s "$fixture/writes" ]] ;;
        old-revision|index-drift|worker-drift|jobs-drift|config-change|not-ready) released && applied_plan ;;
        jev-number) released && applied_plan && grep -Fxq 'secret version 2' "$fixture/writes" &&
            grep -Fxq 'config set --plaintext jevSecretVersion 2' "$fixture/writes" ;;
        jev-off) released && applied_plan && ! grep -q '^secret version ' "$fixture/writes" &&
            grep -Fxq "config set --plaintext jevSecretVersion ''" "$fixture/writes" ;;
        unpublished) [[ $status == 0 && $(grep -c '^push$' "$fixture/writes") == 4 ]] ;;
        failed-rollout|failed-up|mcp-down) restored && grep -q 'apply .*release.yaml .*--plan' "$fixture/writes" ;;
        failed-preview) refused && ! grep -q '^rollout ' "$fixture/writes" ;;
        rbac-denied) restored && grep -q 'Could not confirm the rollout of review-app' "$fixture/log" ;;
        disallowed-create|disallowed-update|service-decoy|evil-decoy|provider-update)
            refused && grep -q 'changes more than the release' "$fixture/log" ;;
        duplicate-resource) refused && grep -Fq 'must own exactly one kubernetes:apps/v1:Deployment::review-app' "$fixture/log" ;;
        missing-resource) refused && grep -Fq 'must own exactly one kubernetes:core/v1:ConfigMap::ms4-worker-job' "$fixture/log" ;;
        targeted|child-targeted)
            released && ! grep -q -- '--plan' "$fixture/writes" && targeted_five &&
                grep -q '^check .*--expect-no-changes' "$fixture/writes" ;;
    esac || fail
    case "$scenario" in
        wrong-image|duplicate-resource|missing-resource) ;;
        *) check_digest_config || fail ;;
    esac
    check_rollout_timeouts || fail
    echo "Release test passed: $scenario"
done
