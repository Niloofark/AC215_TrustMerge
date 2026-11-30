# Frozen tuned validation run

The worker gives fusion this folder as `--from-run`. Fusion takes its per-attribute rules and thresholds from it,
so a job runs without gold labels (`--split none`).

- Source run: `20261026-2241_tuned_validation_pipeline` (`split: validation`, `method: tuned`). The run the upload
  model was trained on, `20261111-051511_tuned_validation_pipeline`, is not on this machine.
- Copied unchanged: `metrics.json` and `tuned_rules.json`.

| File | sha256 |
|---|---|
| `metrics.json` | `c69629428860aa23e414feaf582ab670bfc3e8c974d5d56012967ef7c2222687` |
| `tuned_rules.json` | `6873c6eeaa5892facfe85af48f307a551665e60165787918e7d51e7b7e68e912` |

Niloofar to confirm that these are the rules the team wants jobs to use.
