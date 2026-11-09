# Decision log

What we have agreed on, newest first. "Proposed" means we still talk it through at the next meeting.

## 2026-11-09 (proposed by Farzin)

| # | Decision | Why |
|---|---|---|
| 21 | Commit, push and open pull requests from the development shells: `.git` is writable, the dev images add Git and `gh` (Git's login for github.com), and each shell's home folder is the shared `trustmerge-devhome` volume. Claude Code is optional: the VS Code extension, installed in the container, is kept in that volume. Compose images get neither `gh` nor `/devhome` | Develop entirely in the container, including with Claude Code, with nothing set up on your computer. Replaces "commit from your computer". Trade-off: code in the shell can use your GitHub login and change `.git` settings and hooks that Git on your computer runs |
| 20 | Remove the optional Git hooks (`.githooks/`, `scripts/hooks-install.sh`) | CI runs the same `scripts/check.sh` on every PR push. The hooks were opt-in, needed Docker for each commit and push, and were one more thing to keep in sync |

## 2026-11-02 (proposed by Farzin)

| # | Decision | Why |
|---|---|---|
| 19 | Replace just with Bash scripts in `scripts/`: `app.sh`, `pipeline.sh`, `check.sh` (the CI checks, run in each part's development container), `openapi.sh`, `data.sh` and `hooks-install.sh`. Each part's `docker-shell.sh` opens its development container | Teammates need only Docker, Git and Bash; CI, the Git hooks and developers run the same checks |

## 2026-10-20 (matching and evaluation reassigned)

| # | Decision | Why |
|---|---|---|
| 18 | Niloofar takes evaluation: a `tm-eval` container that grades fusion runs (benchmark scorer, vendored unchanged) and matching output (pair F1 on the labelled pairs). Matching is asked of Andrew (to confirm) | Evaluation already lived inside fusion; matching follows on from ingestion's cleaned tables |

## 2026-10-14 (proposed by Niloofar)

| # | Decision | Why |
|---|---|---|
| 17 | Naive fusion uses the benchmark's anchor order (Forbes > DBpedia > FullContact) for every attribute. The benchmark's trust order (DBpedia > FullContact > Forbes, used for its silver standard and human baseline) is one of the orders tuned tries; it scores lower on validation (e.g. name 0.35 vs 0.97, revenue 0.39 vs 0.80) | Naive stays a fixed, untuned reference; we score against gold, not silver |

## 2026-10-13 (proposed by Niloofar, building on Farzin's plan of 2026-10-12)

| # | Decision | Why |
|---|---|---|
| 1 | Who leads what: Andrew data preparation and DVC; Niloofar fusion and the decision harness (confidence, curves, thresholds, bootstrap, error analysis); Farzin API, frontend, `docker-compose.yml`, `Makefile`, VM; blocking, matching and benchmark scoring (`tm-eval`) as in decision 18. Everyone reviews and understands all parts | Clear lead for each part, and no duplicated curve/bootstrap code |
| 2 | `tm-eval` (evaluation) reports the official benchmark scores; fusion computes accept/review metrics. Both use the pinned MaDI-Bench comparator; a test checks they agree | One scorer, no drift |
| 3 | 8 target attributes (`name, founded, country, city, industry, assets, revenue, keypeople`) | MaDI-Bench target schema; `id` is the identifier, not an attribute |
| 4 | `fused.csv` comes from the **tuned** rules; naive is reported as a comparison | Tuned rules are the MS2 fusion baseline |
| 5 | Fusion writes `fused.csv`, `candidates.csv`, `fusion_decisions.jsonl` per run in `data/runs/<run_id>/` (the app's run format) | The app reads fused.csv and candidates.csv and recomputes confidence itself; fusion_decisions.jsonl is kept for evaluation and audit |
| 6 | "Fusion decision" = engine output (`fusion_decisions.jsonl`); "review" = reviewer action in the app (`reviews.jsonl`) | Two different things had the same name |
| 7 | Matching hands over `membership.csv` + `pairs.csv` (Splink match probabilities) | Benchmark submission format; probabilities feed MS3 features |
| 8 | Data layout, run_id and file schemas as in `docs/team_guide.md`; shared formats as JSON Schemas in `docs/shared_formats/` | Containers do not import each other's code |
| 9 | MS2 evaluates our methods on **validation only**; test is run once at the end | Keep test untouched |
| 10 | Headline: share of values auto-accepted at **1%** error (also 2%, 5%), threshold chosen on validation with the 95% upper bound | TA asked for ~99% accuracy on accepted values |
| 11 | Bootstrap: B = 2000, seed 0, resample gold records | Values in a record are not independent |
| 12 | Error categories as in Farzin's plan (cluster error, unrecoverable, normalization, wrong candidate, empty output) + oracle ceiling + unanimous share | Shared vocabulary for the slides |
| 13 | Keep Jev (Pavlos's recommendation); direct access requested, fallback OpenRouter `typesafe/jev-1.13-20260917`. MS3 only | Core of the project's novelty |
| 14 | Python 3.12, `python:3.12-slim-bookworm`, uv, course container pattern (`docker-shell.sh`) | MaDI-Bench/PyDI need >= 3.12 |
| 15 | Splink for matching | TF suggestion; gives match probabilities |
| 16 | MS3 calibrated model: not started, out of MS2 scope | Scope |
