#!/usr/bin/env bash
set -euo pipefail

fixtures=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
job=(kubectl create --dry-run=server --as=system:serviceaccount:trustmerge:jobs-web -n ms4-jobs)

"${job[@]}" -f "$fixtures/valid.yaml"
printf 'PASS valid: accepted\n'

failed=0
while IFS='|' read -r fixture expected; do
    if output=$("${job[@]}" -f "$fixtures/$fixture.yaml" 2>&1); then
        printf 'FAIL %s: unexpectedly accepted\n%s\n' "$fixture" "$output" >&2
        failed=1
    elif [[ "$output" != *ms4-worker-job* || "$output" != *"$expected"* ]]; then
        printf 'FAIL %s: not denied by the expected policy rule\n%s\n' "$fixture" "$output" >&2
        failed=1
    else
        printf 'PASS %s: denied\n%s\n' "$fixture" "$output"
    fi
done <<'CASES'
image-tag|Worker Jobs must use an image digest under
extra-env|Worker Jobs may only set allowlisted environment variables.
value-from|Worker Jobs must use literal environment values, not valueFrom.
privileged|Worker Jobs must not run privileged containers.
volume|Worker Jobs must not mount volumes, including hostPath.
cpu-limit|Worker Jobs must set limits of at most 4 CPU and 16Gi memory.
completions|Worker Jobs must run one completion at a time, with no other completions.
command|Worker Jobs must run tm-worker run-cloud without overrides.
node-name|Worker Jobs must not set nodeName.
pod-failure-policy|Worker Jobs must not set podFailurePolicy.
node-selector|Worker Jobs must select only the batch node pool.
node-selector-general|Worker Jobs must select only the batch node pool.
affinity|Worker Jobs must not set affinity.
small-requests|Worker Jobs must request exactly 3 CPU and 14Gi memory.
CASES

exit "$failed"
