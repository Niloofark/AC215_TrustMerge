# Evidence: the MS5 final comparison on the test split

The test split was run **once**, on 13 Dec 2026, with the rules, models and thresholds frozen on validation
([decision 29](../../decisions.md)). The validation results, the thresholds and the choice of the final method were
committed before any test run (commit `006948f`, "Freeze MS5 validation thresholds and choice"); every run below
records that commit. Matching's clusters are from `scripts/pipeline.sh run` after PR #92.

## Results on the test split (100 companies, 610 graded values)

| Method | Accuracy [95%] | AUC [95%] | Threshold (frozen on validation) | Accepted | Wrong | Error bound |
|---|---|---|---|---|---|---|
| Tuned rules | 0.820 [0.784, 0.855] | 0.717 [0.665, 0.768] | none | 0 | | |
| Calibrated model (in the app) | 0.820 [0.784, 0.855] | 0.752 [0.701, 0.800] | none | 0 | | |
| Jev, MS5 rules | **0.833** [0.797, 0.868] | 0.706 [0.642, 0.761] | 0.93 | 115 | 4 | 7.8% |
| Jev, as in MS4 (`--jev-raw`) | 0.815 [0.777, 0.850] | 0.694 [0.633, 0.751] | none | 0 | | |
| Claude, MS5 rules | 0.831 [0.793, 0.866] | 0.749 [0.707, 0.790] | 0.92 | **174** | **2** | **3.6%** |
| Claude, as in MS4 (`--jev-raw`) | 0.792 [0.751, 0.830] | 0.756 [0.714, 0.794] | 0.91 | 174 | 2 | 3.6% |
| Calibrated + Jev | 0.820 [0.784, 0.855] | 0.764 [0.713, 0.812] | none | 0 | | |
| **Vote (the method chosen on validation)** | 0.820 [0.784, 0.855] | 0.749 [0.702, 0.794] | 0.61 | 275 | 12 | **7.0%** |

"Error bound": the one-sided 95% upper bound on the error of the accepted values; the 5% promise holds when it is
at or under 5%. "none": no threshold kept the bound at 5% on validation, so the method accepts nothing.

Differences from the tuned rules, on the same values (95% intervals resample the same companies for both):

| Method | Accuracy | AUC |
|---|---|---|
| Calibrated | +0.000 | +0.035 [−0.013, +0.084] |
| Jev, MS5 rules | **+0.013 [0.000, +0.026]** | −0.011 [−0.087, +0.055] |
| Jev, as in MS4 | −0.005 [−0.026, +0.013] | −0.023 [−0.097, +0.045] |
| Claude, MS5 rules | +0.011 [−0.003, +0.026] | +0.031 [−0.030, +0.094] |
| Claude, as in MS4 | −0.028 [−0.055, −0.002] | +0.038 [−0.024, +0.100] |
| Calibrated + Jev | +0.000 | +0.046 [−0.001, +0.094] |
| Vote | +0.000 | +0.032 [−0.024, +0.087] |

## What the test split says

1. **The method chosen on validation missed the 5% promise.** The vote accepted 275 values; 12 were wrong (4.4%),
   but the upper bound is 7.0%. On validation it was 269 accepted, 7 wrong, bound 4.8%: the threshold chosen there
   was too optimistic, as the honest check in [ms5-jev](../ms5-jev/README.md) warned for Jev.
2. **Claude with the MS5 rules kept the promise on the test split**: 174 accepted, 2 wrong, bound 3.6%. It was not
   the method chosen on validation (167 against the vote's 269), so this is a finding, not our chosen method.
   Claude with and without the MS5 rules accepted exactly the same 174 values: at its highest confidence, Claude
   always chose the tuned rules' value.
3. **The MS5 picking rule held.** With it, Jev is more accurate than the tuned rules (+0.013) and than Jev without it
   (0.833 against 0.815); the same for Claude (0.831 against 0.792).
4. **Jev's better ranking did not hold.** On validation Jev's confidence ranked right values above wrong ones far
   better than source agreement (AUC +0.19); on the test split it does not (−0.011). Jev also missed 5% (bound
   7.8%). No AUC difference on the test split is clearly above zero.
5. **The app is unchanged in what it promises.** The calibrated model (retrained on the new clusters, passed
   `fusion-gate`) finds no 5% threshold, so the app accepts nothing automatically and sends every value to review.

## The validation results that were frozen (100 validation companies, 614 graded values)

| Method | Accuracy | AUC | Threshold | Accepted | Wrong | Error bound |
|---|---|---|---|---|---|---|
| Tuned rules | 0.819 | 0.593 | none | 0 | | |
| Calibrated (out-of-fold) | 0.819 | 0.704 | none | 0 | | |
| Jev, MS5 rules | 0.821 | 0.785 | 0.93 | 98 | 1 | 4.8% |
| Jev, as in MS4 | 0.798 | 0.745 | none | 0 | | |
| Claude, MS5 rules | 0.818 | 0.769 | 0.92 | 167 | 2 | 3.7% |
| Claude, as in MS4 | 0.779 | 0.745 | 0.91 | 171 | 3 | 4.5% |
| Calibrated + Jev | 0.819 | 0.714 | none | 0 | | |
| Vote | 0.819 | 0.779 | 0.61 | **269** | 7 | 4.8% |

The thresholds of every method but the calibrated model were chosen on these same values, so they are optimistic;
the calibrated model's numbers are out-of-fold.

## Cost and speed

| | Validation | Test |
|---|---|---|
| Jev (`typesafe/jev-1.13-20260917`): new requests, spend | 100, US$0.0038 | 100, US$0.0042 |
| Claude (`claude-sonnet-5-5`, effort low): new requests, spend | 100, US$0.93 (+5 in a trial, US$0.05) | 100, US$0.86 |
| Median latency per company | Jev 0.23 s, Claude 3.5 s | Jev 0.23 s, Claude 3.1 s |

Claude's spend is counted at US$3 and US$15 per million input and output tokens (`TM_LLM_USD_PER_M_IN`,
`TM_LLM_USD_PER_M_OUT`), on purpose above its list price; the Anthropic bill is the real figure. The runs `--jev-raw`
reused the answers of the runs before them (no new requests).

