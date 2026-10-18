# TrustMerge project plan (written 2026-10-12)

Sources: MS1 proposal, the AC215 Milestone 2 page, the MaDI-Bench README, and the task split agreed on Slack.

## 0. Corrections to the proposal

| Item | Proposal says | Reality | Action |
|---|---|---|---|
| MS2 due date | 10/16 | **10/20, 10 PM ET** (course site). Submit the `milestone2` branch; paste the full commit hash on Canvas. | Use the extra 4 days for a clean end-to-end run, not more scope. |
| Fusion gold cells | 682 val / 691 test | MaDI-Bench gold **v2** grades **610** test cells for Companies (blanked cells that no source could yield are not graded). | Score P1's stored output on both splits, read `n_graded_cells`, and quote the v2 numbers from now on. |
| Reproducing P2 | "reproduce published baselines" | P2 needs a 48 GB GPU to fine-tune Ditto + SC-Block. | Score the **stored** P1–P4 outputs with `madi-score-fusion`; say in the README that P2 was not re-run. |
| Comparison systems | 7 (rules, learned, P1–P4, Jev, LLM) | Too many for the time available. | Rules + P1–P4 stored + one LLM are the core. Jev only if API access lands by 10/24. "Learned baseline" = PyDI's best conflict-resolution function per attribute, chosen on validation. |

## 1. What MS2 is graded on (course page)

1. Environment setup, with a screenshot of running instances (cloud or local).
2. End-to-end containerized pipeline: a Dockerfile **and a uv `pyproject.toml` per container**, `docker-compose.yml`, one-command run (current app: `just app` or `docker compose up`; pipeline orchestration is planned), data versioning (DVC), logs plus a sample input → output artifact as evidence.
3. "Other modalities" track: robust ingestion/preprocessing pipeline, a baseline model (our baseline matcher + rule fuser), documented early experiments and rationale for next decisions.
4. App mock-up: a minimal working skeleton with basic UI **and back-end interaction**.
5. A 15-minute slide deck for the TF meeting, and every member able to explain every part.

## 2. Team split (from Slack) and the contracts between parts

| Owner | Part | Produces | Consumes |
|---|---|---|---|
| Andrew | `ingestion`, `preprocessing` (PyDI normalization), DVC | `data/raw/madi/` (MaDI-Bench `use cases/companies/base`, pinned SHA), normalized source tables, DVC remote on GCS | nothing |
| Lily | `matching` + `evaluation` | correspondences **with match scores**, `membership.csv` (record_id, source, cluster_id), `tm-eval` wrapper around `madi-score-fusion` writing `data/eval/<run>.json` | normalized tables |
| Niloofar | `fusion` (rules) + error analysis | `fused.csv` (`_id` + 9 target attributes) from Forbes > DBpedia > FullContact priority, candidate table, error-analysis notebook | membership + normalized tables |
| Farzin | `api` + `frontend` | FastAPI service, UI with the three wireframe screens | `fused.csv`, `membership.csv`, `data/eval/*.json` |

**Recommended upstream approach (for Andrew/Lily):** adapt the P1 `companies_workflow.ipynb` into a staged script rather than building from scratch. Commit the LLM-produced schema mapping as `mapping.json` so reruns need no OpenAI key. Day-1 fallback: DVC-track P1's stored `output/` as clusters `v0` so downstream work never waits.

**TF suggestion (Shivas, relayed 10/12): Splink for matching.** It replaces only the matcher: tables already in the shared schema go in, and pairwise match probabilities plus clusters come out. Schema mapping and fusion stay as planned. Its clusters write directly to `membership.csv`. The pair probabilities need a new contract file (e.g. `pairs.csv`: `record_id_l, record_id_r, match_probability`) and feed the confidence model.

**Shared data contract to agree at Monday's meeting:** everything passes through files under `data/` mounted into every container. Fixed file names: `membership.csv`, `fused.csv`, `candidates.parquet`, `data/eval/<run_id>.json`. Nobody imports another container's code.

## 3. Farzin's MS2 plan: API + frontend skeleton (Oct 13–19)

Goal for MS2: screens 1–3 of the wireframe work against real files produced by the pipeline, with placeholder logic where fusion confidence does not exist yet. Keep it to roughly 15 hours.

| # | Task | Hrs | Deliverable |
|---|---|---|---|
| 1 | Copy the course container pattern (`python:3.12-slim-bookworm`, uv, `pyproject.toml`, `docker-shell.sh`) into `containers/api` and `containers/frontend` | 2 | Dockerfiles, `pyproject.toml` per container |
| 2 | FastAPI skeleton: `GET /health`, `GET /runs` (lists `data/eval/*.json`), `GET /runs/{id}` (scores), `GET /runs/{id}/records` (fused rows joined with membership → provenance per value), `GET /runs/{id}/queue` (for MS2: rows where sources disagree, using agreement count as a stand-in for confidence), `POST /decisions` (append to `data/decisions/<run>.jsonl`), `GET /runs/{id}/export.csv` | 5 | `containers/api/src/` with a pydantic model for `Decision` and `Candidate` |
| 3 | Frontend with the three screens from the mock: upload/sources + detected mapping (static for MS2), review queue with candidate values + evidence + Accept/Edit/Unresolved, export page. Pick Streamlit unless the team wants React | 5 | `containers/frontend/src/` |
| 4 | Wire `api` and `frontend` into `docker-compose.yml` with `data/` mounted; add `just app` | 1 | compose entries |
| 5 | A fixture: a tiny `fused.csv` + `membership.csv` + eval JSON checked into `containers/api/tests/fixtures/` so the app runs before the pipeline is done, plus 3 pytest tests on the API | 2 | tests |
| 6 | README section "Application skeleton" with screenshots, and 2 slides for the deck | 1 | docs |

