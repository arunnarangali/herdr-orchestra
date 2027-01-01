---
name: pr-review-loop
description: Open a PR on a branch, spawn an independent reviewer agent to review the PR and post a review comment on GitHub, fix every valid finding, push, and repeat until the reviewer signs off cleanly. Use whenever opening or updating a PR in this repo.
---

# PR + Independent Reviewer Loop

Follow this workflow whenever opening a PR in this repository:

1. **Prepare the branch & PR**
   - Work on a linear feature/fix branch (never push to `main`, never merge a PR).
   - Ensure `VERSION`, `package.json`, and `CHANGELOG.md` are updated and `bash tests/parallel.sh` has been run.
   - Push the branch (`git push -u origin <branch>`) and open a PR with `gh pr create` (include the token-budget note required by `AGENTS.md`).

2. **Spawn an independent reviewer agent**
   - Launch a separate reviewer subagent (fresh context, not the author) with the PR number, branch, and repo path.
   - The reviewer must:
     - Inspect the PR diff (`gh pr diff <PR>`), modified files, and tests.
     - Check correctness, edge cases, regressions, security, token budget, and `AGENTS.md` rules.
     - Post its structured review directly on the GitHub PR using `gh pr comment <PR> --body ...` (use `gh pr comment` so it works even on same-account PRs), clearly stating either:
       - **`CHANGES REQUESTED`** with numbered, concrete findings (file, line, problem, why it matters), OR
       - **`APPROVED`** (no blocking findings remaining).
     - Report its verdict and summary back to the parent agent.

3. **Fix & re-review loop**
   - Read the reviewer's PR comment.
   - For every valid finding, implement the fix, add/update tests, re-run affected tests (and `bash tests/parallel.sh` before final sign-off), commit, and push to the same branch.
   - Post a short reply on the PR (`gh pr comment <PR>`) listing what was fixed in the new commit.
   - Send the updated PR back to the same reviewer agent for another review round (the reviewer posts a new `gh pr comment <PR>` confirming whether each item is resolved).
   - Repeat until the reviewer posts **`APPROVED`** with zero remaining findings.

4. **Stop before merging**
   - Never merge the PR; leave it ready for the maintainer to "Rebase and merge".
