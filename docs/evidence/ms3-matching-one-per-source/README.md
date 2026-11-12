# Evidence: one record per source in a cluster

Matching's cluster step used to join records through any chain of links. With the cutoff at 0.001, weak links
chained different companies into one cluster, and fusion then chose among values of the wrong company. The step
now adds the links strongest first and drops a link that would put two records of one source into one cluster
([matching README](../../../containers/matching/README.md), step 6). Borrowed links already followed that rule.

## What the chaining did

In the cloud training run `train-20261110-190909` (matching before the rule), Forbes's Linde shared a cluster of
seven records with a second Forbes company:

| Record | Source |
|---|---|
| Linde | Forbes |
| Principal Financial Group | Forbes |
| The Linde Group, Schaltbau Group, Lansing Trade Group | DBpedia |
| Linde Services Group, Principal Financial Group | FullContact |

Weak links joined the two companies: DBpedia's The Linde Group linked to Forbes's Linde (0.002) and to FullContact's
Principal Financial Group (0.011), which links to Forbes's Principal Financial Group (0.81). Three records said "United States", so
fusion chose that as Linde's country, and the confidence model scored it 0.998. With the rule, the two companies
are separate clusters, each with one record per source.

## Results

Companies, base, validation split; matching at its defaults (cutoff 0.001), fusion with tuned rules, then the
confidence model. "Before" is the cloud run `train-20261110-190909`. "After" is the same steps with the rule, run
on 10 November with each part's locked environment (`uv run --frozen`); the commands are below.

| | Before the rule | With the rule |
|---|---|---|
| Clusters (of 14,016 records) | 10,554, 2,019 with more than one record | 11,039, 2,293 with more than one record |
| Links dropped by the rule (of 3,712) | | 485: DBpedia–Forbes 175, DBpedia–FullContact 168, Forbes–FullContact 142 |
| True validation pairs in one cluster (of 335) | 295 (0.881) | 292 (0.872) |
| Labelled non-matches in one cluster | 9 | 7 |
| Fusion accuracy (614 graded values) | 0.764 | **0.819** |
| Best accuracy these candidates allow | 0.800 | 0.842 |
| Labelled candidate values the model trains on | 1,113 | 1,076 |
| Lowest upper bound on the error of accepted values | 9.4% (203 accepted, 12 wrong) | 5.7% (108 accepted, 2 wrong) |
| Threshold at a 5% tolerance | none | none (124 accepted with 2 wrong would be needed) |

