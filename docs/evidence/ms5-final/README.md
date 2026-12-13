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

## How to recompute

```bash
# from the repo root; the first run is the reference for the differences
containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-final/compare.py --split test \
    tuned=/repo/data/runs/<...> calibrated=/repo/data/runs/<...> jev=/repo/data/runs/<...> \
    jev-ms4=/repo/data/runs/<...> claude=/repo/data/runs/<...> --save
# later, from the copies saved in this folder only
containers/fusion/docker-shell.sh python /repo/docs/evidence/ms5-final/compare.py --split test --from-saved \
    tuned calibrated jev jev-ms4 claude
```

The script refuses runs of another split, and runs that graded different values. Its intervals resample whole
companies (2,000 samples, seed 0), paired across methods for the differences.
