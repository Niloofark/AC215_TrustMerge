# Fusion

Fuses the candidate values of each entity cluster with rule-based baselines and writes one fusion decision
(`accept`, `review` or `unresolved`) per value, with an agreement-based confidence. Also produces the
accuracy-coverage curve, tolerance thresholds and error analysis on the MaDI-Bench gold.

## Inputs

| Path | Description |
|---|---|
| `/data/normalized/<source>.csv` | Prepared source tables (`record_id`, `source`, target attributes) |
| `/data/normalized/sources.json` | Source dates (optional; falls back to the benchmark metadata) |
| `/data/matching/membership.csv` | `record_id, source, cluster_id` (pipeline clusters only) |
| `/data/matching/pairs.csv` | `record_id_l, record_id_r, match_probability` (optional) |
| `/data/raw/madi/` | MaDI-Bench at commit `062058d` (gold, gold clusters, raw sources) |

## Outputs

One folder per run, `/data/runs/<run_id>/` (versioned with DVC as part of `data/runs`; see the root README, Data versioning), with `run_id = <YYYYMMDD-HHMM>_<method>_<split>_<clusters>` (`-2`, `-3`, ... is added if that folder already exists). The first five files are the API's run-folder format ([API README](../api/README.md)); the app ignores the rest.

| File | Description |
|---|---|
| `fused.csv` | `_id` + 8 target attributes, one row per cluster (MaDI-Bench submission format) |
| `candidates.csv` | One row per candidate value: `cluster_id, attribute, record_id, source, value, source_date, match_probability, raw_value, industry_mapping, weak, fusion_value`. For a weak (ambiguous) industry label, `value` is the label as the source wrote it and `fusion_value` the GICS industry fusion used |
| `membership.csv` | `record_id, source, cluster_id` of the clusters used |
| `scores.json` | Benchmark scores (`score_fusion`), keyed by split (gold splits only) |
| `run.json` | Method, description, rules, versions (shown in the app) |
| `fusion_decisions.jsonl` | One decision per cluster and attribute ([schema](../../docs/shared_formats/fusion_decision.schema.json)) |
| `tuned_rules.json`, `rule_trials.csv` | Rule chosen per attribute, and every rule tried (tuned method) |
| `metrics.json`, `curve.csv`, `cells.csv`, `errors_by_attribute.csv` | Accuracy, thresholds, bootstrap intervals, error categories (gold splits only) |
| `run.log`, `manifest.json` | Log, code and data versions |

## Usage

```bash
uv sync
uv run fusion-run --method tuned --split validation --clusters gold \
    --bench ../../data/raw/madi --normalized-dir ../../data/normalized --out-root ../../data/runs
```

| Option | Values | Default |
|---|---|---|
| `--method` | `naive` (prefer Forbes, then DBpedia, then FullContact), `tuned` (best rule per attribute on validation) | `tuned` |
| `--split` | `validation`, `test`, `none` (no gold) | `validation` |
| `--clusters` | `gold`, `pipeline` | `gold` |
| `--from-run` | Validation run to reuse rules and thresholds from | |
| `--final` | Required with `--split test` | |
| `--tolerance` | Error tolerance for decisions: `0.01`, `0.02` or `0.05` | `0.01` |
| `--industry-map` | `flagged`, `all`, `clear`, `none`: how industry labels are mapped to GICS ([details](src/fusion_engine/resources/README.md)) | `flagged` |

`--split test` runs only with `--final` and `--from-run <validation run>`; `--split none` needs `--from-run`.

### Why naive uses Forbes > DBpedia > FullContact

- **Same order as the benchmark's anchor priority** (`ANCHOR_PRIORITY` in `_madi/fusion_gold.py`): gold records are keyed on the Forbes record when there is one.
- **Expected source quality:** Forbes is a curated list whose core content is the financials (assets, revenue), plus name, country and industry; DBpedia is extracted automatically from Wikipedia (broad but noisy); FullContact is narrower commercial data.
- **A naive baseline is not tuned:** the order is fixed in advance, so it stays a fair reference for `tuned` to beat.

