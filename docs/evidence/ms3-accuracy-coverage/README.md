# Evidence: the 5% promise and the accuracy–coverage curve

A value is auto-accepted only while we are 95% sure that at most 5% of the accepted values are wrong: the one-sided
95% upper bound (Clopper–Pearson) on their error must stay at or under 5%. The limit stays at 5% when a model misses
it; the work is to raise how many values are accepted under it ([README](../../../README.md#the-5-promise)).

![Upper bound on the error of auto-accepted values against how many are accepted, for the MS2 model and the current model](accuracy_coverage.png)

| Model, trained on the clusters of | Most values accepted with a bound ≤ 5% | Lowest bound |
|---|---|---|
| The MS2 matcher (`20261026-2241_tuned_validation_pipeline`) | 135, 2 wrong (1.5%), threshold 0.957 | 4.6% at 135 |
| The current matcher, one record per source (`train-20261111-051511`) | none | 5.7% at 108, 2 wrong (1.9%) |

- It would take 124 accepted values with only 2 wrong among them to bring the bound under 5% (row 124 of the current
  curve has 4 wrong, at a bound of 7.2%).
- For information only, the current model accepts 224 values if the bound may reach 8% (11 wrong) and 242 at 10%
  (16 wrong). These looser limits were read off the curve after the fact; they are not targets.
- All numbers are out-of-fold scores on the benchmark's 100 validation companies (614 graded values), the same
  companies the rules and thresholds are chosen on, so they are validation results, not held-out ones. The MS5
  test-split run, with everything fixed, is the check of the promise.
- The bound treats the accepted values as independent draws, but values cluster within companies. The two wrong
  values are in different companies, and a bootstrap that resamples whole companies gives a 95th percentile of 3.3%
  for the MS2 model at 135 accepted and 4.1% for the current model at 108:
  `bootstrap_ratio(cells, accepted & ~correct, accepted, n_boot=10000, level=0.90)` (in
  `containers/fusion/src/fusion_engine/agreement.py`) on each model's 614 out-of-fold cells (`oof_cells.csv` in its
  model folder), with `accepted` the cells whose `confidence_rules_pick` is at or above the threshold (0.957 and
  0.980). With only two errors that bootstrap is less reliable than the exact bound, which stays the measure.
- Picking the best threshold makes its bound optimistic: the MS2 model's 0.957 sits just above a wrong value, and one
  step lower (136 accepted, 3 wrong) the bound is 5.6%.

## Files

- [`curve_ms2_matcher.csv`](curve_ms2_matcher.csv): the MS2 model's accuracy–coverage curve (`curve_rules_pick.csv`
  in the model folder `data/runs/20261026-2241_tuned_validation_pipeline/model/`, in DVC).
- [`../ms3-matching-one-per-source/curve_rules_pick.csv`](../ms3-matching-one-per-source/curve_rules_pick.csv): the
  current model's, identical to `curve_rules_pick.csv` in
  `gs://trustmerge-models/20261111-051511_tuned_validation_pipeline__logreg/`.
- [`plot_accuracy_coverage.py`](plot_accuracy_coverage.py) draws [`accuracy_coverage.png`](accuracy_coverage.png)
  from the two files. It computes every number on the figure and stops if one no longer matches the values above
(also under `python -O`):

```bash
cd docs/evidence/ms3-accuracy-coverage
uv run --no-project --with matplotlib --with pandas python plot_accuracy_coverage.py
```

Each row of a curve is one confidence threshold: `accepted` values score at or above it, `error_rate` of them are
wrong, and `error_ucb` is the bound.
