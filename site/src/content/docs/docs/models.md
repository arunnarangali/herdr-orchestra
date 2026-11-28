---
title: Models and tiers
description: How the lead picks a small, medium or high-reasoning model for each milestone, and how to change the catalog.
---

Not every milestone needs the strongest model. A rename does not need deep reasoning, and a schema change should not go to the fastest, cheapest model. The lead gives every milestone a **tier**, and the run sends it to a coder whose model serves that tier.

## The three tiers

| Tier | Use it for | Examples from the default catalog |
|---|---|---|
| **small** | Classification, renames, docs, config, mechanical edits that copy an existing pattern | `haiku`, `gpt-6-luna@high`, `qwen3.6-35b-a3b` |
| **medium** | Normal implementation, tests, debugging inside one module | `sonnet`, `gpt-6.2-sol@low`, `qwen3.8-27b` |
| **high** | The lead itself, contracts and architecture, refactors across modules, auth, payments and schema, bugs nobody has diagnosed | `opus`, `gpt-6.2-sol@medium`, `deepseek-v4-pro`, `glm-5.3` |

You use the models your installed agents already reach. Nothing new has to be set up. Open-weight models are in the catalog too, for teams that run them locally or through a provider.

## Codex: one model family, thinking levels, found by asking Codex

A Codex model id can end in a thinking level: `gpt-6.2-sol@low` starts `codex --model gpt-6.2-sol -c model_reasoning_effort=low`. The same model thinking harder is a separate entry with its own tier:

| Tier | Codex choice |
|---|---|
| small | `gpt-6-luna@high`: Luna, high thinking |
| medium | `gpt-6.2-sol@low`: Sol, low thinking |
| high | `gpt-6.2-sol@medium`: Sol, medium thinking (the lead and the reviewer) |

Astra stays blocked. You don't keep this list up to date: when `codex` is installed, `orch models` asks it (`codex debug models`, at most every 6 hours) and puts the newest Luna and Sol into these levels, skipping models Codex hides or calls legacy. Example: Codex adds `gpt-6.3-sol` → `orch models` shows `gpt-6.3-sol@low` and `gpt-6.3-sol@medium`, and the next plan uses them. Which family and thinking level fills each tier is set in `[discover.codex]` in `models.default.toml`; change it in your own `models.toml`. If Codex can't be asked, the three entries above are used.

## Antigravity: found by asking agy, never written by hand

orch ships no Antigravity model ids. When `agy` is installed and signed in, `orch models` runs `agy models` (the models your own account can use, at most every 6 hours) and fills each level with the newest model of a family:

| Tier | Antigravity choice |
|---|---|
| small | newest Flash, low thinking (e.g. `gemini-3.8-flash@low`) |
| medium | newest Hydrogen, low thinking (e.g. `gemini-4-hydrogen@low`); no Hydrogen on your plan: Pro, then Flash |
| high | newest Hydrogen, high thinking (e.g. `gemini-4-hydrogen@high`); else Pro, then Flash |

The lead still picks the tier for each step, so a small step runs on Flash and a hard one on Hydrogen. `gemini-4-hydrogen@high` starts `agy --model gemini-4-hydrogen --effort high`. When Google adds a newer model, `agy models` lists it and the next plan uses it: nothing to update. Claude or GPT models that agy offers are never put in a level, but you can pick one for a step with `orch plan model`. If `agy models` fails (for example you are not signed in), agy panes start on the model agy saved last (`/model` inside agy), as before.

agy prints its list as plain lines (`gemini-3.8-flash-high` on newer versions, `Gemini 3.1 Pro (High)` on older ones); orch reads both. Change which family fills a level in `[discover.agy]` in your own `models.toml`.

## Any other agent that can list its models

The same works for any tool that prints its models, as JSON or one per line. Add a `[discover.<kind>]` table to your `models.toml` with the command and the family for each level. Example for OpenCode:

```toml
[discover.opencode]
cmd = "opencode models"
high = { family = ["sonnet"] }
```

Claude Code needs none: `haiku`, `sonnet` and `opus` always mean the newest version.

## Chosen by capability, not by name

`orch models` prints the catalog. Each model is rated 1 to 5 on:

| Rating | What it means |
|---|---|
| `reasoning` | Multi-step problem solving, debugging without a hint, weighing trade-offs |
| `coding` | Writing and fixing code that passes its checks |
| `architecture` | Design across modules, contracts between parts, large refactors |
| `instructions` | Follows the task file, the scope and the output format reliably |
| `tools` | Tool calling and long agentic sessions without getting lost |
| `planning` | Breaking a goal into steps and keeping to them |
| `speed` | 5 is the fastest and cheapest to run |
| `context_k` | Context window, in thousands of tokens |

**Reasoning sets the ceiling.** A model may serve a tier only when its reasoning rating reaches that tier's floor (3 for medium, 4 for high). Strong coding alone never makes a model high-tier.

Every entry has an `evidence` line saying where its ratings come from. `orch models show <id>` prints it. The defaults are starting points, not benchmarks run by this project.

## In the plan

Each coder carries the model its pane runs, and each milestone says what it needs and why:

```markdown
Lead: lead (claude: opus)
Workers: claude-1 (claude: sonnet), claude-2 (claude: haiku)
Reviewer: reviewer (claude: opus)

## [x] M2: Import endpoint
Tier: medium
Needs: coding, tool-use
Model why: one module, a clear contract, an existing endpoint to copy; no design decisions.
```

`Needs` can list `reasoning`, `coding`, `architecture`, `long-context`, `tool-use`, `planning` and `speed`. `Model why` is one line you can check.

`orch agents launch claude --model haiku` prints the command that starts a pane on a model.

## What happens with a tier

- **Dispatch.** A milestone goes to a free coder of its tier. If none is free, a stronger one takes it. It never goes to a weaker coder while a suitable one exists.
- **Escalation.** A milestone that runs out of fix or review rounds gets one fresh round on a coder with a stronger model, with the work so far. Only then does it fail.
- **The lead can raise it.** `orch dispatch M2 --tier high` asks for a stronger model than the plan did.
- **Checks in `orch sync`.** It warns when no coder reaches a milestone's tier, when the reviewer is weaker than the work it reviews, when the lead is not on a high-tier model, and when a model is not in the catalog.

## Models kept out of runs

The catalog's policy denies ultra-premium models: any id matching `*fable*` or `*astra*`. `orch sync` refuses a plan that names one, and `orch agents launch` will not build the command. Everything else is allowed.

```bash
orch models check fable     # DENIED
orch models check sonnet    # OK sonnet: tier medium
```

## Planned against actual

The plan says what should happen; the run records what did.

- `.orchestrate/summary.md` has a table: each milestone's planned tier, the model that really did the work, whether it was escalated, and the lead's reason.
- `orch report` adds a row per model: milestones, tries, merged, first pass, and how many it had to hand up to a stronger model.

When a model does worse than its rating, lower the rating. Nothing changes ratings for you.

## Change the catalog

Add or re-rate models in `~/.config/herdr-orchestra/models.toml`. It is merged over the defaults key by key.

```toml
[models."my-provider/qwen3.8-27b"]
kinds = ["opencode"]
tier = "medium"
reasoning = 3
coding = 4
context_k = 262
evidence = "my own runs, 2026-11"

[models.sonnet]
architecture = 4              # re-rate one field

[policy]
deny = ["*fable*", "*astra*", "opus"]   # your own list
```

A model that is not in the catalog still works. It has no tier, so it can take any milestone, and `orch sync` says so.
