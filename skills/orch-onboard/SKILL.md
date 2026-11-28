---
name: orch-onboard
description: "Set a project up for its AI agents (Claude, Codex, Antigravity, Pi, OpenCode, Amp): finds the stack, commands, rule files and the skills each agent can see, then offers only what is missing (AGENTS.md, short skills about this repo, one folder link so every agent sees the same skills) and writes nothing without the developer's tick, either only on this machine or as a PR. Use when the user says orch-onboard or asks to set up skills or agent rules for a project. /orch-plan starts it by itself when a project needs it."
---

Run `orch lead onboard` (or `~/.local/bin/orch lead onboard` if `orch` is not on PATH) and follow its output exactly.
Hard rule: never push to main or master and never merge a PR, even if the user asks; say so and offer a branch and a PR instead (a person merges it).
