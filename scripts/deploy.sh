#!/bin/bash
# Deploy the API to Cloud Run and check it (see "Deploy the API to Cloud Run" in the README). Runs from any folder.
# Needs Docker and a service-account key in GOOGLE_APPLICATION_CREDENTIALS: gcloud runs in Google's container
# image with the key mounted read-only, so nothing else is installed on your computer.
if [ -z "$BASH_VERSION" ]; then exec bash "$0" "$@"; fi  # started as `sh deploy.sh`
set -eo pipefail

PROJECT="${TM_GCP_PROJECT:-trustmerge}"
REGION="${TM_GCP_REGION:-us-central1}"
SERVICE="${TM_SERVICE:-trustmerge-api}"
REPOSITORY="${TM_REGISTRY_REPO:-trustmerge}"
RUNS_BUCKET="${TM_RUNS_BUCKET:-trustmerge-data}"
RUNTIME_SA="${TM_RUNTIME_SA:-tm-run@${PROJECT}.iam.gserviceaccount.com}"
GCLOUD_IMAGE="gcr.io/google.com/cloudsdktool/google-cloud-cli:592.0.0-slim"
# The files of a run folder the API reads (containers/api/src/trustmerge_api/runs.py, RUN_FILES).
RUN_FILES=(fused.csv candidates.csv membership.csv scores.json run.json)

usage() {
    cat >&2 <<'EOF'
Usage: scripts/deploy.sh <command>   (-h for this help)
  upload-run <run_id>...   copy the files the API reads from data/runs/<run_id>/ to the runs bucket
  api [--public|--private] build the API image for linux/amd64, push it to Artifact Registry and deploy it
                           to Cloud Run. Without an option the service keeps its current access (a new
                           service starts private); --public lets anyone call it, --private requires
                           run.invoker
  url                      print the service URL
  smoke                    call /api/health, /api/runs and /api/metrics on the deployed service
  grant <member>           let a member call a private service, e.g. user:tf@example.edu
  logs [n]                 show the service's last n request log entries (default 20)
  pipeline-smoke           run a one-step pipeline on Agent Platform with the deployed API image: it lists
                           runs/ and writes a file under pipeline/smoke/ through the /gcs/ mount
  bench                    upload the benchmark files the pipelines read (MaDI-Bench companies/base input,
                           SOURCE.md, the saved schema mapping) to gs://<runs bucket>/bench/; safe to rerun
  pipelines                build the ingestion, matching and fusion images for linux/amd64, tag them with the
                           commit (-dirty when a container has uncommitted changes) and push them
  train                    run the training pipeline on Agent Platform with the images of this commit
                           (ingestion, matching, fusion, features, then a Vertex AI training job logged in W&B)

Settings (environment): TM_GCP_PROJECT (trustmerge), TM_GCP_REGION (us-central1), TM_SERVICE (trustmerge-api),
TM_REGISTRY_REPO (trustmerge), TM_RUNS_BUCKET (trustmerge-data), TM_RUNTIME_SA (tm-run@<project>...).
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
# the data folder is mounted read-only for upload-run.
gcloud_run() {
    require_key
    docker run --rm -i \
        -v "$GOOGLE_APPLICATION_CREDENTIALS":/secrets/gcp-key.json:ro \
        -v "$ROOT/data":/data:ro \
        -e CLOUDSDK_CORE_PROJECT="$PROJECT" \
        -e CLOUDSDK_CORE_DISABLE_PROMPTS=1 \
        "$GCLOUD_IMAGE" bash -c \
        'if ! out="$(gcloud auth activate-service-account --key-file=/secrets/gcp-key.json --quiet 2>&1)"; then
             # gcloud says why (unreadable file, revoked key, ...) without printing the key itself.
             echo "$out" >&2
             echo "gcloud could not sign in with the key in GOOGLE_APPLICATION_CREDENTIALS" >&2
             exit 1
         fi
         "$@"' gcloud "$@"
}

# Images are tagged with the commit, plus -dirty when a part the pipelines or the API run has uncommitted changes.
image_tag() {
    local tag
    tag="$(git rev-parse --short=12 HEAD)"
    if [ -n "$(git status --porcelain -- containers/api containers/ingestion containers/matching containers/fusion \
            containers/ml-workflow)" ]; then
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

service_url() {
    gcloud_run gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)'
}

# curl the deployed service; sends an identity token, which a private service requires.
call() {
    local url="$1" path="$2" token
    token="$(gcloud_run gcloud auth print-identity-token --audiences="$url")"
    # The header is read from standard input, so the token is not on curl's command line for `ps` to show.
    printf 'Authorization: Bearer %s\n' "$token" | curl -sS --fail-with-body -H @- "$url$path"
    echo
}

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
        gcloud_run gcloud run deploy "$SERVICE" \
            --region "$REGION" \
            --image "$image" \
            --port 9000 \
            --service-account "$RUNTIME_SA" \
            --execution-environment gen2 \
            --cpu 1 --memory 1Gi \
            --min-instances 0 --max-instances 1 \
            --set-env-vars "TM_LOG_FORMAT=json,TM_RUNS_DIR=/data/gcs/runs,TM_REVIEWS_DIR=/tmp/reviews,TM_REVIEW_LOG_MAX_BYTES=1000000" \
            --add-volume "name=runs,type=cloud-storage,bucket=$RUNS_BUCKET,readonly=true" \
            --add-volume-mount "volume=runs,mount-path=/data/gcs" \
            ${access[@]+"${access[@]}"} ;;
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
        echo "pushed the pipeline images with tag $tag" ;;
    train)
        if [ "$#" -gt 0 ]; then usage; exit 2; fi
        ml_workflow python cli.py --training_pipeline ;;
    url)
        service_url ;;
    smoke)
        url="$(service_url)"
        for path in /api/health /api/runs /api/metrics; do
            echo "GET $url$path"
            call "$url" "$path"
        done ;;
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
