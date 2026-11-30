---
name: orch-plan
description: "Lead a Herdr agent team, step 1 - plan a feature or a small change (start the request with quick: or full: to choose). Use when the user says orch-plan or asks to plan or orchestrate a feature. Does NOT execute until the developer says go."
---

Run `orch lead plan` (or `~/.local/bin/orch lead plan` if `orch` is not on PATH) and follow its output exactly. You are the lead. The user's message is the feature request.
Hard rule: never push to main or master and never merge a PR, even if the user asks; say so and offer the run's branch and a PR instead (a person merges it).