- With the MS2 matcher, fusion's accuracy was 0.777 and the model's lowest bound 4.6% (135 accepted, 2 wrong).
- The two wrong values among the 108 are Steinhoff International's country and Dish Network's revenue. Every source
  agrees on each, and the benchmark's answer differs, so better matching can't avoid them; only a model that scores
  them lower could. They were the
  two wrong values of the MS2 model too. The third wrong value is at rank 109 (China Mobile's city, below).
- At a looser tolerance the model on the new clusters accepts 224 values at 8% (11 wrong) and 242 at 10%
  (16 wrong).

The files here are from the "after" run: [`matching_metrics.json`](matching_metrics.json) (the label checks and the
links dropped per pair), [`fusion_metrics.json`](fusion_metrics.json), [`model_metrics.json`](model_metrics.json)
and the model's accuracy-coverage curve [`curve_rules_pick.csv`](curve_rules_pick.csv), from which the bounds are
read.

## Cloud retrain: `train-20261111-051511`

After the rule was merged (PR #37), the training pipeline ran on Agent Platform with the images of commit
`644d79b40a3e` (`scripts/deploy.sh pipelines`, then `scripts/deploy.sh train`). It reproduces the local "after"
run exactly:

- Matching: `membership.csv` is byte-identical to the DVC copy of `data/matching/`; 292 of 335 true validation pairs
  in one cluster, 7 labelled non-matches, 485 links dropped (175, 168 and 142 per pair).
- Fusion: accuracy 0.819, best accuracy these candidates allow 0.842.
- Training: the Vertex AI custom training job logged the W&B run
  [`m41d6019`](https://forge.coreweave.com/wandb/niloofar_karimi-harvard-university/trustmerge/runs/m41d6019) (the W&B project is private to the team; see the
  [screenshot](../ms3-pipelines/training-wandb.png)) and
  wrote `gs://trustmerge-models/20261111-051511_tuned_validation_pipeline__logreg/` (with `schema/`): 1,076 labelled
  candidates, ECE 0.041, lowest error bound 5.7% (108 accepted, 2 wrong), no threshold at 1%, 2% or 5%.

The upload pipeline uses this model (`UPLOAD_MODEL` in `containers/ml-workflow/cli.py`), so upload runs still send
every value to review.

## What the rule does not fix

- When two links conflict, the stronger one wins, which is not always the right one:
  - Forbes's China Mobile still joins INQ Mobile (0.03) rather than DBpedia's China Mobile (0.004), so its city is
    London.
  - It costs the three true validation pairs the rule loses (295 → 292):
    - Forbes's Mitsubishi Corp and DBpedia's Mitsubishi Corporation (0.44): FullContact's "Mitsubishi" joined DBpedia's
      Mitsubishi UFJ NICOS (0.95) and then Forbes's Mitsubishi (0.81) first.
    - Forbes's Power Finance and DBpedia's Power Finance Corporation (0.32): DBpedia's record had already joined
      FullContact's Jindal Steel & Power (0.67).
    - Forbes's Sharp and FullContact's Sharp HealthCare (0.001): this chain ran through two DBpedia companies, Sharp
      Solar and Sharp HealthCare.
- A weak wrong link between records of different sources stays: Hermès International and Zepter International
  (0.006), whose revenue happens to match.
- A source's real duplicates (DBpedia has some) are split.
- Linde's cluster now holds DBpedia's Schaltbau Group, not The Linde Group: both tie at 0.675 with the same
  FullContact record, and the one-to-one step breaks ties by record ID.

## Caveats

- The rule explains the drop in fusion's accuracy, not all of the confidence model's: its lowest bound, 5.7%, is
  what clustering at cutoff 0.01 without the rule already reached, and the MS2 matcher's clusters gave 4.6%.
- Every number is measured on the 100 validation companies, the same ones the cutoff, the rules and the threshold
  are chosen on. The rule itself has no setting to tune.
- The 5% threshold rests on a handful of values: with two unavoidable errors near the top, one more wrong value
  before rank 124 decides it.
- Before finding the cause, two changes to the model alone were tried on the "before" clusters and did not help:
  fixing its regularization at 0.01, 0.1 or 10 (lowest bounds 5.9% on only 49 accepted values, 8.4%, 8.0%), and
  adding the log of the match probability as an input (8.4% to 10.1%). Clustering at cutoff 0.01 without the rule
  gave 5.7% with fusion accuracy 0.770. Those runs' files were not kept.

## Commands

From the repo root, with `OUT` the absolute path of an empty folder:

```bash
B="$PWD/data/raw/madi/use cases/companies/base/input"
(cd containers/matching && uv run --frozen python cli.py all --normalized-dir ../../data/normalized \
    --schema "$B/schemamatching/target_schema.json" --labels-dir "$B/entitymatching" --out-dir "$OUT/matching")
cd containers/fusion
uv run --frozen fusion-run --method tuned --split validation --clusters pipeline --bench ../../data/raw/madi \
    --normalized-dir ../../data/normalized --membership "$OUT/matching/membership.csv" \
    --pairs "$OUT/matching/pairs.csv" --out-root "$OUT/runs" --run-id one_per_source
uv run --frozen fusion-features --run "$OUT/runs/one_per_source" --bench ../../data/raw/madi
uv run --frozen fusion-train --run "$OUT/runs/one_per_source" --bench ../../data/raw/madi
```
