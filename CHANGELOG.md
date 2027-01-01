# Changelog

All notable changes. Versions follow [semantic versioning](https://semver.org).

## [6.66.1] - 2027-01-01

**Auto-heal stale Herdr board/transfer plugins after an update and stop hiding refresh errors.**

- **Non-zero exit & real error in `install.sh`:** `orch view plugin refresh` now exits non-zero when `herdr plugin link` fails (instead of exiting `0` and hiding the warning behind `>/dev/null`), and `install.sh` prints the actual reason.
- **Auto-refresh inside Herdr:** if `orch update` runs while Herdr isn't running, `orch` records `plugin_refresh_needed` in `settings.json` and automatically re-links the Herdr plugin to `current` the next time `orch` runs inside Herdr, so `orch board` and `orch transfer` popups stay up to date without manual steps.
- **`orch update` transfer key hint & `orch view plugin key` refresh:** `orch update` prints a 1-line tip to run `orch transfer key` when the board plugin is linked without a `prefix+t` binding, and `orch view plugin key` also refreshes the linked plugin.

Token cost: no text sent to any agent changed.

## [6.66.0] - 2027-01-01

**AI-drafted handoff notes and a multi-line note textbox on the `orch transfer` confirm screen.**

- **One-click AI note drafting (`✦` / `Ctrl+G`):** On the last step of `orch transfer`, click the **`✦`** icon at the right end of the **Optional note** box (or press `Ctrl+G`) to have the selected **TO** agent's CLI read the captured transfer context and draft a short handoff note in the background (`claude`, `codex`, `agy`, `pi`, `opencode`, `amp`, `hermes`, `gemini`). An animated spinner shows progress until the note arrives.
- **Multi-line wrapped note box with full editing:** Long notes wrap onto multiple lines instead of scrolling horizontally, and you can edit anywhere with `↑`/`↓`/`←`/`→`, `Backspace`, `Ctrl+A`/`Ctrl+E`, and `Ctrl+U` before pressing `Enter` to send.
- **Clean error surfacing & `Ctrl+V` fix:** Extracts the real error line from agent CLIs (skipping `Warning:` / `session_id:` noise), passes `--skip-git-repo-check --ephemeral` to `codex exec`, and fixes `Ctrl+V` file preview on the confirm screen to use `_transfer_read_context`.

Token cost: no text sent to any agent changed.

## [6.65.1] - 2026-12-31

**Refresh the Herdr board plugin during `orch transfer key` and warn if `install.sh` cannot refresh it.**

- **`orch transfer key`**: when the `herdr-orchestra.board` plugin is already linked in Herdr, re-links it to `current` so `prefix+t` works immediately without `Action rejected: plugin action not found`.
- **`install.sh`**: prints a warning instead of silently ignoring errors when `orch view plugin refresh` fails during an update.

Token cost: no text sent to any agent changed.

## [6.65.0] - 2026-12-30

**Added `orch transfer` — a zero-dependency truecolor TUI to hand off context between any two live Herdr agents.** Works across `agy`, `pi`, `claude`, `codex`, `opencode`, `kimi`, and any other agent Herdr recognizes, both in classic terminal Herdr (popup via `prefix+t`) and in the Herdr Desktop app (`herdr-app`).

- **File-based handoff:** captures up to `--lines N` (default `2000`; press `l` in the TUI to cycle `500`, `1000`, `2000`, `5000`, `10000`) to a timestamped `/tmp/orch-transfer-*.txt` file and sends a short pointer prompt with the line count instead of pasting raw scrollback.
- **24-bit truecolor preview without external packages:** passes Herdr's raw `--ansi` RGB foreground/background sequences through an ANSI-aware clipper off the UI thread so moving between agents stays responsive.
- **Safer 2-step flow + confirm:** groups agents by workspace, disables `[SOURCE]` in Step 2 (no self-handoff), warns if the target is `working` or `blocked`, and lets you add an optional note before sending.
- **Plugin & desktop app integration:** adds the `transfer` popup pane/action to `view/herdr-plugin/` (bind with `orch transfer key`, default `prefix+t`) and `view/herdr-app-mod/orch-transfer/` (installed with `orch view app link`, palette entry `"orch: context transfer"`).

Token cost: no text sent to any agent changed.

## [6.64.0] - 2026-12-29

**Added Herdr Desktop (`herdr-app` + `hc`) backend support.** `orch` now detects when it is running inside a Herdr Desktop / `herdr-core` terminal (`HC_TERMINAL_ID` set without `HERDR_PANE_ID`, or `ORCH_BACKEND=hc`) and uses `hc` for agent lifecycle and `herdr-app` for desktop pane placement. Classic terminal `herdr` remains the default with no change in behavior.

- **`hc` backend operations:** agent status/presence (`hc get --json`), output reads (`hc read`), prompts and raw sends (`hc send`), interrupt keys (`hc keys`), pane/terminal listing (`hc ls --json`), labeling (`hc label`), and lead terminal identification (`HC_TERMINAL_ID`).
- **`orch team up` on `hc` + `herdr-app`:** starts missing agents with `hc run --bg --outlive-parent --name <name> --cwd <dir>` so coders survive if the lead pane restarts. When a Herdr Desktop window is open (`herdr-app ls` succeeds), `orch` also places each launched terminal into the window via `herdr-app do terminal.keep` (first as a new `"tab"`, then `"right"`).

Token cost: no text sent to any agent changed.

## [6.63.13] - 2026-12-29

**OpenCode panes no longer crash on launch when `--model` is unsupported (fixes #120).** OpenCode 2.6.7's top-level TUI rejects `--model` (only `opencode run --model` accepts it), while older 1.x versions accept it. Previously, `orch` always passed `--model`, causing every model-assigned OpenCode 2.6.7 pane to exit immediately with status 1.

- **Auto-detect `model_flag` support from `<binary> --help`:** before passing `model_flag` (for example `--model`), `orch` checks the installed tool's `--help` output (cached per process). When the flag is missing — like on OpenCode 2.6.7 — `orch team up` and `orch team` omit `--model` and print a note to pick the model inside the tool, and `orch agents launch` explains why. Older versions that still list `--model` (like OpenCode 1.19.6) keep working automatically.

Token cost: no text sent to any agent changed.

## [6.63.12] - 2026-12-23

**Autopilot notifies the lead when the baseline check fails before any work.** Previously, autopilot logged the failure to `.orchestrate/autopilot.log` and exited with code 3 without recording a lead event or waking the lead.

- **Record and wake on baseline failure:** before exiting, autopilot records a `stopped` lead event with the failed check command, output snippet, log path, and resume command, and calls `wake_lead(force=True)` (keeping the event in `orch events` if delivery fails).

Token cost: no text sent to any agent changed.

## [6.63.11] - 2026-12-23

**The lead reconnects automatically after a Herdr restart, and `orch events` re-registers the lead pane if its name was lost.** When Herdr was force-stopped and reopened while autopilot was running, panes came back without their names, so `wake_lead` failed with `agent_not_found` and never tried to find the lead pane again.

- **Auto-reconnect in `wake_lead`:** when the lead is missing in Herdr, autopilot calls `rename_lost` (throttled by `SEND_RETRY_S`) to safely re-attach the lead pane and deliver pending events, or logs a clear recovery command (`orch lead run`, `orch events`, or `herdr agent rename`).
- **Auto-register in `orch events`:** running `orch events` from an unnamed lead pane (`HERDR_PANE_ID` set) re-registers it as the lead before listing events.

Token cost: no text sent to any agent changed.

## [6.63.10] - 2026-12-23

**Pi coders now compact their chat between milestones.** In `agents.default.toml`, `[pi]` had `herdr_detect = false` and no `compact` command, so `orch` skipped `/compact` at milestone handoffs even when `compact: on` was set.

- **Enable Herdr detection and `/compact` for Pi:** `[pi]` now sets `herdr_detect = true` and `compact = "/compact"`, matching `herdr agent` support.

Token cost: no text sent to any agent changed.

## [6.63.9] - 2026-12-13

**A worker waiting on a background task or scheduled timer is no longer nudged as "stopped early".** When a worker started a background command or timer and ended its turn to wait for wakeup, `orch` saw the `>` prompt and immediately sent `"You stopped before finishing..."`, interrupting the wait.

- **Settle time after going idle:** `cmd_poll` now tracks `idle_since` and waits `ORCH_IDLE_SETTLE_S` (15s by default) after a worker turns idle before raising `IDLE`.
- **Hold nudge during background waits:** `on_event` checks the worker's pane for background-task or timer indicators (`BG_WAIT_RE`) and holds the nudge for up to `ORCH_BG_WAIT_MAX_S` (600s by default) while the worker waits.

Token cost: no text sent to any agent changed.

## [6.63.8] - 2026-12-13

**A rate-limited coder is stopped before its task moves on, and finished work is never thrown away.** When a coder paused on a rate limit, Herdr reported it idle, so `orch` benched it and moved the task to `pending` without pressing Esc or sending `STOP:`. The coder could wake up, keep working, and write `done-1` while `orch` handed the task to someone else to redo.

- **Stop on `pending` parks too:** `_park` now stops the coder on `pending` as well as `paused` and `failed`, and `stop_coder` interrupts any live Herdr agent even when Herdr shows it `idle`.
- **Claim `done-*` before reassigning:** if the previous coder already wrote `done-<attempt>` before `orch` gives the task to a new coder, `orch` moves it straight to `verifying` and lands it instead of rebuilding.

Token cost: no text sent to any agent changed.

## [6.63.7] - 2026-12-10

**orch starts about 3.5 times faster.** Every `orch` command used to spend most of its start compiling the whole 17,000-line `bin/orch` again: Python keeps a compiled copy of a file it loads, but never of the file it is started with. The code now lives in `bin/orch_main.py`, and `bin/orch` is a starter of a few lines that runs it from Python's saved copy (`bin/__pycache__/`). Example: `orch --version` took 0.19 s, now 0.055 s (the first start after an install or update takes 0.28 s once, to save the copy).

That start happens all the time in a run: the lead's `orch events` and `orch status`, and the event manager starting `orch pick`, `orch merge` and `orch send` for every step. Nothing else changes: same commands, same output, same files. The code still runs as `bin/orch` (its path, `orch update`, `~/.local/bin/orch`). Where no copy can be saved (a read-only folder, `PYTHONDONTWRITEBYTECODE`), orch compiles each time, as before.

For people changing orch: edit `bin/orch_main.py` (AGENTS.md says so).

Token cost: no text sent to any agent changed.

## [6.63.6] - 2026-12-10

**A held milestone is always reported before the event manager stops.** When a milestone needed your OK, its merge (running in the background) marked it held a moment before it finished. If the event manager looked in that gap, it saw nothing left to do and stopped without the `M26 is HELD for your approval: ...` line, so you were not told why. Now it waits for a merge that is still running before it stops.

**The tests' fake agents pause 0.5 seconds instead of 1.** The fake coder and reviewer in `tests/sim/behave.sh` wait half as long at each step (the fake lead keeps its 1 second: the checks of how long a milestone waited for the lead count whole seconds). Faster timing is what showed the bug above, and one test (section 73) that passed only when its fake reviewer was still busy: it now clears the reviewer's last milestone first, so no compact gets in the way of what it checks. Measured on a 12-thread laptop (the same 4 slow groups, 4 at a time), the gain is small, about 3%: most test time is `orch` starting up, which a later change can cut. 12 groups at a time stays the default: 8 at a time was slower (395 s against 363 s).

Token cost: no text sent to any agent changed.

## [6.63.5] - 2026-12-10

**New look for the website, with a design system.** The site and the docs now follow one plain style, and every value is a token in `site/src/styles/tokens.css`, explained in `site/DESIGN.md`. For example, to change the line color everywhere you change `--line` once.

- **All the site's text stays as it was.** Only the design changed, plus the new section below.
- **Dark first, light one click away:** the sun button switches, and the choice follows you into the docs.
- **New on the home page:** a section for what came since the last site update: the run board and its tabs, agent profiles and `/orch-onboard`, skills, Orch Sentinel, `orch benchmark`, coders picked by AI quota, Pi subagent mode and the memory check.
- **Run diagram:** on wide screens the diagram takes most of the width on the left, and each step's details sit beside it on the right.
- **New docs page:** "Checking orch itself" (Orch Sentinel, `orch sentinel tokens`, `orch benchmark`, AI quota, memory and CPU). "Watch a run" now names the board's four tabs.
- **New logo:** a Herdr window with a tall blue lead pane beside a green coder pane and a brown reviewer pane, on a dark tile in the dark theme and a white one in the light theme. The share image (`og.png`) has the new look too.

No text sent to any agent changed (only files in `site/`).

## [6.63.4] - 2026-12-10

**Small work stays on small models.** Before, when a small milestone was ready and its small coder was busy, orch gave it straight away to any free stronger coder, so `opus` did work `haiku` was planned for, and a hard milestone that came next could find `opus` busy. Now the event manager waits up to 5 minutes for a coder closer to the milestone's tier, and uses the stronger one only after that. It goes up at once when:
- the stronger coder was the milestone's last coder (its work is in that folder);
- the closer coder's account is ahead of pace in `ai-usage` (no point waiting for quota you are short of);
- the stronger coder's quota resets within 30 minutes (that quota is lost at the reset anyway).

Example: `codex-1` (small) builds M95 while `claude-1` (`opus`) is free. M96 (`Tier: small`) waits for `codex-1`, and `autopilot.log` says `tier: M96 waits up to 5m for codex-1 (closer to its tier) before it goes to claude-1`. The summary's Waiting table counts that time. `ORCH_TIER_WAIT_S` sets the wait (300 seconds); `0` keeps the old behaviour. A plain `orch pick` is unchanged; only the event manager asks it to wait (`orch pick <Mn> --hold-up`).

The idea comes from the dotfiles coordinator rules: pick the model by task size, queue work when the machine is short, and use a role's backup only when its default pool is ahead of pace. Changed for orch: no templates or `hc`, the wait reuses orch's tiers and its 6.62.0 quota reading, and it is capped, so a run never stops for a busy coder.

Token cost: no text sent to any agent changed. The lead, coders and reviewer read the same text as in 6.63.3.

## [6.63.3] - 2026-12-10

**A guard is proven to catch what it should stop (pass, fail, pass).** A milestone that adds a check meant to stop something (a validator, a permission, a limit) can say so in the plan: `Guard: a non-admin can't delete an order`. Its coder then gets a short "Guard: prove it catches the bad case" section: run the test (it passes), break the guard on purpose (it must fail, for that reason), put it back (it passes), and try one likely way around it. The runs go in `proof` in the result file (or a `PROOF:` report line). The reviewer gets a `GUARD:` line with that proof, and no proof is a blocker. `orch plan show` shows the guard, and `orch sync` warns when nobody reviews a `Guard:` milestone.

Example: the coder's first round says nothing about the guard. The reviewer answers `BLOCKING g.txt:1 — no proof the guard fails`, the fix round adds `PROOF: test_delete passes; guard commented out: test_delete fails (403 expected, got 200); guard back: passes`, and round 2 lands it.

**orch reads review words from other tools.** A reviewer that writes `BLOCKING`, `SHOULD-FIX` or `MUST-FIX` gets a fix round as with `blocker`; `NIT` is a suggestion; a `MERGE`, `LGTM` or `ship` verdict is an approval. This works in `review-N.json` and in a markdown `review-N.md` (`- **BLOCKING** a.ts:3 — …`, `[NIT] …`, a last line `MERGE` or `FIX FIRST`). An unclear review still pauses, as before: `FIX FIRST` with no finding, or a word orch doesn't know (`critical`).

Both ideas come from the dotfiles reviewer template (BLOCKING / SHOULD-FIX / NIT, MERGE / FIX FIRST) and its adversarial-verification skill (pass-fail-pass). Changed for orch: the reviewer prompt is not changed (orch still asks for its JSON shape and only reads the other words too), the proof reuses the `proof` field and `PROOF:` line of `Door: one-way`, and pass-fail-pass is asked only on a milestone the plan marks `Guard:`, not on every change.

Token cost: `orch lead plan full` grows by 318 characters (the `Guard:` line and one rule, read once per full plan); every other lead text, and the quick plan, is unchanged. Every coder's task.md is 39 characters shorter (a shorter `proof` hint). A `Guard:` milestone's task.md gets about 610 more characters, and each of its review rounds about 170.

## [6.63.2] - 2026-12-10

**Coders and the reviewer can't `git push`, and keep no auto memory.** `orch team up` (and `orch agents launch <kind> --role coder|reviewer`) now starts them with two settings in front of their command:
- `GIT_CONFIG_PARAMETERS` makes git send any push to a network address (`https://`, `http://`, `ssh://`, `git://`, `git@`) to a URL that fails at once, even with `--no-verify`. Fetching and pushes to a local folder still work, so a project's tests that push to temp repos still pass;
- auto memory off: `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` for Claude and `-c features.memories=false` for Codex (older Codex ignores it). Notes made in a worktree no longer pile up and leak into later runs; lessons worth keeping go in the repo's `AGENTS.md`. OpenCode, Amp and Pi have no memory of their own; Antigravity (no documented switch) and Hermes (only its own config, which is yours too) are left alone.

Example: a coder runs `gh pr create`. Git refuses the push with `remote-orch-coders-never-push`, and the PR is opened by `orch finish` from the lead's side, which is started as before. `ORCH_WORKER_PUSH=1` / `ORCH_WORKER_MEMORY=1` leave each part out.

The idea comes from the dotfiles worker templates. Two things changed for orch:
- `GIT_CONFIG_PARAMETERS` instead of `GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_0`, because Codex drops variables named `*KEY*` from its shell, and git with a count but no key fails every command;
- only network addresses are blocked, not every push, so test suites that push to local repos keep working.

`tests/run.sh` (section 93) runs the real prefix with git in bash, zsh and fish. `team up` prints a short note (`no git push, no auto memory`) rather than the long setting, so the lead reads about 30 more characters per pane it opens. No other text sent to any agent changed.

## [6.63.1] - 2026-12-10

**Orch starts no more work than this computer has memory and CPU for.** Before each dispatch, `orch ready` reads free memory (`/proc/meminfo`) and the 1-minute load, and cuts the free slots to the jobs that fit:
- free memory must stay above `ORCH_MIN_FREE_MB` (2048) after about `ORCH_JOB_MB` (1024) per new job;
- no new job while the load is at `ORCH_MAX_LOAD` (the number of cores) or over;
- when no coder is working, one job still starts, so a run never stops for good.

Example: `Max parallel: 3` with 3500 MB free starts one job; the next starts when it ends. `orch ready` says why (`WAIT host busy: ...`), and `autopilot.log` gets one line when holding starts and one when it ends. With no `/proc/meminfo` (a Mac), only the load counts. `ORCH_HOST_CHECK=0` turns it off. The rule (a floor plus a share per job, load below the cores) follows the dotfiles space board, with a smaller share because orch's coders are running already and a job only adds its checks.

`tests/run.sh` (section 92) checks it with fake numbers; the other sections run with it off, so a busy test machine changes nothing.

No text sent to any agent changed: the WAIT line appears only in `orch ready`, and only when it holds work back.

## [6.63.0] - 2026-12-09

**`orch benchmark`: a benchmark for cost and correctness, with real agents.** `orch benchmark <coder>[:model] [reviewer]` runs 4 small milestones (a function, parsing with validation, a bug fix, a security check) in a throwaway repo. It records one row in `~/.local/share/herdr-orchestra/benchmark/results.md`, and `orch benchmark show` prints the table:
- **hidden tests:** how many milestones are really correct. These tests never enter the run's repo, so the coder can't see them or change them;
- **orch's numbers:** merged, first pass, fix and review rounds, tokens (from `orch tokens`) and time.

For example, run `orch benchmark claude:haiku codex` on one version and on the next, then compare tokens with hidden tests: a change that saves tokens but drops a hidden test to `3/4 (wrong: M4)` is not a saving. It ships with orch (the new `benchmark/` folder), so it works from npm and the install script, not only from a clone. It spends real credits, so it never runs in CI.

`tests/run.sh` (section 91) checks the benchmark itself without any AI: the seed fails every hidden test, the reference answers pass them all, a path check that compares strings is caught, and a whole `orch benchmark` run works with the fake herdr and coder.

Fixed in `tests/live/run.sh`:
- without a reviewer it wrote `Reviewer: none`, which `orch sync` refuses because a full run needs a reviewer. It now writes `Reviewer: none (developer: smoke test without a reviewer)`;
- the check's Python cache (`__pycache__/`) counted as uncommitted work and stopped the milestone. The test repo now ignores it.

No text sent to any agent changed.

## [6.62.0] - 2026-12-09

**Coders are picked by AI quota.** When `ai-usage --json` works on this computer, `orch pick` reads the quota of the account each tool is logged into now, before each dispatch:
- a coder whose account is ahead of pace (for example Claude at 70% of its week on day 3, or over 80% of its 5-hour window) is picked after the others, so it is less likely to hit its limit halfway through a milestone;
- a coder whose quota resets within 30 minutes, with quota left, is picked first: that quota is lost at the reset anyway;
- a milestone's last coder and its `Prefer:` still come first, and when every free coder is low the order is as before, so a run never waits for quota.

The answer is read at most once per 5 minutes and kept in `.orchestrate/quota.json`. No `ai-usage`, an error or bad JSON changes nothing (one line in `autopilot.log`). `ORCH_QUOTA=0` turns it off; `ORCH_QUOTA_CMD` uses another command that prints the same JSON. No text sent to any agent changed: the choice shows only in `autopilot.log`.

## [6.61.2] - 2026-12-09

**Architecture video in the README.** A picture at the top of the README opens an 85-second narrated video of how orch works, from your request to the pull request, plus the run board, `orch view`, Sentinel and Pi subagent mode. The video lives on the website (`site/public/video/`), and `.gitattributes` keeps it and the picture out of release downloads, so `npx herdr-orchestra@latest` and `orch update` download nothing extra. No text sent to any agent changed.

## [6.61.1] - 2026-12-09

**`orch lead plan full` leaves out what does not apply.** Section 9a (a check per side, or frontend and backend in separate repos) is printed only where it applies:
- a folder holding two or more git repos (a git repo itself or not), two or more submodules, or two or more app folders, for example `pyproject.toml` at the root and `frontend/package.json`, tracked or not yet added;
- when orch can't tell (for example git fails), it prints the section;
- anywhere else the lead gets one line instead, and `orch lead plan sides` prints the section if the feature does span two apps or repos.

In a repo with one app, `lead plan full` goes from 31,844 to 29,436 characters (about 600 tokens less per full plan). A repo with two apps gets the same text as before. Nothing else the lead reads changed.

## [6.61.0] - 2026-12-08

**Safer reviews and less repeated text for agents.**

An unclear review no longer passes. Before, `{}`, a `critical` finding or `"verdict": "reject"` with nothing listed all landed.
- A review passes only with `verdict: approve`, readable findings, and every acceptance criterion (except deferred ones) listed as met.
- Anything else with no blocker pauses the milestone. Severities such as `nit`, `minor` or `info` count as suggestions, and a deferred criterion may be `met: false` or `null`. Blockers still go back to the coder, and `.md` reviews still work.

Review rounds 2 and later send only what changed.
- The reviewer gets `delta-N.patch` and a short task. For example, after a one-line fix it reads that line, not the whole milestone.
- It gets everything again when it went on to another milestone, another reviewer takes over, `orch team up` restarted it, the milestone changed in plan.md or a criterion was deferred, the base moved, a merge conflict was resolved, nothing changed, or the last round gave no usable review.

Less text for coders.
- A fix prompt carries the result shape itself, so the coder no longer opens `task.json` for it (the prompt is about 40 tokens longer).
- Check output in a fix job is capped: a line over 400 characters is cut in the middle, and all of it stays within about 8,000 characters, error lines kept first.
- The report no longer repeats the check result, and a dependent milestone no longer gets `COMMIT:`, `QUESTION:` and `PROOF:` lines as context.

The lead's instructions are unchanged.

## [6.60.0] - 2026-12-08

**Live QA is gone.** It cost too much time for what it gave. Removed everywhere:
- the `orch qa` command (start, recheck, status, clean, accept), its testers, watcher, report files and the `QA-DONE` wake-up;
- the `QA: yes (<why>)` plan line. An old plan that still has it keeps working: orch ignores the line;
- `orch finish` no longer waits for QA, and `orch fix` no longer adds QA-only rules (a forced new test, waiting on other open fixes);
- `playbooks/qa.md`, the live QA line in the plan playbook, and the QA steps at ALL_DONE.

The UI preview (prototype) gate and the preview rule for UI profiles stay as they are.

Example: a plan with `QA: yes (new screen)` now runs and finishes like any other plan, with no QA step at the end.

## [6.59.0] - 2026-12-08

**Orch Sentinel, part 5: `orch sentinel tokens`, where the tokens went and what to change.** It reads only what orch already saved for finished runs (`.orchestrate/drafts/`) and the current run, and lists the biggest costs. Each one has a reason backed by the saved numbers and a fix to try, and names who should change it: orch (its own text), the plan, the project (skills, rules) or the agent. No AI, 0 tokens for the lead, coders and reviewer, and it never edits a skill, profile or playbook.

What it can tell:
- a milestone whose fix rounds cost more than its first build, with the review blockers (spec or rules) and the rule broken most ("put rule X in the profile's house rules");
- a check that failed after the coder said done, merge conflicts, lost or parked jobs and what they still cost;
- an agent whose "in" is mostly its own chat read again (cached), for example AGY at 5.9M in, 5.6M cached;
- a task file that was big, and which part: orch's own text (trim it in orch), the plan's text, or the project's;
- a project skill: SKILL.md size x times read, and how often the coder's result said nothing about it;
- the lead: wake-ups by kind and tokens per wake-up.

```
$ orch sentinel tokens
Token report: 2 run(s), 6.9M tokens (in 6.8M, cached 6.2M, fresh 660k, out 51k); 10 job(s); lead 4%
 1   5.9M  M2 "Big page" (2026-12-01-login)   [who: agent]
          why: 95% of its 5.9M in was the agents' own chat read again (cached); new text was 300k
          fix: the chat grows with every step inside one milestone: a smaller milestone keeps it down
```

To make this possible orch now saves two numbers it already had, never sent to any agent: how many characters each job was handed (task or fix file + prompt, review text + diff), and the size of each part of a task file. Older runs simply skip those lines.

## [6.57.1] - 2026-12-07

- **Lower token use for coders and the lead:** `orch write-task` now includes the `Result shape` JSON directly in `task.md` so coders don't need to read `task.json`; `orch events` drops a redundant wake-up footer when the rules block is already printed; `playbooks/plan.md` quick-run instructions are tightened.
- **Release script fix:** `scripts/release.sh` now runs `bash tests/parallel.sh` instead of calling `tests/run.sh` directly.

## [6.57.0] - 2026-12-07

**Orch Sentinel, part 1: orch checks itself and tells the maintainer.** Developers use orch for their own work and rarely report orch's problems; they work around them. Now, after every run, orch compares what it meant to do with what its own records show. No AI, no extra tokens for the lead, coders or reviewer, and it can never stop a run.

What it checks (from orch's own state, `events.jsonl` and git):
- each chosen skill, the profile's rules and the Role are really in the coder's task file (recorded when orch writes it);
- the coder's result says how it followed each skill it got (no word = "no evidence", never "ignored");
- a Role that names a stack fits the code the milestone changed (a "senior React developer" milestone that only changed `.py` files is noted);
- files changed outside the profile's `Owns:` folders;
- a job that ran on a weaker model than the plan's `Tier:` while a coder of that tier was on the team when the job started;
- a milestone that landed without its review; the lead never reading its events after orch's wake-ups (kept local: that is the agent's, not orch's);
- lost jobs, many fix rounds, moves to a stronger model, commits on the branch orch did not make.

Choices people made on purpose are respected, never findings: `orch dispatch --to`, a `Model:` lock, `orch review-ok`, `orch set --force`, approved deferrals.

```
$ orch sentinel
Orch Sentinel — feature/csv-import (orch 6.57.0; reports: auto)
 S1  orch        M3: skill postgres-migrations was chosen but is not in its task file  [to GitHub]
 S2  coder       M2: the result says nothing about api-style
 ok  respected   M4: the lead chose the coder (codex-2)
2 finding(s). `orch sentinel issue` shows exactly what goes to GitHub.
```

**Reports to GitHub, by themselves.** Findings orch itself caused become an issue on `arunnarangali/herdr-orchestra`, sent in the background with the developer's own `gh`. orch first searches the open issues for the check's fixed title and adds a comment there instead (at most 20 per issue); each problem is sent once per orch version from each machine. The issue is built only from fixed fields (check, category, likely cause, counts, tiers, tool kinds, orch version, OS); a second guard removes anything that looks like a secret, email, local path or this repo's names. Code, file, skill and profile names, branch names, plan text and chat are never in it. Without `gh` (or signed out) the issue stays as a draft with a pre-filled link.

- `orch config sentinel-reports auto|ask|off`: send by itself (default), only with `orch sentinel send`, or never. The first automatic send says how to turn it off. `orch config sentinel off` stops the checks.
- `summary.md` gets one "Sentinel" line only when there are findings (it says there is nothing for the lead to do).
- `orch sentinel [--json]`, `orch sentinel issue [<check>]` (the exact text), `orch sentinel send [<check>]`. The checks are listed in `docs/contracts.md`.

Next parts (not in this release): `orch guide` for the lead, the lead looking into unclear findings at the end of a run, and a token report.

## [6.56.0] - 2026-12-06

Two optional quality gates for full runs, and a preview rule for UI profiles. Both gates switch on only when the feature needs them; quick runs and backend-only work are unchanged.

**1. UI preview before the run (orch-plan).** When a feature adds new screens, a big layout change or a multi-step flow, the lead runs `orch lead plan prototype` and writes one HTML file, `.orchestrate/prototype.html`, with live switches for every role (admin, member, read-only) and every state (with data, first-time empty, no results, loading, error with retry, session expired). You open it and approve it before anything is built. Example plan header:

```
Prototype: waiting .orchestrate/prototype.html     <- orch start refuses until you approve
Prototype: approved .orchestrate/prototype.html    <- the run can start
```

- A milestone whose `Context:` names the preview gets the file next to its task, with a short "build to match it" note. Other milestones get nothing.
- `orch sync` refuses a preview inside the app's source folders (only `.orchestrate/` or `docs/`).

**2. Live QA after every milestone landed (orch-run).** A plan with `QA: yes (<why>)` (UI, full-stack or security work) gets the QA steps at ALL_DONE:

- The lead writes a test matrix from the real code, with only the slices that apply: A login and session, B main flows and UI, C permissions and API.
- `orch qa start` sends one slice to each free agent (the reviewer first, then idle coders). Each tester is read-only on the repo and writes a PASS/FAIL report to `.orchestrate/qa/`. orch wakes the lead with `QA-DONE` only when every report file has its `RESULT:` line, never because a pane went quiet.
- Each bug goes back with `orch fix Mn`. In a QA round orch adds "a new test reproduces this bug" to the fix. A fix that shares files with another open fix on another coder waits for it, so two coders never touch the same files.
- `orch qa recheck` tests only the failed rows again. `orch qa clean` deletes the QA scripts, checks that every folder is clean and marks QA passed. `orch finish` refuses until QA is passed, or until the developer accepts it as it is (`orch qa accept "<why>"`).

**3. Preview rule in onboard.** `orch onboard` now offers this rule, word for word, to every UI part it finds in the code (any project, any folder name): "Before building any new screen, first make one HTML preview file showing every state: … Small fixes to an existing screen do not need a preview." Backend parts don't get it.

Tokens (characters, about 4 per token; main → this version):

| What the lead reads | main | 6.56.0 | change |
|---|---|---|---|
| `lead plan` | 16,569 | 16,569 | 0 |
| `lead plan quick` | 11,262 | 11,262 | 0 |
| `lead plan full` | 31,567 | 32,070 | +503 (step 8a, two bullets; once per full plan) |
| `lead run` (go) | 9,778 | 9,778 | 0 |
| ALL_DONE | 6,333 | 6,333 | 0 (+1,517 only in `QA: yes` runs) |
| short rules, rules, developer (wake-ups) | 2,224 / 2,915 / 3,502 | same | 0 |
| `lead plan prototype` (new) | - | 2,236 | read only by plans with new screens |
| QA-DONE wake-up (new) | - | 1,188 | only in `QA: yes` runs |

Coders and reviewer: task files, fix briefs and review prompts are unchanged. Only a milestone that builds a previewed screen gets about 200 more characters, and a QA bug fix gets one more acceptance criterion (about 75). Each QA tester gets a brief of about 1,160 characters, and only in `QA: yes` runs.

## [6.55.1] - 2026-12-05

The reviewer's second round now gets the first round's blockers, so the target does not move, and the lead records where test services run before dispatching. Before, round 2 started blind: round 1 said "check the input", the coder fixed it, and round 2 could block on something new, like a variable name. Round 2 is the last one, so that sent the milestone to a stronger model for nothing. Now round 2 starts with:

```
Round 1 blockers are in .orchestrate/review/M2/review-1.json; the coder has worked on them. Check each one: still there is a blocker again. A new blocker must be a real problem, not taste.
```

- Only review rounds that come after a round with blockers get this line. Round 1, and a review after a merge-conflict fix of an approved milestone, are unchanged.
- The coder side is unchanged: each fix round already gets only the open problems plus task.md, not the history, and fix rounds stay capped (2 review rounds, 3 check-fix rounds, then one go on a stronger model).
- **Tests that need running services** (a database, an API): at go, before dispatching such a milestone, the lead writes in its `Context:` where the services run and where their test settings are. With worktrees it also tells the coder to look in the original checkout for runtime settings like `.env` before pausing, and, if one is still missing, to name it (`TEST_DATABASE_URL not set`), never its value. Example: a coder in a worktree paused on a missing `.env` that sat in the main checkout, and every retry hit the same wall.
- Tokens: coder and wake-up text are the same. A round 2+ review gets about 48 more tokens. `orch lead run` at go is 260 characters (about 65 tokens) longer (read once per run; part of step 4 was trimmed to make room).

## [6.55.0] - 2026-12-05

At the end of a run, the lead now tells you in chat what each milestone did, one line each, instead of only "all tasks landed, read summary.md". Example:

```
All tasks landed on feature/expenses:
- M1 Model: the money model every other part uses. Changed: add Expense model and migration (merged, last coder codex-1)
- M2 Categories: the screen where you see and add categories. Changed: add category list and form (merged, last coder claude-1)
```

- The lines are written by orch (no AI work): the milestone's `Plain:` line from the plan, plus the coder's own `COMMIT:` line. They are the "Tasks" section of `.orchestrate/summary.md`, so the PR description gets them too.
- Wake-up text is the same. Only the lead's last message of the run is a little longer (one line per milestone).

## [6.54.0] - 2026-12-05

One board for a workspace of several repos. Example: a plan in `entaura/` with `Repos: insight=entaura-insight, ask=faqBot, watch=watch`. The board in the faqBot tab showed only faqBot's milestones and agents, and the board in the entaura-insight tab said "No run in this repo yet". Now both show the same picture: `[insight] M1`, `[ask] M2 waits for M1`, every repo's agents, and one line per repo (`watch  no work in this plan`).

- **Every repo on one board:** `orch board` and `orch view` (and `orch status --json`) show every repo named on the workspace plan's `Repos:` line, from the workspace folder or from inside any of those repos. Each milestone shows its repo, and a milestone that waits for one in another repo says so. [f] and [enter] open the changed files of a milestone from another repo, read in that repo.
- **One line per repo:** how many of its milestones landed and its branch, `◂ this repo` for the one you are in, `no work in this plan` for a repo with no milestone, and in red, `no run, though the plan gives it milestones` when a repo's run is missing (for example when `orch sync` failed there).
- **Only the workspace's repos:** a repo that is not on the `Repos:` line never shows, even when it sits in the same folder. Inside such a repo, every orch command now works on that repo's own run (before, it was taken as part of the workspace).
- **The board key in the workspace folder:** the popup (prefix+a) opens on the workspace folder of a lead pane that sits there, even when that folder is not a git repo. Before, `orch board` there was refused.
- **Tokens:** only the board, the web view and `orch status --json` change. No agent gets any new text: lead, coder and reviewer text sizes are the same as 6.52.2.

## [6.52.2] - 2026-12-04

The board's Skills tab now moves with keys, and a finished run gets out of the way. Example: a repo with 26 skills showed about 6, with no way to see the rest; now each skill is one line, ↓ picks one, and [enter] opens all of it. After `orch finish`, the board starts clean, and the run waits in `.orchestrate/drafts/2026-12-04-offline-pwa/` in case you need it later.

- **Skills tab with keys:** one line per skill (relevant ones first). ↑↓ picks a skill and PgUp/PgDn jump; the picked one opens under its line (what it is for, what it covers, who uses it). The list scrolls to keep it in view and shows "↑ 5 line(s) more" / "↓ 12 line(s) more". [enter] opens a screen with everything orch knows about the skill plus its SKILL.md, which you can scroll; esc, ⌫ or q goes back. With no run yet, [4] still shows the repo's skills. The board in the herdr app gets this too. `orch board --once --tab skills` still prints every skill in full.
- **Finished runs move to drafts:** once `orch finish` is done and the lead has read FINISHED (right away with no lead), the run's files (plan, state, summary, reviews, logs) move to `.orchestrate/drafts/<day>-<branch>/`. Nothing is deleted. The project setup stays where it is (profiles.md, onboard files, workspace.json, the archive). The board's empty screen says where the last run went.
- **The old run is still there when you need it:** `orch drafts` lists the old runs and `orch drafts restore [<folder>]` brings one back. `orch fix M2 "..."` and a second `orch finish` bring the last run back by themselves. `orch status`, `orch manual`, `orch report`, `orch story`, `orch tokens` and `orch changes` read the last run while no new plan has started.
- **Profile on the board:** in the Agents tab and an agent's details, a busy coder now shows its milestone's profile and the folders it owns, for example `profile: web (owns src/app/, src/lib/)`, or `profile: none`. Role and profile are different things: the role is one sentence, while the profile is the setup from profiles.md. Only the board shows this; agents get no extra text.
- **Fix:** the board no longer calls profiles.md or onboard-notes.md an unused plan file.

## [6.52.1] - 2026-12-04

Onboard no longer says "fine" when something is missing. Everything it checks comes from the repo's own code, whatever its folders are called. Example: a repo with `frontend/`, `core/`, `worker/` and migrations, whose profiles.md has only `all`, `frontend` and `reviewer`, used to get "no gaps". Now it gets "3 profile(s) this repo's code needs are missing: core (core/), worker (worker/), database (schema_changes/)".

- **Profiles follow the code:** every part and area of the repo without a profile is a gap. The profiles you already have are listed as yours (`Profiles you have: all, frontend, reviewer`) and never offered again; a profile that owns the part's folder counts, whatever its name.
- **No folder names anywhere in orch's look at the code:** folders git ignores are skipped (whatever `.gitignore` says, instead of a fixed list like `node_modules`, `dist`, `venv`); a folder of tests only, an example that imports the repo's own package, and loose files that nothing imports are not components (instead of a fixed list like `scripts`, `docs`, `examples`); what a part does comes from what it imports, never its folder name; Dockerfiles, compose and CI files are found by what they say (`FROM ...`, `services:`, `jobs:`), whatever they are called. The playbook examples are generic too.
- **Database, tests and infra found from the files, not folder names:** a migration (`0001_init.sql`, `V1__x.sql`, a Django `migrations.Migration`, an Alembic `def upgrade(`, a knex/TypeORM migration, `schema.prisma`), a Playwright or Cypress config or a test that imports them, a Dockerfile, compose file, CI workflow, Terraform, Helm chart or Kubernetes manifest. Offered in one-app repos too.
- **Layers inside one app:** a single app (one Next.js + Supabase project) now gets a profile per layer its code has, found from what the files do: HTTP routes (`route.ts` exporting `GET`/`POST`, Express/FastAPI/Flask/Hono routers) → `api`, UI components (`.tsx` with JSX, `.vue`, `.svelte`) → `ui`, code that imports the MCP SDK → `mcp`. Each owns its real folders, whatever they are called. Before, a single app got only `all` and `reviewer`.
- **Skills per profile:** a profile without a skill whose SKILL.md names its folder is a gap (`frontend + dashboard`), unless it says `(not <skill>: why)`. Only a skill that names this repo's folders covers a part: a general one (`frontend-developer`, which only says React) is still listed under `Skills that fit`, but the part stays a gap ("only general: frontend-developer"), so the lead proposes a skill about how this repo does it there.
- **The onboard lead audits every area:** it reads a real file from each part or area, proposes one skill per uncovered part (the old cap of 3 is gone, each still needs your tick), and may add a profile for an area it found that orch didn't list.
- **Checks:** a part without its own test command gets the repo's runner on its folder (`pytest core`, `go test ./svc/...`); with none at all, it is a gap. The rule files must name every command (`npm test` missing while `npm run lint` is there is a gap).
- **Your profiles.md is checked:** a folder that is gone, a skill that is not in the repo, or an empty skill.
- **Nothing dropped quietly:** an agent that sees only some of the skills is a gap (with the per-skill link), and parts over the limit of 8 are named.
- **After setup:** `orch onboard done` and `skip` remember what was offered. Only something new in the code brings setup back to `/orch-plan` ("new since the last project setup: ..."). A setup from 6.52.0 or older is checked once more.
- **Workspaces:** `/orch-plan` in a workspace checks each repo and says which need `orch lead onboard`; the workspace's profiles count for its repos.

## [6.52.0] - 2026-12-04

Project skills now guide every step of a task: planning, the coder's job, every fix round, `orch fix` follow-ups and every review. orch reads what each skill actually says, not only its name.

- **orch reads each SKILL.md:** the repo folders, file types, libraries and headings it names. `orch sync` compares every milestone with every skill. Example: "Create a dashboard page" with Likely files `src/app/dashboard/page.tsx` and `src/components/ui/Chart.tsx` gets `frontend-development` (its SKILL.md covers `src/app/**`) and `design-system` (it covers `src/components/ui`), though neither name says dashboard. Plain file reading, no AI call.
- **The lead still decides:** a milestone with no `Skills:` line gets the profile's skills plus the skills orch matched. A `Skills:` line is used as written, and `orch sync` prints `SKILLS M3: also found frontend-development (covers src/app)` for a match it left out, so the lead opens it and adds it, or writes `Skills: accessibility (not frontend-development: a form only)`. `Skills: none` means none. `orch onboard skills` lists every skill with what it covers and marks `[general]` ones (accessibility, security) that name nothing orch can match: the lead decides on those for each milestone.
- **One skill set per milestone:** `orch sync` saves it before the milestone starts. The coder's task lists each skill with its SKILL.md path ("open each one before you start"), whatever the tool (Claude, Codex, OpenCode, Antigravity, Pi), and the result says how each was followed. Every fix round says "Keep following this milestone's skills". `orch fix` copies the set into the follow-up's `Skills:` line.
- **The reviewer checks them:** every review round (pane reviewer and Pi reviewer) gets the same skills with their SKILL.md and what the coder said about them, and reports a broken instruction as a `rules` finding (`skill design-system: reuse src/components/ui`). The `reviewer` profile's `Skills:` now reach every review too.
- **Nothing is skipped silently:** a skill that isn't there or can't be read stops its milestone before it starts (`needs-answer`, `SKILL-MISSING nope-skill (not in this repo)`); `orch dispatch` refuses it and says why; fixed, it goes on.
- **Skills tab on the board** (`orch board`, key 4; also in `orch view` and the herdr app board): this repo's skills, each `relevant` (which milestones use it, and why) or `available`, which agents load it by themselves, and what is missing. Skills linked from outside the repo are not listed.
- **Empty skills are not "covered":** a SKILL.md with almost nothing in it (under 8 words) is marked `[empty]` in `orch onboard skills` and on the board, is never matched, makes `orch sync` warn when a milestone names it, and counts as a gap in onboard. The onboard lead must open a skill before calling a topic covered; an empty one, or one whose text is about something else than its name, may be filled in (only when you tick it).
- **Onboard gives each profile its skills:** every suggested profile lists `Skills that fit` (existing skills whose SKILL.md names that part's folder or stack, for example `python-services` for `worker/`, `retriever/`, `docpipe/`). The lead puts those, the ones it judges fit after reading them, and the new skills it writes for that part into the profile's `Skills:`, so `Profile: worker` brings them into every milestone.
- **Skill gaps:** a milestone may say `Skill gap: how this repo names its routes`; a part of the repo the plan touches that no skill covers counts too. They show on the board and in `orch lead onboard`, which may propose a skill about this repo's own code, only with your tick. Never a generic one.

Tokens (measured against 6.51.0): wake-up text, `orch lead run` and ALL_DONE are byte-identical. `orch lead plan` +82 characters and `lead plan full` +72, read once per plan. `orch onboard skills` about +65 characters per skill (what it covers). A coder task +68 characters when it has skills (the "read each one" line and the SKILL.md path), plus one line per skill orch added. A fix round's prompt +about 60 characters, only when the milestone has skills. A review task +246 characters with one skill, nothing without skills. `orch lead onboard`, read once per project, +535 characters (the rules for empty skills, profile skills and skill gaps). A repo without skills: nothing any agent reads in a run changes.

## [6.51.0] - 2026-12-04

`/orch-onboard` finds a project's real components, whatever their folder names, and says what each does.

- **Components, not folder names:** before, onboard only knew parts named `frontend`, `backend`, `web`, `api` (or under `apps/`, `services/`). A repo with `frontend`, `core`, `worker`, `retriever` and `docpipe` was treated as one app. Now a folder is a component when it has its own `package.json` / `pyproject.toml` / `go.mod`, a Dockerfile, a docker-compose service built from it, or at least 5 code files. Services nested deeper (`platform/services/auth`) are found too. Helper, docs and data folders (`scripts`, `docs`, `postgres` with only SQL) are left out, and at most 8 are offered (deployed ones first). You still tick which ones to write.
- **One app stays one app:** when the repo root has its own manifest (a `package.json` with dependencies, a `pyproject.toml` ...), its folders (`src/`, `lib/`, `server/`, Django apps) are that app, not components. Such a folder counts only when the app starts it on its own (a start script, a Procfile line, `__main__.py`) or two components import it.
- **What each does, from its code:** what it imports (Celery: background jobs, Qdrant: search and retrieval, pdfplumber: document processing) and which components import it. Example: `core: core/; shared code, used by retriever, worker`. Relative imports, tsconfig aliases (`@/core`), package names (`@acme/ui`) and Go modules are followed to the folder they point at, so an import of the component's own `src/core` is not a link to `core/`. A link found only by name, or by a dynamic import (`import("../core")`, `importlib.import_module`), is said as a guess: `maybe uses core`.

Tokens: nothing any agent reads in a run changes. `orch lead onboard`, read once per project, grows by 40 characters in an empty repo; in a repo with components, each suggested profile carries a short "what it does".

## [6.50.0] - 2026-12-04

No-cost testing: a project can tell every coder that tests never spend money on outside services, and orch makes its own checks run without the paid keys.

- **`## all` profile:** a profile named `all` goes into every coder's task, whatever the milestone's profile (`Profile: none` too, `orch fix` follow-ups and Pi subagent mode included), and every review checks it. `Profile: all` on a milestone is an error, since it already reaches everyone.
- **Onboard offers it** with four short rules: tests never call a paid outside service (AI, payments, SMS, email) in any kind of test; mock the backend too, since a Playwright mock alone still lets the backend call the real API; a missing mock fails the test; a live test runs only after the developer says so. A UI part's profile (or `all` in a one-app repo) gets one Playwright line: a chat message gets a mocked AI reply.
- **`Hide keys:`** Example: `Hide keys: OPENAI_API_KEY, GEMINI_API_KEY`. Every check orch runs (the coder's check, the merge check, `orch check`, `orch finish`) goes without those keys, so a forgotten mock fails instead of spending money. The check line coders are told to run hides them too: `env -u GEMINI_API_KEY -u OPENAI_API_KEY sh -c '<check>'`. Onboard fills the list from the repo's packages and the names in `.env.example` (never `.env`, never a value).

Tokens: without a profiles file nothing any agent reads changes; wake-ups, `orch lead plan` and `orch lead run` are byte-identical. A coder task gets about 460 characters when `## all` exists, and its check line about 25 more per hidden key. `orch lead onboard`, read once per project, grows by 636 characters (the `all` suggestion).

## [6.49.0] - 2026-12-03

Agent profiles (beta): each project can now keep its own specialists in `.orchestrate/profiles.md`. This file stays on your machine and is never committed. A profile says which folders it owns, the house rules for that part of the repo, its skills and its check. When the lead writes `Profile: web` on a milestone, that coder gets the web profile's role, folders, rules, skills and check, and none of the backend rules. A project without the file works exactly as before.

```markdown
## web
Role: senior frontend engineer with a designer's eye
Owns: apps/web/
Check: cd apps/web && pnpm test
Skills: frontend-design, ~/.claude/skills/react-patterns
Rules:
- New screens go in apps/web/src/features/<feature>/, like the others
Review: keyboard access

## reviewer
Rules:
- Every new API route has a test that calls it
```

- **What the milestone says comes first.** Its own `Role:`, `Skills:` and `Side:` win, then the profile, then the plan's `Check command`. `Profile: none`, or no line, means no profile.
- **Skills from outside the repo:** a personal skill (`~/.claude/skills/react-patterns`) or a plugin skill (`plugin:<plugin>:<skill>`). When the coder's tool reads that folder by itself, the task names the skill. When it doesn't (a Codex coder and a Claude skill), the task gives the file to open.
- **The `reviewer` profile** goes into every review by itself (normal mode and Pi subagent mode), through the reviewer the run already has. No new agent. A coder profile's `Review:` points are added to that milestone's review.
- **`orch sync`** stops on an unknown profile. It warns about a folder that is gone, a skill that isn't there, `Likely files` outside the profile's folders, an unknown line, a profile over 1,200 characters, a rule that `AGENTS.md`, `CLAUDE.md` or `coding-standards.md` already has, and a rule two profiles share (that one belongs in `AGENTS.md`). orch never edits `AGENTS.md`.
- **Kept across follow-ups and away from git:** `orch fix` keeps the milestone's `Profile:`, so the follow-up gets the same rules, folders, check and review points. orch hides `.orchestrate/` from git as soon as it reads or suggests profiles, and `orch onboard done` refuses any path under `.orchestrate/`, so `profiles.md` is never committed or pushed.
- **Safe paths and skills:** an absolute `Owns:` path or one with `..` stops the plan with a clear error (it crashed before). A glob like `apps/*/` works, and a folder with a space goes in backticks. Each review names the files the milestone changed outside its profile's folders. A personal or plugin skill that does orch's job (like `using-git-worktrees`) gets the same warning as a repo skill and is never handed to a coder. A plugin skill comes from the installed plugin (`installed_plugins.json`, else the newest cached version), never a marketplace copy; Claude is told it has it (as `design:ui`) only when the plugin is turned on.
- **`/orch-onboard`** offers only the profiles your repo's folders call for: one per part when there are two or more (`apps/web` and `apps/api`), a database, tests or infra profile when the repo has those folders, and always `reviewer`. You tick which ones to write. A repo with one app is offered only `reviewer`. It also points at an `AGENTS.md` line that is about one part only, so you can move it yourself.

Tokens: wake-ups, `orch lead run` and the quick and full plan parts are unchanged. Without a profiles file, nothing any agent reads changes. With a file, `orch lead plan` prints one short AGENT PROFILES block (about 360 characters for 2 profiles plus `reviewer`), and the lead writes `Profile: web` instead of a long `Role:` and `Skills:` line. A coder brief with a profile is about 200 characters longer than one with the lead's own role line: those are the house rules. A review task is about 300 characters longer when a `reviewer` profile exists. `orch lead onboard`, read once per project, grew by about 860 characters, because it now explains how to offer profiles.

## [6.48.5] - 2026-12-03

`orch team up` now puts the lead in the `team` tab too. Before, the coders and the reviewer opened in the `team` tab and the lead stayed alone in its own tab, so you could not watch the lead and its team at the same time. Now the lead's pane moves into the `team` tab, top left, and the team fills the rest. The lead keeps running: only its place changes, nothing is restarted or closed. Its pane is at least as big as any other (2 agents: the lead on top across the whole width, the 2 below; 3 agents: a 2×2 grid). A big team still spills into `team 2`, without the lead. `orch team tidy` does the same for panes that are already open.

The lead stays where it is, and orch says why in one `NOTE` line, when herdr can't find the lead's pane, when herdr can't move it, when the screen is so small it fits only one agent a tab, or when the lead already sits beside agents of this run. `orch team up --here` works as before.

Example (`orch team up` with codex-1, codex-2 and the reviewer):
```
OPENED  codex-1: pane w1:p3 in app-wt/codex-1 ...
TAB     the lead and the team are in the herdr tab "team", the lead top left (`orch team tidy` moves panes opened by hand there too)
```

No agent gets any new text to read: the lead's playbooks, wake-ups, task files and review prompts are unchanged. The one line `orch team up` prints at the end got shorter.

## [6.48.4] - 2026-12-03

The board's Tokens tab has a new **fresh** column: in minus cached, the part the agent read new. A coder can show "10.8M in" and look very costly, but most of that is its own chat read again from the cache, which costs much less. Fresh shows the part that really costs. It is in each agent's row, the total row, the top line (`tokens 257k so far · fresh 57k`), the agent details (total, now and each milestone) and the browser view's tokens per agent. The numbers are the ones the board already reads from each agent's own log, so no agent spends a single extra token. A tool whose log gives no cached number shows fresh as "n/a", and the total fresh then reads "at least" (`57k+`).

Example (Tokens tab):
```
                                 in   cached   fresh     out
◆ lead-1 (lead)    codex        50k      30k     20k      4k
○ claude-1 (coder) claude       36k      32k      4k      3k
○ agy-3 (coder)    agy           4k        0     n/a     300
  total                         90k      62k    24k+      7k
fresh = in minus cached: what the agent read new. Cached is its own chat read again, much cheaper.
```

## [6.48.3] - 2026-12-02

`orch board` can now show one agent in detail. On the Agents tab or the Tokens tab, pick an agent with up/down and press Enter. You see its tool, model, role, skills and what it does right now; its tokens (in, cached, out) in total, for the job it runs now, and for each milestone it worked on; its milestones with the time it spent on each; and its pane. Esc or Backspace goes back to the list. The numbers come from the same agent logs the board already reads, so no agent spends a single extra token. Where a tool keeps no counts (OpenCode, an old agy), it says "n/a" and why, never a guess.

Every agent name on the board now has its job in brackets: `codex-1 (coder)`, `rev-1 (reviewer)`, `lead-1 (lead)`, on the Milestones, Agents and Tokens tabs and in the details.

Example (Enter on codex-1):
```
orch board · agent   18:47 · live

● codex-1 (coder)
  tool:      codex
  model:     gpt-6.2-sol (medium)
  state:     M2 · building
  step role: senior frontend engineer
  pane:      codex-1 · coder · M2

TOKENS  read live from its own log
                        in   cached     out
  total               100k      76k      7k
  now (M2)             40k      30k      4k
  M2                   40k      30k      4k
  M3                   60k      46k      3k

MILESTONES  1 landed of 2
  ● M2 Card        building  1m
  ✔ M3 Codex step  landed    8m

[j] jump to its pane  [f] changed files  [esc ⌫ q] back
```

### Changed
- Enter on an agent (Agents tab) used to jump straight to its pane. It now opens the details, and `j` there jumps to the pane (in the board popup it still closes the popup too). The footer says so.

### Added
- `orch board`: agent details from the Agents and Tokens tabs (Enter; Esc, Backspace or q back; `j` jump; `f` its milestone's changed files). `orch board --once --agent <name>` prints them once.
- Every agent name on the board shows its job in brackets.

## [6.48.2] - 2026-12-02

`orch board` now has three tabs: Milestones, Agents and Tokens. The run's top lines (how many landed, time so far, total tokens, who needs you) stay on every tab, so nothing important is ever hidden. Switch with Tab, the left and right arrows, or the keys 1, 2 and 3. The board opens on Milestones. Every tab updates live, and the old keys still work: up/down to pick, Enter for a milestone's changed files (Milestones tab) or to jump to an agent (Agents tab), f, w and q. Agent names show in full, however long they are.

Example (the Agents tab):
```
orch board · feat/rupee-flow   17:44 · live
2 of 5 landed · 1 needs you · 38m so far of ~1h 10m
tokens 341k so far · lead 61k

 1 Milestones   [2 Agents]   3 Tokens

 ◆ lead              claude   high    planning
›● agy-2             agy      medium  M3 · building
 ○ rupee-flow-review codex    high    free

[tab ←→ 1-3] switch  [↑↓] pick  [enter] jump to that agent  [f] files  [w] web  [q] close
```

Each agent's pane now carries a label that says who it is and what it does: `agy-2 · coder · M3`, `agy-2 · coder` when it is free, `rupee-flow-review · reviewer`, and `lead`. It changes when a coder moves to another milestone. orch sets it with herdr's `pane rename`, a pane label that is separate from the agent's name, so orch still finds every agent by its name.

### Added
- `orch board`: tabs Milestones, Agents, Tokens (Tab, Shift+Tab, ←→, 1-3). The Tokens tab also lists each milestone's tokens. `orch board --once --tab agents` prints one tab; `--once` alone still prints the whole board.
- Pane labels: orch labels each agent's pane when a coder starts or finishes a milestone, and gives every label again on `orch team up` and `orch resume` (a herdr restart loses them). Only a label that changed is sent. `ORCH_PANE_LABELS=0` turns them off.

### Changed
- The board no longer cuts or misaligns long agent names: the name column is as wide as the longest name.
- AGENTS.md: the token rule now covers every agent, not only the lead. A change must not raise the total tokens of a run (lead, coders, reviewer) without a reason, and must not make runs work worse. PRs report coder and reviewer text sizes too when they change.
- `orch view` (the browser page) has its own layout and is unchanged. The herdr desktop app's board runs `orch board`, so it gets the tabs too. The lead reads no new text.

## [6.48.1] - 2026-12-02

`orch board` gets a TOKENS part: one row per agent (the lead, each coder, the reviewer) with what it read (in, and the cached part of that) and what it wrote (out), counted live. Before, a job's tokens showed only after the job ended. Now the job an agent is running counts too, read from the agent's own log from the job's start to now, so the numbers move after each reply the tool writes. The board looks again every 10 seconds while a job runs. Each coder that is on a milestone also shows that milestone's role and the skills the plan gave it.

Example:
```
AGENTS
 ● codex-1      codex            M2 · building
    role: senior frontend engineer
    skills: frontend-developer (codex can't see its folder), ghost-skill (not in this repo)

TOKENS  read live from each agent's own log
                             in   cached     out
◆ lead-1       codex        50k      30k      4k
● codex-1      codex       100k      76k      7k   M2 now 44k
○ rev-1        codex         8k       6k      1k
○ oc-1         opencode n/a: orch can't read opencode's logs yet
  total                    158k     112k     12k
```

Which agents can show live numbers: Claude Code, Codex and Pi save the token count after every reply, so they show live. Antigravity (agy) is read the same way, but it has not yet been checked on a real machine whether agy writes its log while it works or only at the end. OpenCode logs are not read yet, so OpenCode agents show "n/a" with that reason, never a guessed number.

### Added
- `orch board`: TOKENS part (in, cached, out per agent; "Mn now" for the running job; total), "+Nk now" on a building milestone, and a role and skills line under each busy coder. A skill the coder's tool can't see, or that is not in the repo, is marked.
- `orch view`: "Tokens per agent (live)" in the Time and tokens card, the total includes running jobs, and each busy coder shows its role and skills. The page gets a fresh copy every 10 seconds while a job runs.
- `orch status --json`: `agent_tokens`, plus `step_role` and `skills` on busy coders.

### Changed
- The board and the view read the logs themselves (read only). A log is read again only when its size or change time changed. The lead reads no new text and gets no new wake-ups.

## [6.48.0] - 2026-12-02

The lead now follows a repository's own delivery standard. When `AGENTS.md` points to one (a doc, a checklist, a skill or a link that says what every change must deliver), the lead reads it while planning, writes the requirements that apply to this change into the plan, makes sure every coder's brief spells them out as plain instructions (so a coder that does not have that doc or skill can still follow them), and checks each one at the end. A repository whose `AGENTS.md` names no delivery standard gets exactly the same plan and run as before.

Example: `AGENTS.md` says "follow docs/delivery.md", which asks for a changelog entry and a test for new behaviour. Before, the plan said `## Global instructions` `none` and nothing checked the changelog. Now it says `Delivery standard (from AGENTS.md: docs/delivery.md):` `- Every new behaviour gets a test in the same change`, the last milestone has the acceptance criterion `CHANGELOG.md has a line under [Unreleased] for this change` with CHANGELOG.md in its Likely files, and the summary gets a "Delivery standard" section with one checked line per requirement.

### Changed
- `playbooks/plan.md`: step 2 reads the delivery standard `AGENTS.md` points to (or asks the developer when it can't be opened); a new `Delivery standard` rule (also printed for quick runs) puts it at the top of `## Global instructions` as concrete instructions, gives once-per-change items to one milestone, and keeps PR requirements as `- PR:` lines; step 10 tells the developer about it.
- `playbooks/run.md`: before the first dispatch the lead makes each requirement a concrete instruction in the brief; `orch answer` / `orch fix` texts name requirements in words; ALL_DONE adds a "Delivery standard" section with evidence, offers `orch fix` for a missed one, and adds PR requirements to summary.md (the PR description).
- No change to orch commands, approval holds or event handling.
- `AGENTS.md` (and `CLAUDE.md`, which points to it) for anyone working on this repo: the token budget rule (measure what the lead reads on main vs the branch, put the table in the PR, wake-up text never grows) plus the full-check, version and never-push-to-main rules.

## [6.47.3] - 2026-12-02

The shared lead playbooks no longer name any agent. Every lead (Claude Code, Codex, AGY, Pi, OpenCode or any other) reads the same `orch lead plan` and `orch lead run` text, and that text listed every agent's picker tool ("`AskUserQuestion` in Claude Code, `request_user_input` in Codex, `ask_question` in Antigravity…"), one agent's limit ("Claude Code takes 4 at a time"), one agent's error ("Codex's unavailable in Default mode") and "e.g. `ask_question` in Antigravity" for "Keep this team?". Now each agent's tool name and limits come only from the one `QUESTION PICKER` line orch prints for the agent that is running (unchanged since 6.29.0), and the shared text just says "use the picker that line names".

Example: an AGY lead running /orch-plan still reads `QUESTION PICKER you are Antigravity: ask step 2a's questions with your built-in ask_question tool…` first, and asks in the same picker as before. A Claude Code lead reads `AskUserQuestion (1 to 4 questions per call…)` there instead of in the shared text.

### Changed
- `playbooks/plan.md`: step 2a, the no-picker case, step 10 ("command output is folded away", "Keep this team?"), the research helper and `orch lead check` lines name no agent or tool; the picker limit and "saves the file itself" point to the `QUESTION PICKER` line.
- `playbooks/run.md`: the first line and "Swap a coder" name no agent. `playbooks/onboard.md`: the "name only the agents in this team" example names no agent.

### Tests
- Section 63: the plan and run playbooks contain no agent name or picker tool name, and Claude Code, AGY, Pi and OpenCode each still get their own picker by name (Codex's on, off and unknown cases were already checked).

## [6.47.2] - 2026-12-02

The reviewer is no longer optional in a full run, and it checks security every time. Before, a milestone was reviewed only when the plan said `Review: yes` (the default was no), a full plan could say `Reviewer: none`, and the review prompt mentioned "security" as one word in a list. Example: a milestone that adds `GET /orders/:id` with no check that the order belongs to the logged-in user could land after a green check, unreviewed, when the lead had marked it `Review: no`.

### Changed
- **Every milestone of a full run is reviewed.** A milestone is reviewed whenever the plan has a reviewer, whatever its `Review:` line says; `Review: no` in a full run gets a warning from `orch sync` naming the milestone. Quick runs are unchanged: no reviewer, unless the developer starts with `quick review:` (then `Review: yes`).
- **A full plan must name a reviewer.** `orch sync` refuses a bare `Reviewer: none` in a full plan and says how to add one (`orch team <kind>` picks one). Only when the developer asked for no review may the plan say `Reviewer: none (developer: <their reason>)`.
- **The reviewer checks three security points on every milestone**, and each problem is a blocker: secrets (no API key, token, password or private key in code, config, tests, fixtures or logs), authorization (every new or changed endpoint, action or query checks that the caller may do it: logged in, the right role, only their own data) and input validation (input from users, requests, files or other services is checked before it reaches a database query, a shell command, a file path, HTML or a redirect). Both the pane reviewer's task file and the Pi reviewer subagent have them.
- The plan playbook, README and docs (planning, plan file, workflow, reviews) say the same.

## [6.47.0] - 2026-11-30

The lead reads far less. Most of the playbook text a lead read was text it did not need at that moment: on "go" it got the whole run playbook (22,774 characters), including the event table and the summary steps that `orch events` prints again exactly when they are needed, and it got all of it again on every message the developer sent during a run. Every wake-up repeated the full hard rules. "M1 landed" woke the lead just to write one line. And the whole planning (the plan playbook, every file read while researching) stayed in the lead's chat for the rest of the run, sent again on every call.

Example: a 2-milestone run with a question. Before: go = 22,774 characters, each developer message = 22,774 more, 4 wake-ups with ~2,900 characters of rules each, one of them only to say "M5 landed, M4 started". Now: go = 8,654 characters, a developer message mid-run = the rules, the developer's part and the steps for the open events only, later wake-ups print the short rules, the news comes with the next real wake-up, and the lead's chat is compacted once after go. Sizes measured on the playbooks; the token saving of a whole run is still to be measured on a real run (the summary's token rows, 6.34.0).

### Changed
- **`orch lead run` prints what this moment needs.** At go: the intro, how a run works, the hard rules, the context budget, step 1 and a pointer to the rest (8,654 characters instead of 22,774). During a run (something was dispatched): `RUN IN PROGRESS`, the hard rules, the context budget, the new section 2b (what to do when the developer writes during a run: bench a coder, swap a coder, pick a model, move a milestone, red baseline), the event table rows for the events open now, and ALL_DONE when every milestone has landed. Subagent mode is unchanged. `orch lead run --section short|developer` print the new parts.
- **Later wake-ups print the hard rules in short.** The first wake-up after the lead was given the rules (by `orch lead run`, or after its compact) prints them in full; later ones print "Rules in short" (2,224 characters instead of 2,915). Rule 4 (permission prompts and approvals) and rule 8 (never push to main) are word for word in both.
- **News does not wake the lead on its own.** `MERGED`, `AUTO-DISPATCHED` and `ESCALATED` leave the lead nothing to decide: they wait in its queue and come with the next wake-up that needs it (a question, a failure, a held or ready milestone, at the latest ALL_DONE), and the lead gives their SAY lines then. The board, `orch view` and `orch story` show them at once. `orch config news-wake on` (or `ORCH_NEWS_WAKE=1`) wakes the lead for them again.
- **The lead's chat is compacted once, after go.** When the lead has dispatched and has been idle for 15 seconds (`ORCH_LEAD_COMPACT_IDLE_S`), the event manager types its tool's compact command (`/compact` for Claude Code, Codex, AGY 1.2.15+) into the lead's pane. Wake-ups wait until herdr shows it idle again, and the next one prints the full hard rules. A tool with no compact command is skipped, and `orch story` says why. `orch config lead-compact off` (or `ORCH_LEAD_COMPACT=0`) turns it off. Coders and the reviewer are compacted between milestones as before.
- **A full plan no longer reads the quick run's own steps.** The quick run's step-by-step and its plan format moved from `orch lead plan` to the start of `orch lead plan quick`, which only a quick run reads (`orch lead plan`: 15,878 characters instead of 19,384).
- **Shorter skill descriptions.** The orch-plan, orch-run and orch-onboard descriptions, which every agent's tool keeps in its system prompt on every call, are about half as long (1,800 to 900 characters for all four), with every trigger phrase kept ("orch-run", "go", "start the run", "continue the plan", answers during a run, `orch events`, "orch-plan", `quick:`/`full:`, "orch-onboard").

### Fixed
- `orch lead run --section AUTO-DISPATCHED` (and a wake-up with only that event) found no row, because the row starts with `ESCALATED`. A row that names several events is found for each of them.
## [6.46.0] - 2026-11-30

The team's panes are readable. `orch team up` used to put every new pane in the lead's tab: the first one to the right of the lead, each next one split down from the one before. With two coders and a reviewer the lead got half the screen and the agents got thin strips, so text was cut off.

Example: a Codex lead with codex-1, codex-2 and a reviewer. Before, the lead's tab held all four panes. Now the lead keeps its whole tab, and a new herdr tab `team` holds codex-1 and codex-2 side by side on top and the reviewer full width below.

### Changed
- **`orch team up` opens the team in a herdr tab of its own, as a grid of equal panes.** The tab is called `team` (`backend team` in a workspace of several repos). Layout: 1 agent full size, 2 side by side, 3 as two on top and the reviewer below, 4 as 2×2. At most 4 go in a tab; more go to `team 2`. orch reads the screen size from `herdr pane layout` and keeps each pane at least 80 columns × 20 rows, so a small screen gets fewer panes per tab. The reviewer always comes last. Sizes are set with `--ratio`, so the panes are equal. The lead's tab is never split.
- `orch team up --here` splits next to the lead as before. A herdr that can't make tabs gets a `NOTE`, and the panes then open next to the lead.
- Settings: `ORCH_TEAM_MAX_PER_TAB` (default 4), `ORCH_PANE_MIN_COLS` (80), `ORCH_PANE_MIN_ROWS` (20).

### Added
- **`orch team tidy [--dry-run]`** moves the coder and reviewer panes that are already open (opened by hand, or next to the lead by an older orch) into the same `team` tab grid with `herdr pane move`. The agents keep running and keep their names, so wake-ups and prompts still reach them. It never moves the lead's pane or the pane it runs in.

Not yet tried on a real herdr: tested with the simulated herdr only. The herdr commands it uses (`tab create`, `pane split --ratio`, `pane layout`, `pane move`) were checked against herdr 0.9.5's source and docs.

## [6.45.0] - 2026-11-30

The board stopped showing the wrong run, the board popup key is set up by one command, and the board comes to the Herdr desktop app. A lead planned new work as `.orchestrate/sap-business-one-hana-plan.md` because `plan.md` still held the last, finished run. orch reads only `plan.md`, so the new plan was never loaded: the work got done, but orch never tracked it, and the board kept showing the old run. Separately, `orch view plugin link` linked the popup, but `prefix+a` did nothing: Herdr takes keys only from its own config, and nothing put the key there.

Example: M9 landed 6 days ago and its plan is still in `plan.md`. Before, the lead wrote the SAP plan under another name, and `orch sync` loaded the old M9 plan with only a warning. Now `orch lead plan` first moves the old plan to `.orchestrate/archive/2026-11-24-dashboard-dynamic-cards-plan.md` and tells the lead to write the new one in `plan.md`. If a new plan still lands under another name, `orch sync` stops and says which file to copy to `plan.md`. For the key, `orch view plugin key` adds `prefix+a` to Herdr's `config.toml` and makes Herdr reload it.

### Fixed
- **A finished run's plan is archived when a new plan starts.** `orch lead plan` moves `.orchestrate/plan.md` to `.orchestrate/archive/<date>-<branch>-plan.md` (a second one the same day gets `-2`) when it is still the plan of a run that is over: every milestone landed, nothing running, the same `Branch:` as the run, not changed since. It prints `ARCHIVED ...`. A plan whose run is still going, or a new plan written after the run, is never moved.
- **The lead is told: one plan file.** The plan playbook says every plan, quick or full, goes in `.orchestrate/plan.md`, never under another name, and why.
- **`orch sync` stops instead of loading the old plan.** When `plan.md` is still the finished run's plan and a newer `.orchestrate/*.md` sits next to it, `orch sync` stops, names the file, and says how to keep the old plan and load the new one. While a run is going, a newer file is still only a warning.

### Added
- **`orch view plugin key [<key>]`** puts the board popup key (default `prefix+a`) in Herdr's `config.toml` (`$XDG_CONFIG_HOME/herdr` or `~/.config/herdr`) once, and runs `herdr server reload-config`, so no restart is needed. A key the config already uses is refused, with a free one to pick. A key Herdr uses by default gets a warning. When Herdr can't reload, it says to restart Herdr. `orch view plugin link` now says that linking gives no key, and names this command.
- **The board in the Herdr desktop app.** `orch view app link` puts an `orch-board` mod in the app's mods folder (`~/.config/herdr-app/mods/`). Pick "orch: run board" in the app's command palette, or bind `mod.open:orch-board` to a key in `keys.json`. It starts `orch board` through herdr-core in the folder of the terminal you were in, and shows it in a window with a title bar. `q` or ✕ closes it and ends that terminal. If the board can't start, the window says why. Every install updates an installed mod (`orch view plugin refresh`), and `orch view app unlink` removes it. Enter-to-jump to an agent and full runs still need Herdr in a terminal. It has not been tried in a real desktop app yet.
- **Docs: the board popup, set up and fixed.** The "Watch a run" page has the two setup commands, how to undo, how to pick another key, and a table for when the popup doesn't open: nothing happens on the key, testing without the key, a command run outside the Herdr window, a popup that flashes and closes, an old popup after an update, an old run on the board, and the Herdr desktop app (its own board, below).

## [6.44.2] - 2026-11-30

Project setup no longer asks about agents you are not using. A Codex lead ran `/orch-plan`, and the setup question offered "add a local link from .agent/skills to .agents/skills so Antigravity sees the repo's skills". Antigravity was installed on the machine, but nobody used it in that project. orch checked every agent installed on the machine, not the agents in this team.

Example: Codex leads, and only Codex panes are open on the repo. Before, `orch lead onboard` listed "agy can't see the 2 skill(s) in .agents/skills" and the lead offered an Antigravity link. Now it says "Agents in this team: codex (... left out: agy, claude)", checks only Codex, and when nothing is missing for Codex it doesn't ask at all.

### Fixed
- **Project setup checks only the agents in this team.** The team is the agent running the command (the lead) and the agents herdr shows open on this repo or its worktrees. Installed tools that are not in the team (Antigravity, Claude Code, Pi, ...) get no folder-link gap and no `AGENTS.md`/`CLAUDE.md` choice made for them, and are never named in the setup question. When orch can't tell the team (not in herdr, unknown agent), it checks every installed agent, as before.
- `orch onboard --all` checks every installed agent. `orch onboard link` still checks every installed agent before it links, so a link never makes any agent see a skill twice. `ORCH_ONBOARD_TEAM=codex,claude` names the team by hand.
- The onboard playbook tells the lead to name only the agents in the team, and its examples no longer assume Codex and AGY.

## [6.44.1] - 2026-11-29

A held milestone no longer always stops the run for you. orch now has two kinds of hold. The lead may approve the everyday ones itself, after reading the change and giving a reason. The dangerous ones still wait for you, and you can say "approve Mn" in the lead's chat instead of going to a shell.

Example: M1 adds `migrations/0007_add_deleted_at.sql` with one new column. Before, the run stopped and the lead told you to run `orch approve M1` in a terminal. Now the lead reads the change, runs `orch approve M1 --lead "only adds a nullable deleted_at column, no data changed"`, and M2 starts. M3 deletes `uploads/old/`: the lead shows you why, you reply "approve M3", and it runs `orch approve M3` for you.

### Changed
- **Two kinds of hold.** A migration file, CI configuration, a dependency change the plan did not list or a very large diff: `the lead may approve after reading the change`. A milestone the plan marks `Door: one-way` (hard to undo), deleted files or secrets files: `only the developer may approve`. `orch status`, the HELD event, `orch sub done` (`Who approves:`) and the event manager's message say which.
- **`orch approve Mn --lead "<why it is safe>"`.** The lead's approval, with its reason. It is refused for a hold that needs the developer, and it is kept in the run diary (`orch story`), `orch report`, and a new summary (and PR) section "Risky changes the lead approved".
- **The developer can approve in chat.** For a hold only the developer may approve, the lead asks; when you reply "approve Mn", it runs `orch approve Mn` for you. It never does that without your message. `orch approve Mn` from your own terminal works as before.
- Without a lead (`Lead mode: off`) every hold waits for your `orch approve`, as before. `Risk hold: off` still turns holds off.

## [6.44.0] - 2026-11-29

Enter on an agent in the board popup jumps to that agent and closes the popup.

Example: you press `prefix+a`, pick `agy-3` with the arrow keys and press Enter. Before, herdr moved to agy-3 but the board popup stayed on top of it, and you had to press `q`. Now the popup closes and you are in agy-3's pane.

### Changed
- **Board popup: Enter on an agent closes the popup after the jump.** Only in the popup (herdr's plugin pane, `HERDR_PLUGIN_ID` is the board plugin). An `orch board` in a pane of its own stays open, as before, so you can keep watching. If herdr cannot focus the agent, the board stays open and says so.

## [6.43.0] - 2026-11-28

A fix after a finished run no longer waits in silence when herdr has lost the agents' names.

Example: the run is done, you close and reopen the coder's and the reviewer's panes, and the lead runs `orch fix M2 "make the button blue"`. Before, it printed `FIX M3 ... -> agy-1`, the event manager started, and nothing happened: herdr had no agent called `agy-1` any more, so M3 sat at pending, no coder worked on it, and the lead was never told. Now `orch fix` says at once `LOST agy-1: can't tell which pane is agy-1 ... herdr agent rename <pane> agy-1` and `WAITS M3: ...` (exit 3), and if the event manager meets the same thing it wakes the lead with `WORKER-LOST M3` and the exact fix.

### Fixed
- **`orch fix` checks the agents it needs, like `orch start`.** It looks up the coder the fix goes to (and the reviewer, when the fix is reviewed). When herdr can't find one, it first tries to give the pane its name back by folder (as `orch resume` does), then prints a `LOST` line with the rename command for each agent it still can't find and a `WAITS` line, and exits 3. The milestone is still added and the event manager still starts, so the fix goes on by itself once herdr finds them.
- **The event manager wakes the lead when a ready milestone has no coder in herdr.** When every coder a ready milestone may go to (for a fix: the coder who built it) is missing from herdr (`NO AGENT`, `SHELL ONLY`), it logs `LOST Mn is ready but can't start: ...` and sends the lead a `WORKER-LOST Mn` event with the fix: `herdr agent rename <its pane id> <name>` or `orch resume`, `orch team up` for a pane with only a shell left, and `orch dispatch Mn --to <other>` when another coder is on the team. It says it once, not on every loop, and again only if what is missing changes. Before, it only waited, and `orch events` showed nothing.
- The run playbook's `WORKER-LOST` row and the `orch fix` step say what to tell the developer in this case. `orch story` says "Mn can't start, because its coder is not in herdr".

### After updating
Nothing to do.

## [6.41.0] - 2026-11-28

The board (`prefix+a`, `orch board`) no longer drops keys you typed while it was busy.

Example: on a busy machine you press `↓`, `Enter`, `→` quickly while the board is still reading git. Before, all three reached it at once, were read as one unknown key, and nothing happened. Now it reads them one by one: it picks the milestone, opens its files, and moves to the next milestone.

### Fixed
- **Keys typed while the board was busy were lost.** The board read up to 8 bytes at a time, so keys waiting together in the terminal became one string that matched no key. It now reads one key at a time: a whole escape sequence (arrows, Page Up and Page Down) or one character. This was the 1 failing check in the main CI run after 6.33.0 ("↓ picks a milestone and Enter opens its files"). That run was on a loaded machine, so the keys queued up.
- **Keys typed while the board was starting were thrown away.** This was the 1 failing check in the main CI run after 6.34.0 ("the board popup: f shows the changed files"). On a busy machine the board took over a second to start, and the test typed `f` and `Enter` in that time. Two things lost them. Turning on key-by-key mode flushed what was already typed (now `TCSANOW`). The half-second guard against terminal replies at open dropped every key, not only the replies. It now drops only what a terminal sends by itself (focus, cursor or size reports, OSC strings, a lone Esc), so `f`, Enter and the arrows count. A new check types the keys before the board has started.
- New checks type the keys in one go, and before the board has started. They fail before this fix and pass after it.

## [6.40.0] - 2026-11-28

Tokens per milestone no longer miss a reply written in a job's last second. That also made the CI check "orch report: ... tokens per milestone" fail now and then (main CI after 6.34.0, PR #68).

Example: a coder's last reply is saved at 10:42:07.6 and orch sees the job's done file in the same second. orch keeps whole seconds, so it took 10:42:07 as the job's end and left that reply out. The milestone showed fewer tokens, or "not available" when it was the job's only reply.

### Fixed
- **A job's token window now runs at least one second past its end**, the next job's start still cutting it off after that (`token_measure`).
- A new check in section 65 has a reply 0.6 s after the job's whole-second end. It fails before the fix and passes after. Section 18 run 12 times at once: 3 failed before the fix, none after.
## [6.39.0] - 2026-11-28

The lead now writes the plan and the team in its chat before it asks "Keep this team?". Before, an Antigravity lead ran `orch plan show` as a command, the agent folded its output away ("ctrl+o to expand"), and the picker came up right after, so you were asked to keep a team you never saw.

Example: after `/orch-plan` the lead's chat now has the milestone cards, then the team table (M1 codex-2 gpt-6.2-sol medium, M2 codex-1 gpt-6-luna high, Reviewer gpt-6.2-sol medium), and only then the picker: "Keep this team? (M1 codex-2 gpt-6.2-sol medium; M2 codex-1 gpt-6-luna high; Reviewer reviewer gpt-6.2-sol medium)". Even if the table scrolls away, the question still says who builds what.

### Changed
- **Plan playbook, step 10:** running `orch plan show` is not showing it. The lead copies the cards and the team table into its own reply (Antigravity, Claude Code, Codex and Pi all fold command output), in this order: cards, team table, question. The quick-run five lines are written in chat too.
- **`orch plan show`**, before the run starts, ends with the team table and a `SHOW IN CHAT:` line telling the lead to write it all in its reply before asking anything. Once the run has started it is the cards only, as before. In subagent mode there is no team table.
- **`orch plan team`** ends with an `ASK:` line: the "Keep this team?" question with the whole team in one line, for the lead's picker.
- Docs: the lead page and the commands page say the same.

### Not checked with the real tool
Antigravity can't be downloaded where this was built; the order is a playbook rule, tested with simulated agents.

## [6.35.0] - 2026-11-28

Antigravity (`agy`) panes now start on a model the lead chose for the step, taken from the models your agy account really has. Before, orch knew no agy model, so every agy pane started on whatever model was saved last with `/model` (often an old one).

Example: your account has Gemini 4 Hydrogen. `orch models` asks `agy models` and shows `gemini-3.8-flash@low` (small), `gemini-4-hydrogen@low` (medium) and `gemini-4-hydrogen@high` (high). The lead gives a rename step to the small level and a new API contract to the high one, so `orch team up` opens `agy --mode accept-edits --model gemini-4-hydrogen --effort high` for that coder. When Google adds a newer model, agy lists it and orch uses it the next time: no model name is written in orch.

### Added
- **orch asks agy for its models.** New `[discover.agy]` in `models.default.toml` runs `agy models` (cached for 6 hours, like Codex) and fills small with the newest Flash on low thinking, medium with the newest Hydrogen on low, high with the newest Hydrogen on high. Without Hydrogen it falls back to Pro, then Flash. Claude and GPT models inside agy are never put in a level (you can still pick one with `orch plan model`).
- **agy starts on a model and thinking level.** The agy registry entry has `model_flag = "--model"`, `effort_flag = "--effort {effort}"` and `efforts = ["low", "medium", "high"]`, so `orch agents launch agy --model gemini-4-hydrogen@high`, `orch team agy`, `orch team up` and `orch plan model` work for agy like they do for Codex.
- **Any tool with a plain model list.** Model discovery now reads a list printed one model per line, not only Codex's JSON: `gemini-3.8-flash-high` (level at the end), `Gemini 3.1 Pro (High)` (level in brackets) or `<id>  <description>`. Ids that differ only by level become one model with those levels. A `family` can be a list tried in order, and a model without a ranking is chosen by its highest version number. Add `[discover.<kind>]` in your own `models.toml` for another tool (the docs show OpenCode).

### Changed
- A model found for a tool with no shipped entries borrows the ratings of a model of the same level from another tool and says so in `orch models show <id>` (e.g. "Ratings copied from opus").

### Not checked with the real tool
agy's model options come from public agy guides (1.1 to 1.5): the agy download is blocked where this was built. Tests use a fake agy that prints both list formats. If your `agy models` looks different, `orch models` simply shows no agy models and agy panes start as before.

### After updating
Run `orch models` once: you should see agy lines with Hydrogen. If not, run `agy models` yourself and check you are signed in.
## [6.34.0] - 2026-11-28

The summary now shows how many tokens each milestone used, next to the estimate vs actual time. The board and `orch view` show the same numbers, and `orch tokens` prints the table at any time.

Example: at the end of a run the summary has

```
| M1 Goals screen   | agy-1   | 182k (in 150k, of which 120k cached; out 32k) | 41k (codex-r) | 223k |
| M2 Emergency card | codex-2 | 64k (in 58k, of which 40k cached; out 6k)     | 22k (codex-r) | 86k  |
| Lead (whole run)  |         | 120k                                           |               | 120k |
| Total             |         |                                                |               | 431k |
```

"In" is what the agent read (its task, files and own chat), "cached" is the part that was its own chat read again (much cheaper), "out" is what it wrote.

### Added
- **Tokens per milestone** in `summary.md` ("Tokens: per milestone"), `orch report` (`--no-tokens` skips it, `--json` adds `tokens`) and the new `orch tokens [--json]`: coder jobs (fix rounds shown too), review rounds, the lead for the whole run, "Between jobs" (an agent's `/compact` or you typing in its pane) and the total.
- **Read from each agent's own session log, read only.** Claude Code (`~/.claude/projects`, sub-agent logs included, a reply written twice counted once), Codex (`~/.codex/sessions` rollouts: the job's share of the running total), Pi (`~/.pi/agent/sessions`) and Antigravity (`~/.gemini/antigravity-cli/brain/.../transcript_full.jsonl`). Each tool's own setting is followed (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `PI_CODING_AGENT_SESSION_DIR`); compressed Codex logs (`.jsonl.zst`) are read with `zstd` when it is installed. The formats were checked on a real machine (codex-cli 0.167, Claude Code 2.1.332, pi 1.6.1, agy 1.5.19).
- **Exact split, also for one coder doing several milestones in one chat.** orch finds a job's chat by the exact prompt it typed (unique per job, so coders sharing one folder are told apart) and counts only the replies between that job's start and the agent's next job.
- **Saved when each job ends.** The event manager reads the tokens about 20 seconds after a job ends and saves them in `state.json`, so they stay after the tool deletes its old logs. A log not found within 10 minutes is marked "not available".
- **Board and browser view.** Each milestone line shows its tokens (`42k tok`), the board's header the run's total and the lead; in `orch view` each milestone card and its details show them, and the "Time and tokens" card lists the lead and the total.

### Changed
- **Never a guess.** A job whose log has no token counts (for example agy versions before about October 2026) shows "not available" with the reason, and the total gets a `+`.
- The coder's result file no longer has a `usage` field: coders can't see their own token counts, and orch now reads them itself. The old money cost line is gone (Codex at work is company-paid, and prices change).

### After updating
Nothing to do. Runs started before 6.34.0 show `-` for jobs that ended before the update.

## [6.33.0] - 2026-11-28

Project setup before the first plan (`orch-onboard`). orch checks what a project has for its agents: the stack, the commands, the rule files and the skills each agent can see. If something is missing, the lead offers it in one list and writes only what you tick.

Example: you type `/orch-plan add budget alerts` in rupee-flow. Its 21 skills are in `.agent/skills`, which only AGY reads. Before planning, the lead shows: `[x] Link .agents/skills -> .agent/skills so Codex sees your 21 skills`, `[x] Add the test and lint commands to AGENTS.md`, `[x] Tell coders to skip 4 skills that clash with orch`, and asks **Only for me** or **Share with the repo**. You tick, it sets things up, then it plans budget alerts in the same turn. Next time it says nothing.

### Added
- **`orch lead plan` checks the project by itself.** A project with no skills, or one never checked that has a real gap, gets a `PROJECT SETUP` line: the lead runs `orch lead onboard` right after preflight and then plans as usual. A project set up or skipped before gets no line. `ORCH_ONBOARD=0` turns the check off.
- **`orch lead onboard`** (the `orch-onboard` skill, `/orch-onboard`): what orch found, then the setup playbook. The lead proposes only gaps: an `AGENTS.md` with the commands, up to 3 new short skills about this repo when none covers a topic, a folder link, and the clash note. It asks once with the agent's question picker. Rules: nothing written without a tick, your skills and rule files never edited, no skill pack ever downloaded or suggested, no skill created under a name an agent already sees.
- **`orch onboard [--json]`**: the look itself, with no AI and no changes. Stack from `package.json`, `pyproject.toml`, `go.mod` and others, commands from scripts and the Makefile, rule files, every project skill, what each installed agent sees, and the gaps. `orch onboard skills` lists the skills with what each is for. `orch onboard check` reports a skill an agent sees twice (in the repo and its home folder, or in two folders it reads).
- **`orch onboard link <folder> <to>`**: one relative folder link (`.agents/skills -> .agent/skills`) so another agent reads the same skills. It never replaces a folder, and it undoes itself if an agent would then see a skill twice.
- **`orch onboard done --mode local|shared`**:
  - `local`: new files are hidden from git on this machine only, in `.git/info/exclude`. The repo's `.gitignore` is never touched.
  - `shared`: the files are committed on their own branch, `orch/onboard`, without switching branch or touching your index. orch pushes it and opens a PR, and you merge it.
  - Either way, orch never changes a tracked file quietly. Lines you add to a tracked `AGENTS.md` go between `<!-- orch-onboard -->` marks. In local mode they move to `.orchestrate/onboard-notes.md` and the file goes back to how git has it.
  - `orch onboard skip` stops the offer in that project, and `orch onboard status` shows what was done.
- **Coders get what stayed on this machine.** When a worktree is made or a milestone starts in it, orch links each hidden file and the folder link into the coder's folder. git there stays clean, and nothing lands in a commit.
- **`Skills:` per milestone.** The plan playbook lists the project's skills (`PROJECT SKILLS`), and the lead gives each milestone the ones that fit. The coder's task file gets **Skills for this step** (each with what it is for), **Skills orch does for you** (skills like `using-git-worktrees`, `finishing-a-development-branch`, `dispatching-parallel-agents` and `subagent-driven-development` are not to be used in a run, because orch does their job) and **Project notes (orch onboard)**. `task.json` lists `skills`. `orch sync` warns about a `Skills:` name the repo doesn't have, or one that clashes.
- Agent registry: `project_skills_reads`, the skill folders inside a repo each tool reads: Claude Code `.claude/skills`, Codex and Amp `.agents/skills`, AGY `.agent/skills`, Pi `.pi/skills` and `.agents/skills`, OpenCode `.opencode/skills`, `.claude/skills` and `.agents/skills`. These come from each tool's documentation. They were not tried live with every tool, and Hermes is left out.
- Site: a new page, "Project setup (orch-onboard)", a how-to answer, and the commands and configuration rows.

### After updating
Nothing to do. `orch update` (or the auto-update) installs the `orch-onboard` skill for every agent. The next `/orch-plan` in each project offers the setup once if the project needs it.

## [6.32.0] - 2026-11-28

The board key (`prefix+a`) opens the board again. Since 6.22.0 the popup flashed open and closed at once.

Example: you press `prefix+a` in a pane of your repo. The popup showed for a moment and was gone. Now the board opens and stays until you press `q`.

### Fixed
- **The board popup found no `board.sh`.** The plugin told herdr to run `sh board.sh`. Herdr starts a popup in the folder given with `--cwd` (your repo, since 6.22.0) and resolves only a first word containing a `/` against the plugin folder (herdr 0.9.5, `plugin_command.rs`). So `sh` looked for `board.sh` in your repo, printed "cannot open board.sh" and ended, and herdr closed the popup at once. The 6.30.0 guard lives in `board.sh`, so it never ran. The command is now `sh -c 'exec sh "$HERDR_PLUGIN_ROOT/board.sh"'`; herdr sets `HERDR_PLUGIN_ROOT` to the plugin folder for every plugin pane.
- A new test starts the popup the way herdr does (the manifest's command, in the repo folder, herdr's resolution rules and variables). Before this fix it fails with "cannot open board.sh"; with it, the board stays open until `q`.

### Changed
- Corrected note from 6.30.0: herdr stores the real folder behind a plugin link (it resolves the `current` link to the version folder). The link follows updates because every install and `orch update` re-links it (`orch view plugin refresh`), not because of the `current` path itself.

### After updating
Nothing to do: `orch update` re-links the plugin. If `prefix+a` still flashes, run `orch view plugin unlink` and then `orch view plugin link`.

## [6.31.0] - 2026-11-28

See what each milestone changed, like GitLens shows it: the files by folder with `+/-` counts and A/M/D marks, and each file's diff. In the board popup and in the browser view.

Example: M2 "Goals API" is being built by agy-3. On the board (`prefix+a`), press `f`: you see `app/api/goals/route.ts +177 −0 A`, `lib/app-navigation.ts +5 −1 M`, `lib/hooks/use-goals.ts +229 −0 U` (new, not added to git yet) and so on, updating every 2 seconds while agy-3 works. Press Enter on a file for its coloured diff, q to go back. In `orch view`, click M2 and the same list is in its card; click a file for its diff.

### Added
- **Board: changed files and diffs.** `↑`/`↓` now pick a milestone as well as an agent. `f` (or `Enter` on a milestone) opens its changed files; `Enter` on a file opens its diff (`↑`/`↓`, `space`, `u` scroll); `←`/`→` switch milestone; `q` goes back one screen, and closes the board only from the main screen.
- **Browser view: changed files and diffs.** The card of the milestone you click lists its changed files; a file opens its diff in a panel (Esc closes). New read-only routes `/api/changes?m=Mn` and `/api/diff?m=Mn&f=<path>` (in docs/contracts.md); they keep the page's host and `--lan` token checks.
- **`orch changes [Mn [file]] [--json]`**: the same in any terminal, for you or the lead.
- What is shown: a milestone being built shows the coder's folder against where its work started, unsaved and new files included (and against the branch it merges in while resolving a conflict); work waiting for review or a fix shows what was handed in; a landed milestone shows its commit on the feature branch; a milestone not started says "no changes yet". In a shared folder (subagent mode, `Isolation: shared`) it is the main folder's unsaved files.
- orch now saves the commit each milestone lands as (`landed` in state.json). Runs from older versions are found by the commit's `Milestone: Mn` line.

### Safe by design
- It only reads git: `GIT_OPTIONAL_LOCKS=0` (git does not even refresh its index), no external diff tools, a 15 second limit per git call, at most 500 files and 4000 diff lines. A test checks that the coder's files, its git index and the repo's git objects are exactly the same after the board, `orch changes` and a diff were used on its folder.
- A diff can only show a file the milestone changed: no other file can be read through the board or the page.
- Escape codes inside a file (or a file name) are never sent to the terminal.
- An error while reading changes stays on screen with "[q] back" and is saved in `board-error.log`, like the 6.30.0 board errors; the popup never closes by itself.
- The popup still starts in the pane's repo (6.22.0) and runs from the `current` install (6.30.0); nothing about how it opens changed. A workspace of several repos works per repo, as the board always did.

### Not yet tried
- On real herdr: tested with the simulated herdr and in a real terminal (pty) with real git repos and worktrees, including the popup keys above, and the page in a real browser (Chromium). Not yet seen with real coders working.

## [6.30.0] - 2026-11-27

The board key (`prefix+a`) now always runs the board popup of the version you have installed, and the popup never vanishes without saying why.

Example: you linked the board plugin on 6.11.0 and later updated to 6.27.0. Pressing `prefix+a` still said "This folder is not a git repo with an orch run", because herdr kept running the 6.11.0 popup, from before the 6.22.0 fix. Now the next install or `orch update` moves the link by itself, and the popup opens in your repo.

### Fixed
- **The board plugin link no longer sticks to an old version.** `orch view plugin link` gave herdr the folder of the version running at that moment (`~/.local/share/herdr-orchestra/6.11.0/view/herdr-plugin`). Every update installs into a new folder, so herdr never saw newer popups. orch now links the stable `current/view/herdr-plugin` folder, and unlinks first so an old link is replaced instead of refused.
- **Installs and updates refresh an existing link.** The installer runs the new `orch view plugin refresh`: if the board plugin is linked (orch now remembers it, and asks `herdr plugin list` for links made by older versions) it is re-linked to `current`. Nothing happens when it was never linked, and a failure never stops the install.

- **The board popup no longer disappears silently.** Herdr closes a popup the moment its program ends, so any error in `orch board` made the popup flash and close before you could read it. Now:
  - if drawing the run fails, the board stays open, shows the error in one line and tries again when the run changes; the full traceback is saved in `~/.local/share/herdr-orchestra/board-error.log`;
  - if `orch board` ends by itself (a crash, or orch missing, or the folder is not a repo), the popup stays open with the error and where it is saved, until you press a key;
  - keys a terminal sends while the popup opens (focus or size replies) are ignored for the first half second, and Esc only closes the board when it is the Esc key, not the start of an escape sequence;
  - every close is noted in `~/.local/share/herdr-orchestra/board-last-close.log` (which key, after how long), so "it closed by itself" can be checked.
- `orch board` draws once only when it has no terminal for input or output (before, only output was checked, and a popup without a keyboard crashed).

### If you linked the plugin before 6.30.0
Run `orch view plugin unlink` and then `orch view plugin link` once (or just update to 6.30.0). Restart herdr if the popup still shows the old text.

### Not yet tried
- On real herdr: tested with the simulated herdr and in a real terminal (pty) only, including the popup cases above. The output of `herdr plugin list` is assumed to contain the plugin id; if it does not, the one-time unlink and link above still fixes it.
## [6.29.0] - 2026-11-27

The lead now knows its own question picker by name, so /orch-plan's questions open as a click list in every agent that has one. Before, the playbook only said "Antigravity's own picker" and showed a plain-text example, so an Antigravity lead asked its questions (and "Keep this team?") as numbered text you had to answer by typing.

Example: you start `/orch-plan` in Antigravity. `orch lead plan` now begins with `QUESTION PICKER you are Antigravity: ask ... with your built-in ask_question tool`, and the questions (where Goals live, storage, team) open as a numbered list you pick with the arrow keys, its suggestion first, with "Write-in..." for your own answer. The same goes for "Keep this team?", "Which step?" and "Which model?" after the plan.

### Fixed
- **`orch lead plan` names the lead's picker.** It finds which agent leads (its shell marks, or the kind herdr reports for the pane, which is how it finds Antigravity) and prints one `QUESTION PICKER` line: `AskUserQuestion` (Claude Code), `ask_question` (Antigravity), `request_user_input` (Codex), `orch_ask` (Pi), `question` (OpenCode), with each tool's limits. An agent with no known picker is told to ask in chat. When orch can't tell the agent, the line lists every name.
- **Codex: orch checks whether the picker is on.** Codex refuses `request_user_input` outside Plan mode ("request_user_input is unavailable in Default mode") unless `default_mode_request_user_input` is on. orch already turns it on for a lead it opens. Now `orch lead plan` reads `~/.codex/config.toml` and, where Codex's sandbox shows it, the command that started this Codex. On: use the picker. Off (a Codex you opened yourself): ask in chat, and tell you how to get the picker (`orch team codex`, or `default_mode_request_user_input = true` under `[features]` in `~/.codex/config.toml`). Can't tell (Codex's Linux sandbox hides its own process): try the tool once, and fall back to chat if it is refused.
- **Pi without orch's package** is told to ask in chat and to suggest `pi install npm:herdr-orchestra`.
- The plan playbook points to the `QUESTION PICKER` line, names `ask_question` for Antigravity, says never to write the choices as plain text when a picker exists, and counts Codex's "unavailable in Default mode" as "no picker". "Keep this team?" uses the same picker.

### Checked
- Claude Code 2.1.332, Codex 0.172.0 and Pi 1.7.0 were started for real, with a fake model that calls each picker tool. Claude Code (in the lead's `acceptEdits` mode): the picker opened and the answer came back. Codex with orch's lead flag: the picker opened and the answer came back. Codex opened without it: the tool is listed but answers "unavailable in Default mode". Pi with orch's extension: `orch_ask` opened and saved `.orchestrate/questions.md`.

### Not yet tried
- **Antigravity was not run** (its download is blocked where this was built). The tool name `ask_question` comes from Antigravity's `/grill-me` docs and from other projects that show its questions (agy 1.5.x). Please try one `/orch-plan` with a question in Antigravity.

## [6.28.0] - 2026-11-27

### Changed
- **The README and the website say herdr-orchestra is in beta.** A "status: beta" badge and a short note at the top of the README, a BETA line in the homepage hero and a note at the top of the docs introduction say the project is in active development and that commands, plan format and behaviour may still change. Versions stay on 6.x: going back to 0.x would make `npx herdr-orchestra@latest` and installed copies treat new releases as older.

## [6.27.0] - 2026-11-27

`/orch-board` in Pi: open the run board without leaving Pi.

Example: you lead a run from Pi, inside herdr. Type `/orch-board` and the board opens as a popup in the repo you are in, the same popup the board key (`prefix+a`) opens. Close it with `q`. In a plain terminal (no herdr), `/orch-board` starts `orch view` in the background and shows its address, `http://127.0.0.1:...`.

### Added
- **`/orch-board`** (Pi). Inside herdr it opens the board popup with `--cwd` set to your repo. If herdr refuses (for example the plugin is not linked) it says why, points to `orch view plugin link`, and opens the browser page instead. Without herdr, or without the `orch` command, it says what to do (`/orch-setup`).
- Subagent mode needed no change: `orch sub` already records each milestone's start and finish in `state.json`, so the board and `orch view` show them as in panes mode.

### Not yet tried
- With a real Pi window and real herdr: tested with a stand-in for Pi's API and a fake `herdr` command.
## [6.25.0] - 2026-11-27

You choose the model and thinking level of each milestone and of the reviewer, right after the plan. Before, a milestone only had a level (small, medium, high) and went to any coder of that level; to change a model you edited `Workers:` in plan.md by hand, and nothing stopped orch from moving the milestone to another model later.

Example: after `/orch-plan` shows the plan, the lead shows the team table (M1 codex-2 gpt-6.2-sol medium, M2 codex-1 gpt-6-luna high, Reviewer gpt-6.2-sol medium) and asks "Keep this team?". You pick "Change a step", then M2, gpt-6.2-sol, low. The lead runs `orch plan model M2 gpt-6.2-sol@low`: M2 is locked to Sol on low thinking, no coder ran that, so `codex-3 (codex: gpt-6.2-sol@low)` joins the team and `orch team up` opens its panel when you say go. Later, "M2 use luna high" in the lead's chat changes it again.

### Added
- `orch plan team`: one row per milestone and one for the reviewer, with its coder, model, thinking level and whether you chose it; then the models and thinking levels you can pick (your tool's own list, from `codex debug models` for Codex) and the ones never allowed.
- `orch plan model <Mn|reviewer> <model>@<thinking>` (also `M3 gpt-6.2-sol low`): writes `Model:` on the milestone, or the model on the `Reviewer:` line. A new coder joins `Workers` when none runs that model. `auto` takes a milestone's lock off. It refuses a model the policy blocks (Astra) and a thinking level the tool doesn't have, and says what to do when the milestone is already being built or has landed, or the reviewer's panel is open on the old model.
- The plan playbook: only after the plan is shown (full and quick runs), the lead shows the table and asks "Keep this team?" in its question picker, then one question at a time: which step, which model, which thinking. Without a picker the developer types `ok` or `M3 sol low`.
- Registry key `efforts`: the thinking levels a tool accepts (Codex: low, medium, high, xhigh, max).

### Changed
- A milestone with `Model:` is a lock: only coders on exactly that model take it. orch never moves it to another model by itself: `orch escalate` says NO_ESCALATION, and `orch dispatch --to` a coder on another model or `--tier` is refused. The run playbook has a hard rule for the lead: the developer's model choices stay until the developer changes them.
- `orch sync` stops when a `Model:` line names a model no coder in `Workers` runs (and names the command that adds one), or a blocked model.
- `orch plan show` says "locked by you to <model>" on a locked milestone's card.

### Not yet tried
- With a real lead's question picker and real Codex panels: tested with orch's simulated agents.

## [6.24.0] - 2026-11-27

Frontend and backend, in one repo or in two. Before, a run belonged to the one git repo you started it in: frontend and backend in separate repos could not be one run, two runs side by side both called their agents `codex-1`, and in a monorepo every milestone waited for the whole repo's tests.

Example: `~/work/shop/` holds two git repos, `frontend/` and `backend/`. The lead writes one plan in `~/work/shop/.orchestrate/plan.md` with `Repos: frontend, backend`, M1 (`Repo: backend`, the endpoint) and M2 (`Repo: frontend`, the screen, `Depends on: M1`). The backend coder builds M1 in `backend-wt/backend-claude-1`, it lands on backend's `feature/discounts` after backend's check; then the frontend coder builds M2 in `frontend-wt/frontend-claude-1`, and it lands on frontend's own `feature/discounts`. `orch finish` opens one PR in each repo.

### Added
- **A workspace of several repos.** A plan whose header says `Repos: frontend, backend` (folders next to `.orchestrate/`, or `web=apps/web`) gives every milestone a `Repo:`. `orch sync` there writes each repo's own plan and syncs it, so each repo is an ordinary run: its own coders and reviewer (named after the repo: `frontend-claude-1`), worktrees, feature branch, check and PR. Per repo, optionally: `Check <repo>:`, `Setup <repo>:`, `Workers <repo>:`, `Reviewer <repo>:`.
- **Dependencies across repos.** `Depends on: M1` works when M1 is in another repo (the repo's plan shows `backend:M1`). The waiting repo's event manager stays up and says `waiting for another repo: M2 waits for backend M1`; `orch ready` and `orch status` say it too. It gives up after the usual idle time only when the other repo's event manager is not running.
- **One lead for every repo.** In the workspace folder, milestone commands (`orch dispatch M2`, `orch answer`, `orch set`, `orch approve`, `orch check M1`) go to that milestone's repo, and the others (`orch start`, `status`, `events`, `team up`, `autopilot`, `finish`, `resume`, `stop`) run in every repo. `orch autopilot` there runs every repo's event manager side by side. Inside one repo, orch works on that repo's run only.
- **A check per side in a monorepo.** `Check frontend: cd frontend && npm test` in the header and `Side: frontend` on a milestone: that milestone is checked in its coder's folder and when it lands with its side's command only. The plan's whole `Check command` still runs on the finished branch (a side's pass is never reused for it).
- `orch team <kind> --prefix <name>` starts every name of the team with `<name>-`.

### Fixed
- **Two runs on one machine could send work to the same pane.** herdr finds agents by name, and every run called them `codex-1`, `reviewer`, `lead`. `orch sync` now refuses a name another going run uses (it names that run's folder and suggests `<repo>-codex-1`), and `orch team <kind>` names the team after the repo while another run is going. One lead shared by the repos of a workspace is fine.

### Changed
- A plan header key may now end in a word with digits, dots or dashes (`Check web-app:`, `Workers api2:`).

### Not yet tried
- With real agents and real repos: tested with orch's simulated agents (two repos, a dependency across them, both branches and worktrees, the checks per side). Subagent mode (Pi) stays one folder: plan and run it inside one repo.

## [6.23.0] - 2026-11-27

Subagent mode now belongs to Pi only. Before, `orch setup --mode subagent` saved one machine-wide `"mode": "subagent"`, so every lead got Pi's subagent steps, even Antigravity, Claude Code or Codex.

Example: you turn on subagent mode in Pi, then plan a feature with Antigravity. Before, `orch lead plan` in Antigravity printed `SUBAGENT MODE (Pi, one window)` and told it to skip herdr and use Pi subagents. Now Antigravity gets the normal panes playbook, and Pi still gets subagent mode.

### Fixed
- **The mode is saved per agent**: `~/.config/herdr-orchestra/config.json` holds `"modes": {"pi": "subagent"}`. Any agent not listed uses panes mode.
- **Subagent mode is refused for agents that have none.** Only Pi has it today (through pi-subagents), so orch never gives another agent subagent instructions. `orch mode subagent --agent claude` says no. `orch setup --mode subagent` from a plain terminal saves it for Pi.
- **orch knows which agent is asking**: from `AI_AGENT` (Pi sets `pi`, Claude Code sets `claude-code_...`), then `PI_CODING_AGENT`, `CLAUDECODE`, `CODEX_*` or `OPENCODE`. When it can't tell (for example Antigravity), the agent gets panes. `--agent <kind>` or `ORCH_AGENT=<kind>` says it by hand.
- **An old Pi run no longer leaks into the next plan.** If the repo's last run was a Pi subagent run, another agent's `orch lead plan` / `orch lead run` still gets panes. `orch sync` gives a new plan subagent mode only when its `Lead:` is Pi and Pi's saved mode is subagent.
- `orch mode` shows this agent's mode, and the modes saved for other agents (`saved per agent: pi=subagent`).
- **herdr's sidebar could miss a short review.** The sidebar name (`reviewer · reviewing M2`) was only sent once per event-manager round, so a review that finished quickly never showed up there. Now it is sent as soon as a coder's job or a review starts. This also fixes a test that failed now and then in CI.

### Added
- `ORCH_MODE=panes|subagent` changes the mode for one command, for example `ORCH_MODE=panes orch lead plan` in Pi. `subagent` works only in Pi.
- `--agent <kind>` on `orch mode`, `orch setup` and `orch lead plan|run`.

### Changed
- An old config with `"mode": "subagent"` keeps working: orch reads it as Pi's only. The next `orch mode` or `orch setup --mode` saves it as `"modes": {"pi": "subagent"}` and prints `MOVED`. The Pi extension (`/orch-mode`) reads and writes the new format too.

### Not yet tried
- With real Pi and Antigravity windows. Tested with orch's simulated agents and the Pi extension test harness. Pi sets `AI_AGENT=pi` and `PI_CODING_AGENT=true` (checked in `@earendil-works/pi-coding-agent`); Antigravity sets no known mark, so it is treated as "not Pi" (panes).

## [6.22.0] - 2026-11-26

The board popup (`prefix+a`) now opens in the repo of the pane you were in. Before, it could answer "This folder is not a git repo with an orch run" even while a run was going.

Example: you are in the `rupee-flow` space with a run going and press `ctrl+b`, then `a`. The popup used to start in a folder that was not your repo. Now it starts in your pane's folder and shows the run.

### Fixed
- **The popup started in the wrong folder.** Herdr starts a popup in the plugin's own folder unless it is told otherwise. orch looked for the pane's folder under field names Herdr does not use, found none, and told Herdr nothing. It now reads Herdr's real fields: the focused pane's folder, else the space's folder, else its worktree. It prefers the folder whose repo has an orch run (also from a coder's worktree pane), and always passes the folder to Herdr with `--cwd`.
- When the popup still is not in a repo, it now says which folder it is in.
## [6.20.0] - 2026-11-26

The tests run in about 5 minutes instead of about 21. Nothing in orch changed, and no check was removed, skipped or made easier.

Example: `bash tests/parallel.sh` runs the 66 sections of `tests/run.sh` side by side, about 8 at a time, each in its own temp folder with its own fake herdr and fake agents. It finished in 300s with 764 checks passed, the same 764 checks by name as `bash tests/run.sh` gives one after another (1265s on the same machine).

### Changed
- **`tests/parallel.sh`** runs the sections of `tests/run.sh` side by side. Every section runs as written, with the same waits and timeouts, so a timing bug that shows only with slow agents is still caught. Sections that use what the section before them left behind run together in one group (the `JOINS` list). Three sections whose checks compare how long things take (7, 45, 58) run after the others, one at a time, on a quiet machine as in `tests/run.sh` (the `SOLO` list), so the load of the others cannot fail them. The run fails if a check fails, if a group stops early, or if any section did not print its title. `-j N` sets how many groups run at once, `--list` shows the groups, and `bash tests/parallel.sh 45` runs only the group of section 45, for quick runs while you work.
- **CI and the Release workflow** run `tests/parallel.sh`. `bash tests/run.sh` still runs everything one after another, as before.

### Fixed (tests only)
- **A check could fail for nothing on a busy machine.** `cmd | grep -q text` stops reading at the first match, so `orch` could hit "Broken pipe" while still printing its help, and `pipefail` then failed the check. All 127 such checks now use `qgrep`, a grep that reads everything. What each check tests is unchanged.
- Five things several sections use (`P1`, `MPLAN`, `PRS`, `stpy` and the fake agent programs in `$FAKEBIN`) are defined once at the top of `tests/run.sh` instead of inside the first section that used them, so any section can run on its own.

## [6.17.0] - 2026-11-26

A compact that ended quickly always gets its line in `orch story` now. Nothing else about compacting changed.

Example: `claude-1` finishes M1, gets `/compact`, and is idle again before the event manager looks at it. The next job (M5) was sent at once, and the line `claude-1's chat after M1 is now a short summary (/compact)` was never written (about 1 run in 10 in the tests). Now whichever step sees the compact end first writes that line, exactly once.

### Fixed
- **The "compact is over" line could go missing.** When the next job reached the agent before the event manager noticed the compact had ended, `orch send` / `orch review` dropped the compact silently. Both now write the story line (`<agent>'s chat after Mn is now a short summary`), and the event manager writes it only when it is the one that ends the compact. The work itself was never affected: the agent was idle and got its job.
- The test for it no longer depends on timing: section 60 checks the story lines, and a new check sends the next job before the event manager looks (it failed on 6.14.0).

## [6.15.0] - 2026-11-26

The lead's questions before planning now open in your agent's own question picker, so you click your answers instead of typing `1 a, 2 both, 3 no`. This works in every agent that has a picker, and chat stays the fallback.

Example: `/orch-plan add discounts` in Pi shows `Discount on the whole order or on each item?` with `(a) Whole order [Recommended]`, `(b) Each item` and `Custom answer...`. You pick, the answers are saved to `.orchestrate/questions.md`, and the plan follows straight away.

### Added
- **Native question rule** in the plan playbook (step 2a), for every lead: use your question picker when you have one (Claude Code `AskUserQuestion`, OpenCode `question`, Codex `request_user_input`, Pi `orch_ask`, Antigravity's picker), save questions and answers to `.orchestrate/questions.md`, and go straight on to the plan. If you close the picker, planning pauses and the lead never guesses. With no picker, the lead asks in chat as before. `grill:` is still one question at a time.
- **Pi: `orch_ask` tool** in orch's Pi package (Pi has no question tool of its own). It shows one picker per question, marks the suggestion `[Recommended]`, offers a custom answer, and saves the file in the main checkout's `.orchestrate/`, also from a worktree. Escape returns `cancelled`, and a Pi with no screen returns `no_ui`. A second round in the same planning is added to the file, and questions from an earlier plan are replaced.
- **Codex lead with its picker on.** New registry key `lead_flags`, added only to the lead's start command. For Codex it is `-c features.default_mode_request_user_input=true`, which codex-cli 0.172 lists as an "under development" feature. `orch team codex` and `orch agents launch codex --role lead` include it. Coders and the reviewer never get it, because a picker in an unattended pane would wait for nobody.

### Notes
- The real pickers were not tried by hand in Claude Code, Codex, OpenCode, Antigravity or Pi. The tests drive `orch_ask` with a stand-in for Pi's screen, and the extension type-checks against `@earendil-works/pi-coding-agent` 1.6.1. Antigravity's picker tool name is not documented, so the rule describes the tool instead of naming it.
- A Codex lead that is already open keeps working as before: it asks in chat. Start it again with `orch agents launch codex --role lead` to get the picker.
- `.orchestrate/questions.md` is no longer listed as "a plan file orch does not read" in the views and `orch sync` (orch reads it to tell planning from a run).

## [6.14.0] - 2026-11-26

A coder's and the reviewer's chat no longer keeps growing from milestone to milestone. When one is done with a milestone, orch types its tool's `/compact` into its pane while it is idle, so the tool swaps the long chat for a short summary. Every job orch gives an agent is already written down in files (`task.md`, `task.json`, fix and review files), so the next milestone loses nothing it needs.

Example: `claude-1` builds M2 and M2 lands. `claude-1` is idle, so orch sends `/compact`. When herdr shows it idle again, it gets `Read .orch-task/M4/task.md ...`. `orch story` reads `the event manager did: claude-1 finished M2: orch sent /compact so its chat does not keep growing`.

### Added
- **`/compact` between milestones**, on by default for Claude Code, Codex and AGY. orch sends it only while herdr shows the agent idle and it holds no job: as soon as its milestone lands, or just before it starts a different milestone (then that milestone waits until the compact is done). Never in the middle of work, never for a fix or review round of the same milestone, and never for the lead.
- While it compacts, the agent shows as `compacting` in `orch status`, `orch status --json`, `orch view` and `orch board`, and gets no new work. It is free again once herdr shows it idle for `ORCH_COMPACT_SETTLE_S` (10 s). Still working after `ORCH_COMPACT_MAX_S` (5 min): orch stops waiting and says so.
- **`orch config compact on|off`** (and `ORCH_COMPACT=0|1`) turns it on or off for this machine. `orch config` shows it.
- Registry keys **`compact`** (the command, `/compact`) and **`compact_min_version`**. AGY added `/compact` in 1.2.15: an older or unreadable `agy --version` means no compacting, said once in `orch story`, and `orch doctor agy` shows it. OpenCode, amp, Pi and Hermes stay off until their command is checked; `compact = "/compact"` in your `agents.toml` turns it on for a kind, `compact = ""` turns it off.
- Restart recovery: what each agent's chat holds and a compact in progress are kept across `orch sync` and `orch resume`. A compact that was cut short by a restart does no harm: the agent just gets its next job.
- Docs: [Compact between milestones](https://herdr-orchestra.vercel.app/docs/agents/#compact-between-milestones), the new keys and variables in Configuration, the command in Commands.

### Not yet tried
- With real Claude Code, Codex and AGY windows. It was tested with orch's simulated agents and herdr. The command name was checked in each tool's docs (AGY: from 1.2.15).

## [6.13.0] - 2026-11-26

The views no longer pass an old run off as the current one, and orch says when a plan file has a name it does not read.

Example: a developer saves the new plan as `.orchestrate/csv-import.md` and opens `orch view`. Before, the page still showed last week's `plan.md` milestones as if they were live. Now a note at the top reads "This is the last run (Categories): all its milestones landed 2 d ago. No run is going now" and "`.orchestrate/csv-import.md` is not used: orch only reads `.orchestrate/plan.md`. Rename or copy it to plan.md, then run `orch sync`."

### Added
- **Notes about old runs and unread plans** in `orch view` (a bar at the top), `orch board`, `orch status` (a `note:` line) and `orch status --json` (a `notices` list). They appear only when no run is going: the last run landed everything (`old_run`), `plan.md` changed after the last run (`plan_unsynced`), or a `.orchestrate/*.md` file that orch does not read is newer than the run (`other_plan`). Files orch writes itself (summary, story, pr-body, manual-tests) are never counted. While a milestone is being worked on there are no notes.
- **`orch sync` points out a plan it does not read.** With no `plan.md` it names the other `.md` file and says to rename it; with a newer file beside `plan.md` it warns and still loads `plan.md` as before.

### Not changed
- orch still reads only `.orchestrate/plan.md`, and one repo still has one run at a time.

## [6.12.1] - 2026-11-26

### Fixed
- **The run board key is now `prefix+a`, not `prefix+o`.** `prefix+o` is Herdr's own "open notification target" key, so Herdr kept its key and ignored ours. `orch view plugin link`, `orch view herdr-config` and the docs now give `prefix+a`, which no Herdr default key uses. If you added the old lines to Herdr's config, change `prefix+o` to `prefix+a` and restart Herdr.

## [6.12.0] - 2026-11-26

The website's run diagrams are now interactive. Nothing in `orch` changed.

Example: on the home page, pick the `orch resume` tab in the Herdr window and press step. The computer goes off for 1h49m in the middle of M2; the timers stop at 0:18:04, the coders' worktrees keep their files, and `orch resume` names the panes again and re-sends the work. Without that, M2 would read 2:07:04 against a 40-minute budget.

### Added
- **Herdr window, two modes.** `orch autopilot` plays one run: the lead plans and dispatches M1 and M2, two coders build in their own worktrees, the reviewer reads each diff without editing, and the event manager merges. `orch resume` plays a restart mid-milestone. Play/Pause, Step and Replay; nothing loops.
- **Stage inspector** under the run loop and the event loop diagram: `PLAN_READY`, `DISPATCHED`, `CODING`, `REVIEW_AUDIT`, `GATE_HOLD`, `MERGED`. Click or tab to a state, or to a node in the diagram, to see the command (`orch plan show`, `orch dispatch`, `orch answer`, `--defer`, `orch approve`), the role it wakes, the exact text that role gets, and the line it adds to `orch story`.
- **Role mapper** on the Agents page: pick the lead, the coders and the reviewer from the kinds in `agents.default.toml`, and copy the matching `agents.toml` roles and `plan.md` team lines (models from `models.default.toml`).
- **Timeline scrubber** in "How it works": drag it or use ← → to step through the run log. The pane states, the active and not-counted time, and the milestones on the branch diagram follow it. The example run now has a laptop sleep in the middle (14:22 to 16:11), logged as orch logs it.

### Changed
- Site motion: state changes take 150 ms or less, no blinking cursors or endlessly moving lines.
- `astro check` passes with no errors (the run loop diagram had 23 type errors).

## [6.11.0] - 2026-11-25

You can now watch a run as a picture: in your browser, in a Herdr pane, and in Herdr's own sidebar. Every view shows each milestone with a one-line description of what it is for, not only its id.

Example: run `orch view` and your browser shows the milestones as a graph. `M6 Docs page · Help page that explains the CSV import` is red, and clicking it shows the coder's question and the command `orch answer M6 "..."`. Herdr's sidebar meanwhile reads `codex-1 · M2 building` instead of just `codex-1`.

### Added
- **`orch view`: the run in your browser, live and view only.** The run ring (how many milestones are with the lead, coders, checks, reviewer, or waiting for you), a milestone graph with arrows for "needs this first", coloured by where each milestone is, with its plain description under it. Click a milestone for its question, the exact command to answer it, its steps and files. Also the agents (model, tier, what they hold), time and cost (against the lead's estimates, why a milestone took longer, tokens and cost per model), a replay slider that plays the run back from `events.jsonl`, and an optional browser alert when a milestone starts to need you. It updates by itself (Server-Sent Events) and never writes or locks the run. Listens on 127.0.0.1 only. `orch view --bg`, `stop`, `status`, `--port`, `--no-open`.
- **Phone view.** On a narrow screen the graph becomes a list and the milestone that needs you sits at the top. `orch view --lan` opens it to your phone on the same Wi-Fi, with a secret token in the link; without the token the page refuses. Off unless you ask.
- **`orch board`: the same run as text** for a Herdr pane, split or popup: the milestones as a tree with their descriptions, the agents, the last events. Arrow keys pick an agent, Enter jumps to its pane, `w` starts the browser view. `--once` prints it once.
- **Agent names in Herdr's sidebar.** The event manager tells Herdr what each agent does (`codex-1 · M2 building`, `reviewer · reviewing M7 (round 1)`, `codex-3 · free`) and puts a run line on the Space (`orch: 3/7 landed · 1 needs you`). Display only: Herdr still finds agents by their real name. Sent on a separate thread, only on changes, so it never slows the run (tested with a Herdr that takes 4 seconds per call). Names fade an hour after the last change; `orch finish` gives every agent its own name back. Needs Herdr 0.6.3+ (the extra rows 0.7.4+). `ORCH_SIDEBAR=0` turns it off.
- **`orch view herdr-config`** prints the sidebar rows (each agent's milestone description, the run line) and a popup key for Herdr's config. **`orch view plugin link|unlink`** links a small Herdr plugin shipped with orch that opens `orch board` as a popup (Herdr 0.7.4+). `orch view plugin link` now prints the key lines to paste into Herdr's config (`prefix+o`, which is unused in Herdr's default keys; Herdr keeps its own key if yours clashes).
- **`orch status --json`**: one stable run summary (`"view": 1`) that both views read, documented in `docs/contracts.md`.
- `orch status` prints the browser view's link (or how to start it), and the lead's "needs you" events carry a `SEE:` link straight to that milestone while the view runs.
- `orch doctor` says which views your Herdr supports.
- Docs: [Watch a run](https://herdr-orchestra.vercel.app/docs/watching/), and the new commands in Commands.

### Not yet tried
- The sidebar names, the plugin popup and the Enter-to-jump key with a real Herdr. They follow Herdr 0.9.5's documented commands (`pane report-metadata`, `workspace report-metadata`, `plugin link`, `agent focus`) and were tested with the simulated Herdr. The browser page was checked in Chromium (desktop and phone size).

## [6.10.0] - 2026-11-25

No agent ever pushes to main. This is now a hard rule, in words and in code: the lead, the coders and the reviewer (on any tool: Claude, Codex, Pi, OpenCode, AGY…) never push to `main`, `master` or the repo's default branch, and never merge a PR, in any situation, even when the developer asks. Work stays on the run's branch, `orch finish` pushes only that branch and opens a PR, and a person merges it by hand.

Example: mid-run you type "just push this to main". Before, an agent might have done it. Now the lead answers "I can't push to main, even when asked; the work is on feature/csv-import, `orch finish` pushes that branch and opens a PR, and you merge it", and if any agent still runs `git push origin HEAD:main`, git refuses it with `orch guard: REFUSED push to main`.

### Added
- **Pre-push guard.** `orch start` (and `orch lead plan` / `orch lead run`) installs `.git/hooks/pre-push`, which every coder's worktree shares. It refuses any push that would change `main`, `master`, the remote's default branch, or a branch added with `git config --add orch.protected <branch>`: a plain push, `HEAD:main`, a force push, `--all`, deleting main. A pre-push hook that was already there is kept (as `pre-push.orch-orig`) and still runs after the guard. Hooks kept inside the project (husky via `core.hooksPath`) are not written to: orch says so, and `orch guard --print` gives the script.
- **`orch guard [status|--print]`** installs the guard by hand, or reports it. With `gh` installed, `status` also asks GitHub whether `main` is protected and, if not, says where to turn on "Require a pull request before merging" (the one lock a `--no-verify` push or `gh pr merge` can't get around). `ORCH_GUARD_GITHUB=0` skips that question.
- **`orch doctor`** (with no agent named) reports the guard and fails when it is missing.

### Changed
- `orch sync` refuses a plan whose `Branch:` is a protected branch (`main`, `master`, the default branch); `orch start` and `orch finish` refuse to work on or push one.
- The rule is in every agent-facing text: the `orch-plan`, `orch-run` and `orch-explain` skills and commands (Claude, OpenCode, Pi), the plan, run and subagent playbooks (a new hard rule the lead gets at every wake-up, with the one-line refusal to give when someone asks to push to main), each coder's task file, the reviewer's prompt and the Pi coder and reviewer subagents. Agents are also told never to get around the guard (`--no-verify`, editing `.git/hooks`).

### Not yet tried
- With real agents. The guard was tested with real git pushes to a local remote (every refused form, worktrees, a kept hook, husky); the agents' refusal is in their instructions and was tested with simulated agents only.

## [6.9.0] - 2026-11-25

A new skill, `orch-explain`, makes any agent explain a concept, a code flow, a bug fix or an architecture change simply and visually.

Example: in Claude Code type `/orch-explain how does orch fix work`. The answer comes in four parts: 2–3 plain bullets with an everyday analogy, a small table of the parts involved, an ASCII flowchart under 65 characters wide (so it fits a narrow herdr pane), and a 3-row "why it matters" table, all using one example such as `Turn T1`.

### Added
- **`orch-explain` skill** (`skills/orch-explain/SKILL.md`), installed next to `orch-plan` and `orch-run`: one copy per agent through `orch agents sync`, recorded for `--uninstall`, checked by `orch agents check`. OpenCode gets a `/orch-explain` command; Pi loads it from the package (`/skill:orch-explain`). Unlike the other two it is not a thin wrapper: the playbook is in the skill itself and it needs no run.
- An `orch-explain` copy in a folder orch no longer uses (such as OpenCode's old `command/`) is recognised as orch's own and removed, like old `orch-plan` / `orch-run` copies, so no agent lists it twice.

## [6.8.0] - 2026-11-24

An all-Codex team (Codex as the lead, the coders and the reviewer) now runs without getting stuck and without an approval check on every orch command.

Example: before, a Codex lead typing `orch start` got "cannot create branch" (Codex's sandbox makes `.git` read-only), and `orch team up` or waking the lead failed (the sandbox blocks herdr's socket). Codex then asked its auto-review before running each one again. Now every Codex pane orch opens starts with two settings that open just those two things, so the commands work the first time.

### Fixed
- **Codex panes can reach herdr and the repo's `.git`.** The Codex launch command is now `codex --approve-for-me -c sandbox_workspace_write.network_access=true -c 'sandbox_workspace_write.writable_roots=["<repo>/.git"]'`. The first setting lets herdr's socket through (it also allows the internet); the second lets git make branches, worktrees and commits. Checked with the real codex-cli 0.172 (`codex sandbox`): without them git and the socket are refused, with them both work. `orch team up`, the "start it yourself" hints after a restart and `orch agents launch codex` all use it; a launch command may say `{git_dir}` and orch fills in the repo's `.git` folder.
- **A blocked lead is told how to fix it.** `orch lead plan`, `orch lead run` and `orch lead check` warn when the pane they run in can't reach herdr (Codex's sandbox with the network off) or can't write `.git`, and print the Codex command to restart with.
- **The Codex models were out of date.** orch knew only `gpt-6-luna` and `gpt-6-sol`, which Codex now calls legacy, and had no high Codex model, so every Codex plan warned.

### Added
- **Thinking levels in a model id.** `gpt-6.2-sol@low` means gpt-6.2-sol on low thinking (`-c model_reasoning_effort=low`). New registry key `effort_flag`. The Codex levels: small = `gpt-6-luna@high`, medium = `gpt-6.2-sol@low`, high = `gpt-6.2-sol@medium` (the lead and the reviewer). Astra stays blocked.
- **orch asks Codex for its models.** When `codex` is installed, `orch models` runs `codex debug models` (at most every 6 hours, cached; `ORCH_MODELS_TTL_S`, `ORCH_MODELS_DISCOVER=0` turns it off) and puts the newest Luna and Sol into the levels above, skipping models Codex hides or calls legacy. When Codex adds a new Sol, the next plan uses it without anyone editing a file. The family and thinking level of each tier are in `[discover.codex]` in `models.default.toml`, and your own `models.toml` can change them. If Codex can't be asked, the shipped entries are used.
- `orch team <kind>` prints the command to start your own lead pane on the strongest level.
- `orch doctor` says when your own launch command drops a part orch needs (new registry key `launch_needs`).

### Not yet tried
- A full run with real Codex windows. The sandbox settings and model names were checked against the real Codex 0.172; the run itself was tested with simulated agents.

## [6.7.2] - 2026-11-23

The website docs now have a Pi page: [Pi: setup and use](https://herdr-orchestra.vercel.app/docs/pi/). It walks through every step in order: install Pi, add the package (`pi install git:github.com/arunnarangali/herdr-orchestra`), type `/orch-setup` once, check with `orch version`, pick `panes` or `subagent` with `/orch-mode`, then `/skill:orch-plan <feature>` and say go. It also shows the config file for the subagents' models and `max_turns`, a table of the Pi commands, and what to do when something is off. No change to how orch works.

### Added
- **Docs: Pi page** (`site/src/content/docs/docs/pi.md`), in the sidebar under Agents. Installation, Agents and roles, Modes, Configuration and Commands now point to it, and Commands lists `orch mode`, `orch setup`, `orch sub next` and `orch sub done`.

### Changed
- README: the GitHub install line for Pi no longer pins the old v6.2.1 tag, and links to the new docs page.

## [6.7.1] - 2026-11-23

Pi now gets everything from 6.6.0 without a manual step. Pi's `/orch-plan` already ran the same `orch lead plan`, so the lead there asks first, writes `Door:` lines and new glossary words like everywhere else; its task files already had the project rules and the proof request; and a hard-to-undo milestone was already held. What was missing: the reviewer and coder subagent files written by an older orch kept their old text until you re-ran `orch setup --mode subagent`. This also brings in the 6.7.0 agent text (descriptions that say "only for orch runs", the reviewer's `disallowed_tools`) with no step from you.

### Fixed
- **Pi subagents refresh themselves.** In subagent mode, `orch lead run` and `orch sub next` rewrite `~/.pi/agent/agents/reviewer.md` and `coder.md` when orch wrote them and their text is from an older orch, so the reviewer asks the two questions (`[spec]` and `[rules: …]`) and the coder writes its `PROOF:` line. They print `UPDATED <file>` when they do. A file you edited yourself (the orch line removed) is never touched. Restart Pi if a subagent it already started should use the new text.
- Tests check that Pi's `orch-plan` skill stays the same as the main one, and run the 6.6.0 features in subagent mode.

## [6.7.0] - 2026-11-22

The coder and reviewer agents now follow Claude Code's subagent guide (code.claude.com/docs/en/sub-agents): each agent does one job, has only the tools that job needs, and has a description that names exactly when to use it.

Example: your reviewer pane is Claude Code. `orch team up` now starts it as `claude --permission-mode acceptEdits --disallowedTools Edit,NotebookEdit --model opus`, so it can read the change and write its review file, but it cannot "just fix" the code itself and slip an unreviewed change into the milestone. In Pi subagent mode, asking Pi "fix this typo" in a normal chat no longer starts orch's `coder`: its description now says it is only for orch runs.

### Added
- **Read-only Claude reviewer.** New optional registry key `review_launch`: the command for the reviewer pane. Claude Code's turns off `Edit` and `NotebookEdit` (it keeps `Write` for its review file). `orch team up` uses it for the reviewer, the "start it yourself" hints after a restart show it, `orch agents launch <kind> --role reviewer` prints it, and `orch doctor` checks its flags too. A kind without it starts its reviewer like a coder, as before. If your own `agents.toml` sets `launch` for a kind but no `review_launch`, your `launch` is used for the reviewer too.
- **Pi subagents: `max_turns`.** `"max_turns": 80` under `subagent.coder` or `subagent.reviewer` in `~/.config/herdr-orchestra/config.json` stops a looping subagent after that many turns. The subagent playbook tells the lead to resume a coder that stopped early once, then ask you. Not set: no limit, as before.

### Changed
- **Pi subagent descriptions** say they are only for herdr-orchestra runs, so Pi does not pick `coder` or `reviewer` for other work. The Pi reviewer also lists `disallowed_tools: edit, write`, so an extension's edit tool cannot reach it either. Run `orch setup --mode subagent` (or `/orch-mode subagent` in Pi) to refresh the two agent files.

## [6.6.0] - 2026-11-22

Three upgrades that make plans and reviews follow your project, and show you where the risk is. Each one stays out of the way when you don't use it: a repo without the new files, and a plan without the new lines, run exactly as before.

Example: you ask for "add discounts to orders". The lead reads the code and your `docs/glossary.md` and `docs/adr/`, then asks you 3 questions in one message before it writes any plan. You answer `1 whole order, 2 both, 3 no`, and the plan is written once. M2 (a new column on a 2-million-row table) is marked hard to undo. The reviewer of M3 reports `[spec] AC2 not met: a negative discount is accepted` and `[rules: ADR 0001: money is whole paise] discount kept as a decimal` separately. M2 waits for your `orch approve` with its coder's proof (`migration ran on a copy: 2M rows in 14s, no lock`), and the PR shows a table of what is hard to undo and how much each milestone could break.

### Added
- **House rules.** Optional files in your repo: `docs/glossary.md` (your words, and words to avoid: `- **Discount**: money off an order total. Avoid: coupon, promo`), `docs/adr/*.md` (decisions already made) and `docs/coding-standards.md`. Each coder's task file gets a short "Project rules" block: only the glossary words its milestone uses (orch matches the words, so a long glossary costs nothing extra), one line per decision, and where the coding rules are. task.json lists them under `project_rules`. The plan header `Docs: <folder>` names another folder.
- **Two-question review.** The reviewer answers separately: `spec` (did it build what was asked, no more and no less? orch tells it which files changed outside Likely files) and `rules` (does it follow the repo's written rules? it names the rule). It is told not to report what the check command already catches. `review-N.json` findings get `axis` and `rule` (both optional: older reviews read as before). Blocker and suggestion lines carry `[spec]` or `[rules: <rule>]`. The summary has "Review findings: spec and rules" with the rules broken most often, and `orch report` (and `--json`) counts them. Pi subagent mode's reviewer gets the same two questions.
- **Lead asks first.** Plan playbook step 2a: after research and before any plan, the lead asks what only you can decide, all in one message, each question with 2 or 3 choices and its own suggestion, then waits. No questions when the code settles everything. Start a request with `grill:` for one question at a time. Your answers go into the plan where they apply. The questions are kept in `.orchestrate/questions.md`, and `orch lead run` refuses to start a run from an older plan while they are unanswered (your answer is planning, not "go").
- **New words and decisions get written down.** A plan can list `## Glossary additions`; the milestone that brings the word (or a hard-to-change decision, as `docs/adr/NNNN-*.md`) writes it, through an acceptance criterion. `orch sync` warns when the plan uses a word the glossary says to avoid, when a new word has no milestone with `docs/glossary.md` in its Likely files, and when an acceptance criterion names a glossary or decision file that is not in the milestone's Likely files. `orch plan show` lists the new words.
- **Risky-change label.** `Door: one-way (why)` on a milestone that is hard to undo once it runs (a migration on real data, a public API others call, deleting data, sending emails). It always waits for your `orch approve`, even when no file looks risky, and its coder is asked for proof (`proof` in the result file, or a `PROOF:` report line). `Risk hold: off` still turns every hold off (`orch sync` warns). A quick run is never one-way (`orch sync` refuses it).
- **Blast radius.** orch measures how much each milestone could break, with no AI: risky files, how many milestones build on it, shared hotspot files, deleted files, its size. Small, medium or large, with the reasons. The hold message and `orch status` show it with the proof; the summary (and so the PR) gets an "Undo and blast radius" table when something in it is hard to undo or more than small; `orch report` lists it too.

### Fixed
- When a held milestone was the last thing in progress, the event manager could stop before it said "is HELD for your approval" (and before the desktop notification): it now handles a background merge that just ended before it stops.

### Changed
- The `orch-run` skill no longer claims the developer's answers to the lead's questions before the plan exists.
- Docs: new Q&As (why the lead asks first, how to give the agents your rules, what "hard to undo" means), the plan file fields `Docs:`, `Door:` and `## Glossary additions`, the two-question review, and the contracts.

## [6.5.0] - 2026-11-22

Subagent mode is now set up from inside Pi with one slash command. Before, `/orch-mode subagent` only saved the mode and printed `NEXT run orch setup --mode subagent`, which you had to run in a separate, normal terminal. Now the slash command does that work itself.

Example: in Pi you type `/orch-mode subagent`. Pi shows

```
mode: subagent (saved in ~/.config/herdr-orchestra/config.json)
WROTE   ~/.pi/agent/agents/coder.md (model: the same as the lead)
WROTE   ~/.pi/agent/agents/reviewer.md (model: the same as the lead)
INSTALLED npm:@tintinweb/pi-subagents: ...
Done: subagent mode is ready. Plan with /orch-plan as usual.
```

then reloads itself so the `Agent` tool is there. Type `/orch-plan` next. No terminal needed.

### Changed
- **`/orch-mode subagent` sets subagent mode up.** It runs `orch setup --mode subagent` (saves the mode, writes the coder and reviewer agent files, runs `pi install npm:@tintinweb/pi-subagents`). When the `orch` command is missing or older than the Pi package, it runs this package's installer with `--mode subagent` instead, which does the same after installing `orch`. When pi-subagents was just installed, Pi reloads by itself (`ctx.reload()`), so there is no restart either. If a step fails (no `pi` on PATH, a model the policy denies), it says what failed and to type `/orch-mode subagent` again after fixing it. `/orch-mode panes` is unchanged.
- **`/orch-setup --mode subagent`** (or `/orch-setup subagent`) installs `orch` and sets subagent mode up in one go. `/orch-setup` alone still installs `orch` and, when the saved mode is subagent, sets it up too.
- The terminal stays supported: `orch setup --mode subagent` works as before; its `NEXT` and `INSTALLED` lines now mention the Pi slash command. The subagent playbook tells the lead to point the developer at `/orch-mode subagent` when the `Agent` tool is missing.

## [6.4.0] - 2026-11-21

At the end of a run, the things you should try by hand now come to you as a plain numbered list: `orch finish` prints them, and the lead posts them in its chat. Nothing else changes: the lead writes the same "Manual verification checklist" in the summary as before, and orch reads it from there.

Example: you run `orch finish` in a terminal. It ends with

```
MANUAL TESTS: 2 to try by hand before you merge (from the summary's Manual verification checklist):
  1. Open /settings, click Save → a green "Saved" note appears
  2. Open /settings on a phone → the form fits the screen
```

and the lead's chat shows "Try these by hand before you merge:" with the same two lines, next to the PR link.

### Added
- **Manual tests at `orch finish`.** It reads the summary's "Manual verification checklist" (any heading level, or a bold line) and prints it as a numbered list after the push and PR lines, also with `--no-push`. It says so when the lead wrote `Nothing to check by hand: <why>`, and when the checklist is not written yet. The list is also saved in `.orchestrate/manual-tests.md`.
- **`orch manual`** prints the same list again, at any time (also while the event manager runs).
- **`FINISHED` lead event.** With a lead in the run, `orch finish` queues `FINISHED` (pushed or not, the PR link, how many manual tests) and wakes the lead. `orch events` prints the list under it, and the playbook row tells the lead to post it in its chat, numbered and word for word. When the lead ran `orch finish` itself (from its own pane), it is not woken: the output tells it to post the list. In a subagent run the output tells the lead the same.

### Changed
- **ALL_DONE:** the lead now lists the manual checklist items themselves in its chat (it used to give only how many there are), so you can try them before you run `orch finish`. Same in subagent runs.

## [6.3.0] - 2026-11-21

Moving a milestone away from a coder now really stops that coder. Before, `orch set M7 paused` only typed a STOP note into the coder's pane and marked the coder free at once. An agent in the middle of a step (agy, for example) only reads a typed message after that step, so it kept editing files while `orch status` showed it as free, and it could be handed the next milestone.

### Fixed
- **A paused or moved milestone's coder is interrupted, and stays busy until it has stopped.** orch first presses the agent's interrupt key (Esc, like you would), waits a few seconds for it to go idle, then types the STOP note. Until herdr shows the coder idle (and it stays idle for 10 seconds), `orch status` shows `state=stopping M7 (told to stop 0m40s ago ...)`, it is not picked for new work, and `orch prepare` refuses it (`BUSY rs-agy-1 is still stopping M7`). If it is still working 90 seconds later, the event manager presses the key again (twice at most) and says so in the log. Example: `orch set M7 paused` prints `STOP_NOTE M7 -> rs-agy-1: interrupted (esc) and told to stop ...` and `STOPPING rs-agy-1: herdr still shows it working; it stays busy ...`. For an agent herdr can't watch, orch says to look at its pane before giving it new work.
- **`orch team up` no longer renames the lead's pane.** When the reviewer's pane was missing, team up looked for a pane of the same kind in the repo folder and could pick the lead's own pane, name it `rs-reviewer`, and then `orch start` refused with NO LEAD. The lead's pane, and the pane you run `orch team up` in, are never given a coder's or the reviewer's name now.
- **`orch lead whoami` and `orch lead run` keep the plan's lead name.** `whoami` always named the pane `lead`; `lead run` used the name from the last `orch sync`. Both now use `Lead:` from plan.md (then the run's state, then `lead`), so `Lead: rs-lead` stays `rs-lead`.
- **`--help` never runs the command.** `orch team up --help` used to open panes. Now `orch <command> --help` (or `-h`) prints that command's help and exits; `orch --help` exits 0.
- **The reviewer starts in the repo folder.** herdr can start a split pane in the folder of the pane it splits from (a coder's worktree), so team up now starts each agent with `cd <its folder> && <launch command>`.

### Added
- **`orch free <worker>`**: you checked the pane and the coder that was told to stop has stopped, so it can take work again now.
- **`interrupt_keys` in the agent registry**, per kind, as herdr names keys: `["esc"]` for Claude Code, Codex, agy, Amp and Hermes, `["esc", "esc"]` for OpenCode, and `["esc"]` for Pi and for any kind that does not set it. Override it in `~/.config/herdr-orchestra/agents.toml`.
- **`orch sync` warns when plan.md changed under a running milestone.** A coder works from the task.md it got, which is not rewritten mid-work, so an edit to that milestone's plan text does not reach it by itself. sync now says, for example, `WARN: M7 changed in plan.md, but rs-claude-1 is already working from its old task.md ... orch set M7 paused, then orch dispatch M7`. Answers (`Notes from user`) still reach the coder as before and give no warning.
- `orch status` says `free, but herdr shows it working` for a coder with no task whose pane is busy.
- Tests (section 49): the interrupt key before the STOP note; the stopping coder is not free in status, pick, prepare or ready; the event manager presses the key again; it is free once idle; `orch free`; the interrupt keys per kind; team up leaves the lead's pane and its own pane alone; the reviewer starts with `cd` into the repo; whoami and lead run use the plan's lead name; `--help` and `-h` run nothing; the plan-changed warning. Section 44's whoami test now expects the plan's lead name instead of `lead`.

## [6.2.1] - 2026-11-21

Fixes `/orch-setup` and `/orch-mode` not working in Pi when an older `orch` is already on the machine.

### Fixed
- **Old `orch` next to the new Pi package.** If the `orch` command installed on the machine is older than the Pi package (for example 6.1.0 with package 6.2.0), it does not know `orch mode` or `orch setup`, so `/orch-mode` failed with a bare `usage: orch <command>`. Now Pi says at start-up: `this Pi package is 6.2.0 but the orch command on this machine is 6.1.0 ... Type /orch-setup to update it`. `/orch-mode` still saves your choice (and says the old orch does not know modes yet), and `/orch-setup` installs the matching `orch`, switching the active version to the package's.

### Changed
- README: `pi install git:github.com/arunnarangali/herdr-orchestra@v6.2.1` is listed as a way to install the Pi package straight from GitHub (works without the npm package).

## [6.2.0] - 2026-11-21

herdr-orchestra is now a Pi package, and runs can use a second mode: everything in one Pi window, with the coder and the reviewer as Pi subagents. Nothing changes for anyone who doesn't pick it: `panes` stays the default, runs from older versions are panes runs, and Claude Code, Codex, OpenCode, Amp, Hermes and Antigravity see the same skills and commands as before.

### Added
- **Pi package.** `pi install npm:herdr-orchestra` gives Pi the `orch-plan` and `orch-run` skills and the `orch-mode` extension. `package.json` has the `pi-package` keyword and a `pi` block; only Pi reads them. The extension shows the mode in Pi's footer (`orch: subagent`), tells Pi the mode on every turn, and adds `/orch-mode [panes|subagent]` and `/orch-setup` (installs the `orch` command from the package, needed once). Pi's YAML reader rejects the `orch-plan` skill's description as written, so Pi loads a copy with the same text in quotes (`pi/skills/orch-plan`); every other agent keeps the original, unchanged, and a test checks the two say the same thing.
- **Two modes.** `panes` (default): coders and the reviewer in herdr panes, driven by the event manager, as before. `subagent`: one Pi window; the lead starts the `coder` and `reviewer` subagents (the `Agent` tool of `@tintinweb/pi-subagents`), one milestone at a time. `orch mode [panes|subagent]` shows or switches it; the choice is saved in `~/.config/herdr-orchestra/config.json`, and each run keeps the mode it was planned in (`orch_mode` in `.orchestrate/state.json`; a state file without it is a panes run). A run's mode is not switched while a milestone is in progress.
- **`orch setup [--mode panes|subagent]`**, also `npx herdr-orchestra@latest --mode subagent` and `orch team up --mode subagent`: in subagent mode it writes `~/.pi/agent/agents/coder.md` and `reviewer.md` from the config (model and thinking level; the reviewer cannot edit files) and installs `npm:@tintinweb/pi-subagents`. A denied model is refused; a file you edited yourself is never overwritten. In panes mode it does nothing.
- **`orch check [Mn]`**: runs the plan's check command in the main folder and prints `CHECK PASS`, or `CHECK FAIL` with the last 30 lines (exit 1). A pass is reused by `orch finish` when the files did not change.
- **`orch sub next` / `orch sub done Mn`** (subagent mode): the next ready milestone and its task file; save a finished one (orch commits it on the feature branch, holding risky changes for `orch approve` as in panes mode). `orch finish` works the same at the end.
- **`orch lead run` in subagent mode** prints the new `playbooks/subagent.md` (coder → `orch check` → reviewer → `orch sub done`, then the summary and `orch finish`); `orch lead plan` starts with a short note on the subagent team. The `orch-run` and `orch-plan` skills are unchanged.
- **`pi` in the agent registry**, so Pi can also be a lead, coder or reviewer in panes mode (herdr detection of Pi is unverified, so orch relies on its done file).

### Changed
- In a subagent run, `orch dispatch` and `orch autopilot` refuse with a clear message (there is no event manager), and `orch answer` never starts one.

## [6.1.0] - 2026-11-19

The website gets a new look: a dark, terminal-style design. Every page keeps the same words, links and features; only the design changed.

### Changed
- **Terminal-minimal design.** A near-black background, thin 1px lines, square corners, no shadows, and one amber accent colour. Headings, navigation, buttons and labels use a monospace font (JetBrains Mono); explanations stay in Inter. The docs use the same colours and fonts. The site opens in dark mode; light mode is still one click on the theme button.
- **Diagrams restyled.** The run graph, the event-loop picture and the branch picture use the new colours and square boxes, and animate as before.

### Added
- **"How it works" in four steps, with a live terminal.** On the homepage and the How it works page: the run as four numbered steps (01 plan, 02 say go, 03 run, 04 pull request), a data-flow diagram that lights up the step you are on, and a terminal that replays one run with real `orch` commands and log lines (`orch sync`, `orch plan show`, `orch dispatch`, the event manager's log, a `SAY:` line, `orch finish`). It has Play, Pause, Step and Restart buttons; click a step to jump to it. With reduced motion turned on, the whole log is shown at once.

## [6.0.0] - 2026-11-19

A major version for a major performance change: how fast work moves from a coder to the reviewer, the branch and the lead. Plans, commands and files work as before; three new defaults change timing (early review, auto dispatch, no repeated branch check), and each can be turned off with one plan line.

It also makes a run easier to follow: the plan comes as short cards in plain words (`orch plan show`), the lead says in its chat what each event was and what it did, and `orch story` keeps the whole run as a diary.

Coders' finished work reaches the reviewer, the branch and the lead faster. Example: M5 and M6 finish at the same second and your check takes 10 seconds. Before, the event manager ran M5's check and did nothing else meanwhile, then M6's check, then the same check again on the branch for each one: M5 landed about 32 seconds after it was done. Now the checks run in the background, the reviewer already reads M5 while its check runs, and a check that already passed on exactly these files is not run again: M5 lands about 13 seconds after it is done. How the work is checked, reviewed and committed is the same; it is still one event loop that reacts to events.

### Changed
- **Checks run in the background.** A check works like `fetch()` in a browser: the event manager starts it, keeps handling the other events (reviews, fixes, new milestones, the lead's answers), and the check's end arrives as one more event. One check runs at a time by default, so two test suites never fight over your machine; `Parallel checks: 2` in the plan header allows two. `orch status` shows `[check running 0m04s in its folder]`.
- **No double check when nothing changed.** In worktree mode each milestone was checked in the coder's folder, then again on the feature branch. When nothing else landed in between, the branch gets exactly the files that already passed, so the second check is skipped and the log says `SKIPPED_CHECK M5: ...`. If another milestone landed first, the branch check still runs. `Branch check: always` brings back the old behaviour, for a check that depends on more than the files (the branch name, the clock, a running service).
- **Reviews go first.** A milestone waiting for the reviewer is handled before anything else in each loop, so a free reviewer gets the next review at once.
- **Early review.** A `Review: yes` milestone goes to the reviewer while its check runs (`Early review: off` to wait for the check). If the check fails, the coder gets one fix job with the check output and the reviewer's blockers together, and that review round does not count against the review limit.
- **Auto dispatch.** When a milestone lands and that unlocks the next one (M6 depends on M5), M6 starts at once and the lead gets `AUTO-DISPATCHED M6: started by the event manager as soon as M5 landed`, instead of waiting for the lead to wake up and run `orch dispatch M6`. The first milestones of a run still wait for the lead's go. `Auto dispatch: off` makes every milestone wait for the lead, as before.

### Added
- **The plan in plain words.** Each milestone gets a `Plain:` line: one sentence on what you get, in everyday words. `orch plan show` prints the plan as short cards, for example `M2 Categories list — the screen where you see and add categories` / `Waits for: M1 (needs the category model)` / `Built by: claude-1 (sonnet) · about 40m · reviewed by reviewer`, then the order (`1. M1 and M2 at the same time`, `2. M3 (after M1 and M2)`). After planning, the lead shows you these cards instead of the whole plan file. The coder's task file leaves `Plain:` out.
- **The lead says what happened.** `orch events` gives each event a `SAY:` line in plain words, for example `SAY: M4 (Totals) is paused: the coder asks: which currency should totals use, INR or multi?`, and tells the lead to write it in its chat, with what it did about it, before it stops. A wake-up no longer ends silently.
- **The run diary.** `orch story` prints every event in plain words and what the lead did about it (dispatch, answer, defer, fix), in time order: `16:01  what happened: M4 (Totals) is paused ...` / `16:01  the lead did: M4 (Totals) got the answer "INR only" and goes back to claude-1`. It is saved in `.orchestrate/story.md`.
- **No AI credit on the run's PR.** `orch finish` opens the PR from `.orchestrate/pr-body.md`: the summary without lines like `Co-Authored-By: Claude ...`, `🤖 Generated with [Claude Code]` or a session link (a person's `Co-authored-by` stays; `summary.md` is left as written). orch's own commits never had such lines. A commit an agent made by itself with its own credit is named before the push: `WARN 1 commit(s) on feature/x credit an AI tool`. Without `gh`, finish prints the title and the PR text to use, and the lead is told never to add a credit line.
- **Wait times.** The log says what a finished milestone waited for, for example `M6 waited 0m03s for M5's check`, `M5 -> claude-1 — it waited 0m40s for the lead's dispatch`, or `(M6 waited 0m12s for the reviewer)`. The summary has a new table, **"Waiting: time milestones sat still"**, with each milestone's waits.
- Tests (section 47): orch's commits credit only the developer; the PR text has no AI credit lines but keeps a person's co-author; summary.md is unchanged; an agent's own credited commit is named, and only that one; the no-gh message.
- Tests (section 46): the plan cards, waits and order, the missing-`Plain:` warning, `Plain:` kept out of the coder's task, `plan show` and `story` while the event manager runs, a SAY line for each event and the "before you stop" line, the diary in order with the lead's dispatch, answer and fix, the diary kept across `orch sync`.
- Tests (section 45): reviews come back while a check still runs; the check-slot wait is logged; status shows the running check; the first milestone to land skips the branch check and the second runs it; `Parallel checks: 2`; `Early review: off`; a failed check and a review blocker become one fix round; auto dispatch and its `AUTO-DISPATCHED` event; the Waiting table.

## [5.11.0] - 2026-11-19

Fixes a bug where the lead was never given its name, so orch could not wake it. Example: you run the plan and the run in a Claude Code pane, four agent panes are open in the same folder, and the lead never ran the `herdr agent rename` line its playbook asked for. The run went ahead anyway, M4 landed, and the lead only learned the run had finished when you asked. The log said "can't tell which pane is lead" at the start and "exited (code 0)" at the end, which read like a normal finish.

### Fixed
- **The lead is named by orch, not by a playbook line.** `orch lead plan`, `orch lead run`, `orch lead whoami`, `orch start` and `orch dispatch` run in the lead's own pane, so they name that pane `lead` themselves (`NAMED   this pane (w7:p1) is now \`lead\``). They use the pane id herdr gives the shell (`HERDR_PANE_ID`), never the focused pane, never take the name from another pane that runs an agent, and never rename a coder's or the reviewer's pane.
- **No run starts without a lead that can be woken.** If herdr has no agent named `lead` and the pane can't be named, `orch start` and `orch dispatch` stop with `NO LEAD` and the exact command, for example `herdr agent rename w7:p1 lead`, and change nothing. (`Lead mode: off` runs are not checked.)
- **`orch status` shows it:** `!! LEAD NOT FOUND` with the fix, next to the lead line.
- **The event manager says it loudly.** At its start: `!! LEAD NOT FOUND: the lead (lead) can't be woken`. At ALL_DONE: `ALL_DONE, but the lead (lead) was NEVER WOKEN`. Its last line is now `STOPPED: the event manager finished the run (exit 0) — but the lead \`lead\` was never woken ...: 2 event(s) wait for it`, instead of `exited (code 0)`. A wake-up that herdr answers with `agent_not_found` counts as "lead not found", so the manager no longer waits two more minutes for it.

### Added
- Tests (section 44): dispatch and start refuse without a lead and change nothing; the lead's own pane is named; a shell pane, a coder's pane or a name another pane holds are never used; a wake-up's `--section` asks herdr nothing; the start warning, the ALL_DONE warning and the last log line. The test herdr now answers `agent_not_found` when an agent it has no name for is prompted, as real herdr does.

## [5.10.0] - 2026-11-18

The lead reads less text, and coders get a cleaner task, with no change to how a feature is built or checked. Example: a quick run ("make the login button blue") used to read the whole 31 KB planning playbook; now it reads about 15 KB. A run with 15 wake-ups no longer has the lead print the 17 KB run playbook again on each one. The check command, acceptance criteria, reviews, risk hold, fix rounds and summary work exactly as before.

### Changed
- **Wake-ups.** The orch-run skill and the `/orch-run` commands run only `orch events` when the lead is woken, not `orch lead run` again. `orch events` now prints, under `WHAT TO DO`, the lead's hard rules and the playbook's own rows for the events it shows, word for word (on ALL_DONE: all of section 3). So a lead whose conversation was compacted, or a fresh session, still has every rule it needs.
- **Planning in parts.** `orch lead plan` prints the start (role, preflight, research, quick or full, and the split test from step 4b). A quick run then runs `orch lead plan quick` (the tiers, estimate, check command and milestone rules, word for word from the full process); a full plan runs `orch lead plan full` (steps 3 to 10). Start + full is every line of the old playbook, so full plans read the same rules as before.
- **Coder task file.** `task.md` leaves out the lines only orch uses (`Depends on`, `Why separate`, `Prefer`, `Tier`, `Needs`, `Model why`, `Estimate`, `Review`, `Parallel`; `Role` stays at the top as the coder's role) and lists the acceptance criteria once, with their ids. "Notes from user", where the developer's answers go, is kept as written. All of it is still in `plan.md` and `task.json`.
- **herdr commands.** The plan playbook writes out the three herdr commands the lead uses (`herdr agent list`, `herdr agent rename <pane id> <name>`, `herdr agent read <name> --source recent-unwrapped --lines 60`) and loads the herdr skill only if one of them fails.

### Added
- `orch lead plan quick|full` and `orch lead run --section <EVENT|ALL_DONE|rules>`.
- Tests: a developer's answer still reaches the coder's next `task.md`; a wake-up prints the hard rules and its events' rows; ALL_DONE prints the full summary steps; start + full hold every line of the plan playbook; task.md has no lead-only lines and lists each criterion once.

## [5.9.0] - 2026-11-17

Fixes a bug where a criterion the developer had agreed to leave out kept being sent back for fixes. Example: M7 "the watch syncs with the phone API" can't be built because the API doesn't exist; you say "build the rest, sync later". Before, the coder honestly reported that criterion as `met: false`, and orch sent it back for fix round after fix round, then moved M7 to a stronger model. Your approval was only a note in the plan, and the check never read it.

### Added
- **`orch answer Mn --defer AC2 "<your words>"`** and **`orch defer Mn AC2 "<reason>"`**: the developer's approval to leave a criterion undone is saved as data, with the reason and the time, in the run state, in `task.json` (`"deferred": {"approved_by": "developer", "reason": ...}`) and as a note in `plan.md`. `orch defer` also works on a milestone that is coding, paused or failed (then `orch dispatch Mn`).
- The summary has a new section, **"Deferred: not done, follow-ups"**: each deferred criterion is listed as NOT built, with your reason and a suggested `orch fix Mn "..."`. "Checked automatically" marks it `DEFERRED, NOT done`.
- Timing lines in `.orchestrate/autopilot.log` to diagnose slow event pick-up: how old the oldest event was at the wake-up, when the lead read its events (seconds after the first wake-up and after the oldest event), and seconds from the lead's dispatch or answer to the coder being prompted. Log text only; nothing in how a run behaves changed.

### Changed
- A deferred criterion reported `met: false` starts no fix round, so it never uses up rounds or triggers a stronger model. Every other criterion is checked exactly as before.
- The reviewer is told which criteria are deferred; its `met: false` for one of them is not a blocker. Real problems in the work that was built are still blockers.
- Coders are told to ask (status `question`) instead of retrying when a criterion truly can't be met in the repo, and the criteria fix job says the same.
- Lead playbook, README and website docs (Commands, When a run needs you, Questions and how-tos) explain deferring.

## [5.8.1] - 2026-11-16

A new docs page on the website, **Questions and how-tos** (`/docs/how-to/`): short answers in plain words, each with an example, to the questions people ask most. No change to how orch works.

### Added
- **Questions and how-tos.** How a small change is handled (`quick:`, `quick review:`, `full:`: the lead still reads the code, writes a one-milestone plan, waits for your go, then one coder builds it with no reviewer; risky changes get full planning), several small changes in one quick run, how a feature is split and estimated, answering a coder's question (`orch answer`), a `held` milestone (`orch approve`), sending a milestone to one coder (`orch dispatch --to`), keeping a coder out (`orch bench ... off`), swapping a coder, stopping a run (`orch stop`), one more change after the summary (`orch fix`), getting the PR and what the `<repo>-wt` folder is, carrying on after a restart (`orch resume`), a closed pane (`orch team up`), why a run stopped (`orch doctor --crash`), a team from one tool, which models it uses, and updates (`orch update`, auto-update).
- The page is in the docs sidebar under Getting started, and the Introduction links to it.

## [5.8.0] - 2026-11-16

orch now tells you when a new version is out, and can keep itself up to date. It also fixes the `<repo>-wt` folder that stayed on disk after `orch finish`.

**Already installed? Run `npx herdr-orchestra@latest` once.** Versions before 5.8.0 cannot see new releases, so this one update is by hand. It asks the auto-update question, and after that updates come by themselves.

### Added
- **The installer asks once about auto-update, and the default is on.** `Keep herdr-orchestra up to date automatically? [Y/n]`. The answer is saved in `~/.local/share/herdr-orchestra/settings.json` and not asked again; an install that has no saved answer (every install older than 5.8.0) is asked too. With no keyboard it does not ask and turns it on. `--auto-update`, `--no-auto-update` and `ORCH_AUTO_UPDATE=1|0` answer it for scripts. Under `curl | bash` the question is read from the terminal.
- **`orch update [--check] [--version vX.Y.Z]`.** Installs the latest release with that release's own installer and prints the headline of each changelog entry. `--check` only looks. `--version` installs one exact version, which is also how you go back. A failed update leaves the old version active.
- **`orch config [auto-update on|off]`.** Shows or changes the setting, the installed version and the last check.
- **A new-version notice.** `herdr-orchestra 5.8.1 is out (you have 5.8.0). Run orch update.` at `orch lead plan`, `orch version` and `orch status`. orch asks GitHub at most once a day, waits 3 seconds at most, sends nothing about you or the project, and stays silent with no internet. `orch status` reads the last answer and never waits for the network. `ORCH_NO_UPDATE_CHECK=1` turns the check off.
- **Auto-update when a new plan starts.** With auto-update on, `orch lead plan` installs a newer release first and then runs the plan on it. It installs nothing while an event manager is running anywhere on this machine (each manager signs in under `~/.local/share/herdr-orchestra/active/`), for a major version, in a repo pinned with `.orch-version`, or from a git checkout. A failed update warns once, is logged to `update.log` and is tried again the next day. A run started on the old version finishes on the new one.
- The plan playbook tells the lead to pass the update lines on to the developer and never to run `orch update` itself.
- Installs now ship `CHANGELOG.md`, so `orch update` can say what is new.

### Fixed
- **`orch finish` leaves no `<repo>-wt` folder behind.** It removed each coder folder inside `../<repo>-wt` but never the `-wt` folder itself, so an empty one stayed after every worktree run. Now it goes too.
- **A coder folder is no longer kept for an agent's own files.** One untracked file, such as the `.claude/settings.local.json` that Claude Code writes when you approve a permission, made finish print `SKIP ... has uncommitted changes` and keep the whole folder, though all its work had landed. A folder that holds only agent or orch files (`.claude/`, `.codex/`, `.agents/`, `.opencode/`, `.gemini/`, `.hermes/`, `.amp/`, `.agy/`, `.orch-task/`) is now removed. A folder with real changes no milestone has is kept and named, with the command that deletes it.
- **Folders of coders no longer in the plan are removed.** A coder renamed or taken out of `Workers:` was forgotten by `orch sync`, so its folder stayed. Finish now cleans every coder folder under `<repo>-wt`, not only today's team.
- `orch lead ... | head` (and the other commands that work outside a repo) no longer print a traceback when the reader closes the pipe.

Folders are removed only by `orch finish`, which runs only when every milestone has landed. A stopped, crashed or unfinished run keeps its folders for `orch resume`, and quick runs make none.

### Tests
- Updates (sections 40 to 42, with a fake release on disk, no network): the installer question and its flags, `orch config`, `orch update` with `--check` and `--version`, one check a day, silence with no network, the notice, every case where auto-update holds back (a run going, a major version, a pinned repo, a checkout, a failed install), and a run started on the old version that finishes on the new one.
- Finish removes a coder folder holding only an agent settings file, the folder of a coder no longer in the plan, and the empty `-wt` folder; it keeps a folder with real changes and says how to delete it; and it refuses (keeping every folder) while a milestone is still open.
- No test asks the network for a version, waits for a keyboard, or writes into the developer's own install.

## [5.7.1] - 2026-11-16

A check that quick runs (5.6.0) and the stalled-run fixes (5.7.0) did not change how a real feature is planned. They did not: a plan with no `Mode:` line, or `Mode: full`, is planned and run as before (worktrees, reviewer, `Why separate:`, `Role:`, tier and estimate per milestone, and the same warnings). The check found one bug in quick runs.

### Fixed
- **`orch sync` refused a quick run after `orch fix`.** The follow-up milestone that `orch fix M1 "..."` adds was counted as a second planned milestone, so `orch sync` stopped with "`Mode: quick` is one milestone, and this plan has 2". Follow-ups from `orch fix` no longer count; a second milestone you plan by hand is still refused.

### Tests
- New tests lock in full feature planning: a three-milestone feature with no `Mode:` line stays full (worktrees, reviewer, review per milestone, role, tier, estimate and dependencies kept), none of the quick-run rules touch it (a migration or `package.json` is fine), `Why separate` and `Estimate` warnings still appear, `Mode: full` is the same as no line, an unknown `Mode` is refused, and the planning playbook keeps steps 3 to 10.

## [5.7.0] - 2026-11-15

Found in a real run (orch 5.4.0): a coder hit its usage limit, then the terminal closed and herdr restarted. The event manager had been started from a herdr pane, so it died too. For 2.5 hours `orch status` still said "M3 coding on rs-opencode-1" for a pane that no longer existed, and nobody was told. After that, `orch team up` opened an OpenCode pane that quit at once and left a plain shell, and the task was typed into that shell. `dispatch --to rs-agy-1` said "ok" for a worker with no pane. The developer's "no more Claude" was forgotten as soon as Claude's pane came back. Swapping a coder meant killing the event manager by hand, and a dead manager left no trace of why it died.

### Added
- **`orch bench <worker> off [reason]` / `on`.** Keeps a coder out of the run until you turn it back on. Unlike a usage-limit bench it never ends by itself: it holds across restarts, `orch sync`, `orch resume` and `orch team up`. Milestones sent to that coder with `--to` are freed for the others. `orch status` shows `state=OFF (<reason>)`.
- **`orch stop [--now]`.** Stops the event manager cleanly: it finishes the step it is on (a check, a merge) and exits, keeping every event. Then `orch sync` works, and `orch resume` starts it again. The playbook has a swap-a-coder recipe: `orch stop`, change `Workers:`, `orch sync`, `orch team up`, `orch resume`.
- **Crash notes in `autopilot.log`.** Every stop writes a last line, tagged with the repo and branch: `[shop feature/cart] STOPPED: orch stop`, `STOPPED: the event manager exited (code 3)`, or `CRASHED: ValueError: ...` with the traceback. A manager killed without a word is found by the next `orch status`, `orch resume` or manager start, which looks up why in the computer's own log: the memory guard (`systemd-oomd`) closing the terminal, the kernel killing a process for memory, a crash dump (`coredumpctl`), sleep, shutdown, or a reboot (from the boot time). It writes the reason and the matching system log line once.
- **Crash notes stay with their own project.** When the event manager starts, it records this run's own processes (itself, herdr, and every process working in the run's folders) and their cgroups. A kill in the system log is blamed on this run only when it names one of them. Otherwise it says `unknown — the system log shows a kill then, but not of this run's processes (another project or app)`.
- **`orch doctor --crash`** (in a repo): why the event manager last stopped, the last `STOPPED` / `CRASHED` / `LOST` / `QUIT` notes, and the saved agent screens.
- **Saved screens.** When a coder's agent quits and leaves a shell, or `orch team up` sees an agent quit right after starting, its last 40 lines are saved to `.orchestrate/crash/<agent>-<time>.txt` (newest 20 kept, `ORCH_CRASH_KEEP`).
- **A vanished coder is a lead event, not a log line.** `WORKER-LOST Mn` tells the lead what happened (pane closed, or only a shell left) and the exact fix (`orch resume` after a herdr restart, or `orch team up`). When most agents vanish at once, the log says `HERDR RESTART? 4 of 5 agents vanished at once`, with a desktop alert and a `HERDR-RESTART` lead event.

### Changed
- **An agent counts as there only when herdr runs an agent in its pane.** A name on a pane with only a shell left (`"agent": null`, no status) used to count as alive, so prompts were typed into the shell. Now it counts as gone everywhere orch picks a coder.
- **`orch dispatch --to <worker>` refuses a worker with no agent** (`rs-agy-1 has no agent in herdr (NO AGENT). Run orch team up ...`) or one that is benched off. A plain dispatch warns when none of the possible coders is there.
- **`orch status` and `orch ready` tell the truth.** Each worker line shows `herdr=ok`, `NO AGENT` or `SHELL ONLY`, and `state=free`, `coding M3`, `benched 42m (rate-limit)` or `OFF`. A milestone coding on a vanished worker says `!! but rs-opencode-1 has no agent in herdr: nothing is working on it — orch resume`. `READY`'s free slots count only coders herdr can see, and `NOAGENT` names the rest.
- **`orch team up` looks again a few seconds after starting each agent** (`ORCH_TEAM_CONFIRM_S`, default 5). One that quit at once is reported as `QUIT`, exit 3, instead of `OPENED`.
- **Old notes are cleared.** A milestone's note such as `[rs-claude-1 hit a usage/rate limit]` is cleared when another coder starts on it.
- **The event manager starts in its own systemd scope** (`systemd-run --user --scope`) when it can, so the memory guard closing a terminal, or a closed herdr pane, does not take it down. Where that is not available it starts as before. `ORCH_NO_SCOPE=1` turns it off.
- **Logs stay small.** `autopilot.log` becomes `autopilot.log.1` past 2 MB (`ORCH_LOG_MAX_MB`) and only that one old copy is kept; `manager.out` the same at 1 MB.

Tested with simulated agents and a simulated herdr and system log only. Two things are not proven on a real machine yet: herdr's exact JSON for a pane whose agent quit (orch reads `"agent": null`, or no status at all, as "only a shell"), and the `systemd-run --scope` start on Ubuntu.

## [5.6.0] - 2026-11-15

A small change (a few UI tweaks, a new field in an API response, a validation rule) went through the same process as a big feature: full research, a plan with a breakdown, roles and model reasons, worktrees and setup, a reviewer for every UI change, a long summary, and the check command run four or five times. For a 10-minute change most of the time went on the process around it.

### Added
- **Quick runs for small changes, UI or backend.** After reading the code, the lead makes a change a quick run when all four hold: one coder can do it in one go, nothing about it is unclear, it stays out of risky areas (schema or migrations, auth, payments, new packages, CI, secrets), and it follows a pattern the code already has. No rule about file or line counts: "add `createdAt` to GET /orders" is quick when the column exists, "add `discount`" is not when it needs a migration. The plan is short: `Mode: quick`, `Quick because: <what the lead found>`, one milestone with one acceptance criterion per change, one coder, `Reviewer: none`, `Isolation: shared`, no setup. You still see the plan and say go. The summary is what changed plus your checklist. Start the request with `quick:`, `quick review:` (keep a reviewer) or `full:` to choose yourself.
- **`orch sync` checks a quick plan**: it needs `Quick because:`, has one milestone and no open questions, and may not list migrations, CI, secrets or dependency files (use `Mode: full`). A file that looks like auth, payment or schema code gets a warning. `orch status` starts with `QUICK RUN because: …`.

### Changed
- **A green check is not run again on the same files.** orch remembers the exact files (a git tree hash) the last passing check ran on in your folder. The final check at ALL_DONE and `orch finish` reuse that result when nothing changed since, and run the check when anything did. `orch finish --recheck` runs it anyway. In a quick run the check now runs twice (before work and after the coder) instead of four times; a full run saves one or two runs too.
- Website: a quick-run section on the home page and a new docs page, plus home page tiles for things that were only in the docs: risky changes held for `orch approve`, `orch resume` after a restart, estimate vs actual time, and a `Role` for every milestone.

Tested with simulated agents only (fake herdr and coders), not in a real run.

## [5.5.0] - 2026-11-14

Found in a real run: the developer closed herdr and switched the computer off in the middle of a run, and came back 2 hours later. The panes were back, but the agents had no names and no conversations. The event manager was started again and paused the milestone at once as "over its time budget (121 min)". Dispatching it again failed with "has uncommitted changes — park or clean that worker first", and the work had to be saved with git by hand.

### Added
- **`orch resume`: one command after a restart.** Run it once after a reboot or after closing herdr. It says how long orch was down, gives the agents' panes their names back, saves unsaved work, sends each task that was in progress to its agent again, and starts the event manager. You no longer resume each conversation and type "continue" in each pane: the task and the code are in files, so a fresh conversation carries on from them. Panes are found by folder: a coder's worktree is its own folder, so the pane in it is its pane (`NAMED opencode-1: pane w1:p3`). The reviewer and the lead sit in the main folder next to your own panes, so there a pane is renamed only when herdr shows the right agent kind; otherwise the exact command is printed (`herdr agent rename <pane> reviewer`). It is safe to run more than once, and it stops with exit 3 when an agent with work in progress is still missing. `orch autopilot` and the lead's `orch dispatch` do the same steps by themselves when the event manager starts after a gap.
- **`orch status` says loudly when nothing is watching the run.** When work is in progress and the event manager is not running, the first lines are `!! EVENT MANAGER NOT RUNNING since 11:42 (1h49m ago)` and `!! Run orch resume`. It used to be a few words at the end of the lead line. `orch start` points at `orch resume` when herdr can't find an agent.
- **A paused coder is told to stop.** When a milestone is paused or failed while its coder is still working, the coder gets one line: stop, don't change more files, your work is saved.

### Fixed
- **Time orch was down no longer counts as working time.** The time budget was measured from the moment the prompt was sent, so 2 hours with the computer off were 2 hours of "work". The event manager now writes a heartbeat every loop. When it starts and the last heartbeat is older than `ORCH_DOWN_MIN_S` (120 seconds), the gap is taken out of every open task. Example: M4 was sent at 11:30, the computer went off at 11:42 and came back at 13:31. M4 counts 12 minutes, not 2 hours. The time report leaves that time out too and says so: `Not counted: 1h49m while orch was not running`. Real working time still counts as before. The same holds for a laptop that sleeps while the event manager stays up: the sleep is noticed (the wall clock moved on, the process did not run) and taken out, and the log says `the computer was asleep for 2h00m: that time is not counted against any task`. It is not charged to the run's `Budget:` either.
- **Unsaved work never blocks a task.** `orch prepare` refused a coder's folder that had uncommitted files, and a second `orch park` on an already parked milestone printed PARKED and saved nothing. So a paused coder that kept writing left the milestone stuck. Now `orch park`, `orch dispatch` and `orch prepare` always save what is in the folder first, into the milestone's saved work, and go on. Files orch can't give to a milestone (and files written after a milestone went to review, so nothing slips in behind the reviewer) are kept in a rescue ref whose name is printed, such as `refs/orch/feature-x/rescue-opencode-1-20261114-133100`. `orch finish` keeps rescue refs and lists them. Shared mode does the same for files written in the main folder after a pause; your own uncommitted files there are still left alone.
- **`orch team up` after a restart does not open a second pane next to the old one.** A pane that only lost its name gets it back, and a coder's pane that came back as a plain shell gets its agent started again in that pane.

Tested with simulated agents and a simulated herdr only. herdr's docs say `pane list` gives each pane's `cwd`, but not the exact JSON, so orch reads it loosely and falls back to printing the rename commands.

## [5.4.0] - 2026-11-14

### Fixed
- **Skills no longer show up twice.** An update always wrote over the same files, but the installer put each skill in a shared folder (`~/.agents/skills`) and in every agent's own folder, and several tools read more than one of them. Codex reads `~/.agents/skills` and `~/.codex/skills`, and its docs say two skills with the same name both show up, so it listed `orch-plan` and `orch-run` twice. OpenCode got its slash commands in both `commands` and the older `command` folder. Claude Code, OpenCode and Amp skills were not shown twice (their docs say one copy wins), but an old copy could be the one that wins. Now the agent registry lists every folder a tool reads (`skills_reads`, `commands_reads`, and `skills_one_wins` for tools that show one copy), and `orch agents sync` (run by the installer) writes the fewest folders so each installed agent reads one copy. Example: with Claude, Codex and OpenCode it writes `~/.claude/skills` (Claude) and `~/.agents/skills` (Codex, OpenCode), and removes the copies in `~/.codex/skills`. Claude Code gets the skill only, since a skill is already the `/orch-plan` command and wins over a command file of the same name; the old `~/.claude/commands/orch-*.md` copies are removed.
- **Updates clean up after older versions.** Every sync removes orch's copies from folders it no longer uses, and any skill an older version installed under a name that is no longer shipped (from the install manifest). Only orch's own thin wrappers are removed; your own skills, even ones named `orch-...`, are left alone. A copy in a folder that no installed agent reads is kept (its agent may just be missing from PATH right now), and a skills folder that is a symlink to another one counts as one folder. Installing three times in a row leaves exactly the same files.

### Added
- `orch agents check` (and `orch doctor`) report `DUPLICATE` when an agent would see a skill twice, with the two folders, and tell you to run `orch agents sync`.

## [5.3.0] - 2026-11-13

### Fixed
- **A wake-up that never became a turn is no longer lost.** In a real run the event manager logged `woke the lead` after a milestone merged, the lead never got a turn, and the run sat at ALL_DONE until the developer asked "status?". Two things in the code caused the silence. "Woke the lead" only meant the prompt was handed to herdr; nothing checked that the lead acted on it. And the only retry was after 5 minutes, by a process that exits at ALL_DONE: the ALL_DONE wake-up 4 seconds later was skipped because a wake-up for the same batch was "already pending", and then the event manager left, so nothing was ever sent again. (Why the first prompt did not become a turn could not be confirmed from the logs: most likely it landed in the pane's input box while the developer was typing there.) Now only the lead reading its events (`orch events`) counts. If the lead is idle again and the events are still unread, the wake-up is sent again after `ORCH_LEAD_CONFIRM_S` (30 seconds), then after twice that; after 3 wake-ups the developer gets a notification that says what to do. At ALL_DONE the event manager stays up until the lead has read the last events (at most `ORCH_LEAD_SETTLE_S`, 5 minutes, when the lead is busy). The log is honest about it: `woke the lead … (sent; it counts once the lead reads them)`, `the lead did not pick up its wake-up … -> sent it again (2 of 3)`, `the lead picked up its events`. `orch status` shows `wake-up sent 2x (last 0m40s ago), not picked up yet`. The lead's playbook also tells it to run `orch events` before it stops whenever the developer talks to it.

### Changed
- **The manual checklist holds only what a person must check.** The summary used to ask the lead for a checklist "per user-facing behaviour", which filled it with things like reading code or comments. Now the summary has a "Checked automatically" section written by orch: the check command on the finished branch, each review, and every acceptance criterion with the coder's and the reviewer's recorded evidence. The lead then adds "Checked by the lead": whatever else a command or a look at the code can settle, it settles itself and writes the evidence (it may run the check command, single tests and read-only commands; it still never edits code; a check that fails is offered as an `orch fix`). The "Manual verification checklist" is left with what needs eyes or hands: how the UI looks and behaves in a real browser or on a real device, and anything that needs an outside account or hardware, each written as "where to go, what to do → what you should see". A change with nothing to look at says `Nothing to check by hand`. The plan playbook asks for acceptance criteria a test can prove, and to say plainly when one needs a person.

### Added
- **A role for every coder.** Each milestone gets a `Role:` line from the lead: the specialist the work needs and what that specialist cares about in this milestone (for UI work: "senior frontend engineer with a designer's eye: matches the app's existing components and spacing, works on a small screen, has loading, empty and error states, usable by keyboard"). orch puts it at the top of the coder's task file ("For this task you are: …", work to that standard, review your own result as that specialist before finishing) and in `task.json` as `role`. An `orch fix` follow-up keeps the role of the milestone it fixes. The role sets the standard, never the method: the coder still owns the how. A plan without `Role:` works as before.

## [5.2.0] - 2026-11-13

### Added
- **Estimated vs actual time.** The lead now gives a time estimate when it plans: `Estimate:` on each milestone (dispatch to landed if nothing goes wrong: building on the model it picked, the checks, one review) and `Estimate:` in the plan header for the whole feature (milestones that run side by side count once). `orch sync` refuses a value that is not a time (`40m`, `1h30m`, `2h`) and warns when one is missing. orch measures the real time from what it already records (status changes, every coder and reviewer attempt with its model and job, check times), and now also the time an agent sits at a permission prompt or question in its pane (from herdr's `blocked` state). The summary has a new "Time: estimate vs actual" section, and `orch report` prints it first (`--json` adds it as `time`): the feature's estimate and real time, and one row per milestone with estimate, actual, difference and who built it. When a milestone or the feature took longer, it lists where the extra time went and who or what it waited on, e.g. `10m claude-1 (sonnet): fix rounds: the check command failed`, `20m developer / lead: paused, waiting for the lead or the developer (which currency?)`, `5m claude-1: stopped at a permission prompt or question in its pane`, a usage limit, a lost agent, the reviewer, a second review, merge conflicts, an escalation, or time when no milestone was running. Nothing is guessed: time orch can't place is shown as orch's own steps, and when the planned work alone took longer it says the estimate was too low. Time after every milestone landed and before an `orch fix` is not counted against the feature.

## [5.1.0] - 2026-11-13

### Changed
- **New run graph on the website.** The homepage and the How it works page show one run as a loop instead of a grid of boxes. Steps 1 to 3 (you ask, the lead plans, you say go) are a row of small pills. The orchestration run is a ring of five stops in role colours: the lead dispatches and pauses, a coder builds, checks run (a failure goes back to the coder, up to 3 rounds), the reviewer reads the diff, and the event manager queues it and wakes the lead. Two milestone dots go round the ring once when the graph scrolls into view and drop onto the `feature/csv-import` branch as commits, which ends in "You review the PR". Narrow screens get a tall version of the same graph. With reduced motion the dots don't move.

### Added
- **Event loop picture on the website.** A new diagram explains how the lead is woken, using a browser's event loop as the comparison: agents are like Web APIs, the event queue is like the callback queue, the event manager (`orch autopilot`) is like the event loop, and the lead is like the call stack. It plays once: three agents finish, pause with a question, or run out of fix rounds, and M4 becomes ready; the events (`merged`, `ready`, `paused`, `failed`) wait in the queue while the lead is busy; the lead is woken once with the batch, runs `orch events`, `orch dispatch M4`, `orch answer M2 "..."` (the answer goes back to the same coder) and `orch dispatch M3 --tier high`. Below it, a side-by-side list maps each browser part to its part in a run. It is on the How it works page and in the homepage's "Dispatch, pause, wake, decide" section.

## [5.0.0] - 2026-11-12

### Fixed
- **Links go to github.com again.** Some files pointed at mirror domains in place of github.com and api.github.com: the website's GitHub links (header, footer, docs header, "Star on GitHub"), the PR link `orch finish` prints, and the version lookup and source download in `install.sh` (used for `--version`, `--list` and the git-less fallback). All of them use github.com and api.github.com now.

### Changed
- **Easier to find.** The npm package has a clearer description, more search keywords (agent orchestration, multi-agent, agentic workflow, Claude Code, Codex, OpenCode) and an author. The README opens with one line on what herdr-orchestra is and the `npx herdr-orchestra@latest` command. The website has a canonical URL on every page, full Open Graph and Twitter cards (docs pages included), `robots.txt` pointing at the sitemap, and a SoftwareApplication JSON-LD block on the homepage. Page titles and a few docs titles use the words people search for, such as "Install herdr-orchestra with npx" and "What is herdr-orchestra?".

## [4.11.1] - 2026-11-12

### Fixed
- **A reviewer herdr can't find no longer stalls a review in silence.** orch reaches agents by name only. When the reviewer's pane was closed and the agent came back in a new pane without its name, `orch review` failed with "agent not found", put the milestone back in the review queue and tried again every 2 minutes, with one line in `autopilot.log` and nothing else. `ORCH_MAX_LOST` counts coder failures only, so this retry never stopped, and the loud "reviewer is gone" alert fires only when the reviewer disappears in the middle of a review. Now, on the first failed review send, orch shows a desktop alert, puts a `reviewer-lost` event in the lead's queue (the lead is woken), and prints the fix: `herdr agent list`, then `herdr agent rename <pane> reviewer`. The milestone keeps waiting for review with its work kept, and the review goes out on the next loop once herdr finds the reviewer again, instead of after the 2-minute wait. After 3 failures in a row the reviewer is benched for `ORCH_UNREACHABLE_MIN` (30 min, ended early by a rename) and the lead is told once more.
- **npm publish failures say what to do.** `npx herdr-orchestra@latest` returned E404 because the package was never published: the 4.11.0 publish stopped with EOTP (the `NPM_TOKEN` secret was a token that needs two-factor codes). The Release workflow now explains EOTP and refused tokens in plain words. The fix is a Granular Access Token with Read and write on packages and "Bypass two-factor authentication" ticked (or a Classic Automation token) saved as `NPM_TOKEN`; this release, or a by-hand re-run of the Release workflow, then publishes. A re-run skips the GitHub Release that already exists and only publishes to npm.

### Changed
- The website hero says in plain words what herdr-orchestra is: a skill you install into the coding agents you already use, plus a small `orch` command.

## [4.11.0] - 2026-11-12

### Added
- **Install with npx.** `npx herdr-orchestra@latest` installs herdr-orchestra, the same way the curl script did. The npm package carries the release files and a small launcher (`npm/cli.js`) that runs the bundled `install.sh`, so install behaviour lives in one place. Every `install.sh` option works after the name: `--version v4.2.0` (downloads that release from GitHub), `--list`, `--current`, `--uninstall`, `--no-herdr-skill`. Needs Node, bash, python3 and git (no native Windows; use WSL).
- **npm publish is part of the release.** After the GitHub Release is made, the Release workflow publishes the same version to npm (with provenance) when the `NPM_TOKEN` repository secret is set, and skips it with a warning when it is not. A version already on npm is left alone. CI and the release check that `package.json` and `VERSION` match, and CI installs from the packed tarball.

### Changed
- `install.sh` run from the npm package installs `vX.Y.Z` (not `-dev`). The README, website and install docs show npx first; the curl command stays as the way to install without Node.

## [4.10.1] - 2026-11-12

### Changed
- **Releases are made by themselves.** When a merge to main carries a `VERSION` that has no release yet, the Release workflow runs the tests, tags `vX.Y.Z` on that commit and publishes the GitHub Release with its own `install.sh`. Nobody has to push a tag after merging. A tag pushed by hand still works and must match `VERSION`; a version whose tag already sits on another commit fails loudly. `scripts/release.sh` no longer tags.

## [4.10.0] - 2026-11-12

One installed tool is enough for a whole team. A developer with only Codex (or only Claude Code, or only OpenCode) opens one pane, and the lead builds and opens the rest from that same tool.

### Added
- **`orch team <kind> [--coders N] [--models a,b] [--no-reviewer]`**: the plan's team built from one tool. It picks coders spread over the tiers the model catalog allows for that tool (two by default: the weakest and the strongest) and a reviewer on the strongest, and prints the `Workers:` and `Reviewer:` lines. For Codex: `codex-1 (codex: gpt-6-luna)`, `codex-2 (codex: gpt-6-sol)`, `reviewer (codex: gpt-6-sol)`. It says when the tool has no allowed high-tier model. Read-only, and it works outside a repo.
- **`orch team up [--dry-run]`**: after `orch start`, opens a herdr pane for every worker and the reviewer in the plan that herdr can't find. Each pane is split from the lead's pane, starts in the agent's folder (its worktree, or the repo), runs the tool on its plan model, and gets its plan name. Agents that already run are left alone, so it is safe to run again. It reports `WAITING` with the rename command when a new pane stops at a first-run question, and exits 3 while any agent is not ready.

### Changed
- **The plan playbook builds the team when the lead is alone.** When `herdr agent list` shows no agent pane besides the lead, the lead runs `orch team <its kind>`, writes the lines into the plan, and tells the developer how many windows will open. The run playbook runs `orch team up` when `orch start` shows a missing agent, then `orch start` again. Worktree setup no longer asks the lead to split panes by hand.
- The reviewer can be another pane of the same tool as the coders (the playbook and README no longer point to AGY).

## [4.9.0] - 2026-11-12

The feature decides how many milestones a plan has. Small features no longer get split because coders are free.

### Changed
- **The lead sizes the plan to the feature.** The planning playbook no longer has a milestone budget (1–2 small, 3–4 medium, never more than 4) or the rule that split backend and frontend "even when the feature is small". The lead now writes a `## Feature breakdown` first (the real pieces of work and how they connect), starts from one milestone, and splits a piece off only when another coder can build it in parallel, other work has to build on it first, or the whole is too big for one sitting. More coders never means more milestones. Contract, scaffold and integration milestones are made only when the feature needs them.
- **`orch sync` no longer warns above 4 milestones.** `ORCH_MAX_TASKS` is unset by default; set it to get the warning above a number of your own.

### Added
- **`Why separate:`** on a milestone: why it is its own milestone. In a plan with two or more enabled milestones, `orch sync` warns for each one without it. Plans written for 4.8 keep working (a warning, never an error); a plan with one milestone needs nothing. `orch fix` writes the line for the follow-up milestone it adds.

## [4.8.0] - 2026-11-12

### Added
- **`orch fix Mn "<change>" [--to <worker>]`**: a change to something a milestone already landed, without a new planning round. It adds one small follow-up milestone to `plan.md` (depends on Mn, same Likely files, tier and review setting), already dispatched to the coder who built Mn, and starts the event manager. The check, the review and the summary apply as for any milestone. It works after ALL_DONE and during a run; the developer or the lead may run it (`--to` names another coder). The lead playbook's ALL_DONE section now tells the lead to use it when the developer asks for a change after the summary.

### Changed
- When the summary is written again (a fix after ALL_DONE), the earlier one is kept as `.orchestrate/summary.prev.md`, so the lead's notes and checklist are not lost.

## [4.7.0] - 2026-11-11

The lead is back in the run, without giving up the single crash-safe driver: it plans, picks a model tier for every milestone, dispatches, pauses, and is woken by events. Plans written for 4.6 keep working.

### Added
- **Event-driven lead.** With a `Lead:` line in the plan, a run works like a call stack: the lead dispatches milestones (`orch dispatch M1 M2`) and pauses; `orch autopilot` is now the **event manager**: it sends the work, watches the agents, checks, reviews and merges as before, and wakes the lead with one prompt (`orch events`) when a milestone lands, a coder asks a question, a milestone fails or is held, or new work is ready. The lead decides and pauses again. At ALL_DONE the lead is woken to finish the summary.
- **A queue that loses nothing.** Each event is stored in `state.json` in the same write as the change that caused it. The lead is woken only when it is idle, once per batch; an unread batch is sent again after `ORCH_LEAD_REWAKE_S` (300 s), up to `ORCH_LEAD_MAX_WAKES` (3) times, and then you are told. Reading `orch events` is the acknowledgement (`--peek` looks without acknowledging). Blocking events stay open until their milestone moves on.
- **`orch answer Mn "<text>"`**: the developer's answer goes under the milestone's "Notes from user" in `plan.md`, and the milestone goes back to the same coder with its saved work.
- **`orch dispatch Mn... [--to <worker>] [--tier <tier>]`**: start or restart milestones. It starts the event manager when none is running (`ORCH_NO_AUTOSTART=1` turns that off). While the event manager waits for the lead or for you, it stays up and its waiting time does not count against `Budget:`.
- **A run never stalls on the lead.** Ready milestones the lead has not dispatched after `ORCH_LEAD_WAIT_MIN` (15) start by themselves; a lead pane that is gone is reported once. `Lead mode: off` gives the 4.6 behaviour: autopilot dispatches by itself and exits 3 when it needs you.
- **Model catalog** (`models.default.toml`, yours in `~/.config/herdr-orchestra/models.toml`): each model has a tier (small, medium, high), 1–5 ratings for reasoning, coding, architecture, instruction following, tool use, planning and speed, its context window, and the evidence for the ratings. A tier has a reasoning floor. `orch models`, `orch models show <id>`, `orch models check <id>`.
- **Model policy.** `[policy] deny` keeps ultra-premium models (`*fable*`, `*astra*`) out of runs: `orch sync` refuses a plan that names one, and `orch agents launch` refuses to build the command.
- **Tiers in the plan.** `Workers: claude-1 (claude: sonnet)` records the model each pane runs; milestones take `Tier:`, `Needs:` and `Model why:`. `orch sync` warns when no coder reaches a milestone's tier, when the reviewer is weaker than the work, when the lead is not on a high-tier model, and when a model is not in the catalog. `task.json` carries `tier` and `needs`.
- **Tier-aware dispatch.** `orch pick` gives a milestone to a free coder of its tier, or a stronger one; never a weaker one while a suitable coder exists.
- **One escalation.** A milestone out of fix or review rounds gets one fresh round on a coder with a stronger model (`orch escalate`), with the work so far, before it fails.
- **Planned against actual.** Every attempt records its model. `summary.md` has a table of planned tier, the models that ran, and escalations; `orch report` adds per-model rows (tries, merged, first pass, moved up).
- `orch agents launch <kind> --model <id>` and the registry key `model_flag`.

### Changed
- The lead playbooks: `orch lead plan` adds model discovery and a tier per milestone, and ends by waiting for your go; `orch lead run` is the dispatch, pause, wake, decide loop.
- With a lead in the run, a paused, failed or held milestone no longer ends autopilot: it wakes the lead and keeps waiting (up to `ORCH_LEAD_IDLE_MAX_MIN`, 720).
- One busy or unsuitable coder no longer blocks the dispatch of other ready milestones in the same pass.

### Upgrade notes
- A plan with a `Lead:` line now runs in `Lead mode: events`. Add `Lead mode: off` to keep driving it from a terminal only.
- The default model ratings are starting points with their sources, not benchmarks run by this project. Check the ids against your tools, and re-rate from `orch report`.

## [4.6.0] - 2026-11-11

Answers the architecture review: one driver, checked state transitions, nothing red committed, bounded retries, structured contracts, and a record of what each run did. Plan format and existing commands keep working; in-flight 4.5 runs are migrated on load.

### Changed
- **Autopilot is the only driver of a run.** While `orch autopilot` runs it holds a lease (`.orchestrate/driver.lock`): a second autopilot is refused, and so is any `orch` command that would change the run from another process (`status`, `ready`, `pick`, `report` and `approve` still work). The kernel frees the lease if autopilot dies. The AI-driven scheduler loop is gone from `orch lead run`: the lead now handles what autopilot stopped on (questions, failed or held milestones, a red baseline) and finishes the summary. Recovery rules live in one place, the code.
- **The check runs before the commit.** `orch merge` squashes the milestone, runs the check on the merged result and commits only if it passes. A milestone that passes alone but fails once merged commits nothing, and goes back to a coder as an `integration-fix` round (exit 6, counted against the 3 fix rounds). Before this, the commit landed first and the run stopped on a red branch.
- **Every status change goes through one function** with a transition table and a per-task history. `orch set` only accepts `pending`, `paused`, `failed` and `skipped`; anything else needs `--force` and is logged. `merged` is final.
- A conflict fix on a milestone the reviewer had already approved is reviewed again; the reviewer gets `resolution.patch` (what changed to resolve it).
- Milestones that share a `Likely files` entry run one after the other instead of only producing a warning. `Parallel: allow` on a milestone opts out.
- A red baseline stops autopilot with the failing lines; it no longer leaves a `baseline.txt` behind that made the next run skip the check.
- `orch poll` returns after 5 s when no agent is working, so a short bench doesn't cost a full wait.

### Added
- **Crash safety.** A prompt is recorded before it is sent; after a crash it is confirmed with herdr or re-sent to the same agent (`orch resend`, `UNCONFIRMED` event) and never handed to a second coder. A merge is journaled: the next run finishes it if the commit had landed, or undoes the staged squash and merges again from the saved work.
- **Bounded retries.** Attempts lost to an unreachable, vanished or rate-limited agent are counted (`orch park --lost`); at `ORCH_MAX_LOST` (4) the task fails with the reason. Three failed prompts in a row bench an agent for `ORCH_UNREACHABLE_MIN` (30).
- **Fresh dependencies.** A worktree's setup command runs again when its lockfiles or manifests changed since its last setup (or the files in `Setup inputs:`), and the main folder gets the same before the merge check.
- **Contracts as data** (`docs/contracts.md`): `task.json` per milestone, generated from `plan.md` (numbered acceptance criteria, allowed files, interfaces, the commits of its dependencies); `result-N.json` from coders (status, commit, the check, each criterion met or not, optional usage); `review-N.json` from the reviewer (a verdict per criterion, findings). An invalid result gets one request to rewrite it; an unmet criterion is a fix round or a blocker. The `COMMIT:` / `QUESTION:` / `BLOCKER:` line formats still work when the JSON file is missing.
- **Scope check.** The coder's real diff is compared with `Likely files`: `Scope: warn` (default) lists strays in the summary, `Scope: strict` sends them back.
- **Risk hold.** A milestone that deletes files, touches migrations, CI configuration or secrets files, changes dependency files it didn't list, or exceeds `ORCH_RISK_MAX_LINES` (1500) is `held` before it lands until `orch approve Mn`. `Risk hold: off` disables it.
- **Observability.** `.orchestrate/events.jsonl` (one line per transition), per-attempt timing and check timing in state, `orch report [--json]` (time, rounds, first-pass rate, wasted work; tokens and cost only when agents report them), and the report in `summary.md`. `Budget: 3h` in the plan header stops autopilot when its running time is used up.
- **`orch doctor [kind]`**: checks an installed agent against the real tool (version, whether each launch flag is still in its `--help`, skills, herdr detection). `orch start` warns about a launch flag that is gone. Optional registry keys `version_cmd` and `help_cmd`.
- `tests/live/`: an opt-in smoke run with real agents, and `tests/fixtures/panes/` for captured pane text. The fixtures shipped are synthetic and labelled so; no live run has been recorded yet.
- `state.json` carries `schema: 1` and is migrated on load. `ORCH_FAULT` is a test hook that kills orch at a named step.

### Upgrade notes
- A run that an AI lead was driving by hand should be finished with `orch autopilot`.
- Every worktree runs its setup command once more after the upgrade (no setup fingerprint was stored before).
- `orch sync` warns about a milestone without acceptance criteria. It is a warning, not an error, so existing plans keep running.

## [4.5.0] - 2026-11-10

### Changed
- **One feature branch per run, real commits, one PR.** Planning creates nothing in git. `orch start` creates the plan's `Branch:` (now `feature/<slug>` in every example; `orch sync` warns about `orch/`), and it is the only branch a run makes. Coders work on detached worktrees, and a milestone's work in progress (under review, parked, waiting for a fix or a conflict resolution) is kept in hidden refs under `refs/orch/<branch>/Mn`, which aren't branches and are never pushed. There are no more `orch/<slug>-Mn` branches, and no `orch(Mn)` or `wip(Mn)` commits on your branch.
- Each landed milestone is one commit whose subject is the coder's `COMMIT:` report line (what changed, e.g. `feat(api): add categories endpoint`), falling back to the milestone title, with a `Milestone: Mn` trailer.
- Shared mode parks unfinished work into the milestone's hidden ref (`git stash`) and restores it for the next coder, so the tree is clean between milestones.

### Added
- `orch finish [--no-push]`: final check, removes the worktrees and hidden refs (and task branches left by older versions), pushes the feature branch and opens a PR into the base with `gh`, or prints the compare link. Autopilot never pushes by itself.
- Plan header: optional `Base: <branch>` and `Commits: per-milestone | single` (`single` squashes the run into one commit at finish).
- `orch requeue-review Mn`; `orch cooldown` accepts the reviewer and a reason (`gone` ends the bench as soon as herdr sees the agent again).
- `orch poll` reports `ORPHAN Mn` for a task that looks in progress but whose prompt never went out.
- In-flight runs from older versions keep their work: an existing `orch/<slug>-Mn` branch is picked up into the hidden ref.

### Fixed
- Autopilot no longer crashes in shared mode when a coder hits a rate limit or disappears (the next coder found a dirty tree).
- Autopilot no longer crashes when the reviewer disappears (`cooldown reviewer` raised a KeyError), and the milestone now waits for review instead of being rebuilt by a coder.
- A failed `herdr agent prompt` no longer crashes autopilot and leaves the task stuck in `coding`, which made every later run loop forever. `send`, `send-job` and `review` exit 5 and put the task back with its job kept; `send-job` no longer drops the job before it is delivered; and an orch error in one task pauses that task instead of stopping the run.
- A GONE agent was benched for 600 minutes; it is now 10 minutes and ends as soon as the agent is back.
- `orch set Mn pending|paused|failed` frees the coder and the reviewer like `orch park`.
- Agent status is read from the `status` field of `herdr agent get`, so names or paths containing "working" or "blocked" are no longer misread.
- `orch sync` frees a coder whose milestone left the plan or is no longer in progress, and drops `reviewer_busy` when the reviewer changes.
- herdr calls time out (`ORCH_HERDR_TIMEOUT_S`, 30 s), and every command takes a lock on `.orchestrate/state.lock`, so concurrent commands can't lose updates.
- After the integration check fails, the next autopilot run re-checks the branch and stops until it passes.
- `Key: value` lines inside `## Global instructions` no longer override the plan header.
- Starting on the feature branch itself no longer records the branch as its own base.
- A mistyped task id or missing argument is a clean error, not a traceback.

## [4.4.0] - 2026-11-09

### Added
- **`orch agents sync [kind...]`**: install the `orch-plan` / `orch-run` skills and slash commands into the shared dirs and every installed agent's folders. Run it after installing a new agent (Claude, Hermes, Amp, …) instead of re-running the installer; it reports `NEW` vs `ok` per agent, is idempotent, and records every written path in the uninstall manifest. Optional kind arguments restrict it to those agents.
- `orch sync` warns when 2+ coders get a plan where every milestone waits for the one before (only one coder would work), and when 1 coder gets independent milestones in worktree mode.

### Changed
- `install.sh` now calls `orch agents sync` for the per-agent copy (one implementation); on Python < 3.11 it falls back to the shared dirs only, as in 4.2.
- `orch agents check` and `orch agents` now point at `orch agents sync` instead of "re-run the installer" when skills are missing.
- **The lead splits work for the team it has.** With 2+ coders, a feature that spans backend and frontend (a monorepo's `apps/api` + `apps/web`, or server + client folders) is split by side so both coders work at the same time: a small contract milestone for the shared types, then backend ∥ frontend. With 1 coder it stays one milestone after another in shared mode. The plan playbook now also maps a monorepo's apps and packages during research.

### Fixed
- The plan playbook's preflight no longer stops a lead that really is in a Herdr pane. It used to test `$HERDR_ENV` in the agent's shell tool, but Herdr's pane env doesn't reach that shell for agents whose tools run in a background process (Hermes runs every session in one gateway). The new `orch lead check` passes on `HERDR_ENV=1`, falls back to asking the herdr server (`herdr pane current`), and when it fails says how to fix it, including the Hermes `terminal.client_env_passthrough` setting.
- `orch lead whoami` warns when `HERDR_PANE_ID` is unset, because herdr then reports the focused pane.

## [4.3.1] - 2026-11-08

### Fixed
- `install.sh`: the herdr skill step no longer reads from stdin. Under `curl | bash`, npx was swallowing the rest of the installer script. It now also passes `-y` to `skills add`, and when the step fails it prints the exit code, the last lines of npx's output and a log path instead of a bare warning.

## [4.3.0] - 2026-11-08

### Added
- **Any installed agent can be lead, coder or reviewer**: Claude Code, Codex, Amp, OpenCode, Hermes, Antigravity (`agy`), or any agent that runs shell commands. You pick the lead by starting the plan playbook in its pane. Universal form: "Run `orch lead plan` and follow it. Feature: …".
- `orch lead plan` / `orch lead run` print the lead playbooks (now in `playbooks/`, versioned with `orch`). `orch lead whoami` shows the lead's pane and how to name it `lead`.
- Agent registry: `agents.default.toml` (launch command, herdr detection, roles, skill folders, how to invoke), with overrides in `~/.config/herdr-orchestra/agents.toml`. Commands: `orch agents`, `orch agents launch <kind>`, `orch agents check`.
- Optional `Lead: lead (<kind>)` plan header. `orch sync` rejects a lead that is also a worker or the reviewer.
- Agents herdr can't watch (`herdr_detect = false`, or a kind missing from the registry) rely on their done file and time budget: no GONE/BLOCKED/IDLE for them, `detect:off` in `orch status`. Panes herdr doesn't recognise as agents can be addressed as `name (kind @pane:<id>)`; prompts are typed into the pane, and `orch start` reports a stale pane id.
- Claude Code slash commands `/orch-plan`, `/orch-run` (`~/.claude/commands/`).
- The installer puts the skills into every installed agent's skill folder, prints which agent got what and how to start the lead in it, and records everything in a manifest so `--uninstall` removes exactly what it installed.

### Changed
- `skills/` and the OpenCode commands are thin wrappers that run `orch lead plan|run`.
- Codex's launch command is now `codex --approve-for-me` (codex-cli 0.167 no longer has `--full-auto`).
- The agent registry needs Python 3.11+ (`tomllib`). On older Python, plans and autopilot keep working as in 4.2.

## [4.2.0] - 2026-11-07

### Added
- **Review pipelining (worktree mode):** when a milestone passes its checks, it's committed to its branch and the coder is freed straight away (`orch handoff`). The coder takes the next ready milestone while the reviewer works. Review findings become a **fix job** (`orch needs-fix`) for the next free coder, preferring the one who built it. Fix and conflict jobs are dispatched before new milestones.
- **Lead researches; coders own the how.** The planner has a research phase and writes milestones as issues: Goal, Why, Acceptance criteria, Constraints, Interfaces, Context (facts), Out of scope. Reviews report problems only (`BLOCKER: file:line — what — why`). Fix and conflict jobs describe the problem and leave the solution to the coder.
- **Better dependency planning:** the "could B be built if A never existed?" test, a reason required for every dependency (`Depends on: M1 (what it needs)`), scaffold-first for hotspot files, contract-first for parallel milestones, integration last.
- `orch sync` warnings: dependency without a reason; shared hotspot files (`package.json`, lockfiles, routes, `App.tsx`, `pubspec.yaml`, `go.mod`, `docker-compose.yml`…) in parallel milestones; code blocks or step-by-step "how" in a milestone; independent milestones in shared mode.
- Curl install from the GitHub Release: `curl -fsSL https://github.com/arunnarangali/herdr-orchestra/releases/latest/download/install.sh | bash`. Each release attaches an `install.sh` that installs that version (`/releases/download/vX.Y.Z/install.sh`).
- Installing from a git checkout at a release tag installs as that version; other commits install as `vX.Y.Z-dev`.
- Commands: `orch handoff`, `orch needs-fix`, `orch send-job`, `orch review-ok`. `orch ready` lists `FIX` jobs first.

### Changed
- Review diffs are taken against the merge-base, and from the task branch once the coder has moved on.
- Merge conflicts are queued as jobs for any free coder (up to 2 per milestone).
- `orch pick` prefers the coder who last worked on the milestone.

## [4.1.0] - 2026-11-07
First release in this repository.

### Added
- `orch autopilot`: runs the whole plan with no AI in the loop. Handles dispatch, checks, fix rounds, reviews, conflicts and merges, and stops only when a human is needed (desktop notification + `.orchestrate/autopilot.log`).
- `orch write-task`: builds worker task files from the plan, plus the reports of merged dependencies.
- `orch nudge` and `orch version`.
- Milestone budget: the planner targets 1–2 milestones for small features and 3–4 for medium; `orch sync` warns above 4 (`ORCH_MAX_TASKS`).
- Context-budget rules for the AI lead: short reports, long polls, fresh-session checkpoints.
- Curl installer with versions (`--version`, `--list`, `.orch-version` pinning, `--uninstall`).
- End-to-end test suite with fake agents; CI and tag-driven releases.

### Fixed
- Review snapshots no longer reset the git index, which used to cancel an in-progress merge and loop forever on conflicts.
- Re-reading the plan keeps each task's progress data: review approval, reports, conflict count.

## Before this repository (kit zips)
- **v4.0**: autopilot prototype.
- **v3**: pool of coders (Claude + Codex), task dependencies, worktree and shared modes, the `orch` state CLI.
- **v2**: shared skills so Amp or OpenCode can lead.
- **v1**: single coder/reviewer playbook; done files replace herdr wait callbacks.
