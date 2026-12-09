# Contracts: what orch gives agents, and what it reads back

`.orchestrate/plan.md` is the source you edit. Everything below is generated from it or written by agents, and
`orch` validates what it reads. Files live in the milestone's task folder, `.orch-task/Mn/` inside the coder's
working folder (git-excluded), or in `.orchestrate/review/Mn/` for reviews.

## task.json (orch → coder, reviewer)

Written by `orch write-task Mn` next to `task.md`.

```json
{
  "schema": 1,
  "task_id": "M2",
  "title": "Categories endpoint",
  "kind": "task",
  "goal": "…",
  "why": "…",
  "acceptance_criteria": [{"id": "AC1", "text": "POST /upload returns 400 when the amount column is missing"}],
  "files_allowed": ["server/routes/categories.ts", "server/test/"],
  "scope": "warn",
  "tier": "medium",
  "needs": ["coding", "tool-use"],
  "interfaces": ["GET /categories -> [{id, name}]"],
  "constraints": [],
  "out_of_scope": [],
  "depends_on": [{"task": "M1", "title": "Shared types", "commit": "<sha of M1's commit on the feature branch>"}],
  "check": "npm test",
  "attempt": 1,
  "lost_attempts": 0,
  "previous_work": null,
  "result_format": { "…": "the shape of result-N.json, below" }
}
```

