# GKE release and scaling evidence

15 December 2026, UTC. Cluster `trustmerge`, zone `us-central1-a`, release `770e7b1a`.

## Release

[GitHub Actions run 49643769093](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49643769093) passed on attempt one. During the rollout we granted the release account read-only access to PersistentVolumeClaims in `trustmerge`. Pulumi finished updating the four Deployments at 20:58:49, and `kubectl` confirmed the rollouts by 20:58:56. The release script reported success at 20:59:35.

## Manual replica scaling

We changed the desired replica count for the two web Deployments, waited for both to reach four available replicas, checked the public endpoints, then restored the baseline. These are available replicas, not only requests to scale.

| Time | review-app | jobs-web | Observation |
|---|---:|---:|---|
| 21:00:40 | 2 | 2 | Baseline |
| 21:00:43 | 2 | 2 | Four requested for each |
| 21:00:56 | 4 | 2 | Review app ready |
| 21:01:21 | 4 | 3 | Third jobs replica ready |
| 21:01:28 | 4 | 4 | Review `/api/health` and jobs `/api/capabilities` both returned 200 |
| 21:01:30 | 2 | 2 | Baseline restored |

## Automatic batch scaling

One browser submitted a synthetic company, Zeta Quokka Holdings, with source `ms5_demo`, Splink matching and tuned fusion. The batch pool had zero nodes before submission. No manual node scaling was used.

| Time | Observation |
|---|---|
| 21:02:07 | Browser submitted the company |
| 21:02:08 | Job created in `ms4-jobs`; no batch node was available |
| 21:02:11 | Kubernetes recorded `TriggeredScaleUp` |
| 21:02:59 | First observed one batch node |
| 21:03:11 | Pod scheduled |
| 21:03:57 | Image pulled and worker started |
| 21:05:06 | Worker exited with code 0 |
| 21:05:09 | Job completed successfully |
| 21:08:44 | General pool at two nodes; one batch node still ready |
| 21:16:58 | Batch pool back at zero nodes, with two general nodes remaining |

The worker started 109 seconds after Job creation (110 seconds from submission), within the 330-second cold-start allowance. The container ran for 69 seconds. Creation to Job completion took 181 seconds against a 900-second limit.

Firestore `reserved` and `dispatches` each rose from 4 to 5 of 30. The namespace quota went from zero Jobs and pods to one Job and one pod. After completion the retained Job counted against the 30-Job limit, with zero active pods against the three-pod limit.

The initial browser check expected a local `upload-` URL. We reopened the same completed `job-` run with the original browser session, loaded the review screen and downloaded the CSV with provenance. It contained 1,999 data rows, including the submitted company and `ms5_demo` source (1,043,335 bytes, SHA-256 prefix `377f757631d9`). No second submission was needed.

## Reproduce the pinned rejection

Run in Bash from the repository root with `jq`, the fusion CLI from commit `770e7b1a35ed28a2b60e8e3a20523b1e53c86a7e` on `PATH` and read access to the models bucket. The gate reads only the two metrics files. Expected exit: **1** (reject), not 2 (invalid input). Compare the JSON without overwriting the committed evidence.

```bash
work=$(mktemp -d)
candidate=20261110-190909_tuned_validation_pipeline__logreg
current=20261111-051511_tuned_validation_pipeline__logreg
for model in "$candidate" "$current"; do
  mkdir -p "$work/$model"
  gcloud storage cp "gs://trustmerge-models/$model/metrics.json" "$work/$model/metrics.json"
done
status=0
fusion-gate --candidate "$work/$candidate" --current "$work/$current" --out "$work/gate.json" || status=$?
echo "fusion-gate exit: $status (expected 1)"
test "$status" -eq 1 && test -s "$work/gate.json" &&
  diff -u <(jq -S . "$work/gate.json") <(jq -S . docs/evidence/ms5-final/gate.json)
```

Both models' `oof_cells.csv` files contain 614 rows and 100 distinct gold IDs. The [training code](../../../containers/fusion/src/fusion_engine/train.py#L366-L367) counts distinct candidate cluster IDs for `n_companies`, not gold IDs. We checked `oof_candidates.csv` for both models: 92 clusters for the candidate and 100 for the baseline. The candidate also exceeded the permitted Brier increase (0.0068 versus 0.005).

## Separate retraining workflow

**First attempt.** [Manual run 49647697888](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49647697888) passed the ingestion, matching, fusion and ML workflow tests and authenticated to Google Cloud. [Artifact Registry denied the image upload](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49647697888/job/152915849805). This attempt stopped before training.

**Successful retry.** With a temporary writer grant on the TrustMerge image repository, [manual run 49652175592](https://github.com/Niloofark/AC215_TrustMerge/actions/runs/49652175592) ran Vertex AI pipeline `train-20261215-214306` in `us-central1`. All seven stages succeeded: ingestion, matching, tuned fusion, features, model training, gate and promotion. The pipeline finished at 22:18:46 UTC.

The [cloud gate result](retrain-gate.json) matched an independent calculation using both models' stored metrics. All seven checks passed on 100 validation clusters and 614 graded values. Calibration error was 0.0422. Brier score improved from 0.1163 to 0.1146. Neither model had a qualifying 5% threshold, so neither automatically accepted any values.

The cloud run matches the [13 December comparison](../../../README.md#validation-gate-only-models-that-meet-the-thresholds-are-deployed) at the reported precision (ECE 0.042, Brier 0.1146). The December 15 metrics come from the new cloud model's own `gate.json`.

At 22:18:41 UTC, `gs://trustmerge-models/current.json` recorded model `20261215-214306_tuned_validation_pipeline__logreg` and commit `770e7b1a35ed`. This selects the model for future upload pipelines and gate comparisons. The GKE worker's separate copy was not changed. Its scaling demonstration used tuned rules, not calibrated fusion, so it does not demonstrate the promoted model. We removed both GitHub variables, disabled the retraining provider and removed the temporary repository writer grant.
