#!/bin/bash
# Deploy the API, review app, and MCP staging server to Cloud Run (see "Deploy the API to Cloud Run" and "The review app"
# in the README).
# Runs from any folder.
# Needs Docker and a service-account key in GOOGLE_APPLICATION_CREDENTIALS: gcloud runs in Google's container
# image with the key mounted read-only, so nothing else is installed on your computer. In GitHub Actions the file is
# the workload identity credential google-github-actions/auth writes (no key), which gcloud accepts the same way.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh deploy.sh`
set -eo pipefail

PROJECT="${TM_GCP_PROJECT:-trustmerge}"
REGION="${TM_GCP_REGION:-us-central1}"
SERVICE="${TM_SERVICE:-trustmerge-api}"
APP_SERVICE="${TM_APP_SERVICE:-trustmerge-app}"
MCP_SERVICE=trustmerge-mcp-staging
REPOSITORY="${TM_REGISTRY_REPO:-trustmerge}"
RUNS_BUCKET="${TM_RUNS_BUCKET:-trustmerge-data}"
MODELS_BUCKET="${TM_MODELS_BUCKET:-trustmerge-models}"
RUNTIME_SA="${TM_RUNTIME_SA:-tm-run@${PROJECT}.iam.gserviceaccount.com}"
# The review app is public and reads no data, so it runs as an account of its own with no project roles, only access to
# the API key's secret (scripts/owner-setup.sh).
APP_SA="${TM_APP_SA:-tm-app@${PROJECT}.iam.gserviceaccount.com}"
# The Secret Manager secret that holds the API's key. The API reads it as TM_API_KEY and the review app's nginx as
# API_KEY; Cloud Run injects both from this secret (scripts/owner-setup.sh creates it and grants the access).
API_KEY_SECRET="${TM_API_KEY_SECRET:-trustmerge-api-key}"
GCLOUD_IMAGE="gcr.io/google.com/cloudsdktool/google-cloud-cli:592.0.0-slim"
# The files of a run folder the API reads (containers/api/src/trustmerge_api/runs.py, RUN_FILES).
RUN_FILES=(fused.csv candidates.csv membership.csv scores.json run.json)

