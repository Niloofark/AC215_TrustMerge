# Evidence: the MS5 final comparison on the test split

**Not run yet.** The test split is run once, with the rules, models and thresholds frozen on validation
([decision 29](../../decisions.md)). This page gets its results table from `compare.py` after that run.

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
