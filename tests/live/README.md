# Live smoke suite (opt-in)

`tests/run.sh` proves the orchestration with fake agents. This suite proves the same pipeline with the REAL agent
tools: prompt delivery, the result file, the check, review and the merge. It is not part of CI: it needs Herdr,
the agents signed in, and it spends their credits (one tiny milestone per run).

    bash tests/live/run.sh claude            # claude codes, no reviewer
    bash tests/live/run.sh codex claude      # codex codes, claude reviews

What it does:

1. Runs `orch doctor` for the kinds you named and stops if one is broken.
2. Creates a throwaway repo (a tiny Python module with one test) under `$TMPDIR`.
3. Asks you to start the agents in Herdr panes in that folder and name them `live-coder` (and `live-reviewer`).
   It prints the launch commands and waits until herdr sees them.
4. Runs `orch autopilot` on a one-milestone plan ("add a `mul` function and its test").
5. Asserts: the run finished, the result file was valid JSON, the check passed, exactly one commit landed with a
   real subject, and (with a reviewer) a review file was read. It appends one line to `tests/live/results.md`.

Run it before a release for each agent kind you support, and commit `results.md`. Without a reviewer the plan says `Reviewer: none (developer: smoke test without a reviewer)`: a bare `none` stops at `orch sync`, because a full run needs a reviewer.

## Cost-and-quality benchmark (opt-in)

`run.sh` shows the pipeline works. `bench.sh` measures **how well and how cheaply** it works, so a change that aims
to save tokens or use a cheaper model can show it still gives correct code:

    bash tests/live/bench.sh claude:haiku                       # claude on haiku codes, no reviewer
    bash tests/live/bench.sh claude:sonnet codex --note "before PR 4"

It runs 4 small milestones in a throwaway repo (`tests/live/bench/seed/`, plan in `tests/live/bench/plan.md`):
a small function (M1), parsing with validation (M2), a bug fix (M3) and a security check with several ways around
it (M4). Each milestone has **hidden tests** (`tests/live/bench/hidden/`) that never enter the run's repo. After
the run they are copied next to a fresh export of the branch and run there, so a coder can't see or change them.

It appends one row to `tests/live/bench-results.md` (details per milestone in `bench-results.jsonl`):

| Column | Where it comes from |
|---|---|
| Hidden tests | milestones whose hidden tests all pass, e.g. `3/4 (wrong: M4)` |
| Merged, First pass, Fix rounds, Review rounds | `orch report --json` |
| Tokens | `orch tokens` (each tool's own session log); `≥` means a log could not be read |
| Time | from `orch autopilot` start to end |

To compare, run the same coder and reviewer on `main` and on your branch, and put both rows in the PR. One run is
noisy: run each side 2 or 3 times before you trust a difference.

`tests/run.sh` (section 91) checks the benchmark itself without any AI: the seed fails every hidden test, the
reference answers (`tests/live/bench/reference/`) pass them all, and a classic mistake (a path check that compares
strings, so `data2` passes as inside `data`) is caught.