usage() {
    cat >&2 <<'EOF'
Usage: scripts/deploy.sh <command>   (-h for this help)
  upload-run <run_id>...   copy the files the API reads from data/runs/<run_id>/ to the runs bucket
  api [--public|--private] build the API image for linux/amd64, push it to Artifact Registry and deploy it
                           to Cloud Run, which gives it the API key from Secret Manager (TM_API_KEY, the
                           secret's latest version at deploy time, pinned): every call but /api/health
                           and /docs then needs the header X-API-Key. Without an option
                           the service keeps its current access (a new service starts private); --public
                           lets anyone reach it (with the key), --private requires run.invoker
  app [--public|--private] build the review app image (React, served by nginx) for linux/amd64, push it and
                           deploy it to Cloud Run next to the API, as its own service account (tm-app: no
                           project roles, only the API key's secret; a project owner creates it with
                           scripts/owner-setup.sh). The API has to be deployed first and be public (api
                           --public): the app forwards every /api/ call to the API's URL without the caller's
                           credentials, adding the API key itself (nginx, API_KEY from Secret Manager, the
                           same pinned version), so the browser never holds it. Access works as for api.
                           It then fetches /, /api/health and /api/runs from the deployed app, and fails
                           if any answer is wrong; with --public, they have to answer without credentials
  mcp                      build and deploy the MCP server to a private Cloud Run staging service.
                           Uses the existing TrustMerge API and web app. Requires Cloud Run Invoker for clients.
  url [app]                print the API's URL, or with app the review app's
  smoke                    check the deployed API: /api/health without the key answers 200, /api/runs without
                           it answers 401, and /api/runs and /api/metrics with the secret's latest key
                           answer 200 (after a rotation it fails with 401 until api and app are redeployed)
  api-key                  print the API key to the terminal (a secret: for the team's direct calls to the
                           deployed API with curl; don't paste it into chat, a commit or a screenshot, and
                           it is not for the graders, who call the API through the review app's /api/ path).
                           Needs access to the secret, which scripts/owner-setup.sh gives the deploy account
  grant <member>           let a member call the API when it is private, e.g. user:tf@example.edu
  logs [n]                 show the API's last n request log entries (default 20)
  pipeline-smoke           run a one-step pipeline on Agent Platform with the deployed API image: it lists
                           runs/ and writes a file under pipeline/smoke/ through the /gcs/ mount
  bench                    upload the benchmark files the pipelines read (MaDI-Bench companies/base input,
                           SOURCE.md, the saved schema mapping) to gs://<runs bucket>/bench/; safe to rerun
  pipelines                build the ingestion, matching and fusion images for linux/amd64, tag them with the
                           commit (-dirty when a container has uncommitted changes), push them, and upload the
                           compiled upload pipeline to gs://<runs bucket>/pipeline/templates/<tag>.yaml
  upload <csv> <source> [<mapping.csv>]
                           run the upload pipeline from the terminal with a new source (paths from the repo
                           root); without a mapping, Gemini maps its columns. The run lands in runs/upload-...
  local-check <run_id>
                           rerun a cloud upload run's three steps on this machine with the same images and
                           inputs, and compare its fused.csv with the cloud one
  train                    run the training pipeline on Agent Platform with the images of this commit
                           (ingestion, matching, fusion, features, a Vertex AI training job logged in W&B, then the
                           validation gate, and promote if the gate accepts the new model); writes
                           containers/ml-workflow/compiled/training_run.json (the model and gate.json it will write)
  current                  print gs://trustmerge-models/current.json: the confidence model in use and its gate decision
  promote <model>          make gs://trustmerge-models/<model>/ the current model by hand, without the gate: rewrite
                           current.json to name it. For a rollback (current.json names the previous model). Without
                           a current.json, the pipelines use the model in UPLOAD_MODEL

Settings (environment): TM_GCP_PROJECT (trustmerge), TM_GCP_REGION (us-central1), TM_SERVICE (trustmerge-api),
TM_APP_SERVICE (trustmerge-app), TM_REGISTRY_REPO (trustmerge), TM_RUNS_BUCKET (trustmerge-data), TM_MODELS_BUCKET (trustmerge-models),
TM_RUNTIME_SA (tm-run@<project>...), TM_APP_SA (tm-app@<project>...), TM_API_KEY_SECRET (trustmerge-api-key).
EOF
}

# A relative key path is relative to where the script was started; make it absolute before leaving that folder,
# because Docker would read a relative mount source as the name of a volume.
if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ] && [ -f "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
    GOOGLE_APPLICATION_CREDENTIALS="$(CDPATH='' cd -- "$(dirname -- "$GOOGLE_APPLICATION_CREDENTIALS")" && pwd)/$(basename -- "$GOOGLE_APPLICATION_CREDENTIALS")"
fi

# CDPATH is cleared so `cd` neither prints nor jumps to a folder from the CDPATH search list.
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

require_key() {
    if [ -z "$GOOGLE_APPLICATION_CREDENTIALS" ] || [ ! -r "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
        echo "Set GOOGLE_APPLICATION_CREDENTIALS to the path of the service-account key (outside the repo)." >&2
        exit 1
    fi
}

# Run gcloud in its container as the service account. The key is mounted read-only and never printed;
# the data folder is mounted read-only for upload-run. With GCLOUD_OUT_DIR set, that folder is mounted read-write
# at /out and gcloud runs as you, so the files it downloads there belong to you.
# --log-driver none keeps what the container prints out of Docker's own log (a json file on this computer, kept as
# long as the container lives), because `api-key` and `smoke` read the API key through here; the output still reaches
# this script, which reads the container's attached stdout and stderr.
gcloud_run() {
    require_key
    local out=()
    if [ -n "$GCLOUD_OUT_DIR" ]; then
        out=(-v "$GCLOUD_OUT_DIR":/out --user "$(id -u):$(id -g)" -e HOME=/tmp -e CLOUDSDK_CONFIG=/tmp/gcloud)
    fi
    docker run --rm -i --log-driver none ${out[@]+"${out[@]}"} \
        -v "$GOOGLE_APPLICATION_CREDENTIALS":/secrets/gcp-key.json:ro \
        -v "$ROOT/data":/data:ro \
        -e CLOUDSDK_CORE_PROJECT="$PROJECT" \
        -e CLOUDSDK_CORE_DISABLE_PROMPTS=1 \
        "$GCLOUD_IMAGE" bash -c \
        'if grep -q "\"external_account\"" /secrets/gcp-key.json; then
             signin=(gcloud auth login --cred-file=/secrets/gcp-key.json --quiet)  # workload identity (CI)
         else
             signin=(gcloud auth activate-service-account --key-file=/secrets/gcp-key.json --quiet)
         fi
         if ! out="$("${signin[@]}" 2>&1)"; then
             # gcloud says why (unreadable file, revoked key, ...) without printing the key itself.
             echo "$out" >&2
             echo "gcloud could not sign in with the key in GOOGLE_APPLICATION_CREDENTIALS" >&2
             exit 1
         fi
         "$@"' gcloud "$@"
}

# Images are tagged with the commit, plus -dirty when a part the pipelines or the API run has uncommitted changes.
# With arguments, only those paths are checked instead (the review app passes containers/frontend).
image_tag() {
    local tag paths=(containers/api containers/ingestion containers/matching containers/fusion containers/ml-workflow)
    if [ "$#" -gt 0 ]; then paths=("$@"); fi
    tag="$(git rev-parse --short=12 HEAD)"
    if [ -n "$(git status --porcelain -- "${paths[@]}")" ]; then
        tag="$tag-dirty"
    fi
    echo "$tag"
}

# Sign Docker in to Artifact Registry with a short-lived access token, so the key itself is never stored in
# Docker's credential store; the token is removed from it again when the script exits, whether or not it worked.
registry_login() {
    REGISTRY_URL="https://$REGION-docker.pkg.dev"
    gcloud_run gcloud auth print-access-token | docker login -u oauth2accesstoken --password-stdin "$REGISTRY_URL"
    trap 'docker logout "$REGISTRY_URL" >/dev/null' EXIT
}

# Run a command in the ML workflow container (containers/ml-workflow/docker-shell.sh) under a commit-tagged
# local image name, signed in with the same key; the pipelines it submits run images tagged with that commit.
ml_workflow() {
    require_key
    TM_ML_WORKFLOW_IMAGE="trustmerge-ml-workflow:$(image_tag)" IMAGE_TAG="$(image_tag)" \
        GOOGLE_APPLICATION_CREDENTIALS="$GOOGLE_APPLICATION_CREDENTIALS" containers/ml-workflow/docker-shell.sh "$@"
}

# The URL of a Cloud Run service: the API's, or the one named in the first argument.
service_url() {
    gcloud_run gcloud run services describe "${1:-$SERVICE}" --region "$REGION" --format='value(status.url)'
}

# Stop before building anything when the API key's secret does not exist (or this account cannot see it), and find the
# version of it to deploy: api_key_version is the number of the secret's latest version, read once per deploy. The
# services are deployed with that number, not with "latest": Cloud Run resolves an environment-variable secret when an
# instance starts, so with "latest" a cold start after a rotation would take the new key while an instance that is
# still warm kept the old one, and the API and the app could disagree until their instances all turned over. A pinned
# version changes only when a deploy says so (see "Rotating the key" in the README).
require_api_key_secret() {
    if ! api_key_version="$(gcloud_run gcloud secrets versions describe latest --secret "$API_KEY_SECRET" --project "$PROJECT" \
        --format='value(name.basename())')" || [[ ! "$api_key_version" =~ ^[0-9]+$ ]]; then
        echo "Could not read the secret $API_KEY_SECRET, which holds the API's key. A project owner creates it once with \`bash scripts/owner-setup.sh\` in Cloud Shell." >&2
        exit 1
    fi
    echo "== the API key is version $api_key_version of the secret $API_KEY_SECRET"
}

# curl the deployed service; sends an identity token, which a private service requires, and with a third argument
# the API key in the X-API-Key header. Prints the body, and fails on any HTTP status but 2xx after showing it; when
# the API itself refuses the key (HTTP 401 with the message that names the X-API-Key header), it says what to do.
call() (
    url="$1" path="$2" key="${3:-}"
    reply="$(mktemp)"
    trap 'rm -f "$reply"' EXIT
    token="$(gcloud_run gcloud auth print-identity-token --audiences="$url")"
    # The headers are read from standard input, so neither the token nor the key is on curl's command line for `ps`
    # to show.
    status="$({
        printf 'Authorization: Bearer %s\n' "$token"
        if [ -n "$key" ]; then printf 'X-API-Key: %s\n' "$key"; fi
    } | curl -sS -H @- -o "$reply" -w '%{http_code}' "$url$path")" || status=000
    cat "$reply"
    echo
    if [[ "$status" =~ ^2 ]]; then
        return 0
    fi
    echo "curl: HTTP $status from $url$path" >&2
    if [ -n "$key" ] && [ "$status" = 401 ] && grep -q 'X-API-Key' "$reply"; then
        # A fixed line: the key is never in a message.
        echo "the API rejected the key in the secret's latest version: if the key was just rotated, redeploy with \`scripts/deploy.sh api\`, then \`scripts/deploy.sh app\`" >&2
    fi
    return 1
)

# GET <url><path> with an identity token but no API key, and require the API's own refusal: HTTP 401 with the message
# that names the X-API-Key header (a 401 from Cloud Run's IAM would not say so), which proves the key is enforced.
expect_key_refusal() (
    url="$1" path="$2"
    reply="$(mktemp)"
    trap 'rm -f "$reply"' EXIT
    token="$(gcloud_run gcloud auth print-identity-token --audiences="$url")" || {
        echo "could not get an identity token for $url" >&2
        return 1
    }
    status="$(printf 'Authorization: Bearer %s\n' "$token" | curl -sS -H @- -o "$reply" -w '%{http_code}' "$url$path")" || status=000
    if [ "$status" = 401 ] && grep -q 'X-API-Key' "$reply"; then
        echo "  HTTP 401 from the API, as it should be without the key"
        return 0
    fi
    echo "expected the API's HTTP 401 (Missing or wrong API key) without the key; got HTTP $status:" >&2
    head -c 600 "$reply" >&2
    echo >&2
    return 1
)

# GET <url><path> and require HTTP 200 and a body that matches the extended regular expression <expected>; returns 1,
# after showing what came back, when the answer is wrong. By default it asks without credentials, as a browser does;
# a private service answers 401 or 403, and then it sends an identity token like call(). With "public" as the fourth
# argument it never sends credentials, so passing proves that anyone can call the service. It tries up to 6 times,
# 5 s apart, because right after a deploy an instance may still be starting (no connection, 429, 502, 503, 504); in
# "public" mode every wrong answer is tried again, since a new IAM binding can take a while to apply (401, 403),
# except the API's own refusal of the key (HTTP 401 whose message names X-API-Key): that is a key mismatch, which
# waiting does not fix, so it fails at once with the API's message.
# The body goes to a temporary file that the subshell's EXIT trap removes however the function ends.
# (No `local`: in a subshell function the trap could run after the locals are gone. And when this is called from an
# `if` or `||`, `set -e` does not apply inside it, so a failed command is handled where it is run.)
check_get() (
    url="$1" path="$2" expected="$3" mode="${4:-}"
    reply="$(mktemp)"
    trap 'rm -f "$reply"' EXIT
    echo "GET $url$path"
    tries=6
    for ((try = 1; try <= tries; try++)); do
        status="$(curl -sS -o "$reply" -w '%{http_code}' "$url$path")" || status=000
        if [ "$mode" != public ] && { [ "$status" = 401 ] || [ "$status" = 403 ]; }; then
            token="$(gcloud_run gcloud auth print-identity-token --audiences="$url")" || {
                echo "could not get an identity token for $url" >&2
                return 1
            }
            status="$(printf 'Authorization: Bearer %s\n' "$token" | curl -sS -H @- -o "$reply" -w '%{http_code}' "$url$path")" || status=000
        fi
        if [ "$status" = 200 ] && grep -qiE -- "$expected" "$reply"; then
            echo "  HTTP 200, body matches $expected"
            return 0
        fi
        if [ "$status" = 401 ] && grep -q 'X-API-Key' "$reply"; then
            echo "the API refused the API key (a mismatch, not an access setting that is still applying), so it is not tried again; its answer:" >&2
            head -c 600 "$reply" >&2
            echo >&2
            echo "The app's key (API_KEY) differs from the API's (TM_API_KEY): deploy both again, so they take the same version of the secret (scripts/deploy.sh api, then app)." >&2
            return 1
        fi
        if [ "$try" -lt "$tries" ]; then
            case "$mode:$status" in
                public:* | *:000 | *:429 | *:502 | *:503 | *:504)
                    echo "  HTTP $status, trying again in 5 s ($try of $tries)"
                    sleep 5
                    continue ;;
            esac
        fi
        break
    done
    echo "expected HTTP 200 with a body matching $expected${mode:+ (asking without credentials)}; got HTTP $status:" >&2
    head -c 600 "$reply" >&2
    echo >&2
    return 1
)

