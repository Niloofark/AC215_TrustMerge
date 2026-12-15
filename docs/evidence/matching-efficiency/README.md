# Reproduce the matching efficiency experiment

The [matching report](../../../containers/matching/README.md#experiment-faster-matching-and-missed-links) has the findings and graphs. [Raw results](results.json) include each chunk time, file checks, model decisions, the accuracy breakdown and the link-cutoff sensitivity check.

## Methods

The baseline uses the Parquet matching code from `dc81e0f`. All four arms set the random-pair sampling cap to 5 million and the seed to 1, as in PR #92. They use 2,000-row chunks, one matching process per chunk and an initially empty model store per arm and upload. The minimum training count is 100. Each run starts at the first chunk and ends after the same global merge. The timer includes reading and writing the experimental caches. Preparing and splitting the upload, fusion and the later audit are outside the timer.

- **Baseline.** Run the normal block, score, cluster and merge stages. The existing store can reuse a trained reference model in later chunks.
- **Early check.** Before fitting an upload-to-reference model, count the pairs in its first training pass by multiplying the counts of identical normalized names on both sides. Below 100, record the exact training-pair counts and use the usual donor selection and borrowed-model cutoff. The second count uses the model's usual category and name-prefix rule. The skipped fit has no measured number of untrained levels. Pairs that clear the first count take the full baseline path.
- **Reference reuse.** Store the fixed reference-to-reference candidate lists and the scored pairs as Parquet within the run. Cache keys include the source file hashes, schema, code fingerprint, library versions and sampling settings. Score entries also include the full effective model and score cutoff. Upload candidates are always computed and scored within their own chunk. The normal chunk files, cutoff rules and final merge still run.
- **Both.** Enable both changes on the same inputs.

Inputs come from the [pinned company benchmark](../../../data/raw/madi/SOURCE.md). The original upload is the 10,069-row hard DBpedia file. The 20,000-row replay adds the first 9,931 rows again with unique IDs. Each copy has the same reference answer as its original. The one-record-per-source rule lets only one of the two upload records join a given DBpedia record. Use the original upload to judge matching quality and the replay to study batch cost and competition between duplicates.

Source files and training labels are separate. All matching commands receive an empty labels directory. The audit uses the original source IDs and the benchmark validation labels after matching. It compares final scored pair and membership hashes and checks every upload's DBpedia assignment. It also compares every chunk's candidates, scores, memberships, training modes, donor choice, counts and prior. Differences in diagnostic fields from a deliberately skipped fit are reported separately.

For each upload row with a known counterpart, the audit follows the true direct link through candidate generation, the score output cutoff, the trained or borrowed link cutoff, one-to-one selection, and the one-record-per-source cluster rule. It reruns the baseline merge with an observer on the last two stages and requires the ordinary merged files to match the observed merge byte for byte. A pair that lost its direct link can still be correctly linked through a third source. The reported final misses exclude these recoveries.

The link-cutoff sensitivity check remerges existing scores at three borrowed-model cutoffs. It changes this cutoff for **all borrowed source pairs**, while keeping the trained-model cutoff and the scores fixed. All three values were set before inspecting the outcome. The same two related uploads are used for diagnosis. A cutoff chosen on these results needs independent validation on a different upload.

## Commands

Run from the repository root on Linux with the locked ingestion and matching environments. The commands use a systemd user session, cores 0 through 3 and a RAM-backed scratch directory. Adjust the core numbers for your host. The measured host had a 12 GiB scratch mount. The trial order reverses the four methods between workloads and again on the second trial. Each method and trial needs a fresh output folder. The temporary jobs stay outside the repository.

```bash
uv sync --frozen --project containers/ingestion
uv sync --frozen --project containers/matching
exp="$PWD/docs/evidence/matching-efficiency"
match_python="$PWD/containers/matching/.venv/bin/python"
ingest_python="$PWD/containers/ingestion/.venv/bin/python"
scratch=$(mktemp -d /dev/shm/trustmerge-efficiency.XXXXXX)
set -e
for trial in 1 2; do
  if [ "$trial" = 1 ]; then
    groups="10069:baseline 10069:early 10069:reuse 10069:both 20000:both 20000:reuse 20000:early 20000:baseline"
  else
    groups="20000:baseline 20000:early 20000:reuse 20000:both 10069:both 10069:reuse 10069:early 10069:baseline"
  fi
  for group in $groups; do
    systemd-run --user --scope --quiet -p MemoryMax=10G -p MemorySwapMax=0 \
      taskset -c 0-3 "$match_python" -B "$exp/run.py" "$scratch" "${group%:*}" "${group#*:}" \
      --ingestion-python "$ingest_python" --trial "$trial"
  done
done
"$match_python" -B "$exp/audit.py" "$scratch" "$exp/results.json"
uv run --no-project --with matplotlib==3.11.2 python "$exp/plot.py"
```
