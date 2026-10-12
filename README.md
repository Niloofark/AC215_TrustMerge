# TrustMerge: Knowing When to Trust the Merge

AC215 Fall 2026 project by Niloofar Karimi, Lily Nguyen, Farzin Golkhosh, and Andrew Russo.

Organizations hold the same company under different names across systems, and the copies disagree.
TrustMerge fuses company records from Forbes, DBpedia, and FullContact (the Companies task of
[MaDI-Bench](https://github.com/wbsg-uni-mannheim/MaDI-Bench)) and gives every fused value a confidence.
Values above a threshold are accepted automatically. The rest go to a reviewer with the candidate values
and their sources. The goal is to raise the share of values accepted automatically while keeping the
error rate of accepted values below a chosen tolerance.

## Repository layout

| Path | Owner | Content |
|---|---|---|
| `containers/ingestion`, `containers/preprocessing` | Andrew | MaDI-Bench download, PyDI normalization, DVC |
| `containers/matching`, `containers/evaluation` | Lily | Baseline matcher, evaluation harness around `madi-score-fusion` |
| `containers/fusion` | Niloofar | Rule-based fusion baseline, error analysis |
| `containers/api` | Farzin | FastAPI service: runs, review queue, decisions, provenance export ([README](containers/api/README.md)) |
| `containers/frontend` | Farzin | React review app ([README](containers/frontend/README.md)) |
| `data/` | | DVC-tracked data. `data/runs/<run_id>/` holds fusion runs the app reads |
| `docs/plan.md` | | Project plan for MS2 to MS5 |

## Data flow

```
ingestion -> preprocessing -> matching -> fusion -> data/runs/<run_id>/ -> api -> frontend
                                            \-> evaluation (scores.json in the run folder)
```

The fusion step writes each run as a folder with `fused.csv` and `candidates.csv`, plus optional
`membership.csv`, `scores.json`, and `run.json`. The full contract is in the
[API README](containers/api/README.md#run-folder-contract).

## Run the application

Requires Docker with Compose.

```bash
make app            # builds and starts the API on :9000 and the review app on :3000
make app-logs       # follow logs
make app-down       # stop
```

Open http://localhost:3000 for the app and http://localhost:9000/docs for the API.
A 39-entity sample of the MaDI-Bench P1 output ships with the API, so the app works from a clean clone.
To load the full P1 output (1,738 entities) as the run `p1_stored`:

```bash
git clone --depth 1 --filter=blob:none --sparse https://github.com/wbsg-uni-mannheim/MaDI-Bench.git data/raw/madi
git -C data/raw/madi sparse-checkout set "use cases/companies/base"
make import-p1
```

Development without Docker: `make api-test`, `make frontend-dev` (Vite on :5173), and the commands in
each container's README. `make help` lists every target.