## Limits

- 100 test companies, one run of each method. The intervals are wide; most differences between methods are within
  them.
- **Claude may know these companies**: they are large public companies, and its answers can come from what it
  learned rather than from the records. Jev was told to judge as of 2016 too; neither can be checked for this here.
- **One Claude answer was not fully read** on the test split: for one company Claude wrote a malformed answer, then
  "Wait ... Corrected:" and a valid one; the reader takes the first object that names the questions, so 3 of that
  company's values (name, country, revenue) count as no usable answer (the tuned rules' value, confidence 0, review).
  The reader was not changed after the test: the fix (read the last complete answer) is left for later.
- The vote cannot run in the app, which does not call Claude; it is a research result.
- The MS5 Jev rules were chosen on the MS4 validation runs (before PR #92); the clusters here are after it.

## The runs

| Label | Validation run | Test run |
|---|---|---|
| tuned | `20261213-1910_tuned_validation_pipeline` | `20261213-2114_tuned_test_pipeline` |
| calibrated | model `20261213-1910_tuned_validation_pipeline__logreg` (W&B `bs6wwpse`) | `20261213-2115_calibrated_test_pipeline` |
| jev | `20261213-1919_jev_validation_pipeline` | `20261213-2115_jev_test_pipeline` |
| jev-ms4 | `20261213-1920_jev_validation_pipeline` | `20261213-2116_jev_test_pipeline` |
| claude | `20261213-1936_llm-claude_validation_pipeline` | `20261213-2117_llm-claude_test_pipeline` |
| claude-ms4 | `20261213-1938_llm-claude_validation_pipeline` | `20261213-2119_llm-claude_test_pipeline` |

`fusion-gate` passed the calibrated model against the deployed one (`gate.json` in the model folder: ECE 0.042,
Brier 0.1146 against 0.1163, no threshold, so it accepts nothing).

## What is compared

Every method fuses the same 100 test companies on matching's clusters, and is scored on the same graded values
(MaDI-Bench fusion gold v2). Each threshold comes from that method's own validation run, at a 5% tolerance.

| Label | Run | Threshold from |
|---|---|---|
| tuned | `fusion-run --method tuned --split test --final --tolerance 0.05 --from-run <tuned validation run>` | the tuned validation run |
| calibrated | `fusion-run --method calibrated --split test --final --model <model folder>` | the model folder (passed `fusion-gate`) |
| jev | `fusion-run --method jev --split test --final --tolerance 0.05 --from-run <Jev validation run>` | the Jev validation run, MS5 rules ([ms5-jev](../ms5-jev/README.md)) |
| jev-ms4 | the same with `--jev-raw` | a Jev validation run with `--jev-raw` |
| claude | the same with `--llm claude` | a Claude validation run |

Two combinations of these runs, decided before any MS5 run, are added by `compare.py` (no new model calls):

| Label | Value | Confidence |
|---|---|---|
| calibrated+jev | the calibrated model's (the tuned rules' pick) | the calibrated model's, or 0 where Jev chose another value |
| vote | the tuned rules' | the lower of Jev's and Claude's where the tuned rules, Jev and Claude all chose the same value, else 0 |

Their 5% thresholds are chosen on validation and applied unchanged on test.

## How the final method is chosen (decided before the runs)

On **validation**: the method that auto-accepts the most values with the one-sided 95% error bound at or under 5%; a
tie goes to the more accurate one; if none accepts anything, the calibrated model (which then accepts nothing and
sends every value to review). The test split reports that method as the headline, and every other method for
comparison. The choice is never made on the test results.

## How to recompute

```bash
# from the repo root; the first run is the reference for the differences
# 1. validation (calibrated= is the model folder: its out-of-fold values): freezes the thresholds and the choice
containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-final/compare.py --split validation \
    tuned=/repo/data/runs/<...> calibrated=/repo/data/models/<model folder> jev=/repo/data/runs/<...> \
    jev-ms4=/repo/data/runs/<...> claude=/repo/data/runs/<...> --save
# 2. test, once, after freezing
containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-final/compare.py --split test \
    tuned=/repo/data/runs/<...> calibrated=/repo/data/runs/<...> jev=/repo/data/runs/<...> \
    jev-ms4=/repo/data/runs/<...> claude=/repo/data/runs/<...> --save
# later, from the copies saved in this folder only
containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-final/compare.py --split test --from-saved \
    tuned calibrated jev jev-ms4 claude
```

The script refuses runs of another split, and runs that graded different values. Its intervals resample whole
companies (2,000 samples, seed 0), paired across methods for the differences.
