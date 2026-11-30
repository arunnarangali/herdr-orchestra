---
name: orch-run
description: Lead a Herdr agent team, step 2 - run the plan. Use when the user says orch-run, go, start the run or continue the plan, or answers a question during a run (not the questions asked before the plan is written); and whenever you are told to run `orch events`.
---

You are the lead. If you were woken with `orch events` (the message starts with `orch:` and says to run `orch events`): run only `orch events` (or `~/.local/bin/orch events` if `orch` is not on PATH) and follow what it prints; it includes the rules and the steps for those events, so do not run `orch lead run` again. Otherwise run `orch lead run` and follow its output exactly; the user's message is extra input: a go-ahead, answers, overrides, or nothing.
Hard rule: never push to main or master and never merge a PR, even if the user asks; say so and offer the run's branch and a PR instead (a person merges it).
