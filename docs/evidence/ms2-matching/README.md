# MS2 evidence: matching, fusion on its clusters, and evaluation

Recorded on 2026-10-20 at commit `6fb8fab` (main after PRs #16 and #17), on the committed `data/normalized` tables. It fills
the gap left by the [10/19 run evidence](../ms2-run/README.md), which predates the matching and evaluation containers and
used the benchmark's gold clusters.

## How it was run

Docker was not available on the machine that recorded this, so each stage ran natively with its container's locked
environment (`uv run --locked --python 3.12`), the same code and dependencies the images install. The commands are in
[run-native.sh](run-native.sh) (`bash run-native.sh <scratch folder>`): matching, then fusion with `--clusters pipeline` on matching's output and with
`--clusters gold` for comparison, then `tm-eval` on the matching output and on both fusion runs. Outputs went to a scratch
folder, written as `<scratch>` in the copied logs; `<repo>` is the repository root. The Docker equivalent is
`just run` followed by `just eval-run` ([Run the whole pipeline](../../../README.md#run-the-whole-pipeline)); the launcher was simplified after this evidence was recorded.

## Matching

| | |
|---|---|
| Input | 14,016 normalized records: DBpedia 10,085, Forbes 2,000, FullContact 1,931 |
| Links kept at cutoff 0.01, after the one-to-one step | DBpedia–Forbes 1,103, DBpedia–FullContact 1,101, Forbes–FullContact 834 |
| Output | 11,166 clusters, 1,970 of them with more than one record |
| Time and memory (6 CPUs) | 34 s wall clock, 8,370,276 KiB (about 8 GiB) peak resident memory ([time.txt](matching/time.txt)) |

Files: [run.log](matching/run.log), [metrics.json](matching/metrics.json) (per pair: compared columns, blocking, cutoff,
links), [manifest.json](matching/manifest.json) (library versions, settings, Git commit, and the sha256 of every input and
of `membership.csv`, `pairs.csv`, and `metrics.json`), and [membership-sample.csv](matching/membership-sample.csv), the cluster of Exelon's three records:

```
record_id,source,cluster_id
http://dbpedia.org/resource/Exelon,dbpedia,c00588
http://www.forbes.com/companies/exelon/,forbes,c00588
fullcontact_1541,fullcontact,c00588
```

`tm-eval matching` on MaDI-Bench's validation pairs ([result](eval/matching_splink_validation.json)):

| Pair file | Precision | Recall | F1 |
|---|---|---|---|
| Forbes–DBpedia | 0.968 | 0.875 | 0.919 |
| Forbes–FullContact | 0.968 | 0.775 | 0.861 |
| Overall (948 labelled pairs) | 0.968 | 0.806 | 0.879 |

The [matching README](../../../containers/matching/README.md#performance-companies-base-validation) reports 0.924 and 0.869 and
11,175 clusters from an earlier run; this run, on main's code, gives the numbers above.

## Fusion on matching's clusters

Tuned rules, validation split, MaDI-Bench `062058d`, gold v2. Matching's clusters: [run.log](fusion/run.log),
[metrics.json](fusion/metrics.json), [curve.csv](fusion/curve.csv) (accepted values and errors per threshold),
[scores.json](fusion/scores.json), [manifest.json](fusion/manifest.json). Gold clusters:
[run.log](fusion-gold/run.log), [metrics.json](fusion-gold/metrics.json), [curve.csv](fusion-gold/curve.csv).

| Measure | Matching's clusters | Gold clusters (oracle) |
|---|---|---|
| Accuracy over all 614 graded values (benchmark scorer) | **0.775** | **0.873** |
| Validation companies with a cluster | 96 of 100 | 100 of 100 |
| Best possible with these candidates | 0.805 | 0.904 |
| Auto-accepted at the app's default threshold, 0.75 | 136 (22.1 %), 4 wrong (2.9 %, upper 95 % bound 6.6 %) | 118 (19.2 %), 2 wrong (1.7 %, upper 95 % bound 5.2 %) |
| Auto-accepted at 0.80 | 47 (7.7 %), 1 wrong | 46 (7.5 %), none wrong |
| Strict 1 % rule (upper 95 % bound) | No threshold qualifies | No threshold qualifies |

Per attribute on matching's clusters: name 0.93, country 0.90, assets 0.84, revenue 0.77, industry 0.72, key people 0.69,
founded 0.63, city 0.51 ([evaluation result](eval/native_tuned_validation_pipeline_validation.json); gold-cluster run:
[result](eval/native_tuned_validation_gold_validation.json)).

Matching costs about 10 points of accuracy against the oracle. Four validation companies get no cluster, and wrong or
missing links hurt the attributes that only some sources give (city, founded, key people) most. The gold-cluster run
reproduces the 10/19 accuracy, 0.873; one more value is auto-accepted at 0.75 (118 against 117) because PR #17 changed how
names, countries, and cities are compared for agreement.
