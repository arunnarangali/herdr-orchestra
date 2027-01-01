---
title: "Watch a run: in your browser and inside Herdr"
description: "See every milestone, what it is for, what each agent does and what needs you, live: orch view in the browser, orch board in a Herdr pane, and agent names in Herdr's sidebar."
---

While a run goes, three views show it. None of them changes the run: they only read it.

| View | Where | Start it |
|---|---|---|
| **orch view** | your browser (and your phone, if you want) | `orch view` |
| **orch board** | any terminal, e.g. a Herdr pane or popup | `orch board` |
| **sidebar names** | Herdr's own sidebar | nothing: the event manager does it |

All three show each milestone with its id and a one-line description of what it is for (the plan's `Plain:` line, or the title when there is none), so you see *what* is being built, not only `M2`.

![orch view in the browser: the run ring, the milestone graph with descriptions, agents, the milestone that needs you, time and cost, and the timeline](/docs/orch-view.png)

## orch view (browser)

```
$ orch view
orch view: http://127.0.0.1:47231/   (Ctrl-C to stop)
```

It opens your browser. The page updates by itself the moment the run changes.

- **The run ring** on top: the five stops of a run (lead, coders, checks, reviewer, waiting for you), with how many milestones are at each.
- **The milestone graph**: one box per milestone, arrows for "needs this first", coloured by where it is. Red means it needs you.
- **Click a milestone** for its description, the question it asks, the exact command to answer it (`orch answer M6 "..."`), its steps so far and its files.
- **Changed files**: the card of the milestone you click lists the files it changed, by folder, with `+177 −0` and a letter (A added, M changed, D deleted, R renamed, U new and not added to git yet). Click a file for its diff. While a coder works on it you see its changes so far, unsaved files included, refreshed every few seconds; a landed milestone shows exactly what it added to the feature branch.
- **Agents**: every coder, the reviewer and the lead, with model, tier and what they hold.
- **Time and cost**: time so far against the lead's estimate, each milestone against its own estimate (and why one took longer), and tokens and cost per model when the agents report them.
- **Replay**: press *Replay* and drag the slider to watch the run again step by step. Works for a finished run too.
- **Alerts**: press *alerts: off* once to turn on a browser notification whenever a milestone starts to need you.

Other ways to start it:

| Command | What it does |
|---|---|
| `orch view --bg` | start it in the background; `orch view stop` stops it |
| `orch view status` | print its link |
| `orch view --port 8080` | use that port |
| `orch view --no-open` | do not open the browser |
| `orch view --lan` | also reachable from your phone on the same Wi-Fi, with a secret link (the page refuses without it). Off unless you ask. |

While it runs, `orch status` prints its link, and the lead's "needs you" lines carry a link straight to that milestone. Over SSH, `orch view` prints the `ssh -L` line to use.

On a phone the graph becomes a list ("after M1" says what each milestone waits for) and the milestone that needs you sits at the top.

## orch board (terminal)

`orch board` draws the same run as text and redraws when it changes: milestones as a tree with their descriptions, the agents, and the last events. It has four tabs, picked with keys `1` to `4`: **Milestones**, **Agents**, **Tokens** and **Skills** (this repo's skills, which milestones use each one and why, and what is missing). `↑`/`↓` pick a milestone or an agent, `Enter` on an agent (Agents or Tokens tab) opens its details: tool, model, role, skills, what it does now, its tokens in total, now and per milestone, its milestones with the time on each, and its pane. There `j` jumps to its Herdr pane and `Esc` goes back. `w` starts the browser view, `q` closes. `orch board --once` prints it one time. Tokens show in, cached, fresh and out per agent: fresh = in minus cached, what the agent read new. Cached is its own chat read again, which costs much less, so fresh is the number to watch for cost. A tool whose log has no cached number shows fresh as n/a.

**What a milestone changed.** Press `f` (or `Enter` on a milestone) to see its changed files, by folder, with `+177 −0` and a letter (A added, M changed, D deleted, R renamed, U new and not added to git yet). `Enter` on a file shows its diff in colour (`↑`/`↓` scroll, `space`/`u` page). `←`/`→` move to the next or previous milestone; `q` goes back one screen. `f` opens the milestone you picked, the picked agent's, or else the one being built.

- **Being built**: what the coder has changed in its folder so far, unsaved files included, refreshed every 2 seconds, so you can watch it work.
- **Waiting for review or a fix**: the work it handed in.
- **Landed**: exactly what it added to the feature branch (its commit).
- **Not started**: "no changes yet".

It only reads git (it never touches the coder's files, its git index or a branch), so looking can't disturb a run. `orch changes` prints the same in any terminal: `orch changes` (one line per milestone), `orch changes M2` (its files), `orch changes M2 lib/goals.ts` (one file's diff), `--json` for tools.

Open it in a Herdr split or tab, or as a popup with one key (next section).

## The board as a popup in Herdr (prefix+a)

Herdr 0.7.4 or newer. Two steps, once per machine:

```
orch view plugin link      # 1. gives Herdr the board popup
orch view plugin key       # 2. adds prefix+a to Herdr's config and makes Herdr reload it
```

Then press your Herdr prefix (default `ctrl+b`), let go, and press `a`. The board opens over your panes in the repo of the pane you were in. `q` or `Esc` closes it, and `prefix+a` opens it again.

**Why two steps.** `link` only hands Herdr the popup. Herdr takes keys from its own config file only, so without step 2 pressing `prefix+a` does nothing. `orch view plugin key` adds these lines to `~/.config/herdr/config.toml` (once; running it again changes nothing) and runs `herdr server reload-config`, so no restart is needed:

```toml
[[keys.command]]
key = "prefix+a"
type = "plugin_action"
command = "herdr-orchestra.board.open"
description = "orch run board"
```

You can add them by hand instead, then run `herdr server reload-config` (or restart Herdr). `orch view herdr-config` prints them too, with the optional sidebar rows.

**Another key.** `prefix+a` is free in Herdr's defaults. If you already use it, `orch view plugin key prefix+i` picks another letter (also free by default: `d`, `i`, `m`, `u`). Herdr keeps its own key when two clash, and `orch view plugin key` refuses a key your config already uses. `prefix+?` lists every key in use.

**Undo.** `orch view plugin unlink` removes the popup. Delete the `[[keys.command]]` lines above from `config.toml` to free the key.

### When the popup doesn't open

Go down this list. Each step shows where the problem is.

| What you see | What it means | What to do |
|---|---|---|
| `prefix+a` does nothing at all | Herdr has no key for the board | `orch view plugin key`, then press it again. `grep -n -A3 'prefix+a' ~/.config/herdr/config.toml` should show the 4 lines. In Herdr, `prefix+?` should list "orch run board". If it doesn't, another key setting uses `prefix+a`: pick another letter. |
| Still nothing | Check the popup without the key | `herdr plugin action invoke open --plugin herdr-orchestra.board`. If the board opens, only the key is wrong (row above). If it says the plugin is not found, run `orch view plugin link`. |
| You ran a herdr command in a terminal outside Herdr and saw nothing | The popup opens in the Herdr window, not in that terminal | Look at the Herdr window, or run the command in a Herdr pane. |
| Still nothing | Open the popup directly, skipping orch's open step | `herdr plugin pane open --plugin herdr-orchestra.board --entrypoint board --placement popup --cwd <your repo>`. Then `herdr plugin log list --plugin herdr-orchestra.board --limit 3` shows whether orch's open step failed, and why. |
| The popup flashes and closes | The board stopped with an error | Read `~/.local/share/herdr-orchestra/board-error.log` and `board-last-close.log`, or run `orch board` in that repo in a normal pane to see the error. |
| The popup still acts like an older orch after `orch update` | Herdr keeps the plugin folder it was given | `orch view plugin refresh` (the installer runs it for you), or `orch view plugin unlink` then `orch view plugin link`. The `v6.x.y` folder in `link`'s output is normal: Herdr stores the real folder. |
| The board opens but shows an old run, or none | It shows what `.orchestrate/state.json` holds | See the next section. |
| You use the Herdr **desktop app** (herdr-app), not Herdr in a terminal | The desktop app has no Herdr plugins and no prefix key | Use the app's own board below (`orch view app link`). |

## The board in the Herdr desktop app

The Herdr desktop app (herdr-app) has its own kind of add-on, called a mod, and its own command palette. orch ships a board mod for it:

```
orch view app link       # undo: orch view app unlink
```

Then in the app press Ctrl+Shift+P (Cmd+Shift+P on macOS) and pick **orch: run board**. The board opens in a window over your tabs, for the repo of the terminal you were in. `q` in the board, or the ✕ in its title bar, closes it. For a key, add a line to `~/.config/herdr-app/keys.json` under `"global"` (Ctrl+Shift+P shows whether a key is free):

```json
"ctrl-shift-b": "mod.open:orch-board"
```

The app runs its terminals on herdr-core (`hc`), so orch starts the board there. Every orch install updates the mod. Two things stay in Herdr in a terminal: `j` in an agent's details can't jump to its pane, and a full orch run (lead, coders, wake-ups) needs Herdr in a terminal. You can run `herdr` itself in one of the app's terminals. If the board doesn't start, the window says why. `orch board` in any app terminal works too.

## orch transfer (context handoff)

`orch transfer` lets you hand off work between any two live Herdr agents (`agy`, `pi`, `claude`, `codex`, `opencode`, `kimi`, and any other agent Herdr recognizes). It needs no external packages and works inside or outside a git repo.

**When it's useful:**
- **Hitting a usage limit or slow model:** move the active task to another agent right away without losing progress.
- **Switching tools mid-task:** e.g. let `pi` debug the issue and hand the context straight to `agy` (or Claude/Codex) to finish fixing it.
- **Long or stuck sessions:** give a fresh agent the full scrollback via a file instead of re-explaining everything or pasting thousands of raw lines.

**How it works:**
- **File-based handoff:** captures up to `--lines N` (default `2000`; press `l` in the TUI to cycle `500 → 1000 → 2000 → 5000 → 10000`) to `/tmp/orch-transfer-<pane>-<ts>.txt` and sends only a short pointer prompt with the line count so you don't waste tokens pasting raw scrollback.
- **Live 24-bit truecolor preview:** renders each agent's raw `--ansi` RGB foregrounds and backgrounds off the UI thread as you move through agents grouped by workspace.
- **Safe 2-step flow + confirm:** pick `SOURCE`, then `TARGET` (the source row is disabled so you can't send to itself), review a warning if the target is `working` or `blocked`, and add an optional note before pressing `Enter` to send. Click **`✦`** at the right end of the note box (or press `Ctrl+G`) to have the selected target agent draft an editable handoff note from the captured context.
- **Keys:** `↑`/`↓` or `j`/`k` move, `Enter` select/send, `l` cycle lines, `b`/`Esc` go back, `r` refresh, `q` quit; on confirm: `Ctrl+G` or click `✦` to draft note, `Ctrl+U` clear note, `Ctrl+V` view captured text, `Ctrl+L` cycle lines. `orch transfer --once` prints live agents once.

### Open it with a keybind (terminal Herdr)

Run these once per machine (if you already ran `orch view plugin link` for `orch board`, skip step 1):

```
orch view plugin link      # registers the board + transfer popups
orch transfer key          # adds prefix+t to ~/.config/herdr/config.toml and reloads Herdr
```

Then press your Herdr prefix (default `ctrl+b`), let go, and press `t`. Pick another key with `orch transfer key prefix+u`.

### Open it in the Herdr desktop app

Run `orch view app link` once (undo: `orch view app unlink`). In the app, press Ctrl+Shift+P (Cmd+Shift+P on macOS) and pick **orch: context transfer**.

## When the view shows an old run

The views read `.orchestrate/state.json`, which `orch sync` writes from `.orchestrate/plan.md`. orch reads that one file name only. A plan saved as `.orchestrate/csv-import.md` is never loaded, so `state.json` still holds the last run. The work in it may even get done by hand, but orch never tracks it: no milestones, no events, nothing on the board.

When no run is going, `orch view` (top bar), `orch board` and `orch status` say so in plain words: "This is the last run ... No run is going now", and, if there is a `.orchestrate/*.md` file orch does not read, "`.orchestrate/csv-import.md` is not used: orch only reads `.orchestrate/plan.md`".

So that a new plan never lands under another name:

- **`orch lead plan` clears the desk.** When `plan.md` is still the plan of a finished run (every milestone landed, nothing running, same `Branch:` as the run, not changed since), it moves the plan to `.orchestrate/archive/<date>-<branch>-plan.md` and prints `ARCHIVED ...`. The lead writes the new plan in `plan.md`. The old plan is kept, not deleted.
- **The lead is told plainly.** Every plan, quick or full, goes in `.orchestrate/plan.md`, never under another name.
- **`orch sync` stops instead of loading the old plan.** If `plan.md` is still the finished run's plan and a newer `.orchestrate/*.md` sits next to it, `orch sync` stops and says so. Keep the old plan (`mkdir -p .orchestrate/archive && mv .orchestrate/plan.md .orchestrate/archive/`), copy the new plan to `.orchestrate/plan.md`, and run `orch sync` again. While a run is still going, a newer file is only a warning, as before.

## Agent names in Herdr's sidebar

During a run the event manager tells Herdr what each agent is doing, so Herdr's normal sidebar reads like this:

```
● lead · waiting
● codex-1 · M2 building
● codex-2 · M3 fix round 1
○ codex-3 · free
● reviewer · reviewing M7 (round 1)
```

This needs no setup (Herdr 0.6.3 or newer). It is display only: Herdr still finds each agent by its real name. Only changes are sent, on a separate thread, so it never slows the run. `orch finish` gives every agent its own name back; names also fade out by themselves an hour after the last change. Set `ORCH_SIDEBAR=0` to turn it off.

For one more line per agent (its milestone's description) and a run line on the Space (`orch: 3/7 landed · 1 needs you`), add the rows that `orch view herdr-config` prints to Herdr's config (Herdr 0.7.4 or newer). `orch doctor` says which of these your Herdr supports.

## For tools: the run summary

`orch status --json` prints the run as one stable JSON summary (`"view": 1`): milestones with status, group, description, dependencies, coder, time and cost; the agents; counts; recent status changes. Both views read it; see [Files](/docs/files/) and `docs/contracts.md` in the repo.
