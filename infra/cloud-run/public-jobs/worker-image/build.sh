#!/usr/bin/env bash
# Build from a reviewed revision containing both the cloud worker and this Dockerfile.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
revision=$(git rev-parse "${1:-HEAD}^{commit}")
short=${revision:0:12}
image=trustmerge-ms4-worker:$short
base=trustmerge-ms4-worker-base:$short
git cat-file -e "$revision:containers/worker/src/tm_worker/cloud.py"
if [[ -n ${TM_CI_WORKER_BASE:-} ]]; then
    base=$TM_CI_WORKER_BASE
    docker image inspect "$base" >/dev/null
else
    git archive "$revision:containers" | docker build --platform linux/amd64 --target runtime -t "$base" -f worker/Dockerfile -
fi
taxonomy='data/raw/madi/use cases/companies/base/input/schemamatching'
dockerfile=infra/cloud-run/public-jobs/worker-image/Dockerfile
git archive "$revision" -- "$dockerfile" infra/cloud-run/public-jobs/worker-image/make_jev_demo.py \
    containers/worker/tests/fixtures/baseline_small data/raw/madi/SOURCE.md \
    "$taxonomy/target_schema.json" "$taxonomy/CLDR_Country_Taxonomy.csv" "$taxonomy/GICS_Industry_Taxonomy.csv" |
    docker build --platform linux/amd64 --build-arg "WORKER_IMAGE=$base" -t "$image" -f "$dockerfile" -
docker run --rm --network none "$image" --help
echo "$image"
