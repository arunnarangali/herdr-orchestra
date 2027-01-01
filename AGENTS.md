# Rules for agents working on herdr-orchestra

These rules apply to every agent and every person changing this repo, for every feature and every fix.

## Token budget: never add token use without a reason, for any agent

The goal is low **total** token use in a run: the lead, every coder and the reviewer. The lead reads the text that `orch` prints (`playbooks/*.md`, `skills/*/SKILL.md`, the prompts in `bin/orch_main.py`) at every plan, run and wake-up. Coders and the reviewer read the task files, fix briefs and review prompts `orch` writes for them. Every extra line costs tokens on every run on every user's machine. 6.47.0 cut that cost, and new work must keep it down, without making runs work worse (a cut that makes agents miss steps or redo work costs more in the end).

1. **Measure before you open a PR** that touches `playbooks/`, `skills/`, `claude-commands/`, `opencode-commands/`, `pi/` or any text orch (`bin/orch_main.py`) prints to an agent. Count the characters (about 4 characters = 1 token) of each part the lead reads, on `main` and on your branch, from an empty git repo:

   ```sh
   for a in "lead plan" "lead plan quick" "lead plan full" "lead run" \
            "lead run --section ALL_DONE" "lead run --section short" \
            "lead run --section rules" "lead run --section developer"; do
     printf '%-30s %s\n' "$a" "$(/path/to/bin/orch $a 2>&1 | wc -c)"
   done
   ```

   When the change touches what coders or the reviewer get (task files, fix briefs, review prompts, `task_skill_lines` and the like in `bin/orch_main.py`), also count one of each on `main` and on your branch, for example the files `.orch-task/<Mn>/` holds after the same test run.

2. **Put the table (main, branch, difference) in the PR description**, in plain words, for the lead and, when it changed, for coders and the reviewer. A change that sends no text to any agent (a view, a label, a fix in orch's own logic) says so in one line.
3. **Wake-up text must never grow**: the short rules (`--section short`), the event rows and what `orch events` prints. These are read again and again in every run.
4. **Text read once per run** (plan, `lead run` at go, ALL_DONE) may grow only when the feature needs it. Say why, and write it as short as it can be. When text matters only in some repos, prefer printing it only when it applies.
5. **Coder and reviewer text follows the same rules:** text sent with every job or fix round must not grow without a reason; say why when it does, and keep it as short as it can be.
6. **The size-budget tests in `tests/run.sh` must pass.** Never raise a budget to make a change fit without the maintainer's OK.

## Other rules

- **Where the code is:** `bin/orch_main.py`. `bin/orch` is only its starter (a few lines: it runs the code from Python's compiled copy, so each start is fast). Change the code in `orch_main.py`.
- **Full check:** run `bash tests/parallel.sh` after every change. Never run `tests/run.sh` directly: it is only the source `parallel.sh` reads. Re-check all existing features, not only the new one.
- **Version and changelog:** every PR bumps `VERSION` and `package.json` to the next free version above `main` and adds a `CHANGELOG.md` entry. A merge to main with a new version releases by itself.
- **Never push to main** and never merge a PR. Work on a branch and open a PR; the maintainer merges by hand ("Rebase and merge", so keep the branch linear, no merge commits).
- **PR review loop:** after opening any PR, always follow `.agents/skills/pr-review-loop/SKILL.md` (spawn an independent reviewer agent to review and comment on the PR, fix every finding, push, and repeat until the reviewer posts `APPROVED`).
- **Plain words:** changelogs, PR descriptions and lead text use simple language with a short example.
