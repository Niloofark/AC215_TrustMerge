# Evaluation

The team's grader. It scores a fusion run, or a matching result, against the MaDI-Bench gold, using the
benchmark's own scoring code, so every method (rules, the MS3 model, an LLM, Jev) is graded the same way and the
numbers are comparable with the published pipelines P1-P4.

## Inputs

| Input | Where |
|---|---|
| A fusion run folder: `fused.csv` and `membership.csv` | `data/runs/<run_id>/` |
| Or a matching result: `membership.csv` (`record_id`, `source`, `cluster_id`) | `data/matching/<name>/` |
| The gold: fusion gold (`validation_set.xml`, `test_set.xml`) and labelled entity-matching pairs | `data/raw/madi/use cases/companies/base/input/` (committed, pinned commit) |

## Outputs

One JSON file per evaluation in `data/eval/`:

| File | Contents |
|---|---|
| `<run_id>_<split>.json` | fusion accuracy on all gold values, coverage, per-attribute accuracy, and whether the run's own `scores.json` agrees |
| `matching_<name>_<split>.json` | pair precision, recall and F1, overall and per source pair (Forbes-DBpedia, Forbes-FullContact), and the share of labelled records the membership covers |

Each file also records the evaluation version, the MaDI-Bench commit, for fusion the gold version (v2, read with the
benchmark's own check), the git commit (`scripts/pipeline.sh eval` and `docker-shell.sh` pass it, with `-dirty` when the code has
uncommitted changes) and the sha256 of every input. Grading the same run
and split again overwrites the earlier file.

## Usage

```bash
scripts/pipeline.sh eval fusion --run /data/runs/<run_id>                          # validation (default)
scripts/pipeline.sh eval matching --membership /data/matching/v0_p1/membership.csv
scripts/pipeline.sh eval fusion --run /data/runs/<run_id> --split test --final      # the test set, once, at the end
```

Without Docker, from this folder: `uv run tm-eval fusion --run ../../data/runs/<run_id> --bench ../../data/raw/madi --out-root ../../data/eval`.

| Option | Meaning | Default |
|---|---|---|
| `--split` | `validation` or `test` | `validation` |
| `--final` | required for `--split test`: everything is tuned on validation; the test set is scored once | off |
| `--bench` | benchmark folder with the gold | `/data/raw/madi` |
| `--out-root` | where the JSON is written | `/data/eval` |
| `--name` | matching only: the result's name | the membership's folder (e.g. `v0_p1`) |

A fusion run is graded on the split it was fused on: if its `run.json` names another split, was fused without gold
(`--split none`), or cannot be read, `tm-eval` stops with an error instead of grading it against the wrong gold.

Input problems (a missing file, the wrong split, a malformed membership) stop with a one-line `tm-eval:` message;
set `TM_EVAL_DEBUG=1` to see the full traceback. Any other error keeps its traceback. If a run's `scores.json` exists
but cannot be compared, the result has `"run_scores_json_agrees": null` and a `run_scores_json_note` saying why.

A labelled pair counts as a predicted match when both records are in the same cluster; a record missing from the
membership, or with an empty `cluster_id`, is predicted "no match". A `record_id` listed twice is an error.

## Docker

`./docker-shell.sh` builds the development image (with pytest) and opens a shell in `/repo/containers/evaluation`,
with the repository at `/repo`, `data/` at `/data` (read-write; results go to `/data/eval`) and `data/raw` at
`/data/raw` (read-only); `./docker-shell.sh pytest -q` runs the tests. See
[Develop inside a container](../../README.md#develop-inside-a-container). In Compose the service is `evaluation`, profile `eval`; `scripts/pipeline.sh eval` rebuilds
the image first (`--build`), so the grade always comes from the current code.
Same pattern as the other containers: Python 3.12 slim, pinned uv, dependencies installed before the code, non-root user.

## Tests

```bash
scripts/check.sh evaluation
```

The tests use the committed benchmark gold: the gold itself as a submission scores 100%, wrong values lower the
score, clusters built from the true pairs give recall 1, singleton clusters give recall 0, and the test split
needs `--final`. With a full MaDI-Bench clone, a test also checks that the vendored scorer is byte-identical to
the pinned commit.

## Code

| File | Purpose |
|---|---|
| `src/trustmerge_eval/cli.py` | the `tm-eval` command (`fusion`, `matching`) |
| `src/trustmerge_eval/fusion_eval.py` | fusion scores of a run folder |
| `src/trustmerge_eval/matching_eval.py` | pair precision, recall and F1 of a membership file |
| `src/trustmerge_eval/_madi/` | MaDI-Bench's fusion scorer, copied unchanged from the pinned commit |
| `src/trustmerge_eval/config.py` | paths and the pinned commit |

## Validation results so far (19 Oct)

| What | Result |
|---|---|
| Our fusion, gold clusters | 87.3% (agrees with the run's own `scores.json`) |
| Our fusion, P1's clusters / P4's clusters | 83.2% / 81.8% |
| P1's clusters as matching | pair F1 0.923 (precision 0.970, recall 0.881) |
| P4's clusters as matching | pair F1 0.865 (precision 0.996, recall 0.764) |

The matching numbers are pair scores of the clusters, on validation; they are not the benchmark's published
entity-matching scores (which are on test and score each pipeline's own pair decisions).

To reproduce: the P1 and P4 clusters are not in the repository (they come from the published pipelines' stored
outputs, in a full MaDI-Bench clone). Rebuild them with the fusion container, then run fusion and grade:

```bash
cd containers/fusion
uv run fusion-clusters --from p1 --madi ../../data/raw/MaDI-Bench --normalized-dir ../../data/normalized \
    --out ../../data/matching/v0_p1/membership.csv              # and --from p4 ... v0_p4
uv run fusion-run --method tuned --split validation --clusters pipeline \
    --membership ../../data/matching/v0_p1/membership.csv --bench ../../data/raw/madi \
    --normalized-dir ../../data/normalized --out-root ../../data/runs
cd ../evaluation
uv run tm-eval matching --membership ../../data/matching/v0_p1/membership.csv --bench ../../data/raw/madi --out-root ../../data/eval
uv run tm-eval fusion --run ../../data/runs/<run_id> --bench ../../data/raw/madi --out-root ../../data/eval
```

`data/matching/` and `data/eval/` are not versioned yet; matching now writes its own output, so both are next for DVC
pointers (`data/matching.dvc`, `data/eval.dvc`). Each result file records its inputs' sha256 in the meantime.