Decision to raise Monday: Streamlit (fast, Python only, fine for MS2–MS3) versus React (what the course reference project uses, better for MS4's review UI). Recommendation: Streamlit now, decide on React at MS3 once the decision API is stable.

## 4. Team-level MS2 checklist (Oct 13–20)

- Mon 13: meeting. Confirm the split, data contract, GCP project + bucket owner, LLM provider + key, Streamlit vs React. Create `docs/decisions.md`.
- Tue 14: ingestion + DVC remote working; evaluation container scores P1 stored output and matches `results/scores_v2.json`; API skeleton running on fixtures.
- Wed 15: P1 rerun (or `v0` fallback) produces `membership.csv`; rule fuser produces `fused.csv`; frontend screens 1–3 on fixtures.
- Thu 16: scores for P1–P4 stored + our rules on validation and test; error analysis first figures; app reading real files.
- Fri 17–Sat 18: README (overview, architecture diagram, data versioning, exact run commands, baseline table, error analysis, known issues), verify `just app` from a clean clone and add the planned pipeline run after `dvc pull`, screenshots.
- Sun 19: slides; dry-run the 15-minute presentation; each member reads the other three parts.
- Mon 20: open `milestone2` branch from main, submit commit hash before 10 PM ET.

## 5. Evaluation harness (Lily, but everyone depends on it)

`tm-eval score --method <name> --split validation|test --fused … --membership … [--confidence col]` writes `data/eval/<run_id>.json`:

- run metadata: method, split, gold version, MaDI SHA, PyDI SHA, git SHA, cluster source (pipeline or gold)
- `benchmark`: all-gold accuracy, graded accuracy, gold coverage, cell coverage, `n_graded_cells`, per-attribute results, straight from `score_fusion`
- `selective` (MS3+, needs a confidence column): curve of {threshold, coverage, error on accepted}, coverage at 5% error with a 95% bootstrap CI (resample gold **records**, B=2000), chosen threshold, abstention on unrecoverable cells
- `cost`: tokens, USD, p50/p95 latency
- `cells_path`: per-cell parquet (gold_id, attribute, fused, gold, correct, confidence, decision)

Day-1 risk: `score_fusion` may not return per-cell results. If not, write our own per-cell comparator that imports `STRICT_RULES` from `madi_bench/evaluation/fusion_rules.py` and the anchor rule (Forbes URL > DBpedia URL > `fullcontact_`), with a test asserting our totals equal `score_fusion` exactly on P1.

## 6. Error analysis for MS2 (Niloofar)

Classify each wrong validation cell, in this order: cluster error → value in no source (unrecoverable) → normalization miss (scale, encoding, alias) → wrong candidate chosen (tag staleness vs priority) → empty output. Present a stacked bar per attribute for P1, P3, P4 and rules; the **oracle ceiling** (accuracy if a perfect selector always picked a correct candidate when one exists); the share of **unanimous** cells (early estimate of auto-accept rate); 10 annotated examples.

## 7. Roadmap after MS2

**MS3 (Nov 6): calibrated fusion + decision API**
- Features on the candidate table: agreement count/share (equality under STRICT_RULES), source × attribute, out-of-fold source reliability, publication date and recency gap, schema/taxonomy validity, magnitude consistency (revenue vs assets), encoding-garbage flag, min/mean match probability of the cluster, cluster size.
- Model: L2 logistic regression predicting P(candidate correct); shallow GBM as an ablation only (about 2k candidate rows).
- Calibration: 5-fold out-of-fold on validation, split by record; Platt or beta calibration (isotonic needs more data). Report ECE and reliability diagrams.
- Threshold: smallest global t whose upper 95% bound on error among accepted out-of-fold cells is ≤ 5%. One global threshold; freeze it; run test once.
- Three-way decision: accept if conf ≥ t; unresolved if no valid candidate or top probability below a floor; otherwise review. Log every decision with candidates, features, confidence, provenance.
- LLM baseline: may only choose among source candidates, must return a probability, pinned model, masked-name ablation, cost and latency logged. Jev through the same interface if access exists.
- API: `/fuse`, `/decisions`, `/metrics` with cost and latency monitoring. This is where Farzin's MS2 skeleton grows.

**MS4 (Nov 24):** review queue UI (Accept/Edit/Unresolved) on real decisions, CSV export with provenance and decision log, first test-set accuracy–coverage curve with CIs, GitHub Actions CI (lint, harness equivalence test, image builds), Cloud Run deployment.

**MS5 (Dec 7):** simulated reviewers using validation gold only (never test), retrain and show the curve shift, final test evaluation with CIs and ablations (no dates, no match probabilities, gold vs pipeline clusters), demo video, blog post, showcase Dec 10. Stretch: hard variants, team-trained matcher.

**Risks in the order to retire them:** per-cell scoring that exactly matches the benchmark (MS2) → candidate coverage and oracle ceiling (MS2) → calibration with 100 records (MS3 week 1) → LLM cost and memorization → Jev access → deployment → retraining loop.

## 8. Questions for Monday's meeting

1. Does everyone agree with the file contract in section 2 and the fixed file names?
2. Whose GCP project and billing; bucket name; who holds the service-account key?
3. LLM provider and pinned model for schema matching and the LLM baseline; whose key; budget cap?
4. Jev access by 10/24, or drop it?
5. P1-script approach with the stored-output fallback by Wednesday night?
6. Streamlit or React for the frontend?
7. Headline metric: coverage at 5% error using the upper confidence bound, or the point estimate?
8. Who makes the slides and who presents which part?
9. Splink (TF suggestion) as Lily's MS2 baseline matcher, or the PyDI matcher now and Splink in MS3? If Splink, what do we call the pairs file?
