# Evidence: Jev as a fusion method on the validation split

Jev picks each value of the 100 validation companies about as well as the tuned rules (accuracy 0.777 against 0.783).
After two changes to its questions, its probability separates right values from wrong ones better than source
agreement on validation (AUC 0.778 against 0.648; the gain is +0.130, 95% interval +0.056 to +0.200). The changes were
designed on these same companies, so this is a validation result for the MS5 test split to confirm. Jev still accepts
nothing at the 5% promise, so a Jev run keeps `threshold: null`.

The runs are `fusion-run --method jev` ([Jev guide](../../jev.md)) on matching's clusters, validation split, MaDI-Bench
fusion gold v2, 614 graded values, with model `typesafe/jev-1.13-20260917` through OpenRouter. All three runs use the
same clusters and the tuned rules of the first run. They were made on 1 to 3 December 2026.

## What changed between the two Jev runs

"Jev before" asked Jev the questions as merged in PR #48. "Jev after" asked them with two changes:

- **The question matches the gold.** The name question asked for the company's "legal name", but the gold gives names
  without legal suffixes. It now asks for the name without legal suffixes such as Inc, Ltd, AG or PLC. The task also
  says to judge each value as of about 2016, when the sources were published, which is how the gold judges values
  that change over time.
- **A "none of these" option.** Every `choice` question also offers `none` ("None of these values is correct"). Jev
  chose it 37 times. It never becomes a value: the value is still the most probable source value, and the
  probability Jev gave `none` lowers its confidence, so it goes to review. In each of the 37 answers Jev gave some
  probability to a source value, so the case where it gives none (the tuned rules' pick is kept) does not occur here.

Both changes were made together, so this page cannot say how much each one helped.

## Results

| | Tuned rules | Jev before | Jev after |
|---|---|---|---|
| Accuracy (614 graded values) | 0.783 | 0.779 | 0.777 |
| How well the confidence ranks right values above wrong ones (AUC) | 0.648 | 0.665 | **0.778** |
| AUC, 95% interval (resampling the 97 graded companies) | 0.591 to 0.706 | 0.605 to 0.722 | 0.725 to 0.826 |
| Wrong values among the 50 most confident, with ties at the cut kept in | 3 of 136 (0.75 or more) | 6 of 50 (0.98 or more) | 2 of 65 (0.95 or more) |
| Values with confidence 0.75 or more | 136, 3 wrong (2.2%) | 284, 33 wrong (11.6%) | 257, 16 wrong (6.2%) |
| Most values accepted with the upper bound at 5% | 0 | 0 | 0 |
| at 6% | 136 (3 wrong) | 0 | 129 (3 wrong) |
| at 8% | 136 (3 wrong) | 0 | 199 (9 wrong) |
| at 10% | 136 (3 wrong) | 0 | 312 (21 wrong) |
| Jev requests, cost, latency p50 / p95 | | 100 new, US$0.0037, 0.21 s / 0.34 s | 100 new, US$0.0041, 0.24 s / 0.35 s |

The upper bound is the one-sided 95% bound on the error of the accepted values, as for
[the 5% promise](../../../README.md#the-5-promise). A threshold may only cut between different confidences. The tuned
rules' agreement confidence takes few values (48 values at 0.8 with 1 wrong, then 88 at 0.75 with 2 wrong), so they
accept those 136 values together or the 48 alone.
Accuracy counts all 614 graded values. The other rows use the 577 that have a confidence: 37 graded values have no
source value in their cluster, or no cluster, in every run, and count as wrong in accuracy. (That this is also the
number of `none` answers is a coincidence.)

The AUC differences, on the same 577 values, with 95% intervals that resample the same 97 companies for both runs
(`bootstrap_by_cluster`, 2,000 samples): Jev after against the tuned rules +0.130 (+0.056 to +0.200), Jev after
against Jev before +0.113 (+0.067 to +0.162), Jev before against the tuned rules +0.017 (−0.079 to +0.111). So on
validation the questions' changes made a real difference, and Jev before did not rank better than agreement.

- **Accuracy did not change.** Jev after picks a different value than the tuned rules in 32 of the 614 values: Jev is
  right in 13 of them, the rules in 17, and both are wrong in 2. It does better on `founded` (0.681 against 0.625) and
  `city` (0.583 against 0.533) and worse on `name` (0.850 against 0.940).
- **The names stay lower.** Values such as "BP" and "BP P.l.c." state the same fact, so they form one option, and the
  tuned rule picks the text inside it. Jev's wording cannot change that pick, only which option wins.
- **Jev before was confidently wrong.** It gave 0.98 to 0.99 to names with legal suffixes and to a garbled city
  ("Los AngelesL.A. Live"). After the changes, 2 of its 65 values at 0.95 or more are wrong.
- **Against the calibrated model, only roughly.** The [MS3 model](../ms3-matching-one-per-source/README.md#results)
  accepts 108 values at a 5.7% bound, 224 at 8% and 242 at 10%. Its clusters are not these: the tuned rules score
  0.819 on them and 0.783 here. So Jev after (199 at 8%, 312 at 10%) is in the same range, not proven better.

## Limits

- 100 validation companies, and one run of each. The tuned rules were chosen on these same companies, which favours
  them. Picking the best bound after the fact is optimistic for every column.
- **The new questions were also chosen on these companies.** They answer errors seen in Jev before's run on the same
  100 companies (names with legal suffixes, a confident garbled city), which favours Jev after in the same way. The
  AUC gain is a validation result; the test split in MS5, run once with everything frozen, is the check.
- Nothing here changes the promise: a Jev run writes `threshold: null`, and the app accepts no Jev value
  automatically. The held-out test split is run once, with everything frozen, in MS5
  ([decision 29](../../decisions.md)).
- An earlier trial on 1 December asked Jev about the first 100 clusters by ID, of which only 2 were graded; PR #61
  fixed the order. That run is not used here.

## How the runs were made

From the repo root, with `OPENROUTER_API_KEY` in the repo's git-ignored `.env` (the fusion shell passes it in):

```bash
# the tuned rules on matching's clusters (no Jev, no cost)
containers/fusion/docker-shell.sh fusion-run --method tuned --split validation --clusters pipeline \
    --bench /data/raw/MaDI-Bench
# Jev on the same clusters with those rules: the graded companies are asked first, at most 100 new requests
containers/fusion/docker-shell.sh fusion-run --method jev --split validation --clusters pipeline \
    --bench /data/raw/MaDI-Bench --from-run /data/runs/<the tuned run> --limit 100 --jev-max-usd 0.60 \
    --jev-cache /data/jev/fusion-cache.jsonl
```

The runs are `20261201-2102_tuned_validation_pipeline`, `20261202-2118_jev_validation_pipeline` (before) and
`20261203-1538_jev_validation_pipeline` (after) in `data/runs/`.

## Files

- [`tuned_cells.csv`](tuned_cells.csv), [`jev_before_cells.csv`](jev_before_cells.csv),
  [`jev_after_cells.csv`](jev_after_cells.csv): each run's `cells.csv`, one row per graded value with the fused
  value, its confidence and whether it is correct.
- [`tuned_metrics.json`](tuned_metrics.json), [`jev_before_metrics.json`](jev_before_metrics.json),
  [`jev_after_metrics.json`](jev_after_metrics.json): accuracy, per-attribute accuracy and, for Jev, the `jev` block
  (requests, tokens, cost, latency) from each run's `metrics.json`.
- [`compare.py`](compare.py) recomputes the table from the three CSVs and asserts every number in it:

```bash
containers/fusion/docker-shell.sh python /repo/docs/evidence/ms4-jev/compare.py
```
