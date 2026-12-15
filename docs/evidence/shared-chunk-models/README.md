# Reproducing the shared matching model experiment

The [matching README](../../../containers/matching/README.md#experiment-sharing-models-across-chunks) has the results and graphs. The pinned reproduction commit `76fa263` adds only documentation and experiment evidence to `54f2802`; its matching code is identical. Run the scripts only in that pinned checkout: they use the original CSV input path and are not compatible with the current Parquet pipeline on `main`.

The comparison uses Splink 4.0.17, DuckDB 1.5.6 and Python 3.12. The company data comes from the [pinned MaDI-Bench snapshot](../../../data/raw/madi/SOURCE.md).

## What each run does

Both methods use the worker's ingestion and chunk helpers. Each chunk contains the three benchmark sources and up to 2,000 rows from the upload. Both methods use the same name-word blocking, 5-million-pair sampling cap, seed 1, cutoff rules, one-record-per-source rule and final merge.

The scripts are specific to the fixed hard DBpedia fixture: `experiment.py` prepares the upload as `dbpedia_hard.csv`, and `shared_score.py` expects that filename to distinguish the varying upload slices from the fixed benchmark inputs.

- **Per chunk** runs the standard matching CLI with an empty model store at the start of each upload. Later chunks can reuse trained benchmark models. Each new upload slice goes through the usual training and fallback checks.
- **Shared** draws 4,000 upload rows without replacement, using seed 1. It keeps them in input order and fits once using the same CLI, benchmark records and fallback checks. The fit writes one effective model per source pair. Each chunk scores its candidates with those weights. A pair that borrowed a model during the fit keeps its borrowed cutoff. Its starting match probability uses the scoring chunk's source sizes, just as in the baseline. Benchmark pairs are scored again in every chunk in both arms.
- **Timing** starts before the first matching operation and stops after the final merge. Shared timing includes drawing the sample, blocking it, fitting it and writing its models. Ingestion, splitting, evaluation and fusion are outside the timer. Each method uses one process per chunk in sequence. The 20,000-row run goes baseline first and the original upload goes shared first. Each elapsed time is one observation.

## How accuracy is measured

The original upload contains the 10,069 hard DBpedia records, in file order. The 20,000-row stress fixture repeats the first 9,931 rows with distinct upload IDs. A repeated row and its original have the same reference answer. Because a cluster permits one record per source, the two upload rows compete for the same DBpedia record. Read the two workloads separately.

The source ID gives the reference DBpedia record for each upload row. **Correct** means that record and the upload row share a final cluster. **Wrong** means the row shares a cluster with a different DBpedia record, including a link from a row whose original ID has no DBpedia counterpart. Recall divides correct links by rows with a known counterpart. The wrong-link rate divides wrong links by all upload rows. An unmatched row with a known counterpart counts as a miss. These measures assess the upload-to-DBpedia links only.

The JSON files give counts for the full upload, each chunk and the upload identities inside and outside the fit sample. A replay is grouped with its original identity for that split. The benchmark check counts labeled positive and negative pairs in the final merged clusters using only `*_val.csv`. Matching sees an empty labels directory. This is an unsupervised within-upload experiment. The outside-sample slice measures how the shared weights applied to other records from the same upload.

## Run it

Start from the repository root and create a disposable worktree at the original experiment commit. Enter the pinned worktree before installing either locked environment or running the scripts.

Run both arms in the same job for each workload. The evaluator reads the shared arm's `fit-input` to decide which upload identities are inside or outside the fit sample for both arms.

The commands below run on Linux with a writable RAM-backed scratch directory, four available cores numbered 0 through 3 and a systemd user session. Set the CPU list to match the host if needed.

```bash
repro="$(mktemp -d)/shared-chunk-models"
git worktree add --detach "$repro" 76fa2637f1d4925bb95eca32c2e28e4c1ecc7e06
cd "$repro"

uv sync --frozen --project containers/ingestion
uv sync --frozen --project containers/matching
exp="$PWD/docs/evidence/shared-chunk-models"
scratch=$(mktemp -d /dev/shm/tm-share.XXXXXX)
for rows in 20000 10069; do
  systemd-run --user --scope --quiet -p MemoryMax=10G -p MemorySwapMax=0 \
    taskset -c 0-3 "$PWD/containers/matching/.venv/bin/python" -B \
    "$exp/experiment.py" "$scratch/job-$rows" "$exp" --rows "$rows" \
    --ingestion-python "$PWD/containers/ingestion/.venv/bin/python"
done
uv run --no-project --with matplotlib==3.11.2 python "$exp/plot.py"
```

Each run requires a fresh job directory. It leaves its logs, fitted models and final memberships there for inspection. Compare the regenerated JSON and plots in the disposable checkout with the unchanged [original upload results](results-10069.json), [stress fixture results](results-20000.json) and plots in the matching README on `main`. Each JSON file includes timings, counts, model modes and input hashes. Compare the counts, modes and hashes, but expect elapsed times and timing plots to vary by run and host. The audit reads the models written by every shared chunk, checks the comparison weights and modes against the fit, and counts uploaded rows whose assigned DBpedia record changed.

### Accuracy only without systemd or RAM-backed scratch

On Linux without a systemd user session or `/dev/shm`, use the same pinned checkout and environment setup through the `exp` assignment. Then use `mktemp -d` for scratch and run without `systemd-run` or `taskset`:

```bash
scratch=$(mktemp -d)
for rows in 20000 10069; do
  "$PWD/containers/matching/.venv/bin/python" -B \
    "$exp/experiment.py" "$scratch/job-$rows" "$exp" --rows "$rows" \
    --ingestion-python "$PWD/containers/ingestion/.venv/bin/python"
done
```

Use the resulting JSON to compare accuracy only. Do not compare timings from this fallback.
