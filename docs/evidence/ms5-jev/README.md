# Evidence: how the MS5 Jev rules were chosen (validation split)

Two rules were added to the `jev` fusion method in MS5 (`containers/fusion/src/fusion_engine/jev_fusion.py`). Both
were chosen on the 100 validation companies, from the MS4 runs' graded values in [../ms4-jev/](../ms4-jev/README.md)
(614 values, matching's clusters before PR #92), and frozen before the test split.

1. **The agreement rule.** A value keeps Jev's probability as its confidence only when Jev and the tuned rules chose
   the same value. When they disagree, its confidence is 0, so it goes to review.
2. **The picking rule.** Jev picks the value only for `city`, `founded` and `industry`, the attributes where it was
   more accurate than the tuned rules. For the others the tuned rules' value stays.

`fusion-run --method jev --jev-raw` keeps the MS4 behaviour (Jev picks every value, its probability is always the
confidence), so the final comparison can show both.

## The agreement rule

Of the 577 values with a confidence in both runs, Jev and the tuned rules chose the same value for 545, and 85.1% of
those are correct. Where they disagree (32 values), each is right about half the time (rules 17, Jev 13).

| Confidence | Accepted at the 5% bound | at 8% |
|---|---|---|
| Tuned rules (source agreement) | 0 | 136 (3 wrong) |
| Jev | 0 | 199 (9 wrong) |
| **Jev, only when it agrees with the tuned rules** | **124 (2 wrong)** | **296 (15 wrong)** |

"Accepted at 5%": the most values a threshold accepts with the one-sided 95% upper bound on their error at or under
5% (`fusion_engine.agreement.threshold_for_tolerance`), chosen on these same companies.

**Honest check.** The threshold chosen on 4/5 of the companies and used on the other 1/5 (5 folds by company, mean of
20 repeats, summed over the folds):

| Confidence | Target 5%: accepted, wrong | Target 8%: accepted, wrong |
|---|---|---|
| Tuned rules | 14.2, 1.1 | 136.0, 3.0 |
| Jev | 14.7, 1.4 | 187.6, 9.8 |
| Jev, only when it agrees | 53.7, 3.4 (6.2%) | 286.3, 14.9 (5.2%) |

So the 5% result is fragile: on companies the threshold was not chosen on, about 6% of the accepted values were
wrong. The steadier gain is in how many values are accepted at a given error: about 286 against 188 for Jev alone, at
the same 5.2% error.

## The picking rule

| Attribute | Graded values | Tuned rules | Jev |
|---|---|---|---|
| assets | 86 | 0.849 | 0.837 |
| city | 60 | 0.533 | **0.583** |
| country | 99 | 0.909 | 0.909 |
| founded | 72 | 0.625 | **0.681** |
| industry | 100 | 0.720 | **0.730** |
| keypeople | 14 | 0.714 | 0.714 |
| name | 100 | **0.940** | 0.850 |
| revenue | 83 | **0.783** | 0.759 |

The rule "Jev where it is more accurate" picks city, founded and industry. Accuracy: 0.796, against 0.783 for the
tuned rules and 0.777 for Jev. Chosen on 4/5 of the companies and scored on the other 1/5: 0.792 (0.787 to 0.795 over
20 repeats), so a small gain (about +0.01) that held up. Only `founded` (+0.056) and `name` (−0.090) differ clearly;
the other differences rest on a few values.

The two rules fit together: the picking rule only changes values where Jev and the rules disagree, and those go to
review under the agreement rule.

## Limits

- 100 companies, one run each; both rules were chosen on these companies. The test split, run once with everything
  frozen, is the check (`docs/evidence/ms5-final/`).
- These clusters are from before PR #92 (matching's u-value sample), which changed matching a little.
- A threshold per attribute was considered and rejected: with 60 to 100 graded values per attribute, a 5% bound
  needs at least 59 accepted values with no error, so it would almost never pass and would overfit.

## Files

- [`choose.py`](choose.py) recomputes every number on this page from `../ms4-jev/*_cells.csv` and asserts them:

```bash
containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-jev/choose.py
```
