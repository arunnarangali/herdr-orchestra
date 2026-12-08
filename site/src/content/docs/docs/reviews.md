---
title: Checks, reviews and fixes
description: How a coder's work is checked and reviewed, and what happens when something fails.
---

## Checks

Your `Check command:` runs on every coder's result. Before the run starts it is saved as a baseline in `.orchestrate/baseline.txt`; it has to pass before the run starts. If it already fails, the lead helps you pick a narrower check that passes today.

A failing check goes back to the coder with the last 60 lines of output: "These checks fail. Diagnose and fix; you decide how. Don't weaken or skip tests." Up to 3 rounds. A milestone that is still failing then gets one fresh round on a coder with a stronger model, if the team has one, with the work so far. If that fails too it is parked as failed, the work is kept, and the lead is woken to work out what is missing.

After each milestone lands in worktree mode, the check runs again on the feature branch, so a merge that breaks something is caught right away. When nothing else landed in between, the branch gets exactly the files that already passed in the coder's folder, so that second run is skipped (`SKIPPED_CHECK` in the log); `Branch check: always` runs it anyway.

Checks run in the background: while one runs, the event manager keeps sending reviews, fixes and new milestones. One check runs at a time by default (`Parallel checks: 2` for two). A milestone that is reviewed goes to the reviewer while its check runs (`Early review: off` to wait for the check); if the check then fails, the coder gets one fix job with the check output and the reviewer's blockers together, and that review round does not count against the review limit.

## Reviews

Every milestone of a full run goes to the reviewer once its checks pass. A full plan must name a reviewer: `orch sync` refuses a bare `Reviewer: none`, and accepts `Reviewer: none (developer: <why>)` only when you asked for no review. `Review: no` on a milestone of a full run gets a warning and is reviewed anyway. A [quick run](/docs/quick-runs/) has no reviewer unless you start it with `quick review:`. The reviewer gets the diff from the merge-base and reports only problems. It answers two questions, separately:

1. **Spec:** did it build what the milestone asks, no more and no less? Every acceptance criterion, nothing missing, nothing extra. orch tells it which files changed outside the milestone's Likely files.
2. **Rules:** does it follow your repo's written rules: `docs/coding-standards.md` (or `AGENTS.md` / `CLAUDE.md`), the decisions in `docs/adr/` and the words in `docs/glossary.md`? Each rules finding names the rule it breaks.

Under spec, the reviewer checks three security points on every milestone, and each problem it finds is a blocker:

- **Secrets:** no API key, token, password or private key in code, config, tests, fixtures or logs.
- **Authorization:** every new or changed endpoint, action or query checks that the caller may do it (logged in, the right role, only their own data).
- **Input validation:** input from users, requests, files or other services is checked before it reaches a database query, a shell command, a file path, HTML or a redirect (injection, path traversal, XSS).

It is told not to report what the check command (lint, types, tests) already catches.

```text
BLOCKER: [spec] server/imports/parse.ts:41 — missing amount column returns 500 — the plan says 400
BLOCKER: [rules: ADR 0001: money is whole paise] server/orders/discount.ts:12 — discount kept as a decimal
SUGGESTION: [spec] web/src/pages/Import.tsx:88 — the preview re-renders on every keystroke
```

The summary lists every finding under Spec or Rules, and which rules were broken most often; `orch report` counts them too.

- **Round 2 and later:** the reviewer gets only what changed since its last round (`delta-N.patch`) and a short task. It gets everything again when it went on to another milestone, the reviewer changed or was restarted, the milestone changed in plan.md or a criterion was deferred, the base moved, a conflict was resolved, or there is no usable last review.
- **Clear approval:** the review passes. Suggestions are kept for the summary.
- **Unclear review** (for example no verdict, an unknown severity, or a criterion left out): the milestone is paused and nothing lands.
- **Blockers:** they become a problem-only **fix job** for the next free coder, preferring the one who built it. Up to 2 rounds, then one more on a stronger model.

A reviewer should be at least as strong as the work it reviews: `orch sync` warns when a high-tier milestone is reviewed by a lower-tier model.

### Review pipelining

In worktree mode the coder is freed as soon as its checks pass: the work is saved to a hidden ref and the coder takes the next ready milestone while the reviewer reads. Fix jobs are dispatched before new milestones.

## Conflicts

If a milestone no longer merges cleanly because others landed first, a conflict job goes to a coder: merge the feature branch in its worktree and resolve it so both sides keep working. Up to 2 rounds.

## Other things handled for you

| Situation | What happens |
|---|---|
| A coder hits a usage limit | It is benched for 60 minutes; another coder continues with the work so far |
| An agent disappears | A coder's task moves on with its work; for the reviewer only the review waits. It is used again as soon as it's back |
| A prompt can't be delivered | The task goes back in the queue and that agent is retried after 2 minutes |
| A permission prompt | You get a desktop alert; other tasks keep running |
| An agent stops early | It is nudged once, then the task is parked |
| A coder writes `QUESTION:` | That task and its dependents wait and the lead is woken. It answers from the plan or the code, or asks you; `orch answer` sends the milestone back to the same coder. Everything else continues |