- `acceptance_criteria` are the plan's `Acceptance criteria:` lines, numbered in order.
- `files_allowed` is the plan's `Likely files:`. A path, a folder (`src/auth/`) or a glob (`src/auth/**`).
- `tier` and `needs` are the plan's `Tier:` and `Needs:` (null and empty when the plan has none).
- `previous_work` is `{"by": "<coder>"}` when an earlier attempt left work in the folder.
- `project_rules` (only when the repo has them): `glossary` (the words from `docs/glossary.md` that this milestone's text uses), `decisions` (every `docs/adr/*.md`) and `coding_rules` (`docs/coding-standards.md` or null). The same rules are in task.md under "Project rules". A `Docs:` plan header names another folder.
- `door` (only for a milestone the plan marks `Door: one-way`): `{"kind": "one-way", "why": "…"}`. The coder is asked for `proof` in its result.
- `guard` (only for a milestone with `Guard: <what its new check must stop>`): that text. The coder is asked for pass-fail-pass `proof`, and the reviewer gets it.
- A fix, review-fix, conflict or integration-fix job also gets a small `job-N.json` (`kind`, `file`).

## result-N.json (coder → orch)

The prompt names the exact file. `N` is the attempt number.

```json
{
  "status": "done",
  "commit": "feat(api): add the categories endpoint",
  "files_changed": ["server/routes/categories.ts", "server/test/categories.test.ts"],
  "check": {"ran": true, "passed": true, "summary": "lint ok, 42 tests pass"},
  "criteria": [{"id": "AC1", "met": true, "evidence": "test 'rejects a missing amount column' passes"}],
  "questions": [],
  "proof": "only for a hard-to-undo milestone: what you ran to show it is safe, and what it showed"
}
```

What orch does with it:

| Field | Rule |
|---|---|
| `status` | Required: `done`, `question` or `blocked`. `question`/`blocked` pause the milestone with `questions`. |
| `commit` | Becomes the commit subject (falls back to the report's `COMMIT:` line, then the milestone title). |
| `criteria` | Each entry needs `id` and `met` (true/false). Any `met: false` sends the milestone back for a fix round. |
| `usage` | No longer asked for (6.34.0): coders cannot see their own token counts. orch reads them from the tool's own log instead (`orch tokens`). |
| `proof` | Optional; asked for only on a `Door: one-way` or `Guard:` milestone (falls back to the report's `PROOF:` line). Shown when the milestone is held for `orch approve`, and in the summary's "Undo and blast radius" table. |
| invalid JSON or shape | One request to rewrite it; a second invalid file pauses the milestone. |
| no file at all | The short `report-N.md` is parsed as before (`QUESTION:`, `COMMIT:`). |

orch does not trust `files_changed` or `check`: it compares the real diff with `files_allowed` and runs the
check command itself, in the coder's folder and again on the merged result before committing.

## review-N.json (reviewer → orch)

```json
{
  "verdict": "changes",
  "criteria": [{"id": "AC1", "met": false, "note": "no test covers the missing column"}],
  "findings": [
    {"severity": "blocker", "axis": "spec", "file": "server/routes/upload.ts", "line": 42,
     "problem": "the amount column is read before it is validated", "why": "throws a 500", "criterion": "AC1"},
    {"severity": "suggestion", "axis": "rules", "rule": "ADR 0001: money is whole paise",
     "file": "server/routes/upload.ts", "line": 10, "problem": "…", "why": "…"}
  ]
}
```

`axis` says which of the reviewer's two questions a finding answers: `spec` (did it build what was asked, no more
and no less?) or `rules` (does it follow the repo's written rules?); a `rules` finding names the `rule`. Both are
optional: a review without them is read as before. The summary groups findings by axis, and `orch report` counts
how often each rule was broken.

A `blocker` finding or an unmet criterion becomes a problem-only fix job for a coder. Suggestions go into the
summary. A review passes only when it says so clearly: `verdict` is `approve`, `findings` is a list whose severities are
`blocker` or `suggestion`, and every acceptance criterion (except deferred ones) is listed with `met` `true`.
Anything else with no blocker pauses the milestone. Without a readable JSON file, `review-N.md` lines starting `BLOCKER:`, `SUGGESTION:` or `NO FINDINGS` are read.

Words other review tools use are read too (6.63.3): the verdict `merge`, `lgtm` or `ship` is an approval; the severity
`blocking`, `should-fix`, `must-fix` or `fix first` is a blocker, and `nit` a suggestion. In `review-N.md`, lines
tagged `BLOCKING`, `SHOULD-FIX`, `MUST-FIX` or `NIT` (in capitals, also as `- **BLOCKING**` or `[NIT]`) count as
findings, and a line that is only `MERGE`, `LGTM` or `Verdict: MERGE` is an approval. `FIX FIRST` with no finding
still pauses, and so does any other word (`critical`, `major`): nothing lands on a guess.

## events.jsonl (orch → you)

One line per status change, written when the state that contains it is saved:

```json
{"ts": 1731250000, "task": "M2", "from": "verifying", "to": "reviewing", "why": "", "agent": "codex-1", "attempt": 1}
```

Replaying the file gives every task's current status. `"forced": true` marks `orch sync` rebuilding state from
the plan, or a manual `orch set … --force`.

## The lead's event queue (orch → lead)

With a `Lead:` line in the plan (and not `Lead mode: off`), every change the lead should hear about is stored in
`state.json` under `lead_events`, in the same write as the change that caused it:

```json
{"id": 7, "ts": 1731250000, "kind": "paused", "task": "M2", "text": "skip empty rows or reject the file?", "read": null}
```

| `kind` | Raised when | Open until |
|---|---|---|
| `paused`, `failed`, `held`, `needs-answer` | a milestone enters that status | the milestone leaves it |
| `merged` | a milestone lands | read |
| `ready` | milestones are waiting for `orch dispatch` | read, or nothing is left to dispatch |
| `escalated`, `auto-dispatched` | orch moved a milestone to a stronger model, or started one the lead did not dispatch in time | read |
| `reviewer-lost` | a review prompt could not reach the reviewer (first failure, and again after `ORCH_UNREACHABLE_AFTER`); the text has the rename fix | read |
| `all_done` | every milestone has landed | read |

`orch events` prints the unread and still-open events and marks the unread ones read (`--peek` does not). The
event manager wakes the lead with one prompt per batch, only when the lead is idle. A sent prompt is not a
delivered one: only the lead reading its events counts. If the lead is idle again with the batch unread, the prompt
is sent again after `ORCH_LEAD_CONFIRM_S` (30s, doubling, at most `ORCH_LEAD_REWAKE_S`), up to `ORCH_LEAD_MAX_WAKES`
times; then the developer is notified. At ALL_DONE the event manager stays up (at most `ORCH_LEAD_SETTLE_S`) until
the last batch is read. `lead_wake` in state.json holds `upto`, `ts`, `n`, `wait`. The lead's requests are fields on the task, set under the state
lock and carried out by the event manager: `go` (dispatched), `assign` (one coder, for the next dispatch),
`min_tier` (a stronger model than the plan asked for).

Each attempt in a task's `attempts` list carries the `model` and `tier` of the agent that made it, which is where
the summary's model table and `orch report`'s per-model rows come from.

## The run summary (orch → views and tools)

`orch status --json` prints it; `orch view` serves the same JSON at `/api/state` (and pushes it on `/api/stream`,
Server-Sent Events, whenever `state.json` or `events.jsonl` changes). It is built from those two files (and, at most once a minute, the lead's own agent log for its token count): it
never asks herdr, never takes the state lock and never writes.

```json
{
  "view": 1, "repo": "my-app", "title": "Categories", "branch": "feature/categories", "base": "main",
  "mode": "full", "orch_mode": "panes", "updated": 1764072400,
  "manager": {"running": true, "beat": 1764072398, "applies": true},
  "counts": {"total": 7, "landed": 3, "needs_you": 1, "active": 2, "waiting": 1},
  "time": {"driven_s": 2280, "estimate_s": 4200},
  "tokens": {"total": 456000, "partial": true, "lead": {"total": 120000, "in": 110000, "cached": 90000, "out": 10000}},
  "usage": {"total": null, "by_model": {}},
  "milestones": [
    {"id": "M2", "title": "Categories API", "plain": "Endpoint that lists and creates categories",
     "desc": "Endpoint that lists and creates categories", "status": "coding", "group": "building", "word": "building",
     "deps": ["M1"], "worker": "codex-1", "tier": "medium", "attempt": 1, "fix": 0, "review_round": 0,
     "reason": "", "question": "", "estimate_s": 1200, "started": 1764071700, "spent_s": 720,
     "usage": null, "tokens": {"total": 86000, "partial": false, "coder": {"total": 64000, "in": 58000, "cached": 40000, "out": 6000, "known": 1, "jobs": 1, "na": []}, "review": null},
     "attempts": [], "files": ["server/routes/categories.ts"], "door": null}
  ],
  "agents": [{"name": "codex-1", "role": "coder", "kind": "codex", "model": "gpt-6.2-sol@low", "tier": "medium",
              "task": "M2", "state": "building"}],
  "lead": {"name": "lead", "unread": 2, "open": 3},
  "recent": [{"ts": 1764072400, "task": "M2", "from": "pending", "to": "coding", "why": "", "agent": "codex-1"}],
  "all_done": false,
  "notices": [{"kind": "old_run", "text": "This is the last run (Categories): all its milestones landed 2 d ago. No run is going now. ..."}]
}
```

- `desc` is the plan's `Plain:` line, or the title when the plan has none.
- `group` is one of `waiting`, `building`, `checking`, `review`, `landing`, `needs_you`, `landed`, `skipped`.
- `manager.applies` is false in subagent mode (Pi drives the run one milestone at a time; there is no event manager).
- `tokens` (6.34.0): per milestone and for the run, read from each agent's own log (see `orch tokens`). A milestone's
  `tokens` is null before its first job; `coder` / `review` hold `in` (cached included), `cached`, `out`, how many jobs
  had counts (`known` of `jobs`) and the first reason when some did not (`na`). `partial` means some jobs' tokens are
  not available, so the real number is higher. The lead's is `{"na": "<why>"}` when its log can't be found.
- `usage` is the old self-reported field: null for runs from 6.34.0 on (kept so older pages still load).
- `notices` is empty while a run is going. Otherwise it holds plain-words notes: `old_run` (every milestone of the run shown landed and
  nothing is going now), `plan_unsynced` (`plan.md` is newer than the run: run `orch sync`) and `other_plan`
  (a `.orchestrate/*.md` file that orch does not read: orch reads `plan.md` only). The same list is in the empty
  summary (`"empty": true`) when only an unread plan file exists.
- Adding fields keeps `"view": 1`; renaming or removing one needs `"view": 2`.

`/api/history` returns every line of `events.jsonl` (`{"events": [...]}`), for the page's replay.

## What a milestone changed (orch → views and tools)

`orch changes Mn --json` prints it; `orch view` serves the same at `/api/changes?m=Mn`. Read-only git.

```json
{"id": "M2", "title": "Goals API", "status": "coding", "group": "building",
 "kind": "live", "note": "live: what the coder has changed so far, unsaved files included",
 "worker": "agy-3", "dir": "/home/me/app-wt/agy-3", "commit": null, "error": null,
 "files": [{"path": "app/api/goals/route.ts", "old": null, "status": "A", "add": 177, "del": 0, "untracked": false}],
 "more": 0, "totals": {"files": 11, "add": 1301, "del": 10}}
```

- `kind`: `live` (a coder holds it: its folder, unsaved and new files included, against where its work started),
  `saved` (work kept between steps, e.g. waiting for review), `landed` (the one commit it landed as on the
  feature branch, `commit`), `none` (nothing yet; `note` says why).
- `status`: A added, M changed, D deleted, R renamed (`old` is the old name), T type changed. `untracked: true` is a
  new file the coder has not added to git yet (shown as U). `add`/`del` are `null` for a binary file.
- At most 500 files are listed; `more` counts the rest. `totals` counts all of them.

`/api/diff?m=Mn&f=<path>` (and `orch changes Mn <path> --json`) returns `{"id", "path", "lines", "cut", "total",
"error"}`: one file's diff, cut at 4000 lines. The path must be one of Mn's changed files, so no other file can be
read through it. With
`orch view --lan` every URL needs the `?t=<token>` the command printed.

## Sentinel findings (orch → you, and GitHub)

`orch sentinel` (and once at ALL_DONE) writes `.orchestrate/sentinel.json`:

```json
{"version": "6.57.0", "ts": 1731250000,
 "findings": [{"id": "S1", "check": "skill-not-delivered", "task": "M3",
               "text": "M3: skill postgres-migrations was chosen but is not in its task file", "facts": {"agent": "codex"}}],
 "respected": ["M4: the lead chose the coder (codex-2)"]}
```

`text` stays on this machine. A GitHub issue carries only the check's fixed wording and `facts` that are numbers,
tiers or tool kinds. Each check re-reads what orch itself recorded, so its expectation moves with the code:

| Check | Compares | Likely cause | GitHub |
|---|---|---|---|
| `skill-not-delivered` | the milestone's saved skill set (`orch sync`) vs the task file orch wrote (`sent` on the task) | orch | yes |
| `skill-missing-at-delivery` | a chosen skill that could not be read when the task file was written | unknown | no |
| `profile-not-delivered`, `role-not-delivered` | the milestone's profile rules / Role vs the task file | orch | yes |
| `skill-no-evidence` | skills in the task file vs the `skills` the coder's last result names | coder | no |
| `role-files-mismatch` | a Role naming a stack (React, Python, Go...) vs the kinds of code files the milestone changed | lead | no |
| `outside-profile-folders` | the profile's `Owns:` vs the files the milestone changed | coder | no |
| `weaker-model-than-planned` | the plan's `Tier:` vs the tier each coder job ran on, when a coder of that tier was on the team at the moment the job started (both saved with the attempt; not a coder the lead chose with `--to`, not a `Model:` lock) | orch | yes |
| `review-skipped` | a milestone that needed a review vs its review rounds (not `orch review-ok`, not `orch set --force` in this run, not Pi subagent mode) | orch | yes |
| `lead-wake-gave-up` | orch's wake-ups vs the lead reading its events (none once the lead caught up) | lead | no |
| `many-lost-attempts`, `many-fix-rounds`, `escalated` | lost attempts (2+), fix rounds (3+), a move to a stronger model | unknown / model | no |
| `by-hand-commits` | commits on the run's branch since it started without a `Milestone:` line | lead | no |

Before sending, orch searches the open issues for the check's fixed title; when one exists it adds a comment (until
it has `ORCH_SENTINEL_MAX_COMMENTS`, 20, of them). Sent checks are remembered in
`~/.local/share/herdr-orchestra/sentinel-sent.json` (one per check and orch version).

