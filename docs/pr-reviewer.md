# Claude PR reviewer

`.github/workflows/pr-reviewer.yml` runs Claude Code (model `claude-opus-5-5`) on our pull requests and posts one review comment. It only comments: it cannot approve, push, or merge. It does **not** replace our rule of one human review before merging.

## When it runs

| Event | Review? |
|---|---|
| PR opened, new commits pushed, reopened, or marked ready for review | Yes |
| Draft PR | No. Mark it ready for review to trigger one. |
| A PR comment containing `@claude` | Yes, a fresh review of the current head |
| Any other comment | No |

A push while a review is still running cancels that review and starts a new one on the new commits.

## What the review looks like

One comment with these sections:

- **Summary**: what the PR does and whether it achieves its stated goal.
- **Security**: always present; "No security concerns found." when clean. Findings are tagged Critical / High / Medium / Low.
- **Performance**: always present. Reviews latency, memory, compute, and paid API usage at the expected workload. Findings are tagged Blocking / Advisory; a clean pass says "No material performance concerns found." This is a static review, not a benchmark.
- **Type hints**: always present. Checks parameter and return annotations on new or changed production Python functions. Missing or imprecise hints are advisory; only demonstrated correctness or contract bugs are blocking.
- **Tests**: always present. Checks that new or changed tests would actually fail if the change were reverted.
- **Must-fix**: blocking issues.
- **Should-fix**, **Nits**, **Questions**.

## What it looks for in this repo

- **Evaluation leakage**: thresholds, fusion functions, or features chosen on the test split or on gold labels; validation and test mixed.
- **Data-contract drift**: a change to `fused.csv`, `membership.csv`, the candidate table, `scores.json`, `run.json`, or `data/eval/*.json` that another container reads, without updating that container in the same PR.
- **API ↔ frontend drift**: API routes or models changed without regenerating `containers/frontend/openapi.json` and `src/api/schema.d.ts`.
- **Build parity**: `pyproject.toml` changed without `uv.lock`, `package.json` without `package-lock.json`, or changes that break `just app` from a clean clone.
- **Data and secrets**: data or model files committed instead of DVC-tracked, except the intentionally shared MaDI inputs in `data/raw/madi/`, `data/normalized/*.csv`, and small test fixtures; API keys, GCP service-account JSON, or `.env` files committed anywhere. Shared CSVs should be updated with ingestion changes.
- **API input handling**: `run_id`, `cell_id`, or upload file names that could read or write outside the data folders.
- **Performance on every trigger**: candidate explosions and repeated table work in the pipeline; repeated CSV parsing, blocking work, and unbounded memory in the API; duplicate fetches and expensive renders in React; unnecessary LLM calls, token usage, retries, or concurrency; and unused dependencies or redundant build/CI work.
- **Python type hints**: function signatures that match callers and return paths, explicit optional values, meaningful container types, and casts or type ignores that conceal mismatches. Checks cover changed production code across all containers, without requiring an annotation sweep of untouched code or trivial tests.
- Ordinary correctness bugs, pandas pitfalls (ID dtypes, NaN vs empty string, merges that drop rows), and React/TypeScript issues.

Performance findings must identify the code location, triggering workload and scale, evidence or a labeled
estimate, likely impact, and a concrete improvement. Severe regressions or resource exhaustion supported by
evidence belong in Must-fix; other material improvements belong in Should-fix. The reviewer does not run
benchmarks or paid calls, invent measurements, or flag loops merely for existing. When evidence is missing,
it suggests a focused measurement. Optimizations must preserve outputs, cache validity, and review decisions.

Type-hint review is static inspection; Python CI does not currently run a dedicated type checker. Each finding
names the affected contract and suggests an accurate annotation or correction. DataFrame annotations do not
replace runtime column, dtype, or missing-value validation. Missing annotations alone never block a merge.

## One-time setup

1. **Agree whose Claude plan pays.** Every review on every PR counts against the token owner's Claude subscription usage.
2. **The token owner** runs `claude setup-token` locally and copies the token it prints.
3. **Niloofar** (repo owner; collaborators on a personal repo cannot manage secrets) adds it under **Settings → Secrets and variables → Actions → New repository secret**, named `CLAUDE_CODE_OAUTH_TOKEN`.
4. **Merge the workflow to `main`.** Before that, it runs only on PRs whose branch contains the file, such as the PR that adds it. `@claude` comments only work once the file is on `main`.

## Using it

- Treat it like a teammate's review: check a finding before acting on it. It can be wrong, and "Questions" are often the most useful part.
- After addressing feedback, pushing triggers a new review automatically. To re-review without pushing, comment `@claude please review`. Wait until your push has settled first, because a comment right after a push cancels the run already in progress.
- **Red check with a "No review was posted" comment**: the job finished without posting. Retry once with `@claude please review`. If it comes back empty twice, ask a teammate for a manual review.
- A red check does not block merging. Nothing enforces it on this repo.

## Changing what it checks

The instructions are the `prompt:` block in the workflow file. Edit them in a PR: the PR's own run uses the edited version, so you see the effect right away.

Do not rename the `## Summary` heading in the prompt's output format. The last step of the job counts bot comments with that heading to prove a review was posted, so renaming it makes every run fail.

## Security note

Any collaborator can edit the workflow in a PR, and a PR runs its own copy of the workflow with access to the secret, so a teammate could print the token. That is acceptable among the four of us. Before adding anyone else to the repo, generate a new token and replace the secret.