Forbes has no `founded`, `city` or `keypeople`, so for those attributes naive is effectively DBpedia > FullContact. MaDI-Bench's own human fusion workflow (used for its silver standard) uses the opposite trust order (DBpedia > FullContact > Forbes). On validation (gold clusters, 100 companies), Forbes first is best for `name`, `assets` and `revenue`, and FullContact first is best for `city`.

## Borrowed clusters and error analysis

Until our matcher is ready, fusion can run on the clusters of a published pipeline, and the error analysis explains
every wrong validation value of P1, P3, P4 and our runs ([notebook](../../notebooks/fusion_error_analysis.ipynb)):

```bash
uv run fusion-clusters --from p1 --madi ../../data/raw/MaDI-Bench --normalized-dir ../../data/normalized \
    --out ../../data/matching/v0_p1/membership.csv            # or --from p4
uv run fusion-run --method tuned --split validation --clusters pipeline \
    --membership ../../data/matching/v0_p1/membership.csv --bench ../../data/raw/madi \
    --normalized-dir ../../data/normalized --out-root ../../data/runs
uv run fusion-errors --madi-full ../../data/raw/MaDI-Bench --bench ../../data/raw/madi \
    --ours "Ours, P1 clusters=../../data/runs/<run_id>" --out ../../data/analysis/errors_validation
uv sync --group analysis   # then run the notebook
```

`--madi-full` is a full MaDI-Bench clone (stored outputs of the published pipelines), not the input-only `data/raw/madi`.

## Notes on the numbers

- On a validation run, the rules and the thresholds are chosen on the same cells, so the validation error at a threshold is in-sample and somewhat optimistic. The test split reuses the rules and thresholds from a validation run (`--from-run`) and is run once (`--final`).
- Gold clusters come from the benchmark's own labels: the gold provenance plus the positive entity-matching labels of all splits. A few are wrong in the benchmark itself (for example, `kuwait-projects` includes a Google record through a wrong label), so these clusters show fusion with near-perfect matching, not a clean test of matching.

## Docker

```bash
./docker-shell.sh                                   # shell in /repo/containers/fusion, data/ at /data
./docker-shell.sh fusion-run --method naive         # run one command
./docker-shell.sh pytest -q                         # run the tests
```

With no arguments the container runs `fusion-run --method tuned --split validation --clusters gold`; the
script opens a shell instead. See [Develop inside a container](../../README.md#develop-inside-a-container).

## Tests

```bash
uv run pytest                                          # 2 benchmark tests skip
MADI_BENCH=/path/to/full/MaDI-Bench uv run pytest      # runs them too
```

The two benchmark tests need a full MaDI-Bench clone, with `madi_bench/evaluation` and `results/`; `data/raw/madi` holds only the input files, so it does not qualify. They look at `MADI_BENCH`, then `data/upstream/madi`, then `data/raw/MaDI-Bench`, and skip when none is a full clone (`tests/conftest.py`).

## Code

| Module | Purpose |
|---|---|
| `run_baseline.py` | CLI (`fusion-run`) |
| `candidates.py` | Builds the candidate table |
| `industry.py`, `resources/industry_to_gics.csv` | Industry labels mapped to GICS |
| `rules.py`, `baseline.py` | Conflict-resolution rules, naive and tuned baselines |
| `decision.py` | Fusion decision record and accept/review/unresolved logic |
| `agreement.py` | Confidence, accuracy-coverage curve, thresholds, bootstrap |
| `error_analysis.py` | Error categories |
| `scoring.py` | Value comparison with the MaDI-Bench comparator |
| `benchmark_adapter.py` | Gold cells, gold clusters, raw tables |
| `clusters.py` | Clusters borrowed from P1 / P4 (`fusion-clusters`) |
| `error_report.py` | Error analysis of P1, P3, P4 and our runs (`fusion-errors`) |
| `_madi/` | MaDI-Bench evaluation code, copied unchanged from commit `062058d` |

Shared names and file formats: [docs/team_guide.md](../../docs/team_guide.md).
