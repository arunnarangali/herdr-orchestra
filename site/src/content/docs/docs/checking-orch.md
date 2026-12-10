---
title: Checking orch itself
description: "Orch Sentinel checks each run against orch's own records, orch sentinel tokens shows where the tokens went, orch benchmark scores orch with real agents, and coders are picked by AI quota and free memory."
---

These tools look at orch, not at your code. None of them use AI or tokens, except `orch benchmark`, which runs real agents on purpose.

## Orch Sentinel

After every run, orch compares what it meant to do with what its own records show. For example: was each chosen skill, the profile and the `Role:` really in the coder's task file, did a milestone land without its review, did a job run on a weaker model than planned while a stronger coder was free, or are there commits on the branch orch did not make.

```
$ orch sentinel
 S1  orch        M3: skill postgres-migrations was chosen but is not in its task file  [to GitHub]
 S2  coder       M2: the result says nothing about api-style
 ok  respected   M4: the lead chose the coder (codex-2)
```

Each finding names who likely caused it: orch, the lead, a coder, the agent tool or the model. Choices people made on purpose (`orch dispatch --to`, a `Model:` lock, `orch set --force`) are never findings.

Findings orch itself caused become an issue on the herdr-orchestra repo, sent with your own `gh`. The issue holds only fixed fields (check, counts, tiers, tool kinds, orch version), never code, file names, paths, repo or branch names. `orch sentinel issue` shows the exact text first.

| Command | What it does |
|---|---|
| `orch sentinel [--json]` | list the findings of the last run |
| `orch sentinel issue [<check>]` | show exactly what would go to GitHub |
| `orch sentinel send [<check>]` | send it now |
| `orch config sentinel-reports auto\|ask\|off` | send by itself (default), only with `send`, or never |
| `orch config sentinel off` | stop the checks |

## Where the tokens went

`orch sentinel tokens` reads the finished runs in `.orchestrate/drafts/` and the current run, and lists the biggest costs. Each one has a reason from the saved data, what to change, and who should change it.

```
$ orch sentinel tokens
 1   5.9M  M2 "Big page" (12-01-login)   [who: agent]
          why: 95% of its 5.9M in was the agents' own chat read again (cached); new text was 300k
          fix: the chat grows with every step inside one milestone: a smaller milestone keeps it down
```

It never edits a skill, profile or playbook. The board's Tokens tab shows the same numbers live, with a fresh column (in minus cached).

## orch benchmark

`orch benchmark <coder>[:model] [reviewer]` runs 4 small milestones with real agents: a function, parsing with validation, a bug fix and a security check. Hidden tests, which never enter the run's repo, score how many are really correct. Next to them you get orch's own numbers: merged, first pass, fix and review rounds, tokens and time.

```
orch benchmark claude:haiku codex
orch benchmark show
```

Run it on one version and on the next. A change that saves tokens but drops a hidden test to `3/4 (wrong: M4)` is not a saving. It spends credits, so it only runs when you start it. Rows are kept in `~/.local/share/herdr-orchestra/benchmark/results.md`.

## AI quota

When `ai-usage --json` works on your computer, orch reads the quota of the account each tool is logged into before each dispatch (at most once per 5 minutes, kept in `.orchestrate/quota.json`):

- a coder whose account is ahead of pace (for example Claude at 70% of its week on day 3, or over 80% of its 5-hour window) is picked after the others;
- a coder whose quota resets within 30 minutes, with quota left, is picked first, because that quota is lost at the reset anyway;
- a milestone's last coder and its `Prefer:` still come first, and when every free coder is low the order is as before, so a run never waits for quota.

No `ai-usage`, or an error, changes nothing. `ORCH_QUOTA=0` turns it off.

## Memory and CPU

Before it starts a job, orch checks free memory and the 1-minute load, and starts only as many jobs as fit. When no coder is working, one job still starts, so a run never stops for good.

For example, with `Max parallel: 3` and 3500 MB free, one job starts now and the next when one ends. `orch ready` then shows `WAIT host busy: 3500 MB memory free ...`. `ORCH_HOST_CHECK=0` turns it off.
