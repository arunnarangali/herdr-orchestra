---
title: Project setup (orch-onboard)
description: How orch sets a project up for its agents before the first plan. It writes AGENTS.md and short skills about your repo, links one skill folder so every agent sees it, and notes skills that clash with a run, only after you tick each item.
---

Before the first plan in a project, orch checks what the project has for its agents: the stack, the commands, the rule files and the skills each agent can see. If something is missing, the lead offers to set it up. **Nothing is written without your tick.**

You don't have to type anything extra. `/orch-plan` does the check by itself, and the free part costs no AI. You can also start it by hand: `/orch-onboard` (Claude Code, OpenCode), `$orch-onboard` (Codex), `/skill:orch-onboard` (Pi) or "use the orch-onboard skill" (any agent).

## What happens, by project

| The project | What orch does |
|---|---|
| **No skills at all** (a new project) | The lead reads a few real files and offers a full setup: an `AGENTS.md` with your commands and up to 3 short skills about this repo |
| **Has skills, never checked** (rupee-flow with 21 skills in `.agent/skills`) | It adds no extra skills. It only lists real gaps, for example "Codex can't see your skills", "no file names your test command" or "4 skills clash with orch". With no gaps it says nothing and plans |
| **Checked or skipped before** | It says nothing and plans. If a feature needs something no skill covers, the plan can say so in one line |

## Example

```text
/orch-plan add budget alerts

Lead: I looked at rupee-flow first.
  Stack: Next.js, Supabase, Tailwind, Vitest
  Commands: npm run dev, npm test, npm run lint
  Skills: 21 in .agent/skills (AGY sees them, Codex sees none)

  What should I set up?
  [x] Add the test, lint and build commands to AGENTS.md
  [x] New skill supabase-changes: how this repo adds tables
  [x] Link .agents/skills -> .agent/skills so Codex sees your 21 skills
  [x] Tell coders to skip 4 skills that clash with orch
  Where should it go?  (•) Only for me   ( ) Share with the repo
```

You tick and choose, the lead writes the files, and then it plans your feature in the same turn.

## Only for me, or share with the repo

| Choice | What happens | Good for |
|---|---|---|
| **Only for me** | The files stay in your project folder and are hidden from git **on your machine only**, through `.git/info/exclude`. The repo's `.gitignore` is not touched. Nothing is committed and teammates never see the files | Company and team repos |
| **Share with the repo** | orch commits the files on their own branch, `orch/onboard`, pushes it and opens a PR. Your current branch and folder stay as they are, and you merge the PR | Your own projects |

In both cases every coder gets the files. Each coder works in its own folder (a git worktree), and hidden files don't show up there by themselves, so orch links them in when the coder's milestone starts.

## Your skills are never changed

- orch never edits, moves or deletes a skill or rule file you already have.
- A fact that is missing, like your test command, goes into `AGENTS.md`. If `AGENTS.md` exists, orch adds one marked block and leaves your own lines alone:

  ```markdown
  <!-- orch-onboard -->
  Tests: npm test (Vitest, test files next to the code)
  <!-- /orch-onboard -->
  ```

  In **only for me** mode, orch never changes a tracked file quietly. Those lines go to orch's own notes (`.orchestrate/onboard-notes.md`) and from there into every coder's task.
- A topic that is missing becomes a **new** short skill about this repo: real folders, real commands, one example file. orch never downloads or suggests outside skill packs.
- orch never creates a skill whose name an agent already sees, so no agent lists a skill twice. `orch onboard check` shows any skill that an agent sees twice.

## Each agent reads its own folder

| Agent | Skill folder inside the repo |
|---|---|
| Antigravity (AGY) | `.agent/skills` |
| Codex, Amp | `.agents/skills` |
| Claude Code | `.claude/skills` |
| Pi | `.pi/skills` and `.agents/skills` |
| OpenCode | `.opencode/skills`, `.claude/skills` and `.agents/skills` |

So the skills in `.agent/skills` are invisible to Codex. orch fixes that with one folder link (`.agents/skills -> .agent/skills`), not copies. You edit one copy, and both agents read it. The list is `project_skills_reads` in the [agent registry](/docs/configuration/). It comes from each tool's documentation and was not tried with every tool.

## Skills in a run

- When the lead plans, it gives each milestone the skills that fit: `Skills: supabase-changes, test-driven-development`. The coder's task file lists them under **Skills for this step**, with what each one is for.
- Some skills do orch's job: `using-git-worktrees` makes its own folder, `finishing-a-development-branch` merges or pushes, and `dispatching-parallel-agents` or `subagent-driven-development` start helper agents. In a run the coder's task says not to use them, because orch already does that. Outside orch they work as before. `orch onboard done --no-clash-note` turns this note off.
- `orch sync` warns about a `Skills:` name the repo doesn't have, or one that clashes.

## Commands

| Command | What it does |
|---|---|
| `orch onboard [--json]` | What the project has for its agents and what is missing. No AI, changes nothing |
| `orch onboard skills` | The project's skills and what each is for (the names for `Skills:`) |
| `orch onboard check` | Any skill an agent sees twice (exit 1) |
| `orch onboard link <folder> <to>` | One folder link so another agent sees the same skills |
| `orch onboard done --mode local\|shared <paths>` | Record the setup: hide the files on this machine, or commit them on `orch/onboard` with a PR |
| `orch onboard skip` | Don't offer the setup in this project again |
| `orch onboard status` | What setup did here |
| `orch lead onboard` | The lead's setup playbook (what `/orch-onboard` runs) |

Set `ORCH_ONBOARD=0` to turn the check in `orch lead plan` off. In a workspace of several repos, run the setup inside each repo.
