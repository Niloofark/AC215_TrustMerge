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

One folder per run, `/data/fusion/<run_id>/`, with `run_id = <YYYYMMDD-HHMM>_<method>_<split>_<clusters>`:

| File | Description |
|---|---|
| `fused.csv` | `_id` + 8 target attributes, one row per cluster (MaDI-Bench submission format) |
| `candidates.parquet` | One row per candidate value |
| `fusion_decisions.jsonl` | One decision per cluster and attribute ([schema](../../docs/shared_formats/fusion_decision.schema.json)) |
| `tuned_rules.json`, `rule_trials.csv` | Rule chosen per attribute, and every rule tried (tuned method) |
| `metrics.json`, `curve.csv`, `cells.csv`, `errors_by_attribute.csv` | Accuracy, thresholds, bootstrap intervals, error categories (gold splits only) |
| `run.log`, `manifest.json` | Log, code and data versions |

## Usage

```bash
uv sync
uv run fusion-run --method tuned --split validation --clusters gold \
    --bench ../../data/raw/madi --normalized-dir ../../data/normalized --out-root ../../data/fusion
```

| Option | Values | Default |
|---|---|---|
| `--method` | `naive` (prefer Forbes, then DBpedia, then FullContact), `tuned` (best rule per attribute on validation) | `tuned` |
| `--split` | `validation`, `test`, `none` (no gold) | `validation` |
| `--clusters` | `gold`, `pipeline` | `gold` |
| `--from-run` | Validation run to reuse rules and thresholds from | |
| `--final` | Required with `--split test` | |
| `--tolerance` | Error tolerance for decisions | `0.01` |

`--split test` runs only with `--final` and `--from-run <validation run>`; `--split none` needs `--from-run`.

### Why naive uses Forbes > DBpedia > FullContact

- **Same order as the benchmark's anchor priority** (`ANCHOR_PRIORITY` in `_madi/fusion_gold.py`): gold records are keyed on the Forbes record when there is one.
- **Expected source quality:** Forbes is a curated list whose core content is the financials (assets, revenue), plus name, country and industry; DBpedia is extracted automatically from Wikipedia (broad but noisy); FullContact is narrower commercial data.
- **A naive baseline is not tuned:** the order is fixed in advance, so it stays a fair reference for `tuned` to beat.

Forbes has no `founded`, `city` or `keypeople`, so for those attributes naive is effectively DBpedia > FullContact. MaDI-Bench's own human fusion workflow (used for its silver standard) uses the opposite trust order (DBpedia > FullContact > Forbes). On validation (gold clusters, 100 companies), Forbes first is best for `name`, `assets` and `revenue`, and FullContact first is best for `city`.

## Docker

```bash
./docker-shell.sh                                   # shell with ../../data mounted at /data
./docker-shell.sh fusion-run --method naive         # run one command
```

With no arguments the container runs `fusion-run --method tuned --split validation --clusters gold`.

## Tests

```bash
MADI_BENCH=../../data/raw/madi uv run pytest
```

Benchmark tests are skipped when `MADI_BENCH` is not set.

## Code

| Module | Purpose |
|---|---|
| `run_baseline.py` | CLI (`fusion-run`) |
| `candidates.py` | Builds the candidate table |
| `rules.py`, `baseline.py` | Conflict-resolution rules, naive and tuned baselines |
| `decision.py` | Fusion decision record and accept/review/unresolved logic |
| `agreement.py` | Confidence, accuracy-coverage curve, thresholds, bootstrap |
| `error_analysis.py` | Error categories |
| `scoring.py` | Value comparison with the MaDI-Bench comparator |
| `benchmark_adapter.py` | Gold cells, gold clusters, raw tables |
| `_madi/` | MaDI-Bench evaluation code, copied unchanged from commit `062058d` |

Shared names and file formats: [docs/team_guide.md](../../docs/team_guide.md).
