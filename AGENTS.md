# Rules for agents working on herdr-orchestra

These rules apply to every agent and every person changing this repo, for every feature and every fix.

## Token budget: never add lead token use without a reason

The lead reads the text that `orch` prints (`playbooks/*.md`, `skills/*/SKILL.md`, the prompts in `bin/orch`) at every plan, run and wake-up. Every extra line costs tokens on every run on every user's machine. 6.47.0 cut that cost, and new work must keep it down.

1. **Measure before you open a PR** that touches `playbooks/`, `skills/`, `claude-commands/`, `opencode-commands/`, `pi/` or any text `bin/orch` prints to an agent. Count the characters (about 4 characters = 1 token) of each part the lead reads, on `main` and on your branch, from an empty git repo:

   ```sh
   for a in "lead plan" "lead plan quick" "lead plan full" "lead run" \
            "lead run --section ALL_DONE" "lead run --section short" \
            "lead run --section rules" "lead run --section developer"; do
     printf '%-30s %s\n' "$a" "$(/path/to/bin/orch $a 2>&1 | wc -c)"
   done
   ```

2. **Put the table (main, branch, difference) in the PR description**, in plain words.
3. **Wake-up text must never grow**: the short rules (`--section short`), the event rows and what `orch events` prints. These are read again and again in every run.
4. **Text read once per run** (plan, `lead run` at go, ALL_DONE) may grow only when the feature needs it. Say why, and write it as short as it can be. When text matters only in some repos, prefer printing it only when it applies.
5. **The size-budget tests in `tests/run.sh` must pass.** Never raise a budget to make a change fit without the maintainer's OK.

## Other rules

- **Full check:** run `bash tests/parallel.sh` after every change. Never run `tests/run.sh` directly: it is only the source `parallel.sh` reads. Re-check all existing features, not only the new one.
- **Version and changelog:** every PR bumps `VERSION` and `package.json` to the next free version above `main` and adds a `CHANGELOG.md` entry. A merge to main with a new version releases by itself.
- **Never push to main** and never merge a PR. Work on a branch and open a PR; the maintainer merges by hand ("Rebase and merge", so keep the branch linear, no merge commits).
- **Plain words:** changelogs, PR descriptions and lead text use simple language with a short example.
