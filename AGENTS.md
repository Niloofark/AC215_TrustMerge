# Agent instructions

These instructions currently cover PR authorship and review. For setup, test
commands, and component conventions, read the [README](README.md) and the relevant
container's README.

## Pull request review loop

When authoring or updating a PR, or addressing its review feedback, continue through
the review loop until it converges. Agents assigned only to review, including the
Claude CI reviewer, inspect and report findings within that role; they do not edit,
commit, push, or start this remediation loop. A push or a successful review job
alone does not mean the PR work is complete.

1. Read automated and human reviews, PR comments, inline threads, and CI results for each affected PR. Track findings from every review section across rounds: the Claude CI reviewer intentionally avoids repeating prior concerns.
2. Verify each finding against the code. Fix relevant issues, including should-fix items and nits, and address questions. Record evidence for findings that are incorrect or inapplicable instead of making an incorrect change.
3. Run the tests, lint, formatting, build, and contract checks appropriate to the changes. Update affected documentation and screenshots.
4. Commit and push the fixes to the PR's feature branch. For a non-draft PR, wait for CI and the automatically triggered re-review to finish on the latest commit instead of immediately posting another review request.
5. Read the new review comments and repeat. Finish only when the latest review has no remaining findings, all earlier relevant feedback is addressed, and all applicable CI checks pass on the current PR head. Wait for **Pre-merge tests** on the current merge candidate before calling the PR ready to merge. After the last push to a ready PR, add the `run pre-merge` label. Remove it first if it is already there. Recheck the head if another commit arrives while waiting.

Read [the PR reviewer guide](docs/pr-reviewer.md#review-until-convergence) for the
completion criteria and handling of missing reviews, disputed findings, and draft
dependencies. Report those cases as pending; do not describe them as a clean review.
Stay within the current task's authorization for comments, readiness changes, and
merging. The existing requirement for a human review before merging still applies.