command="$1"
if [ "$#" -gt 0 ]; then shift; fi
case "$command" in
    -h | --help)
        usage ;;
    upload-run)
        if [ "$#" -eq 0 ]; then usage; exit 2; fi
        for run_id in "$@"; do
            if [ ! -f "data/runs/$run_id/fused.csv" ]; then
                echo "data/runs/$run_id/fused.csv not found: is $run_id a complete run?" >&2
                exit 1
            fi
            files=()
            for f in "${RUN_FILES[@]}"; do
                if [ -f "data/runs/$run_id/$f" ]; then files+=("/data/runs/$run_id/$f"); fi
            done
            gcloud_run gcloud storage cp "${files[@]}" "gs://$RUNS_BUCKET/runs/$run_id/"
        done ;;
    api)
        # No option: gcloud leaves the service's access as it is, so a routine redeploy cannot lock out
        # the people who call a public service. Prompts are off, so a new service starts private.
        access=()
        case "$1" in
            --public) access=(--allow-unauthenticated); shift ;;
            --private) access=(--no-allow-unauthenticated); shift ;;
        esac
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        require_key
        # The API refuses calls without its key, so the key's secret has to be there before anything is built (this also
        # sets api_key_version, the version to deploy)
        require_api_key_secret
        image="$REGION-docker.pkg.dev/$PROJECT/$REPOSITORY/api:$(image_tag)"
        # Cloud Run runs linux/amd64 images; Macs with Apple chips build arm64 unless told otherwise.
        docker build --platform linux/amd64 --target runtime -t "$image" containers/api
        registry_login
        docker push "$image"
        docker logout "$REGISTRY_URL" >/dev/null
        trap - EXIT
        # The runs bucket is mounted read-only at /data/gcs, so the API lists gs://<bucket>/runs/<run_id>/.
        # Reviewer decisions go to /tmp, which lives in the instance's memory: a demo only, lost on restart.
        # Anyone may record decisions on a public service, so each run's log is capped at 1 MB (thousands of
        # decisions), which bounds the memory it takes and the time each read spends parsing it.
        # One instance at most, so /api/metrics and the decisions describe the whole service.
        # TM_API_KEY comes from Secret Manager (the runtime account tm-run may read that secret): every call but
        # /api/health and /docs needs it in the X-API-Key header. The version is the one read above, so a new key
        # version reaches the API only with a deploy, and a deploy with a new version makes a new revision (see "Rotating
        # the key" in the README).
        gcloud_run gcloud run deploy "$SERVICE" \
            --region "$REGION" \
            --image "$image" \
            --port 9000 \
            --service-account "$RUNTIME_SA" \
            --execution-environment gen2 \
            --cpu 1 --memory 1Gi \
            --min-instances 0 --max-instances 1 \
            --set-env-vars "TM_LOG_FORMAT=json,TM_RUNS_DIR=/data/gcs/runs,TM_REVIEWS_DIR=/tmp/reviews,TM_REVIEW_LOG_MAX_BYTES=1000000" \
            --set-secrets "TM_API_KEY=$API_KEY_SECRET:$api_key_version" \
            --add-volume "name=runs,type=cloud-storage,bucket=$RUNS_BUCKET,readonly=true" \
            --add-volume-mount "volume=runs,mount-path=/data/gcs" \
            ${access[@]+"${access[@]}"}
        gcloud_run gcloud run services update-traffic "$SERVICE" --region "$REGION" --to-latest ;;
    app)
        # Access works as for the API: no option keeps the service's current access, and a new service starts private.
        access=() public=""
        case "$1" in
            --public) access=(--allow-unauthenticated); public=public; shift ;;
            --private) access=(--no-allow-unauthenticated); shift ;;
        esac
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        require_key
        # Every /api/ call of the app goes to the API's URL, so read it first: no point building an image without it.
        if ! api_url="$(service_url)" || [ -z "$api_url" ]; then
            echo "Could not read the URL of the API service $SERVICE in $REGION: deploy the API first (scripts/deploy.sh api --public)." >&2
            exit 1
        fi
        # nginx forwards the calls without the caller's credentials (a caller's token is never passed on; it adds the
        # API key itself), so the app only works against a public API. Ask the way the app will, before building
        # anything. /api/health needs no key.
        echo "== checking that the API at $api_url answers without credentials"
        if ! check_get "$api_url" /api/health '"status": *"ok"' public; then
            echo "The app forwards calls to the API without credentials, so the API must be public: scripts/deploy.sh api --public" >&2
            exit 1
        fi
        # The app runs as its own account, which a project owner creates once (scripts/owner-setup.sh)
        if ! gcloud_run gcloud iam service-accounts describe "$APP_SA" --project "$PROJECT" >/dev/null; then
            echo "Could not read the service account $APP_SA. The app runs as its own account with no project roles; a project owner creates it once with \`bash scripts/owner-setup.sh\` in Cloud Shell." >&2
            exit 1
        fi
        # nginx adds the API key to every /api/ call, from the same secret the API reads (and sets api_key_version)
        require_api_key_secret
        image="$REGION-docker.pkg.dev/$PROJECT/$REPOSITORY/frontend:$(image_tag containers/frontend)"
        docker build --platform linux/amd64 --target runtime -t "$image" containers/frontend
        registry_login
        docker push "$image"
        docker logout "$REGISTRY_URL" >/dev/null
        trap - EXIT
        # The app holds no data: nginx serves the built pages and forwards every /api/ call to the API's URL
        # (API_UPSTREAM), so the API's limits (one instance, the cap on a run's decision log) and its request logs
        # apply to the app's traffic too. nginx adds the API key to those calls (API_KEY, from Secret Manager), so the
        # browser never holds it; it also limits the calls per instance (see nginx.conf.template). It runs as tm-app,
        # an account with no project roles and access to that one secret: it is public and reads no data, so unlike the
        # API's tm-run it can't reach the data bucket, now or when tm-run gets pipeline roles.
        # Two instances at most: it only serves files and relays requests.
        gcloud_run gcloud run deploy "$APP_SERVICE" \
            --region "$REGION" \
            --image "$image" \
            --port 80 \
            --service-account "$APP_SA" \
            --cpu 1 --memory 512Mi \
            --min-instances 0 --max-instances 2 \
            --set-env-vars "API_UPSTREAM=$api_url" \
            --set-secrets "API_KEY=$API_KEY_SECRET:$api_key_version" \
            ${access[@]+"${access[@]}"}
        gcloud_run gcloud run services update-traffic "$APP_SERVICE" --region "$REGION" --to-latest
        app_url="$(service_url "$APP_SERVICE")"
        echo "== checking the deployed app at $app_url"
        # The app's page, then a call that goes through nginx to the API (the first one can wait for the API to start).
        # After --public, both have to answer without credentials: that is what the teaching staff's browsers send.
        check_get "$app_url" / '<div id="root">' "$public"
        check_get "$app_url" /api/health '"status": *"ok"' "$public"
        # A call that needs the key: it only answers 200 when nginx adds the right one.
        check_get "$app_url" /api/runs '^\[' "$public"
        echo "the review app is at $app_url" ;;
    mcp)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        require_key
        require_api_key_secret
        api_url="$(service_url)"
        app_url="$(service_url "$APP_SERVICE")"
        if [[ "$api_url" != https://* || "$app_url" != https://* ]]; then
            echo "Deploy the TrustMerge API and web app before MCP staging." >&2
            exit 1
        fi
        project_number="$(gcloud_run gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
        if [[ ! "$project_number" =~ ^[0-9]+$ ]]; then
            echo "Could not read the project number for the MCP service hostname." >&2
            exit 1
        fi
        mcp_host="$MCP_SERVICE-$project_number.$REGION.run.app"
        image="$REGION-docker.pkg.dev/$PROJECT/$REPOSITORY/mcp:$(image_tag containers/mcp)"
        docker build --platform linux/amd64 --target runtime -t "$image" containers/mcp
        registry_login
        docker push "$image"
        docker logout "$REGISTRY_URL" >/dev/null
        trap - EXIT
        # IAM authenticates callers before their MCP requests reach the container.
        gcloud_run gcloud run deploy "$MCP_SERVICE" \
            --region "$REGION" --image "$image" --port 8080 \
            --service-account "$APP_SA" --no-allow-unauthenticated --invoker-iam-check \
            --cpu 1 --memory 512Mi --min-instances 0 --max-instances 1 \
            --args=--transport,streamable-http,--host,0.0.0.0 \
            --set-env-vars "TM_MCP_ALLOWED_HOSTS=$mcp_host,TM_API_URL=$api_url,TM_APP_URL=$app_url" \
            --set-secrets "TM_API_KEY=$API_KEY_SECRET:$api_key_version"
        gcloud_run gcloud run services update-traffic "$MCP_SERVICE" --region "$REGION" --to-latest
        echo "MCP staging endpoint: https://$mcp_host/mcp" ;;
    pipeline-smoke)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        # The deployed API image: already in the registry, and its entrypoint runs the step's command
        image="$(gcloud_run gcloud run services describe "$SERVICE" --region "$REGION" \
            --format='value(spec.template.spec.containers[0].image)')"
        ml_workflow python cli.py --smoke --image "$image" ;;
    bench)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        bench="gs://$RUNS_BUCKET/bench"
        gcloud_run gcloud storage cp /data/raw/madi/SOURCE.md "$bench/madi/SOURCE.md"
        gcloud_run gcloud storage cp -r "/data/raw/madi/use cases/companies/base/input" \
            "$bench/madi/use cases/companies/base/"
        gcloud_run gcloud storage cp /data/normalized/schema_mapping.csv "$bench/schema_mapping.csv" ;;
    pipelines)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        require_key
        tag="$(image_tag)"
        registry_login
        for part in ingestion matching fusion; do
            image="$REGION-docker.pkg.dev/$PROJECT/$REPOSITORY/$part:$tag"
            target=()
            # Fusion's Dockerfile has a dev and a runtime stage; the pipelines run the runtime one
            if grep -q ' AS runtime' "containers/$part/Dockerfile"; then target=(--target runtime); fi
            docker build --platform linux/amd64 ${target[@]+"${target[@]}"} -t "$image" "containers/$part"
            docker push "$image"
        done
        docker logout "$REGISTRY_URL" >/dev/null
        trap - EXIT
        echo "pushed the pipeline images with tag $tag"
        # The upload pipeline, compiled with this tag, for the API to submit once it starts runs (after MS3; not yet
        # read). Uploads from the terminal compile their own, with the images of the current commit
        ml_workflow bash -c "python cli.py --upload_pipeline --compile_only && \
            gcloud storage cp compiled/upload_pipeline.yaml gs://$RUNS_BUCKET/pipeline/templates/$tag.yaml" ;;
    upload)
        if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then usage; exit 2; fi
        args=(--csv "/repo/$1" --source "$2")
        if [ "$#" -eq 3 ]; then args+=(--mapping "/repo/$3"); fi
        ml_workflow python cli.py --upload_pipeline "${args[@]}" ;;
    local-check)
        if [ "$#" -ne 1 ]; then usage; exit 2; fi
        run_id="$1"; tag="$(image_tag)"
        # The upload pipeline's fusion uses the model current.json names, or UPLOAD_MODEL while there is none
        # (RESOLVE_CURRENT in containers/ml-workflow/cli.py), so the same pointer and folder are copied here. If a
        # model was promoted after the cloud run, the comparison can differ
        pointer="$(gcloud_run gcloud storage cat "gs://$MODELS_BUCKET/current.json" 2>/dev/null || true)"
        if [ -n "$pointer" ]; then
            model="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["model"])' "$pointer")"
        else
            model="$(sed -n 's/^UPLOAD_MODEL = "\(.*\)"$/\1/p' containers/ml-workflow/cli.py)"
        fi
        if [[ ! "$model" =~ ^[A-Za-z0-9_-][A-Za-z0-9._-]*$ ]]; then
            echo "local-check: current.json names no model folder" >&2
            exit 1
        fi
        work="$(mktemp -d)"
        gcs="$work/gcs"
        mkdir -p "$gcs/trustmerge-data/pipeline/$run_id" "$gcs/trustmerge-data/runs" "$gcs/trustmerge-models" "$work/cloud"
        echo "== downloading the run's inputs, the benchmark files, model $model and the cloud results (tag $tag)"
        export GCLOUD_OUT_DIR="$work"
        gcloud_run gcloud storage cp -r "gs://$RUNS_BUCKET/pipeline/$run_id/input" "/out/gcs/trustmerge-data/pipeline/$run_id/"
        gcloud_run gcloud storage cp -r "gs://$RUNS_BUCKET/bench" /out/gcs/trustmerge-data/
        gcloud_run gcloud storage cp -r "gs://$MODELS_BUCKET/$model" /out/gcs/trustmerge-models/
        if [ -n "$pointer" ]; then printf '%s\n' "$pointer" > "$gcs/trustmerge-models/current.json"; fi
        gcloud_run gcloud storage cp "gs://$RUNS_BUCKET/runs/$run_id/fused.csv" "gs://$RUNS_BUCKET/runs/$run_id/run.json" \
            "gs://$RUNS_BUCKET/pipeline/$run_id/matching/metrics.json" /out/cloud/
        unset GCLOUD_OUT_DIR
        # The source and origin as the run recorded them (the source name was normalized when the run started)
        read -r source started_from < <(python3 -c 'import json, sys
info = json.load(open(sys.argv[1]))
if not info.get("added_source"):
    sys.exit(f"{sys.argv[2]} has no added_source in run.json: not an upload run")
print(info["added_source"], info.get("started_from") or "terminal")' "$work/cloud/run.json" "$run_id")
        # When the check above fails, `read` gets no line and returns 1, so `set -e` already stops here with the
        # message on stderr; this line only matters if the script ever runs without `set -e`
        if [ -z "$source" ]; then exit 1; fi
        echo "== how the cloud run matched $source"
        python3 - "$work/cloud/metrics.json" "$source" <<'PY'
import json
import sys

for pair, m in sorted(json.load(open(sys.argv[1])).items()):
    if sys.argv[2] in pair.split("__"):
        donor = f" (borrowed from {m['borrowed_from']})" if m.get("borrowed_from") and m["mode"] == "borrowed" else ""
        print(f"  {pair}: {m['mode']}{donor}")
PY
        echo "== rerunning the three steps locally with the images tagged $tag"
        # The values are arguments of bash -c, never part of its script
        commands="$(ml_workflow bash -c 'python cli.py --upload_pipeline --compile_only >/dev/null &&
            python cli.py --local_commands --template compiled/upload_pipeline.yaml --run_id "$1" \
                --source_name "$2" --started_from "$3"' _ "$run_id" "$source" "$started_from")"
        registry_login
        LOCAL_GCS="$gcs" bash -ec "$commands"
        docker logout "$REGISTRY_URL" >/dev/null
        trap - EXIT
        local_fused="$gcs/trustmerge-data/runs/$run_id/fused.csv"
        if diff <(sort "$work/cloud/fused.csv") <(sort "$local_fused") >"$work/fused.diff"; then
            echo "fused.csv: identical ($(($(wc -l < "$local_fused") - 1)) rows)"
        else
            echo "fused.csv: differs (cloud < , local >):"
            head -40 "$work/fused.diff"
        fi
        echo "local copies kept in $work" ;;
    train)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        ml_workflow python cli.py --training_pipeline ;;
    current)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        gcloud_run gcloud storage cat "gs://$MODELS_BUCKET/current.json" ;;
    promote)
        if [ "$#" -ne 1 ]; then usage; exit 2; fi
        model="$1"
        if [[ ! "$model" =~ ^[A-Za-z0-9._-]+$ ]] || [ "$model" = current ]; then
            echo "promote: give a model folder name in gs://$MODELS_BUCKET/, e.g. $(sed -n 's/^UPLOAD_MODEL = "\(.*\)"$/\1/p' containers/ml-workflow/cli.py)" >&2
            exit 2
        fi
        # Same as the pipeline's Promote step (containers/ml-workflow/promote.py): only current.json changes, in one
        # object write; the model folder is never copied or changed. The values are arguments of bash -c, never part
        # of its script
        gcloud_run bash -ec '
            bucket=$1 model=$2 commit=$3
            gcloud storage ls "gs://$bucket/$model/model.json" >/dev/null
            previous=$(gcloud storage cat "gs://$bucket/current.json" 2>/dev/null \
                | python3 -c "import json, sys; print(json.load(sys.stdin).get(\"model\") or \"\")" 2>/dev/null || true)
            python3 -c "import json, sys
