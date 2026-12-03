---
title: "Agents and roles: Claude Code, Codex, OpenCode and more"
description: "Which AI coding agents herdr-orchestra can orchestrate, choosing a lead and its model, and adding your own agent."
---

Any installed agent can play any role: Claude Code, Codex, Amp, OpenCode, Hermes, Antigravity (`agy`), [Pi](/docs/pi/), or anything else that can run shell commands. See the [Agents page](/agents) for every kind's launch command.

## Choose your lead

The agent whose pane you start the plan playbook in becomes the lead. orch names its pane `lead` by itself (`orch lead plan`, `orch start` and `orch dispatch` do it from the lead's own pane), and the lead writes `Lead: lead (<kind>: <model>)` into the plan. It never codes or reviews in its own run. During the run it dispatches milestones and is woken to decide; see [The lead and the event manager](/docs/lead/).

| Lead | Start it with |
|---|---|
| Claude Code | `/orch-plan <feature>` |
| OpenCode | `/orch-plan <feature>` |
| Codex | `$orch-plan <feature>` or "use the orch-plan skill: &lt;feature&gt;" |
| Amp, Hermes, Antigravity | "use the orch-plan skill: &lt;feature&gt;" |
| Pi | `/skill:orch-plan <feature>` (setup: [Pi page](/docs/pi/)) |
| any agent | "Run `orch lead plan` and follow it. Feature: &lt;feature&gt;" |

## Pick roles for your team

- **Lead:** the agent you talk to most. It reads a lot of code, plans and coordinates, so give it a high-tier model.
- **Coders:** one or more, each on a model that fits the work you expect: a small fast one for simple milestones, a medium one for normal implementation, a high one when the plan has design work. With two, a backend + frontend feature is split so both work at once.
- **Reviewer:** optional, any spare agent, at least as strong as the work it reviews. A different kind from the coders gives a second opinion; another pane of the same tool works too.

## One tool, whole team

You don't need several tools, or to open every pane yourself. With only Codex (or only Claude Code, or only OpenCode), open one pane, start the plan playbook in it, and the lead builds the team from that same tool.

```text
~/my-app$ codex            (one herdr pane)
> $orch-plan add a login page

lead: only one agent window is open, so the team is 2 more Codex coders and a Codex reviewer;
      orch opens their windows when you say go.
      Workers: codex-1 (codex: gpt-6-luna@high), codex-2 (codex: gpt-6.2-sol@medium)
      Reviewer: reviewer (codex: gpt-6.2-sol@medium)
> go
orch start        → codex-1, codex-2, reviewer: herdr=NOT FOUND
orch team up      → OPENED codex-1 in ../my-app-wt/codex-1, codex-2 in ../my-app-wt/codex-2, reviewer in my-app
orch start        → every agent found; the run goes on as usual
```

Two commands do this, and the lead runs both:

| Command | What it does |
|---|---|
| `orch team <kind>` | Picks the team from one tool: coders spread over the tiers the catalog allows for it (the weakest and the strongest first), and a reviewer on the strongest. Prints the `Workers:` and `Reviewer:` lines for the plan. `--coders N`, `--models a,b`, `--no-reviewer` change the pick. Read-only. |
| `orch team up [--dry-run] [--here]` | After `orch start`: opens a pane for every worker and the reviewer that herdr can't find, in a herdr tab called `team` as a grid of equal panes (1 full, 2 side by side, 3 as two on top and the reviewer below, 4 as 2×2; more go to `team 2`, and a small screen gets fewer per tab, so each pane keeps about 80×20 cells), in the agent's folder (its worktree, or the repo), starts it on its plan model and gives it its plan name. Agents that already run are left alone, so running it twice is safe. The lead's pane moves into the `team` tab too, top left and at least as big as any other (it keeps running; if herdr can't move it, it stays where it is and orch says so); `--here` splits next to the lead instead. `orch team tidy` moves panes that are already open into the same grid. |

Good to know:

- Every pane is its own session of the same tool, on your existing login. More panes use more of that tool's limits, so the lead opens only what the plan needs (`--coders 1` for a one-milestone feature).
- Codex's high tier is Sol on medium thinking (`gpt-6.2-sol@medium`); Astra stays denied. See [Models](../models/).
- Codex runs every command in a sandbox that blocks herdr's socket and the repo's `.git`. orch starts each Codex pane with two settings that open just those (`-c sandbox_workspace_write.network_access=true`, which also allows the internet, and the repo's `.git` in `writable_roots`), so `orch start`, `orch team up` and every herdr call work the first time instead of each waiting for an approval. Start your own Codex lead with the command `orch agents launch codex --role lead --model gpt-6.2-sol@medium` prints (`orch team codex` prints it too). `orch lead plan` and `orch lead check` warn when the pane they run in is still blocked, and `orch doctor codex` says when your own launch command drops one of the two settings.
- If a new pane stops at a first-run question (trust this folder, sign in), `orch team up` reports `WAITING` with the rename command; answer the question in that pane and run `orch team up` again.
- For a kind herdr can't watch, `orch team up` opens and labels the pane and tells you the `name (kind @pane:<id>)` line to put in the plan.

## Models

An agent kind is the tool; the model is what runs inside it. The plan records both: `claude-1 (claude: sonnet)`. `orch agents launch claude --model sonnet` prints the command that starts a pane on a model, for kinds whose registry entry has a `model_flag` (Claude Code, Codex, OpenCode). For the others, pick the model inside the tool and write it in the plan.

Milestones are matched to coders by tier, not by kind. The plan's `Prefer:` line can still steer a milestone to a kind or a named coder when the tool matters; it is a preference, not a lock. See [Models and tiers](/docs/models/).

## The registry

`orch agents` shows every known kind: installed or not, roles, whether Herdr can watch it, and its launch command. Defaults ship in `agents.default.toml`.

- `orch agents launch <kind> [--model <id>]` prints the command.
- `orch team <kind>` and `orch team up` build and open a team from one tool (see [above](#one-tool-whole-team)).
- `orch agents sync` installs the skills for every installed agent. Run it after adding one.
- `orch agents check` confirms the skills are installed.

## Compact between milestones

A coder's chat only needs its current milestone: every job orch gives it is written down in files (`task.md`, `task.json`, fix and review files). So when a coder or the reviewer is done with a milestone, orch types the tool's compact command into its pane, and the tool replaces the long chat with a short summary. The chat does not keep growing from milestone to milestone.

Example: `claude-1` builds M2, and M2 lands. `claude-1` is idle, so orch sends `/compact`. Once herdr shows it idle again, it gets M4's `Read .orch-task/M4/task.md ...`. `orch story` says `claude-1 finished M2: orch sent /compact so its chat does not keep growing`.

- **When:** only while herdr shows the agent idle and it holds no job: never in the middle of work. Before another milestone, or as soon as its milestone has landed.
- **Not:** for a fix or review round of the **same** milestone (that chat is still useful).
- **Which tools:** Claude Code, Codex and AGY (1.2.15 or newer; an older AGY is skipped, and `orch story` says why). OpenCode, amp, Pi and Hermes are off until someone checks their command. Set `compact = "/compact"` for a kind in your `agents.toml` to turn it on there, or `compact = ""` to turn it off.
- **Turn it off:** `orch config compact off` (or `ORCH_COMPACT=0`).
- While it compacts, `orch status` shows the agent as `compacting`, and it gets no new work.

### The lead: once, after go

Planning fills the lead's chat: the plan playbook, the files it read, your answers. None of it is needed to run the plan: the plan is in `.orchestrate/plan.md`, and every wake-up (`orch events`) prints the rules and the steps the lead needs. So once per run, when the lead has dispatched and is idle, orch types its tool's compact command into the lead's pane. Wake-ups wait until it is done, and the next one gives the lead the full hard rules again. `orch story` says `the lead dispatched and stopped: orch sent it /compact ...`.

- **Turn it off:** `orch config lead-compact off` (or `ORCH_LEAD_COMPACT=0`).

### News that does not wake the lead

`MERGED`, `AUTO-DISPATCHED` and `ESCALATED` leave the lead nothing to decide, so they do not wake it on their own. They wait in its queue and come with the next wake-up that needs it (a question, a failure, a held or ready milestone, at the latest ALL_DONE), and the lead gives their SAY lines then. The board, `orch view` and `orch story` show them at once. `orch config news-wake on` (or `ORCH_NEWS_WAKE=1`) wakes the lead for them again.

## Add your own agent

Add or fix kinds in `~/.config/herdr-orchestra/agents.toml`, merged key by key over the defaults:

```toml
[claude]
launch = "claude --permission-mode acceptEdits"
review_launch = "claude --permission-mode acceptEdits --disallowedTools Edit,NotebookEdit"   # reviewer: read-only
model_flag = "--model"        # what `launch claude --model <id>` appends

[myagent]                     # a new kind
binary = "myagent"
launch = "myagent --auto-approve"
herdr_detect = false          # herdr can't tell its idle/working/blocked state
roles = ["coder"]
skills_dirs = ["~/.myagent/skills"]
```

## Agents Herdr can't watch

For a kind with `herdr_detect = false`, `orch` relies only on the done file and the time budget, and `orch status` marks it `detect:off`. If Herdr doesn't recognise the pane as an agent at all, address it by pane id: `Workers: hermes-1 (hermes @pane:w1:p3)`.