from datetime import UTC, datetime
bucket, model, commit, previous = sys.argv[1:5]
print(json.dumps({\"model\": model, \"path\": f\"gs://{bucket}/{model}\",
    \"gate\": {\"decision\": \"manual\", \"reason\": \"scripts/deploy.sh promote\"}, \"commit\": commit,
    \"promoted_at\": datetime.now(UTC).strftime(\"%Y-%m-%dT%H:%M:%SZ\"), \"previous\": previous or None}, indent=2))
" "$bucket" "$model" "$commit" "$previous" | gcloud storage cp - "gs://$bucket/current.json"
            echo "gs://$bucket/current.json now names $model (previous: ${previous:-none})"
        ' _ "$MODELS_BUCKET" "$model" "$(git rev-parse --short=12 HEAD)" ;;
    url)
        case "${1:-}" in
            "") if [ "$#" -gt 0 ]; then usage; exit 2; fi
                # Only the URL, so `URL=$(scripts/deploy.sh url)` keeps working
                service_url ;;
            app) if [ "$#" -gt 1 ]; then usage; exit 2; fi
                if ! app_url="$(service_url "$APP_SERVICE")" || [ -z "$app_url" ]; then
                    echo "The review app $APP_SERVICE is not deployed in $REGION (scripts/deploy.sh app)." >&2
                    exit 1
                fi
                echo "$app_url" ;;
            *) usage; exit 2 ;;
        esac ;;
    smoke)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        url="$(service_url)"
        # The secret's latest version, not the one the API was deployed with: the services are pinned to a version, so
        # after a rotation the key calls here get 401 until api and app are deployed again, which is the state smoke
        # should report (the key in Secret Manager is not the one the API checks). Reading the deployed version would
        # pass and say nothing about the new key; it would also need the service's configuration parsed.
        # Kept in a variable, never printed; each call hands it to curl on standard input
        if ! key="$(gcloud_run gcloud secrets versions access latest --secret "$API_KEY_SECRET" --project "$PROJECT")" || [ -z "$key" ]; then
            echo "Could not read the API key from the secret $API_KEY_SECRET: the deploy account needs access to it (scripts/owner-setup.sh)." >&2
            exit 1
        fi
        echo "GET $url/api/health (without the key)"
        call "$url" /api/health
        echo "GET $url/api/runs (without the key)"
        expect_key_refusal "$url" /api/runs
        for path in /api/runs /api/metrics; do
            echo "GET $url$path (with the key)"
            call "$url" "$path" "$key"
        done ;;
    api-key)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        # A secret goes to the terminal on request: KEY="$(scripts/deploy.sh api-key)" keeps it out of the screen
        gcloud_run gcloud secrets versions access latest --secret "$API_KEY_SECRET" --project "$PROJECT"
        echo ;;
    grant)
        if [ "$#" -ne 1 ]; then usage; exit 2; fi
        gcloud_run gcloud run services add-iam-policy-binding "$SERVICE" --region "$REGION" \
            --member "$1" --role roles/run.invoker ;;
    logs)
        if [ "$#" -gt 1 ]; then usage; exit 2; fi
        gcloud_run gcloud logging read \
            "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"$SERVICE\" AND jsonPayload.logger=\"trustmerge.api.request\"" \
            --limit "${1:-20}" --freshness 30d \
            --format='table(timestamp, jsonPayload.status, jsonPayload.latency_ms, jsonPayload.method, jsonPayload.path)' ;;
    *)
        usage
        exit 2 ;;
esac
