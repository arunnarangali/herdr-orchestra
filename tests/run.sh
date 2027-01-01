#!/usr/bin/env bash
# End-to-end tests for orch + autopilot, using a fake herdr and fake workers. No AI, no network.
# shellcheck disable=SC2034  # variables are read inside the eval strings passed to check()
#   bash tests/run.sh
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
ORCH="$ROOT/bin/orch"
ORCH_SRC="$ROOT/bin/orch_main.py"   # the code (bin/orch only starts it): greps of orch's text read this file
export HERDR="$ROOT/tests/sim/herdr" ORCH_POLL_STEP_S=1 ORCH_IDLE_GRACE_S=4 ORCH_BIN="$ORCH" ORCH_LEAD_CONFIRM_S=3
WORK=$(mktemp -d); trap 'pkill -f -- "$WORK" 2>/dev/null; rm -rf "$WORK"' EXIT
export ORCH_AGENTS_FILE="$WORK/user-agents.toml"   # keep the developer's own agents.toml out of the tests
export ORCH_MODELS_FILE="$WORK/user-models.toml" ORCH_NO_AUTOSTART=1   # ...and their models.toml; no stray managers
# the computer's own logs are not read in tests (each crash test gives its own fake), and managers start plainly
export ORCH_JOURNALCTL=false ORCH_COREDUMPCTL=false ORCH_NO_SCOPE=1 ORCH_TEAM_CONFIRM_S=0.3
# no test asks the network for a new version, waits for a keyboard, or writes into the developer's own install
export ORCH_NO_UPDATE_CHECK=1 ORCH_TTY=/dev/null ORCH_SHARE="$WORK/share"
# ...nor asks an installed codex for its models: the shipped catalog is used (section 54 tests the asking)
export ORCH_MODELS_DISCOVER=0
# ...nor asks GitHub whether main is protected (section 55 tests the asking with a fake gh)
export ORCH_GUARD_GITHUB=0
# ...nor sends Orch Sentinel reports to GitHub (section 82 tests the sending with a fake gh)
export ORCH_SENTINEL_REPORTS=off
# ...nor takes a run another section left going for a run of the developer's that uses the same agent names
# (section 61 tests that check)
export ORCH_NAME_CHECK=0
# ...nor into their orch config (mode) or their Pi agents folder
export ORCH_CONFIG_FILE="$WORK/config/config.json" PI_CODING_AGENT_DIR="$WORK/pi-agent" ORCH_PI="$WORK/pibin/pi"
# ...nor takes the agent running the tests (Claude Code, Pi, Codex) as the agent under test: each test says its agent
unset ORCH_AGENT ORCH_MODE AI_AGENT PI_CODING_AGENT CLAUDECODE OPENCODE
# a coder told to stop: short waits (section 49 tests the real behaviour with its own values)
export ORCH_HALT_WAIT_S=2 ORCH_HALT_SETTLE_S=1
# a coder or reviewer that got /compact between milestones: free again 1s after herdr shows it idle (section 59)
export ORCH_COMPACT_SETTLE_S=1
# ...nor reads the developer's own agent logs for token counts: the fake agents write theirs here (section 64)
export ORCH_TOKEN_HOME="$WORK/toklogs" ORCH_TOKEN_GRACE_S=0
# ...nor asks the developer's own `ai-usage` for AI quota (section 90 tests it with a fake)
export ORCH_QUOTA=0
# ...nor holds work back because the machine running the tests is busy (section 92 tests it with fake numbers)
export ORCH_HOST_CHECK=0
pass=0 fail=0
ok()   { echo "  ok   $*"; pass=$((pass+1)); }
bad()  { echo "  FAIL $*"; fail=$((fail+1)); }
check(){ if eval "$2"; then ok "$1"; else bad "$1"; fi; }
wcheck(){ ORCH_WORKER_PUSH=1 ORCH_WORKER_MEMORY=1 check "$@"; }   # launch-flag checks without the coder env (section 93)
# qgrep: grep that reads all of its input. `cmd | grep -q x` stops reading at the first match, so a busy machine can
# make cmd fail with "Broken pipe" while it is still writing, and pipefail then fails the check for nothing
qgrep(){ grep "$@"; local r=$?; cat >/dev/null; return $r; }

newrepo() {  # newrepo <name> ; sets APP and FH
  APP="$WORK/$1/app"; export FH="$WORK/$1/fh"; mkdir -p "$APP" "$FH"
  cd "$APP" && git init -q -b main && git config user.email t@t && git config user.name t
  echo base > shared.txt && git add . && git commit -qm init && mkdir .orchestrate
  echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; echo "$APP/../app-wt/codex-1" > "$FH/codex-1.dir"
  echo "$APP" > "$FH/reviewer.dir"
}
status_of(){ python3 -c "import json;print(json.load(open('$APP/.orchestrate/state.json'))['tasks']['$1']['status'])"; }

# shared by several sections (kept up here so tests/parallel.sh can run any section on its own)
P1='# Plan: t\nBranch: feature/x\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n'
MPLAN='# Plan: t\nBranch: feature/md\nCheck command: test ! -f broken.txt\nIsolation: worktree\nMax parallel: 2\nLEADLINE\nWorkers: claude-1 (claude: sonnet), codex-1 (codex: gpt-6-luna@high)\nReviewer: none (developer: test)\n\n## [x] M1: Model\nDepends on: none\nTier: medium\nNeeds: coding\nModel why: one module, a pattern to copy.\nOpen questions:\n- none\n\n## [x] M4: Totals\nDepends on: none\nTier: small\nModel why: one small function.\nOpen questions:\n- none\n'
FAKEBIN="$WORK/fakebin"; IH="$WORK/home"; mkdir -p "$FAKEBIN" "$IH"
for b in claude codex hermes agy; do printf '#!/bin/sh\n' > "$FAKEBIN/$b"; chmod +x "$FAKEBIN/$b"; done
# stpy '<python>': change the run's state.json directly (st = the state, now = the time)
stpy(){ python3 -c "
import json, time; p = '$APP/.orchestrate/state.json'; st = json.load(open(p)); now = int(time.time())
$1
json.dump(st, open(p, 'w'))"; }
PRS='# Plan: t\nBranch: feature/rs\nCheck command: true\nIsolation: ISO\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: reviewer (agy)\n\n## [x] M9: Stalls\nDepends on: none\nPrefer: codex\nOpen questions:\n- none\n\n## [x] M5: e\nDepends on: none\nPrefer: claude\nOpen questions:\n- none\n'

PLAN5='# Plan: Categories
Branch: feature/cat
Check command: test ! -f broken.txt
Setup command: none
Isolation: ISO
Max parallel: 2
Workers: claude-1 (claude), codex-1 (codex)
Reviewer: reviewer (agy)

## Global instructions
Use INR everywhere.

## [x] M1: Model
Depends on: none
Prefer: claude
Likely files: shared.txt
Open questions:
- none

## [x] M2: Endpoint
Depends on: none
Prefer: codex
Review: yes
Likely files: shared.txt, b.txt
Parallel: allow
Open questions:
- none

## [x] M3: UI
Depends on: M1, M2
Open questions:
- none

## [x] M4: Totals
Depends on: none
Open questions:
- none
'

echo "1. worktree mode: parallel, deps, review blocker, conflict, failing check, question"
newrepo wt; printf '%s' "${PLAN5/ISO/worktree}" > .orchestrate/plan.md
timeout 180 "$ORCH" autopilot > "$WORK/wt.log" 2>&1; code=$?
check "stops for the human (exit 3)" '[ $code -eq 3 ]'
check "M1, M2, M3 merged" '[ "$(status_of M1)$(status_of M2)$(status_of M3)" = mergedmergedmerged ]'
check "M4 paused with its question" '[ "$(status_of M4)" = paused ] && grep -q "which currency" "$WORK/wt.log"'
check "M3 saw both dependencies" 'grep -q deps-ok c.txt'
check "review blocker was fixed" 'grep -q validated b.txt'
check "the review after the blocker fix gets only what changed (worktree mode, the coder handed off)" '[ -s .orchestrate/review/M2/delta-2.patch ] && grep -q "round 2, only what changed" .orchestrate/review/M2/review-task-2.md'
check "conflict resolved, both lines kept" 'grep -q "M1 line" shared.txt && grep -q "M2 line" shared.txt'
check "one commit per merged task" '[ "$(git log --format=%B | grep -c "^Milestone: M")" -eq 3 ]'
check "commit subject is the coder's COMMIT line" 'git log --format=%s | qgrep -qx "feat(api): add the categories endpoint"'
check "no milestone-named commits on the branch" '! git log --format=%s | qgrep -qE "^(orch|wip)[( ]"'
check "the run made one branch, no milestone branches" '[ "$(git branch --format="%(refname:short)" | sort | tr "\n" " ")" = "feature/cat main " ]'
check "parked M4 keeps its work in a hidden ref only" '! git branch -a | qgrep -q M4'
check "a conflict fix on an approved milestone is reviewed again, with the resolution" '[ -s .orchestrate/review/M2/resolution.patch ] && grep -q "MERGE-CONFLICT RESOLUTION" .orchestrate/review/M2/review-task-3.md'

out=$("$ORCH" finish --no-push 2>&1); code=$?
check "finish refuses while a milestone is still open, and keeps every coder folder" '[ $code -ne 0 ] && grep -q "not every milestone has landed: M4 (paused)" <<<"$out" && [ -d "$APP/../app-wt/claude-1" ] && [ -d "$APP/../app-wt/codex-1" ]'
echo "2. resume after the developer answers"
python3 - "$APP/.orchestrate/plan.md" <<'PY'
import sys; p=sys.argv[1]; s=open(p).read()
s=s.replace("## [x] M4: Totals\nDepends on: none\nOpen questions:\n- none\n","## [x] M4: Totals\nDepends on: none\nOpen questions:\n- none\nNotes from user:\nINR only.\n")
open(p,"w").write(s)
PY
"$ORCH" set M4 pending >/dev/null
timeout 120 "$ORCH" autopilot > "$WORK/wt2.log" 2>&1; code=$?
check "ALL_DONE (exit 0)" '[ $code -eq 0 ]'
check "M4 merged with the answer" '[ "$(status_of M4)" = merged ] && [ -f d.txt ]'
check "summary written" 'grep -q "Final check on the branch: PASS" .orchestrate/summary.md'
check "the summary says what each milestone changed, from the coder's COMMIT line" 'grep -q "^## Tasks: what each milestone did" .orchestrate/summary.md && grep -qE "^- M[0-9] .*\. Changed: feat\(api\): add the categories endpoint \(merged, last coder" .orchestrate/summary.md'
git init -q --bare "$WORK/remote.git"; git remote add origin "$WORK/remote.git"
git update-ref refs/orch/feature-cat/M9 HEAD   # a leftover hidden ref
"$ORCH" sync >/dev/null   # a second sync keeps the reviewer's state readable
mkdir -p "$APP/../app-wt/claude-1/.claude" && echo '{}' > "$APP/../app-wt/claude-1/.claude/settings.local.json"
git worktree add -q --detach "$APP/../app-wt/gone-1" HEAD   # a coder that is no longer in the plan
out=$("$ORCH" finish 2>&1); code=$?
check "finish pushes the feature branch" '[ $code -eq 0 ] && git --git-dir="$WORK/remote.git" rev-parse -q --verify feature/cat >/dev/null'
check "finish removes hidden refs and worktrees" '[ -z "$(git for-each-ref refs/orch)" ] && [ ! -d "$APP/../app-wt/claude-1" ]'
check "finish removes a coder folder that holds only an agent's settings file" 'grep -q "REMOVED .*app-wt/claude-1 (only agent files: .claude/)" <<<"$out"'
check "finish removes the folder of a coder no longer in the plan" '[ ! -d "$APP/../app-wt/gone-1" ] && ! git worktree list | qgrep -q gone-1'
check "finish removes the empty app-wt folder" '[ ! -e "$APP/../app-wt" ] && grep -q "REMOVED .*/app-wt$" <<<"$out" && [ "$(git worktree list | wc -l)" -eq 1 ]'
check "finish says how to open the PR" 'grep -q "OPEN A PR from feature/cat into main" <<<"$out"'
check "finish with no lead and no checklist says the manual tests are not written, and wakes nobody" 'grep -q "^MANUAL TESTS: not written yet" <<<"$out" && ! grep -q "LEAD" <<<"$out"'
check "only the feature branch was pushed" '[ "$(git --git-dir="$WORK/remote.git" for-each-ref --format="%(refname)" | tr "\n" " ")" = "refs/heads/feature/cat " ]'
git worktree add -q --detach "$APP/../app-wt/keep-1" HEAD && echo "not in any milestone" >> "$APP/../app-wt/keep-1/shared.txt"
out=$("$ORCH" finish --no-push 2>&1); code=$?
check "finish keeps a coder folder with real changes, names it and says how to delete it" '[ $code -eq 0 ] && grep -q "KEPT .*app-wt/keep-1: changes no milestone has (shared.txt)" <<<"$out" && grep -q "git worktree remove --force" <<<"$out" && grep -q "not in any milestone" "$APP/../app-wt/keep-1/shared.txt"'
git worktree remove --force "$APP/../app-wt/keep-1" && rmdir "$APP/../app-wt"

echo "3. rate limit moves the task (and its partial work) to the other coder"
newrepo rl
printf '# Plan: t\nBranch: orch/rl\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M1: Model\nDepends on: none\nPrefer: codex\nOpen questions:\n- none\n' > .orchestrate/plan.md
touch "$FH/ratelimit-codex-1-M1"
timeout 120 "$ORCH" autopilot > "$WORK/rl.log" 2>&1; code=$?
check "finished (exit 0)" '[ $code -eq 0 ]'
check "codex benched" '"$ORCH" status | qgrep -q "codex-1 .*cooldown"'
check "claude finished it" '"$ORCH" status | qgrep -q "M1 .*merged .*claude-1"'
check "partial work kept" '[ -f partial-M1.txt ]'

echo "4. shared mode"
newrepo sh; echo "$APP" > "$FH/claude-1.dir"; echo "$APP" > "$FH/codex-1.dir"
printf '%s' "${PLAN5/ISO/shared}" | sed 's/Notes from user:/&/' > .orchestrate/plan.md
sed -i 's/## \[x\] M4: Totals/## [ ] M4: Totals/' .orchestrate/plan.md
timeout 180 "$ORCH" autopilot > "$WORK/sh.log" 2>&1; code=$?
check "finished (exit 0)" '[ $code -eq 0 ]'
check "no worktrees created" '[ ! -d "$APP/../app-wt" ]'
check "tasks landed in order" '[ "$(git log --format=%B | grep -c "^Milestone: M")" -ge 2 ]'

echo "5. permission prompt alerts, early stop is nudged then parked"
newrepo bl
printf '# Plan: t\nBranch: orch/x\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M8: Needs permission\nDepends on: none\nPrefer: claude\nOpen questions:\n- none\n\n## [x] M9: Stalls\nDepends on: none\nPrefer: codex\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/bl.log" 2>&1; code=$?
check "alerted about the permission prompt" 'grep -q PERMISSION "$WORK/bl.log"'
check "blocked task still finished" '[ "$(status_of M8)" = merged ]'
check "staller nudged then parked" 'grep -q "nudged once" "$WORK/bl.log" && [ "$(status_of M9)" = paused ]'
check "the permission alert is remembered in state (no second alert after a restart)" '[ "$(grep -c PERMISSION "$WORK/bl.log")" -eq 1 ] && python3 -c "import json; assert json.load(open(\".orchestrate/state.json\"))[\"notified\"]"'

newrepo bgw
printf '# Plan: t\nBranch: orch/bgw\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M97: Background wait\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/bgw.log" 2>&1; code=$?
check "idle worker waiting on a background task/timer is not nudged and finishes" '[ $code -eq 0 ] && [ "$(status_of M97)" = merged ] && grep -q "waiting on a background task/timer" "$WORK/bgw.log" && ! grep -q "You stopped before finishing" "$FH/prompts.log" && ! grep -q "nudged once" "$WORK/bgw.log"'

echo "7. review pipelining: the coder takes another milestone while its work is in review"
newrepo pl; touch "$FH/slow-review"; echo 0 > "$FH/compact-secs"   # /compact before M6 takes no time here
printf '# Plan: t\nBranch: orch/pl\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: codex-1 (codex)\nReviewer: reviewer (agy)\n\n## [x] M2: Endpoint\nDepends on: none\nReview: yes\nOpen questions:\n- none\n\n## [x] M6: Other screen\nDepends on: none\nReview: no\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 150 "$ORCH" autopilot > "$WORK/pl.log" 2>&1; code=$?
check "finished (exit 0)" '[ $code -eq 0 ]'
check "coder freed at handoff" 'grep -qE "M2 (saved for review|passed its check while being reviewed); codex-1 is free" "$WORK/pl.log"'
check "M6 started while M2 was in review" '[ "$(grep -n "M6 -> codex-1" "$WORK/pl.log" | cut -d: -f1)" -lt "$(grep -n "M2 review: 1 blocker" "$WORK/pl.log" | cut -d: -f1)" ]'
check "blocker fix ran as a queued job" 'grep -q "M2 fix job -> codex-1" "$WORK/pl.log"'
check "fix kept on M2 and merged" '[ "$(status_of M2)$(status_of M6)" = mergedmerged ] && grep -q validated b.txt'
check "review findings are problems, not fixes" 'grep -q "Report PROBLEMS, not solutions" .orchestrate/review/M2/review-task-1.md'
check "the review task lists the three security checks as blockers" 'f=.orchestrate/review/M2/review-task-1.md; grep -q "Security, check all three every time, each problem is a \`blocker\`" $f && grep -q "secrets: no API key, token, password or private key" $f && grep -q "authorization: every new or changed endpoint, action or query checks that the caller may do it" $f && grep -q "input validation: input from users, requests, files or other services is checked" $f'

echo "6. plan validation"
newrepo pv
printf '# Plan: t\nBranch: orch/v\nCheck command: true\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: a\nDepends on: M2\nOpen questions:\n- none\n\n## [x] M2: b\nDepends on: M1\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "dependency cycle rejected" '[ $code -eq 2 ] && grep -q cycle <<<"$out"'
{ printf '# Plan: t\nBranch: orch/v\nCheck command: true\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n'; for i in 1 2 3 4 5; do printf '\n## [x] M%s: t\nDepends on: none\nOpen questions:\n- none\n' $i; done; } > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "the number of milestones alone is not a warning" '! grep -q "enabled milestones" <<<"$out"'
check "a split without a reason warns, per milestone" '[ "$(grep -c "has no .Why separate:" <<<"$out")" -eq 5 ]'
check "ORCH_MAX_TASKS still warns when you set it" 'ORCH_MAX_TASKS=4 "$ORCH" sync | qgrep -q "5 enabled milestones"'
{ printf '# Plan: t\nBranch: orch/v\nCheck command: true\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## Feature breakdown\n- api and ui\n'; for i in 1 2; do printf '\n## [x] M%s: t\nDepends on: none\nWhy separate: built in parallel by another coder\nOpen questions:\n- none\n' $i; done; } > .orchestrate/plan.md
check "milestones that say why they are separate do not warn" '! "$ORCH" sync 2>&1 | qgrep -q "Why separate"'
printf '# Plan: t\nBranch: orch/v\nCheck command: true\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: t\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
check "a one-milestone plan needs no reason" '! "$ORCH" sync 2>&1 | qgrep -q "Why separate"'
cat > .orchestrate/plan.md <<'PLAN'
# Plan: Insights
Branch: orch/ins
Check command: true
Isolation: worktree
Workers: claude-1 (claude), codex-1 (codex)
Reviewer: none (developer: test)

## [x] M1: Scaffold
Depends on: none
Likely files: src/routes.tsx, package.json
Open questions:
- none

## [x] M2: Charts
Depends on: M1 (uses the page shell M1 creates)
Likely files: src/charts/Chart.tsx, package.json
Open questions:
- none

## [x] M3: Filters
Depends on: M1
Likely files: src/filters/Filters.tsx
1. Create a function filterRows
Open questions:
- none
PLAN
out=$("$ORCH" sync 2>&1)
check "dependency without a reason warns" 'grep -q "M3 depends on M1 without a reason" <<<"$out"'
check "reason text is not parsed as a dependency" '! grep -q "depends on unknown" <<<"$out"'
check "hotspot file in parallel milestones warns" 'grep -q "M2 touches shared hotspot" <<<"$out"'
check "step-by-step how in a milestone warns" 'grep -q "M3 reads like step-by-step implementation" <<<"$out"'
sed -i 's/Isolation: worktree/Isolation: shared/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "shared mode suggests worktree for independent milestones" 'grep -q "M2 and M3 are independent" <<<"$out"'
printf '# Plan: t\nBranch: orch/v\nCheck command: true\nIsolation: shared\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M1: api\nDepends on: none\nOpen questions:\n- none\n\n## [x] M2: web\nDepends on: M1 (needs the API)\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "2 coders on a fully sequential plan warns" 'grep -q "2 coders but every milestone depends" <<<"$out"'
sed -i 's/^Depends on: M1 (needs the API)/Depends on: none/; s/Isolation: shared/Isolation: worktree/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "backend and frontend in parallel: no idle-coder warning" '! grep -q "every milestone depends" <<<"$out"'
sed -i 's/^Workers: .*/Workers: claude-1 (claude)/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "1 coder with parallel milestones suggests shared" 'grep -q "1 coder: independent milestones" <<<"$out"'
check "orch version prints" '"$ORCH" version | qgrep -q "herdr-orchestra"'

echo "8. any agent can lead: playbooks, Lead header, agent registry"
out=$("$ORCH" lead plan)
check "lead plan prints version line + playbook" 'grep -q "^herdr-orchestra .* lead playbook: plan" <<<"$out" && grep -q "You are the LEAD" <<<"$out"'
out=$("$ORCH" lead run)
check "lead run prints version line + playbook" 'grep -q "lead playbook: run" <<<"$out" && grep -q "event manager" <<<"$out" && grep -q "orch dispatch" <<<"$out"'
check "lead commands work outside a git repo" '(cd "$WORK" && "$ORCH" lead plan >/dev/null && "$ORCH" agents >/dev/null)'
st=$("$ORCH" lead plan); qu=$("$ORCH" lead plan quick); fu=$("$ORCH" lead plan full); sd=$("$ORCH" lead plan sides)
check "lead plan prints only the start: the quick-or-full decision and the split test, not steps 3-10" 'grep -q "## 2b. Quick or full" <<<"$st" && grep -q "Step 4b, the split test" <<<"$st" && grep -q "Start from ONE milestone" <<<"$st" && ! grep -q "## 3. Discover the team" <<<"$st" && grep -q "orch lead plan quick" <<<"$st" && grep -q "orch lead plan full" <<<"$st"'
check "lead plan quick prints the rules a quick plan uses" 'grep -q "lead playbook: plan (quick)" <<<"$qu" && grep -q "Acceptance criteria are observable" <<<"$qu" && grep -q "Likely files is the scope" <<<"$qu" && grep -q "\*\*small\*\*: mechanical" <<<"$qu" && grep -q "Check command\*\*: one command" <<<"$qu" && grep -q "Estimate the time" <<<"$qu" && ! grep -q "## 3. Discover" <<<"$qu"'
check "lead plan full prints steps 3-10 with no markers" 'grep -q "## 3. Discover the team" <<<"$fu" && grep -q "## 10. Validate and show the plan" <<<"$fu" && ! grep -q "<!--" <<<"$fu$st$qu" && ! grep -q "Start from ONE milestone" <<<"$fu"'
check "start + full + the quick run's own steps hold every line of the plan playbook (nothing lost)" 'python3 -c "
import collections,re,sys
src=[l for l in open(\"$ROOT/playbooks/plan.md\").read().splitlines() if not re.match(r\"^<!-- \",l)]
got=collections.Counter(sys.argv[1].splitlines()+sys.argv[2].splitlines()+sys.argv[3].splitlines()+sys.argv[4].splitlines())
sys.exit(any(got[l]<n for l,n in collections.Counter(src).items() if l.strip()))" "$st" "$fu" "$qu" "$sd"'
check "lead plan refuses an unknown part" '! "$ORCH" lead plan fast >/dev/null 2>&1'
check "lead run --section prints one part of the run playbook" '"$ORCH" lead run --section FAILED | qgrep -q "^| \`FAILED Mn\`: checks" && "$ORCH" lead run --section ALL_DONE | qgrep -q "^## 3. ALL_DONE" && "$ORCH" lead run --section rules | qgrep -q "^## Hard rules"'
check "a wake-up runs only orch events, not the whole run playbook again" 'for f in "$ROOT/skills/orch-run/SKILL.md" "$ROOT/claude-commands/orch-run.md" "$ROOT/opencode-commands/orch-run.md"; do grep -q "run only \`orch events\`" "$f" && grep -q "do not run \`orch lead run\` again" "$f" || exit 1; done'
check "the plan playbook spells out the herdr commands instead of loading the herdr skill first" 'grep -q "herdr agent rename <pane id> <name>" "$ROOT/playbooks/plan.md" && grep -q "Load the \`herdr\` skill (or run \`herdr --skill\`) only if one of these fails" "$ROOT/playbooks/plan.md" && ! grep -q "skill for exact CLI syntax if you have it" "$ROOT/playbooks/plan.md"'
check "lead whoami names the pane" 'env -u HERDR_PANE_ID "$ORCH" lead whoami | qgrep -q "herdr agent rename w1:p1 lead"'
check "lead check passes on HERDR_ENV=1" 'HERDR_ENV=1 "$ORCH" lead check | qgrep -q "^OK inside a Herdr pane"'
out=$(env -u HERDR_ENV "$ORCH" lead check 2>&1); code=$?
check "lead check passes when herdr answers but HERDR_ENV is unset (Hermes gateway)" '[ $code -eq 0 ] && grep -q "^OK herdr is reachable" <<<"$out" && grep -q "client_env_passthrough" <<<"$out"'
out=$(env -u HERDR_ENV HERDR=/nonexistent/herdr "$ORCH" lead check 2>&1); code=$?
check "lead check fails clearly when herdr is unreachable" '[ $code -ne 0 ] && grep -q "Herdr not detected" <<<"$out" && grep -q "Start this agent from a Herdr pane" <<<"$out"'
check "lead whoami warns when HERDR_PANE_ID is unset" 'env -u HERDR_PANE_ID "$ORCH" lead whoami | qgrep -q "FOCUSED pane"'
check "plan playbook preflight uses lead check, not \$HERDR_ENV" 'grep -q "orch lead check" "$ROOT/playbooks/plan.md" && ! grep -q "echo \$HERDR_ENV" "$ROOT/playbooks/plan.md"'
newrepo ld
printf '# Plan: t\nBranch: orch/ld\nCheck command: true\nLead: lead (claude)\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: reviewer (agy)\n\n## [x] M1: a\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "Lead header stored by sync" '[ $code -eq 0 ] && python3 -c "import json,sys;s=json.load(open(\".orchestrate/state.json\"));sys.exit(s[\"lead\"]!={\"name\":\"lead\",\"kind\":\"claude\"} or s[\"lead_mode\"]!=\"events\")"'
sed -i 's/^Lead: .*/Lead: claude-1 (claude)/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "lead that is also a worker is an ERROR" '[ $code -eq 2 ] && grep -q "also listed in Workers" <<<"$out"'
sed -i 's/^Lead: .*/Lead: reviewer (agy)/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "lead that is also the reviewer is an ERROR" '[ $code -eq 2 ] && grep -q "also the Reviewer" <<<"$out"'
check "registry defaults load" 'grep -q "^hermes" <<<"$("$ORCH" agents)" && [ "$("$ORCH" agents launch claude)" = "claude --permission-mode acceptEdits" ]'
wcheck "the Claude reviewer starts with its edit tools off" '[ "$("$ORCH" agents launch claude --role reviewer)" = "claude --permission-mode acceptEdits --disallowedTools Edit,NotebookEdit" ] && [ "$("$ORCH" agents launch claude --role reviewer --model opus)" = "claude --permission-mode acceptEdits --disallowedTools Edit,NotebookEdit --model opus" ]'
wcheck "a kind with no review_launch starts its reviewer like a coder" '[ "$("$ORCH" agents launch codex --role reviewer)" = "$("$ORCH" agents launch codex)" ] && [ "$("$ORCH" agents launch claude --role coder)" = "claude --permission-mode acceptEdits" ] && ! "$ORCH" agents launch claude --role boss >/dev/null 2>&1'
printf '[claude]\nlaunch = "claude --model opus"\n\n[mystery]\nbinary = "mystery"\nlaunch = "mystery --yolo"\n' > "$ORCH_AGENTS_FILE"
check "user agents.toml overrides and adds kinds" '[ "$("$ORCH" agents launch claude)" = "claude --model opus" ] && [ "$("$ORCH" agents launch mystery)" = "mystery --yolo" ]'
wcheck "your own launch command is used for the reviewer too when you set no review_launch" '[ "$("$ORCH" agents launch claude --role reviewer)" = "claude --model opus" ]'
rm -f "$ORCH_AGENTS_FILE"

echo "9. agents herdr can't watch rely on their done file"
newrepo nd; echo "$APP/../app-wt/odd-1" > "$FH/odd-1.dir"; touch "$FH/odd-1.gone"
printf '# Plan: t\nBranch: orch/nd\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: odd-1 (oddagent)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "unknown kind warns, not an error" 'grep -q "WARN: Workers kind .oddagent. is not in the agent registry" <<<"$out"'
timeout 120 "$ORCH" autopilot > "$WORK/nd.log" 2>&1; code=$?
check "detect=false worker finished via its done file" '[ $code -eq 0 ] && [ "$(status_of M5)" = merged ]'
check "never parked as GONE" '! grep -qi "gone" "$WORK/nd.log" && grep -q "can.t watch odd-1" "$WORK/nd.log"'
check "status shows detect:off" '"$ORCH" status | qgrep -q "odd-1 .*detect:off"'

echo "10. @pane: workers get prompts typed into their pane"
newrepo pn; echo "$APP/../app-wt/hermes-1" > "$FH/hermes-1.dir"; echo hermes-1 > "$FH/pane-w9:p2.name"
printf '# Plan: t\nBranch: orch/pn\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: hermes-1 (hermes @pane:w9:p2)\nReviewer: none (developer: test)\n\n## [x] M6: g\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/pn.log" 2>&1; code=$?
check "pane worker finished" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ]'
check "prompt went through pane send-text + enter" 'grep -q "pane w9:p2 (hermes-1) <- Read .orch-task/M6/task.md" "$FH/pane-prompts.log" && grep -q "pane w9:p2 keys enter" "$FH/pane-prompts.log"'
check "agent prompt was not used for it" '! grep -q "^hermes-1 <-" "$FH/prompts.log" 2>/dev/null'
sed -i 's/@pane:w9:p2/@pane:w9:p7/' .orchestrate/plan.md; "$ORCH" sync >/dev/null
check "stale pane id reported by start" '"$ORCH" start | qgrep -q "STALE pane w9:p7"'

echo "12. recovery: an error in one task never crashes or hangs the run"
newrepo srl; echo "$APP" > "$FH/claude-1.dir"; echo "$APP" > "$FH/codex-1.dir"
printf '# Plan: t\nBranch: feature/srl\nCheck command: true\nIsolation: shared\nMax parallel: 1\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M1: Model\nDepends on: none\nPrefer: codex\nOpen questions:\n- none\n' > .orchestrate/plan.md
touch "$FH/ratelimit-codex-1-M1"
ORCH_HALT_SETTLE_S=0.2 timeout 120 "$ORCH" autopilot > "$WORK/srl.log" 2>&1; code=$?
check "shared mode: rate-limited task moves to the other coder" '[ $code -eq 0 ] && "$ORCH" status | qgrep -q "M1 .*merged .*claude-1"'
check "shared mode: partial work came along" 'git show --stat HEAD | qgrep -q partial-M1.txt && ! grep -q Traceback "$WORK/srl.log"'
check "rate-limited idle worker is stopped before its task is reassigned" 'grep -q "^codex-1 keys esc$" "$FH/keys.log" && grep -q "^codex-1 <- STOP: M1 is pending" "$FH/prompts.log"'

newrepo srlr; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; echo "$APP/../app-wt/codex-1" > "$FH/codex-1.dir"
printf '# Plan: t\nBranch: feature/srlr\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M1: Model\nDepends on: none\nPrefer: codex\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null && "$ORCH" prepare M1 codex-1 >/dev/null && "$ORCH" write-task M1 >/dev/null && "$ORCH" send M1 task.md >/dev/null
sleep 1; pkill -f -- "behave.sh codex-1 $WORK/srlr" 2>/dev/null || true
echo "Error: You've hit your usage limit. Try again in 3h." > "$FH/codex-1.pane"; echo idle > "$FH/codex-1.status"
ORCH_HALT_SETTLE_S=0.2 "$ORCH" park M1 pending --lost "codex-1 hit a usage/rate limit" > "$WORK/srlr-park.log" 2>&1
"$ORCH" cooldown codex-1 60 rate-limit >/dev/null
echo a > "$APP/../app-wt/codex-1/a.txt"
printf 'built model\nCOMMIT: feat(model): add a\n' > "$APP/../app-wt/codex-1/.orch-task/M1/report-1.md"
printf '{"status":"done","commit":"feat(model): add a","files_changed":["a.txt"],"check":{"ran":true,"passed":true,"summary":"ok"},"criteria":[],"questions":[]}\n' > "$APP/../app-wt/codex-1/.orch-task/M1/result-1.json"
touch "$APP/../app-wt/codex-1/.orch-task/M1/done-1"
ORCH_HALT_SETTLE_S=0.2 timeout 60 "$ORCH" autopilot > "$WORK/srlr.log" 2>&1; code=$?
check "completion race: if done-* already exists before reassignment, orch lands it without rebuilding" '[ $code -eq 0 ] && [ "$(status_of M1)" = merged ] && ! grep -q "^claude-1 <-" "$FH/prompts.log" && git show --stat HEAD | qgrep -q a.txt'

newrepo rg; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; touch "$FH/slow-review"
printf '# Plan: t\nBranch: feature/rg\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M5: E\nDepends on: none\nReview: yes\nOpen questions:\n- none\n' > .orchestrate/plan.md
( for _ in $(seq 300); do grep -q review-task "$FH/prompts.log" 2>/dev/null && break; sleep 0.2; done
  touch "$FH/reviewer.gone"; sleep 4; rm -f "$FH/reviewer.gone" ) &
timeout 120 "$ORCH" autopilot > "$WORK/rg.log" 2>&1; code=$?; wait
check "reviewer gone: no crash, review waits, then lands" '[ $code -eq 0 ] && [ "$(status_of M5)" = merged ] && ! grep -q Traceback "$WORK/rg.log"'
check "reviewer gone: the coder did not rebuild it" '[ "$(grep -c "M5 -> claude-1" "$WORK/rg.log")" -eq 1 ] && grep -q "reviewer reviewer is gone" "$WORK/rg.log"'

newrepo fl; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
printf '#!/usr/bin/env bash\nif [ "$1 $2" = "agent prompt" ] && [ ! -f "$FH/failed-once" ]; then touch "$FH/failed-once"; echo "socket timeout" >&2; exit 1; fi\nexec "%s" "$@"\n' "$ROOT/tests/sim/herdr" > "$WORK/flaky-herdr"; chmod +x "$WORK/flaky-herdr"
printf '# Plan: t\nBranch: feature/fl\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M5: E\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
HERDR="$WORK/flaky-herdr" ORCH_SEND_RETRY_S=2 timeout 60 "$ORCH" autopilot > "$WORK/fl.log" 2>&1; code=$?
check "a failed prompt is retried, not a crash or a hang" '[ $code -eq 0 ] && grep -q "could not reach claude-1" "$WORK/fl.log" && [ "$(status_of M5)" = merged ]'

newrepo gn; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
printf '# Plan: t\nBranch: feature/gn\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M7: H\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/gn.log" 2>&1; code=$?
check "a GONE coder gets work again as soon as it is back (not 10 h later)" '[ $code -eq 0 ] && grep -q "LOST claude-1: herdr can.t find it" "$WORK/gn.log" && [ "$(status_of M7)" = merged ]'

newrepo orp; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
printf '# Plan: t\nBranch: feature/orp\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M5: E\nDepends on: none\nOpen questions:\n- none\n\n## [ ] M6: G\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null && "$ORCH" prepare M5 claude-1 >/dev/null
out=$("$ORCH" poll 2 2>&1)
check "poll reports a task whose prompt never went out" 'grep -q "^ORPHAN M5" <<<"$out"'
"$ORCH" set M5 pending >/dev/null
check "set pending frees the coder" '"$ORCH" status | qgrep -q "claude-1 .*task=- "'
"$ORCH" prepare M5 claude-1 >/dev/null
python3 - .orchestrate/plan.md <<'PY'
import re, sys; p = sys.argv[1]; s = open(p).read()
open(p, "w").write(re.sub(r"## \[x\] M5: E\n(.*\n)*?(?=## )", "", s))
PY
out=$("$ORCH" sync 2>&1)
check "sync frees a coder whose milestone left the plan" 'grep -q "claude-1 was holding M5" <<<"$out" && "$ORCH" status | qgrep -q "claude-1 .*task=- "'
out=$("$ORCH" send M99 task.md 2>&1); code=$?
check "unknown task id is a clean error" '[ $code -eq 2 ] && grep -q "unknown task .M99" <<<"$out" && ! grep -q Traceback <<<"$out"'
out=$("$ORCH" cooldown reviewer 5 2>&1); code=$?
check "cooldown of an unknown agent is a clean error" '[ $code -eq 2 ] && ! grep -q Traceback <<<"$out"'

newrepo js; echo "$APP/../app-wt/working-1" > "$FH/working-1.dir"
printf '# Plan: t\nBranch: feature/js\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: working-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/js.log" 2>&1; code=$?
check "herdr status is read from its JSON field (agent named working-1 is free)" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ]'

newrepo ib; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
printf '# Plan: t\nBranch: feature/ib\nCheck command: test "$(git rev-parse --abbrev-ref HEAD)" = HEAD || test ! -f boom.txt\nBranch check: always\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M10: Boom\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 90 "$ORCH" autopilot > "$WORK/ib.log" 2>&1; code=$?
check "a milestone that fails the check once merged is never committed" '[ $code -eq 3 ] && [ "$(git rev-parse feature/ib)" = "$(git rev-parse main)" ] && [ -z "$(git status --porcelain)" ]'
check "…it gets fix rounds, then fails with the reason" '[ "$(status_of M10)" = failed ] && grep -q "passes alone but fails the check on feature/ib" "$WORK/ib.log" && [ -f "$APP/../app-wt/claude-1/.orch-task/M10/integration-fix-1.md" ]'
echo boom > boom.txt && git add boom.txt && git commit -qm "break the branch by hand"
python3 -c "import json; p='.orchestrate/state.json'; s=json.load(open(p)); s['integration_broken']='a manual commit'; json.dump(s, open(p,'w'))"
timeout 60 "$ORCH" autopilot > "$WORK/ib2.log" 2>&1; code=$?
check "a branch broken by hand: the next run re-checks and stops" '[ $code -eq 3 ] && grep -q "still fails its check" "$WORK/ib2.log"'
git rm -q boom.txt && git commit -qm "fix: remove boom"
timeout 60 "$ORCH" autopilot > "$WORK/ib3.log" 2>&1; code=$?
check "after the fix it carries on" 'grep -q "passes its check again" "$WORK/ib3.log"'

echo "13. git flow: feature branch, plan header rules, legacy runs"
newrepo sg; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; echo "$APP/../app-wt/codex-1" > "$FH/codex-1.dir"
printf '# Plan: Two things\nBranch: feature/sg\nCommits: single\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## Global instructions\nBranch: never-use-this\nKeep it small.\n\n## [x] M5: E\nDepends on: none\nOpen questions:\n- none\n\n## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "Key: value lines in Global instructions don't override the header" 'grep -q "^OK" <<<"$out" && "$ORCH" status | qgrep -q "^branch=feature/sg "'
timeout 60 "$ORCH" autopilot > "$WORK/sg.log" 2>&1; code=$?
out=$("$ORCH" finish --no-push 2>&1); fcode=$?
check "Commits: single squashes the run into one commit" '[ $code -eq 0 ] && [ $fcode -eq 0 ] && [ "$(git rev-list --count main..feature/sg)" -eq 1 ] && git log -1 --format=%B | qgrep -q "Milestones: M5, M6"'
check "finish --no-push does not push" 'grep -q "NOT PUSHED" <<<"$out"'

newrepo lg; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
git switch -qc orch/lg-M6 && echo legacy > legacy.txt && git add legacy.txt && git commit -qm "wip(M6): parked" && git switch -q main
printf '# Plan: t\nBranch: orch/lg\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "orch/ branch prefix warns" 'grep -q "prefer .Branch: feature/<slug>." <<<"$out"'
timeout 60 "$ORCH" autopilot > "$WORK/lg.log" 2>&1; code=$?
check "a pre-4.5 task branch is picked up (in-flight runs keep their work)" '[ $code -eq 0 ] && [ -f legacy.txt ] && [ -f g.txt ]'
"$ORCH" finish --no-push >/dev/null 2>&1
check "finish deletes the old milestone branch" '! git rev-parse -q --verify orch/lg-M6 >/dev/null'

newrepo ob; git switch -qc feature/ob
printf '# Plan: t\nBranch: feature/ob\nCheck command: true\nIsolation: shared\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null; "$ORCH" start >/dev/null 2>&1
check "starting on the branch itself still records the real base" '"$ORCH" status | qgrep -q "base=main "'

echo "14. one driver per run"
newrepo ls; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; touch "$FH/slow-review"
printf '# Plan: t\nBranch: feature/ls\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M5: E\nDepends on: none\nReview: yes\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/ls.log" 2>&1 & first=$!
for _ in $(seq 100); do "$ORCH" status 2>/dev/null | qgrep -q "^driven by" && break; sleep 0.2; done
out=$(timeout 30 "$ORCH" autopilot 2>&1); code=$?
check "a second autopilot is refused" '[ $code -eq 2 ] && grep -q "already driven by orch autopilot (pid" <<<"$out"'
out=$("$ORCH" set M5 paused 2>&1); code=$?
check "changing the run by hand is refused while autopilot drives" '[ $code -eq 2 ] && grep -q "driven by" <<<"$out"'
check "status still works and shows the driver" '"$ORCH" status | qgrep -q "^driven by orch autopilot (pid"'
wait $first; code=$?
check "the first autopilot was not disturbed" '[ $code -eq 0 ] && [ "$(status_of M5)" = merged ] && ! grep -q "orch error" "$WORK/ls.log"'
check "the lease is free again afterwards" '! "$ORCH" status | qgrep -q "^driven by" && "$ORCH" set M5 merged --force >/dev/null'

newrepo lk; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
{ printf '%b' "$P1"; printf '## [x] M8: Slow\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
"$ORCH" autopilot > "$WORK/lk.log" 2>&1 & first=$!
for _ in $(seq 100); do grep -q "M8 -> claude-1" "$WORK/lk.log" 2>/dev/null && break; sleep 0.2; done
kill -9 $first; wait $first 2>/dev/null
timeout 120 "$ORCH" autopilot > "$WORK/lk2.log" 2>&1; code=$?
check "a killed autopilot leaves no stale lease; the next one finishes the run" '[ $code -eq 0 ] && [ "$(status_of M8)" = merged ]'
check "the restart did not hand the milestone to a coder twice" '[ "$(grep -c "M8/task.md" "$FH/prompts.log")" -eq 1 ]'

echo "15. crash safety: a crash at any step is recovered on the next run"
crash_then_resume() {   # crash_then_resume <fault point> <name>: sets ccode (crashed run) and code (resumed run)
  newrepo "$2"; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
  { printf '%b' "${3:-$P1}"; printf '## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
  ORCH_FAULT=$1 timeout 60 "$ORCH" autopilot > "$WORK/$2-crash.log" 2>&1; ccode=$?
  sleep 2
  ORCH_CONFIRM_S=2 timeout 90 "$ORCH" autopilot > "$WORK/$2.log" 2>&1; code=$?
}
landed_once() { [ "$(git log --format=%B | grep -c "^Milestone: M6$")" -eq 1 ] && [ -z "$(git status --porcelain)" ] && [ -z "$(git for-each-ref refs/orch)" ]; }
crash_then_resume after-deliver cd1
check "crash right after a prompt went out: the run was really killed" '[ $ccode -ne 0 ] && [ $ccode -ne 3 ] && ! grep -q "orch error" "$WORK/cd1-crash.log"'
check "…the same coder's work is used, nobody else is prompted" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ] && [ "$(grep -c "M6/task.md" "$FH/prompts.log")" -eq 1 ] && ! grep -q ORPHAN "$WORK/cd1.log"'
crash_then_resume after-squash cs1
check "crash between squash and check: undone, merged again, one commit" '[ $ccode -ne 0 ] && [ $code -eq 0 ] && landed_once && grep -q "RECOVERED M6: undid the half-done merge" "$WORK/cs1.log"'
crash_then_resume after-check cc1
check "crash between check and commit: one commit" '[ $ccode -ne 0 ] && [ $code -eq 0 ] && landed_once'
crash_then_resume after-check cc2 "${P1/Check command:/Branch check: always\\nCheck command:}"
check "…the same with the check run again on the branch (Branch check: always)" '[ $ccode -ne 0 ] && [ $code -eq 0 ] && landed_once && ! grep -q SKIPPED_CHECK "$WORK/cc2-crash.log" "$WORK/cc2.log"'
crash_then_resume after-merge-commit cm1
check "crash right after the commit: not merged twice" '[ $ccode -ne 0 ] && [ $code -eq 0 ] && landed_once && grep -q "RECOVERED M6: its commit had landed" "$WORK/cm1.log"'

newrepo uc; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
{ printf '%b' "$P1"; printf '## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null && "$ORCH" prepare M6 claude-1 >/dev/null && "$ORCH" write-task M6 >/dev/null
ORCH_FAULT=after-deliver "$ORCH" send M6 task.md >/dev/null 2>&1; code=$?
sleep 3; rm -f "$APP/../app-wt/claude-1/.orch-task/M6/"{done-1,result-1.json,report-1.md}   # as if the prompt was lost
out=$(ORCH_CONFIRM_S=0 "$ORCH" poll 2 2>&1)
check "a recorded prompt that herdr can't confirm is reported, not treated as an orphan" '[ $code -eq 99 ] && grep -q "^UNCONFIRMED M6 agent=claude-1" <<<"$out" && ! grep -q ORPHAN <<<"$out"'
out=$("$ORCH" resend M6 2>&1); sleep 3; out2=$("$ORCH" poll 5 2>&1)
check "orch resend sends it again to the same agent, same attempt" 'grep -q "^RESENT M6 -> claude-1" <<<"$out" && [ "$(grep -c "^claude-1 <- .*M6/task.md.*done-1" "$FH/prompts.log")" -eq 2 ] && grep -q "^DONE M6" <<<"$out2"'

echo "16. retries are bounded"
newrepo df; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; touch "$FH/claude-1.deaf"
{ printf '%b' "$P1"; printf '## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
ORCH_MAX_LOST=3 ORCH_SEND_RETRY_S=1 timeout 120 "$ORCH" autopilot > "$WORK/df.log" 2>&1; code=$?
check "an agent that never takes a prompt: the task fails after ORCH_MAX_LOST, no endless loop" '[ $code -eq 3 ] && [ "$(status_of M6)" = failed ] && grep -q "lost 3 attempts" "$WORK/df.log"'
check "…and the agent is benched after 3 failed prompts in a row" 'grep -q "BENCHED claude-1" "$WORK/df.log"'

echo "17. dependencies are installed again when lockfiles change"
newrepo dp; echo ".installed" >> .git/info/exclude
printf '# Plan: t\nBranch: feature/dp\nCheck command: test "$(git ls-files -s package-lock.json)" = "$(cat .installed 2>/dev/null)"\nSetup command: git ls-files -s package-lock.json > .installed\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M11: Deps\nDepends on: none\nPrefer: claude\nLikely files: package-lock.json\nOpen questions:\n- none\n\n## [x] M13: Other\nDepends on: none\nPrefer: codex\nOpen questions:\n- none\n\n## [x] M12: Uses the dep\nDepends on: M11 (needs the package)\nPrefer: codex\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/dp.log" 2>&1; code=$?
fix_of(){ python3 -c "import json;print(json.load(open('$APP/.orchestrate/state.json'))['tasks']['$1']['fix'])"; }
check "all three landed" '[ $code -eq 0 ] && [ "$(status_of M11)$(status_of M12)$(status_of M13)" = mergedmergedmerged ]'
check "the worktree set up before the lockfile changed was set up again" 'grep -q "installing dependencies in .*(dependency files changed)" "$WORK/dp.log"'
check "…so the dependent milestone needed no fix round" '[ "$(fix_of M12)" = 0 ] && [ "$(fix_of M11)" = 0 ]'

echo "18. contracts: task.json, result.json, scope, overlap, risk hold"
newrepo rj; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
{ printf '%b' "$P1"; printf '## [x] M14: N\nDepends on: none\nOpen questions:\n- none\n\n## [x] M17: P\nDepends on: M14 (order)\nAcceptance criteria:\n- p has a test\n- p is documented\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/rj.log" 2>&1; code=$?
check "an invalid result file gets one request to rewrite it, then lands" '[ $code -eq 0 ] && [ "$(status_of M14)" = merged ] && [ "$(grep -c "result file not usable" "$WORK/rj.log")" -eq 1 ]'
check "a criterion the coder reports as not met goes back for a fix" 'grep -q "M17: the coder reports AC1 not met" "$WORK/rj.log" && [ "$(status_of M17)" = merged ] && [ -f p.test ]'
check "task.json carries numbered acceptance criteria and the dependency's commit" 'python3 -c "
import json; c=json.load(open(\"$APP/../app-wt/claude-1/.orch-task/M17/task.json\"))
assert [a[\"id\"] for a in c[\"acceptance_criteria\"]] == [\"AC1\", \"AC2\"], c
assert c[\"depends_on\"][0][\"task\"] == \"M14\" and len(c[\"depends_on\"][0][\"commit\"]) == 40, c
assert \"status\" in c[\"result_format\"]"'
check "the commit subject comes from result.json" 'git log --format=%s | qgrep -qx "feat: p"'

newrepo nr; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; touch "$FH/noresult"
{ printf '%b' "$P1"; printf '## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/nr.log" 2>&1; code=$?
check "a coder that writes only the report still lands (fallback)" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ]'

newrepo sc; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
printf '# Plan: t\nBranch: feature/sc\nScope: strict\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M15: O\nDepends on: none\nLikely files: o.txt\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/sc.log" 2>&1; code=$?
check "Scope: strict sends back a change outside Likely files" '[ $code -eq 0 ] && grep -q "outside its Likely files: stray.txt -> fix round" "$WORK/sc.log" && [ -f o.txt ] && [ ! -f stray.txt ]'
newrepo sw; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
{ printf '%b' "$P1"; printf '## [x] M15: O\nDepends on: none\nLikely files: o.txt\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/sw.log" 2>&1; code=$?
check "the default (warn) lands it and lists it in the summary" '[ $code -eq 0 ] && [ -f stray.txt ] && grep -q "M15: stray.txt" .orchestrate/summary.md'

newrepo ov
printf '# Plan: t\nBranch: feature/ov\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M5: E\nDepends on: none\nLikely files: same.txt, e.txt\nOpen questions:\n- none\n\n## [x] M6: G\nDepends on: none\nLikely files: same.txt, g.txt\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync > "$WORK/ov-sync.log" 2>&1; "$ORCH" start >/dev/null 2>&1; out=$("$ORCH" ready)
check "milestones that share Likely files are not started together" 'grep -q "^READY M5" <<<"$out" && grep -q "^WAIT M6 shares files with M5" <<<"$out" && ! grep -q "^READY M6" <<<"$out"'
timeout 90 "$ORCH" autopilot > "$WORK/ov.log" 2>&1; code=$?
check "…they run one after the other and both land" '[ $code -eq 0 ] && [ "$(status_of M5)$(status_of M6)" = mergedmerged ] && ! grep -q "merge conflict" "$WORK/ov.log"'

newrepo rk; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
{ printf '%b' "$P1"; printf '## [x] M16: Remove a file\nDepends on: none\nOpen questions:\n- none\n\n## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
timeout 90 "$ORCH" autopilot > "$WORK/rk.log" 2>&1; code=$?
check "a milestone that deletes a file is held, the rest lands" '[ $code -eq 3 ] && [ "$(status_of M16)" = held ] && [ "$(status_of M6)" = merged ] && grep -q "M16 is HELD for your approval: deletes shared.txt" "$WORK/rk.log" && [ -f shared.txt ]'
out=$("$ORCH" approve M16 2>&1)
timeout 60 "$ORCH" autopilot > "$WORK/rk2.log" 2>&1; code=$?
check "orch approve lets it land" 'grep -q "^APPROVED M16" <<<"$out" && [ $code -eq 0 ] && [ "$(status_of M16)" = merged ] && [ ! -f shared.txt ]'

newrepo rs; echo "$APP" > "$FH/claude-1.dir"
printf '# Plan: t\nBranch: feature/rs\nCheck command: true\nIsolation: shared\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M16: Remove a file\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/rs.log" 2>&1; code=$?
"$ORCH" approve M16 >/dev/null 2>&1; timeout 60 "$ORCH" autopilot > "$WORK/rs2.log" 2>&1; code2=$?
check "shared mode: held, then lands after approve" '[ $code -eq 3 ] && grep -q "M16 is HELD" "$WORK/rs.log" && [ $code2 -eq 0 ] && [ "$(status_of M16)" = merged ] && git show --stat HEAD | qgrep -q shared.txt'

echo "19. state: transitions, migration, events, report, budget"
out=$("$ORCH" set M16 coding 2>&1); code=$?
check "orch set refuses statuses that skip the real steps" '[ $code -eq 2 ] && grep -q "add --force" <<<"$out"'
out=$("$ORCH" set M16 pending 2>&1); code=$?
check "merged is final: no transition out of it" '[ $code -eq 2 ] && grep -q "merged -> pending is not an allowed transition" <<<"$out"'
check "no status is assigned outside move()" '[ "$(grep -cE "\[\"status\"\]\s*=[^=]|status=\"" "$ORCH_SRC")" -eq 1 ]'
check "every status has a transition entry" 'python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
assert set(m.TRANSITIONS) == m.STATUSES, set(m.TRANSITIONS) ^ m.STATUSES
assert all(v <= m.STATUSES for v in m.TRANSITIONS.values())"'
check "events.jsonl replays to the final state" 'python3 -c "
import json
st = json.load(open(\".orchestrate/state.json\")); last = {}
for l in open(\".orchestrate/events.jsonl\"): e = json.loads(l); last[e[\"task\"]] = e[\"to\"]
assert all(last.get(k, \"pending\") == v[\"status\"] for k, v in st[\"tasks\"].items()), (last, st[\"tasks\"])"'
python3 - <<'PY'
import json; p = ".orchestrate/state.json"; st = json.load(open(p))
for k in ("schema", "notified", "merging", "run", "root_setup_hash"): st.pop(k, None)
for t in st["tasks"].values():
    for k in ("history", "lost", "attempts"): t.pop(k, None)
json.dump(st, open(p, "w"))
PY
out=$("$ORCH" status 2>&1); code=$?; "$ORCH" sync >/dev/null 2>&1
check "a state file from 4.5 (no schema) loads and is migrated" '[ $code -eq 0 ] && grep -q "M16 .*merged" <<<"$out" && python3 -c "
import json; st = json.load(open(\".orchestrate/state.json\")); assert st[\"schema\"] == 1 and st[\"notified\"] == [] and st[\"tasks\"][\"M16\"][\"lost\"] == 0"'
cd "$WORK/rj/app" && FH="$WORK/rj/fh"; APP="$WORK/rj/app"
out=$("$ORCH" report 2>&1); code=$?
check "orch report: per-task rows, first-pass rate, tokens per milestone from the agents' logs" '[ $code -eq 0 ] && grep -qE "^M14 +merged" <<<"$out" && grep -q "first pass 0/2" <<<"$out" && grep -q "^Tokens per milestone" <<<"$out" && grep -qE "^\| M14 .*\| claude-1 \| [0-9.]+k \(in " <<<"$out"'
check "orch report --json is machine-readable" '"$ORCH" report --json | python3 -c "import json,sys; r=json.load(sys.stdin); assert r[\"totals\"][\"merged\"] == 2 and r[\"totals\"][\"fix_rounds\"] >= 1"'
check "the summary includes the run report" 'grep -q "## Run report" .orchestrate/summary.md && grep -q "first pass" .orchestrate/summary.md'
check "the summary has the estimate vs actual section once, not again inside the run report" '[ "$(grep -c "Whole feature: estimated" .orchestrate/summary.md)" -eq 1 ] && grep -q "## Time: estimate vs actual" .orchestrate/summary.md && grep -q "| M14 | none |" .orchestrate/summary.md'

newrepo bg; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
printf '# Plan: t\nBranch: feature/bg\nBudget: 0.01m\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M8: Slow\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/bg.log" 2>&1; code=$?
check "Budget: stops the run cleanly when it is used up" '[ $code -eq 3 ] && grep -q "budget .* is used up" "$WORK/bg.log" && [ "$(status_of M8)" != failed ]'
printf '# Plan: t\nBranch: feature/bg\nBudget: soon\nCheck command: true\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M8: Slow\nDepends on: none\nOpen questions:\n- none\n' > "$WORK/badplan.md"
newrepo bb; cp "$WORK/badplan.md" .orchestrate/plan.md; out=$("$ORCH" sync 2>&1); code=$?
check "a Budget orch can't read is an error" '[ $code -eq 2 ] && grep -q "Budget must look like" <<<"$out"'

echo "20. orch doctor and real-output fixtures"
DOC="$WORK/docbin"; mkdir -p "$DOC"
printf '#!/bin/sh\ncase "$1" in --version) echo "goodagent 1.2.3";; --help) echo "  --yolo   approve everything";; esac\n' > "$DOC/goodagent"
printf '#!/bin/sh\ncase "$1" in --version) echo "oldagent 0.1";; --help) echo "  --careful   ask first";; esac\n' > "$DOC/oldagent"
chmod +x "$DOC/goodagent" "$DOC/oldagent"
printf '[goodagent]\nbinary = "goodagent"\nlaunch = "goodagent --yolo"\nherdr_detect = false\nroles = ["coder"]\n\n[oldagent]\nbinary = "oldagent"\nlaunch = "oldagent --yolo"\nherdr_detect = false\nroles = ["coder"]\n' > "$ORCH_AGENTS_FILE"
out=$(PATH="$DOC:$PATH" "$ORCH" doctor goodagent 2>&1); code=$?
check "doctor passes an agent whose launch flag is in --help" '[ $code -eq 0 ] && grep -q "^ok .*goodagent" <<<"$out" && grep -q "version: goodagent 1.2.3" <<<"$out"'
out=$(PATH="$DOC:$PATH" "$ORCH" doctor oldagent 2>&1); code=$?
check "doctor reports a launch flag the tool no longer has" '[ $code -eq 1 ] && grep -q "^BROKEN .*oldagent" <<<"$out" && grep -q "launch flag --yolo is NOT in" <<<"$out"'
printf '[revagent]\nbinary = "goodagent"\nlaunch = "goodagent --yolo"\nreview_launch = "goodagent --yolo --no-edits"\nherdr_detect = false\nroles = ["reviewer"]\n' >> "$ORCH_AGENTS_FILE"
out=$(PATH="$DOC:$PATH" "$ORCH" doctor revagent 2>&1); code=$?
check "doctor checks the reviewer launch flags too" '[ $code -eq 1 ] && grep -q "launch flag --no-edits is NOT in" <<<"$out" && grep -q "launch flag --yolo is listed" <<<"$out"'
out=$("$ORCH" doctor mystery-nope 2>&1); code=$?
check "doctor: unknown kind is reported, not a traceback" '[ $code -eq 1 ] && ! grep -q Traceback <<<"$out"'
rm -f "$ORCH_AGENTS_FILE"
check "pane fixtures: rate-limit samples match, others don't" 'python3 - "$ROOT" <<PY
import importlib.machinery, importlib.util, pathlib, sys
root = pathlib.Path(sys.argv[1])
l = importlib.machinery.SourceFileLoader("orch", str(root / "bin/orch")); m = importlib.util.module_from_spec(importlib.util.spec_from_loader("orch", l)); l.exec_module(m)
files = sorted((root / "tests/fixtures/panes").glob("*.txt"))
assert files, "no fixtures"
for f in files:
    hit = bool(m.RATE_RE.search(f.read_text()))
    assert hit == ("ratelimit" in f.name), (f.name, hit)
PY'
out=$("$ORCH" lead run)
check "the run playbook no longer has the lead drive the scheduler" '! grep -qE "orch (poll|send|prepare|merge)\b" <<<"$out" && grep -q "orch autopilot" <<<"$out"'

echo "21. models: catalog, policy, tiers in the plan"
out=$("$ORCH" models 2>&1)
check "orch models lists the three tiers" 'grep -qE "^opus +high" <<<"$out" && grep -qE "^sonnet +medium" <<<"$out" && grep -qE "^haiku +small" <<<"$out"'
check "ultra-premium models are not listed, and the policy says so" '! grep -qiE "^[a-z0-9.-]*(fable|astra)" <<<"$out" && grep -q "Not allowed in runs: .*fable.*astra" <<<"$out"'
"$ORCH" models check fable >/dev/null 2>&1; code=$?
check "models check refuses a denied model" '[ $code -eq 1 ] && grep -q DENIED <<<"$("$ORCH" models check gpt-6-astra-medium 2>&1)"'
check "models show prints the evidence" '"$ORCH" models show opus | qgrep -q "evidence"'
check "launch --model builds the command" '[ "$("$ORCH" agents launch claude --model haiku)" = "claude --permission-mode acceptEdits --model haiku" ]'
check "launch --model refuses a denied model" '! "$ORCH" agents launch claude --model fable >/dev/null 2>&1'
check "launch --model says when a kind has no model flag" 'grep -q "no \`model_flag\`" <<<"$("$ORCH" agents launch amp --model x 2>&1)"'
mkdir -p "$WORK/oc267" "$WORK/oc119"
printf '#!/bin/sh\n[ "$1" = --help ] && echo "FLAGS:\n  --standalone\n  --server"\nexit 0\n' > "$WORK/oc267/opencode"; chmod +x "$WORK/oc267/opencode"
printf '#!/bin/sh\n[ "$1" = --help ] && echo "Options:\n  -m, --model  model to use"\nexit 0\n' > "$WORK/oc119/opencode"; chmod +x "$WORK/oc119/opencode"
check "launch --model detects when opencode --help lacks --model (2.6.7)" 'grep -q "does not support \`--model\`" <<<"$(PATH="$WORK/oc267:$PATH" "$ORCH" agents launch opencode --model x 2>&1)"'
check "launch --model keeps --model when opencode --help lists it (1.x)" '[ "$(PATH="$WORK/oc119:$PATH" "$ORCH" agents launch opencode --model x)" = "opencode --model x" ]'
check "launch_cmd with strict=False drops --model when opencode --help lacks it" 'PATH="$WORK/oc267:$PATH" python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)
reg = m.registry()
assert m.launch_cmd(\"opencode\", reg[\"opencode\"], \"anthropic/claude-sonnet-4\", strict=False) == \"opencode\"
"'
printf '[models.my-local]\nkinds = ["opencode"]\ntier = "high"\nreasoning = 2\n[policy]\ndeny = ["*fable*", "sonnet"]\n' > "$ORCH_MODELS_FILE"
check "user models.toml adds a model; a high tier needs the reasoning for it" '"$ORCH" models check my-local | qgrep -q "tier small"'
check "user models.toml can change the policy" 'grep -q DENIED <<<"$("$ORCH" models check sonnet 2>&1)" && "$ORCH" models check gpt-6-astra-light | qgrep -q UNRATED'
rm -f "$ORCH_MODELS_FILE"
newrepo md
printf "${MPLAN/LEADLINE/Lead mode: off}" > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "a plan with models and tiers syncs clean" '[ $code -eq 0 ] && ! grep -qiE "WARN.*(tier|model)" <<<"$out"'
check "state knows each coder model and tier" 'python3 -c "import json,sys;s=json.load(open(\".orchestrate/state.json\"));w=s[\"workers\"];sys.exit(not (w[\"claude-1\"][\"tier\"]==\"medium\" and w[\"codex-1\"][\"model\"]==\"gpt-6-luna@high\" and s[\"tasks\"][\"M1\"][\"tier\"]==\"medium\"))"'
check "pick sends medium work to the medium model, small work to the small one" '[ "$("$ORCH" pick M1)" = claude-1 ] && [ "$("$ORCH" pick M4)" = codex-1 ]'
sed -i 's/claude: sonnet/claude: fable/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "a denied model in Workers is an ERROR" '[ $code -eq 2 ] && grep -q "model policy does not allow" <<<"$out"'
sed -i 's/claude: fable/claude: mystery-9/; s/^Tier: medium/Tier: high/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "an unknown model warns; a tier nobody can serve warns" '[ $code -eq 0 ] && grep -q "not in the model catalog" <<<"$out"'
sed -i 's/claude: mystery-9/claude: haiku/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "a tier no coder reaches warns, and the strongest coder still gets it" 'grep -q "asks for a high-tier model, but no coder" <<<"$out" && [ -n "$("$ORCH" pick M1)" ]'
sed -i 's/^Tier: high/Tier: huge/' .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1; code=$?
check "an unknown tier is an ERROR" '[ $code -eq 2 ]'

echo "22. escalation: out of fix rounds on a small model, one fresh round on a stronger one"
newrepo es
printf '# Plan: t\nBranch: feature/es\nCheck command: test ! -f broken.txt\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude: sonnet), codex-1 (codex: gpt-6-luna@high)\nReviewer: none (developer: test)\n\n## [x] M18: Report\nDepends on: none\nTier: small\nModel why: looks mechanical.\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 180 "$ORCH" autopilot > "$WORK/es.log" 2>&1; code=$?
check "finished (exit 0)" '[ $code -eq 0 ]'
check "the small model ran out of rounds and the milestone moved up" 'grep -q "medium-tier model gets one fresh round" "$WORK/es.log"'
check "the stronger coder finished it" '"$ORCH" status | qgrep -q "M18 .*merged .*claude-1" && [ -f r.txt ]'
check "report shows each model and the escalation" '"$ORCH" report --json | python3 -c "import json,sys; m={x[\"model\"]:x for x in json.load(sys.stdin)[\"models\"]}; sys.exit(not (m[\"gpt-6-luna@high\"][\"escalated_away\"]==1 and m[\"sonnet\"][\"merged\"]==1))" && "$ORCH" report | qgrep -q "moved up"'
check "summary has the planned-vs-actual model table" 'grep -q "Models: planned and actual" .orchestrate/summary.md && grep -q "| M18 | small | gpt-6-luna@high (small), sonnet (medium) | yes |" .orchestrate/summary.md'

echo "23. the lead's event queue (no event manager running)"
newrepo ev; echo "$APP" > "$FH/lead.dir"
printf "${MPLAN/LEADLINE/Lead: lead (claude: opus)}" > .orchestrate/plan.md
"$ORCH" sync >/dev/null
check "ready milestones wait for the lead's dispatch" '"$ORCH" ready | qgrep -q "HOLD M1" && ! "$ORCH" ready | qgrep -q "^READY"'
out=$("$ORCH" dispatch M1 2>&1)
check "dispatch releases a milestone and names who can take it" 'grep -q "DISPATCH M1 -> claude-1 (tier medium)" <<<"$out" && "$ORCH" ready | qgrep -q "^READY M1"'
check "dispatch says the event manager is not running (autostart off in tests)" 'grep -q "event manager is NOT running" <<<"$out"'
"$ORCH" set M4 paused "which currency should totals use?" >/dev/null
check "a pause is queued for the lead with nobody listening" '"$ORCH" events --peek | qgrep -q "PAUSED M4 .*which currency"'
check "peek does not acknowledge" '"$ORCH" events --peek | qgrep -q "1 new"'
out=$("$ORCH" events --peek)
check "a wake-up prints the hard rules and the playbook rows for its events, word for word" 'grep -q "^WHAT TO DO" <<<"$out" && grep -q "Never answer a worker.s permission prompt yourself" <<<"$out" && grep -q "orch answer Mn --defer AC<n>" <<<"$out" && grep -qF "$(grep "^| \`PAUSED Mn\` with a coder" "$ROOT/playbooks/run.md")" <<<"$out" && ! grep -q "^| \`HELD" <<<"$out"'
"$ORCH" events >/dev/null
check "reading acknowledges; the event stays open until the milestone moves on" '"$ORCH" events | qgrep -q "0 new, 1 still open"'
out=$("$ORCH" answer M4 "INR only" 2>&1)
check "answer writes the note into plan.md and requeues the milestone" 'grep -q "^- INR only" .orchestrate/plan.md && [ "$(status_of M4)" = pending ] && "$ORCH" ready | qgrep -q "^READY M4"'
check "the answered event is closed" '"$ORCH" events | qgrep -q "0 new, 0 still open"'
check "answer refuses a milestone that is not paused" '! "$ORCH" answer M1 "x" >/dev/null 2>&1'
check "sync keeps the queue and the dispatch" '"$ORCH" sync >/dev/null && "$ORCH" ready | qgrep -q "^READY M1"'

echo "24. event-driven run: the lead dispatches, pauses, is woken, answers, and the same coder carries on"
newrepo lr; echo "$APP" > "$FH/lead.dir"; echo "INR only" > "$FH/lead-answer"
printf "${MPLAN/LEADLINE/Lead: lead (claude: opus)}" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" dispatch M1 M4 >/dev/null
timeout 180 "$ORCH" autopilot > "$WORK/lr.log" 2>&1; code=$?
check "ALL_DONE with no human in between (exit 0)" '[ $code -eq 0 ] && [ "$(status_of M1)$(status_of M4)" = mergedmerged ]'
check "the lead was woken for the question" 'grep -q "woke the lead (lead)" "$WORK/lr.log" && grep -q "PAUSED M4" "$FH/lead-events.log"'
check "the answer reached plan.md and the task file" 'grep -q "^- INR only" .orchestrate/plan.md && [ -f d.txt ]'
check "the answer reached the coder: task.md for its second try has it under Notes from user" 'python3 -c "
import re,sys; t=open(\"$APP/../app-wt/codex-1/.orch-task/M4/task.md\").read()
sys.exit(not re.search(r\"^Notes from user:\\n(.*\\n)*- INR only\", t, re.M))"'
check "the same coder got the milestone back" '[ "$(grep -c "^codex-1 <- .*M4/task.md" "$FH/prompts.log")" -eq 2 ] && ! grep -q "^claude-1 <- .*M4/" "$FH/prompts.log"'
check "…which was orch's choice, not the lead's (orch sentinel does not list it as the lead's)" 'python3 -c "import json,sys; t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M4\"]; sys.exit(bool(t.get(\"lead_picked\")) or \"assign_by\" in t)"'
check "the lead was woken at ALL_DONE and finished the summary" 'grep -q "ALL_DONE" "$FH/lead-events.log" && grep -q "check totals by hand" .orchestrate/summary.md'
check "no duplicate wake-ups: one per batch of events" '[ "$(wc -l < "$FH/lead-wakes.log")" -le 4 ]'
check "every event was delivered and read" 'python3 -c "import json,sys;s=json.load(open(\".orchestrate/state.json\"));sys.exit(any(not e[\"read\"] for e in s[\"lead_events\"]) or not s[\"lead_events\"])"'

echo "27. orch fix: a change after ALL_DONE goes straight to the coder who built it"
out=$("$ORCH" fix M1 "the model must also say hello" 2>&1); code=$?
check "fix adds a small follow-up milestone for the coder who built M1" '[ $code -eq 0 ] && grep -q "^FIX M5 .*-> claude-1" <<<"$out" && grep -q "^## \[x\] M5: Fix for M1: the model must also say hello" .orchestrate/plan.md'
check "the fix milestone says why it is separate, so sync does not warn about it" 'grep -q "^Why separate: a change the developer asked for after M1 landed" .orchestrate/plan.md && ! "$ORCH" sync 2>&1 | qgrep -q "M5 has no .Why separate"'
check "it is dispatched already and tied to that coder, with no new plan round" 'python3 -c "import json,sys;t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M5\"];sys.exit(not (t[\"go\"] and t[\"assign\"]==\"claude-1\" and t[\"fix_of\"]==\"M1\" and t[\"deps\"]==[\"M1\"] and t[\"tier\"]==\"medium\"))" && "$ORCH" ready | qgrep -q "^READY M5"'
check "the plan with the fix in it still syncs, and keeps the dispatch" '"$ORCH" sync >/dev/null 2>&1 && "$ORCH" ready | qgrep -q "^READY M5"'
out=$("$ORCH" fix M5 "x" 2>&1); code=$?
check "fix refuses a milestone that has not landed" '[ $code -eq 2 ] && grep -q "not landed yet" <<<"$out"'
timeout 180 "$ORCH" autopilot > "$WORK/lr2.log" 2>&1; code=$?
check "the fix ran through the check and landed (exit 0)" '[ $code -eq 0 ] && [ "$(status_of M5)" = merged ] && [ -f e.txt ]'
check "only the coder who built M1 was prompted for it" 'grep -q "^claude-1 <- .*M5/task.md" "$FH/prompts.log" && ! grep -q "^codex-1 <- .*M5/" "$FH/prompts.log"'
check "the summary was written again and the earlier one kept" 'grep -q "^- M5 Fix for M1" .orchestrate/summary.md && grep -q "summary.prev.md" .orchestrate/summary.md && grep -q "check totals by hand" .orchestrate/summary.prev.md'
out=$("$ORCH" fix M4 "totals need a header" --to claude-1 2>&1)
check "--to sends a fix to another coder" 'grep -q "^FIX M6 .*-> claude-1" <<<"$out"'

echo "25. the lead dispatches what becomes ready; a silent lead never stalls the run"
newrepo lw; echo "$APP" > "$FH/lead.dir"
printf '# Plan: t\nBranch: feature/lw\nAuto dispatch: off\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet), codex-1 (codex: gpt-6-luna@high)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n\n## [x] M6: g\nDepends on: M5 (needs e)\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 180 "$ORCH" autopilot > "$WORK/lw.log" 2>&1; code=$?
check "woken with READY, the lead dispatches each milestone as it unlocks" '[ $code -eq 0 ] && [ "$(status_of M5)$(status_of M6)" = mergedmerged ] && grep -q "orch dispatch M6" "$FH/lead-events.log"'
check "the event manager waited for the lead instead of stopping" 'grep -q "waiting for the lead: dispatch M5" "$WORK/lw.log" && ! grep -q "started without it" "$WORK/lw.log"'
newrepo lsil; echo "$APP" > "$FH/lead.dir"; touch "$FH/lead-deaf"
printf '# Plan: t\nBranch: feature/ls\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
ORCH_LEAD_WAIT_MIN=0 ORCH_LEAD_REWAKE_S=2 timeout 120 "$ORCH" autopilot > "$WORK/lsil.log" 2>&1; code=$?
check "a lead that never answers: ready work starts by itself" '[ $code -eq 0 ] && [ "$(status_of M5)" = merged ] && grep -q "M5: the lead did not dispatch it" "$WORK/lsil.log"'
check "its events are still in the queue, unread" '"$ORCH" events --peek | qgrep -q "AUTO-DISPATCHED M5" && "$ORCH" events --peek | qgrep -q "ALL_DONE"'
check "ALL_DONE in orch events carries the whole summary step, so the lead needs no playbook reload" 'out=$("$ORCH" events --peek); grep -q "^## 3. ALL_DONE" <<<"$out" && grep -q "Checked by the lead" <<<"$out" && grep -q "Manual verification checklist" <<<"$out" && grep -q "Run \`orch finish\` yourself only when the developer says so" <<<"$out"'
check "a wake-up nobody picked up is sent again, then the developer is told" 'grep -q "did not pick up its wake-up .*-> sent it again (2 of 3)" "$WORK/lsil.log" && grep -q "has not read its events after 3 wake-ups" "$WORK/lsil.log"'
check "status says the wake-up was not picked up" '"$ORCH" status | qgrep -q "wake-up sent 3x .*not picked up yet"'
# the bug report: the last wake-up of a run is lost in the lead's pane, and the event manager used to exit right after
newrepo llost; echo "$APP" > "$FH/lead.dir"; touch "$FH/lead-deaf-once"
printf '# Plan: t\nBranch: feature/ll\nCheck command: true\nIsolation: worktree\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nRole: senior backend engineer who cares about clear error messages\nAcceptance criteria:\n- e.txt exists\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" dispatch M5 >/dev/null
timeout 120 "$ORCH" autopilot > "$WORK/llost.log" 2>&1; code=$?
check "a lost wake-up at the end of a run is noticed and sent again before the event manager leaves" '[ $code -eq 0 ] && grep -q "did not pick up its wake-up" "$WORK/llost.log" && [ "$(wc -l < "$FH/lead-wakes.log")" -eq 2 ]'
check "the second wake-up became a turn: ALL_DONE was read and the log says so" 'grep -q "ALL_DONE" "$FH/lead-events.log" && grep -q "the lead (lead) picked up its events" "$WORK/llost.log" && "$ORCH" events --peek | qgrep -q "0 new"'
check "the summary lists what the run already checked, per acceptance criterion" 'grep -q "^## Checked automatically" .orchestrate/summary.md && grep -q "Check command \`true\` on the finished branch: PASS" .orchestrate/summary.md && grep -q "AC1 e.txt exists" .orchestrate/summary.md'
check "the summary asks for a manual checklist of only what a person must see or do" 'grep -q "Manual verification checklist: only what a person must see or do" .orchestrate/summary.md && grep -q "Checked by the lead" .orchestrate/summary.md'
check "the coder is given the role the lead wrote, in task.md and task.json" 'grep -q "For this task you are: \*\*senior backend engineer who cares about clear error messages\*\*" ../app-wt/claude-1/.orch-task/M5/task.md && grep -q "\"role\": \"senior backend engineer" ../app-wt/claude-1/.orch-task/M5/task.json'
check "task.md leaves out the lines only orch uses, and lists the criteria once, with their ids" 'T=../app-wt/claude-1/.orch-task/M5/task.md; ! grep -qE "^(Depends on|Role|Tier|Estimate|Prefer|Review|Model why|Needs|Why separate|Parallel):" $T && [ "$(grep -c "e.txt exists" $T)" -eq 1 ] && grep -q "^- AC1: e.txt exists" $T && grep -q "^Title: e" $T'
check "the playbooks ask for a role per milestone and a by-hand-only checklist" 'grep -q "^Role:" "$ROOT/playbooks/plan.md" && grep -q "Checked by the lead" "$ROOT/playbooks/run.md"'
echo "25b. orch finish: the manual tests go to the developer and to the lead's chat"
out=$("$ORCH" finish --no-push 2>&1); code=$?
check "finish prints the summary's manual tests, numbered, a wrapped line kept with its item" '[ $code -eq 0 ] && grep -q "^MANUAL TESTS: 2 to try by hand before you merge" <<<"$out" && grep -q "^  1. check totals by hand$" <<<"$out" && grep -q "^  2. open /totals on a phone -> the table fits the screen$" <<<"$out"'
check "...and saves them in manual-tests.md" 'grep -q "^2. open /totals on a phone" .orchestrate/manual-tests.md'
check "finish queues FINISHED for the lead and wakes it" 'grep -q "^TOLD THE LEAD (lead)" <<<"$out" && tail -1 "$FH/lead-wakes.log" | qgrep -q "orch finish. ran on feature/ll"'
for _ in $(seq 20); do grep -q "^#[0-9]* FINISHED" "$FH/lead-events.log" && break; sleep 0.5; done
check "the woken lead reads FINISHED with the list and the playbook row to post it in chat" 'grep -q "^#[0-9]* FINISHED: cleaned up, not pushed (--no-push).*2 manual test" "$FH/lead-events.log" && grep -q "^    MANUAL TESTS: 2 to try" "$FH/lead-events.log" && grep -q "^    SAY: The run is finished" "$FH/lead-events.log" && grep -q "^| \`FINISHED\` | .*Try these by hand before you merge" "$FH/lead-events.log"'
for _ in $(seq 20); do ls .orchestrate/drafts/*-ll/state.json >/dev/null 2>&1 && break; sleep 0.5; done
check "once the lead has read FINISHED, the run moves to .orchestrate/drafts/<day>-<branch>/ (6.52.2)" 'ls .orchestrate/drafts/*-ll/state.json >/dev/null 2>&1 && [ ! -e .orchestrate/state.json ] && [ ! -e .orchestrate/plan.md ]'
check "orch manual prints the same list again" '"$ORCH" manual | qgrep -q "^  2. open /totals on a phone"'
HERDR_PANE_ID=w9:p1; echo w9:p1 > "$FH/lead.paneid"; export HERDR_PANE_ID
nw=$(wc -l < "$FH/lead-wakes.log"); out=$("$ORCH" finish --no-push 2>&1)
check "the lead running finish itself is told to post the list, and not woken" 'grep -q "^LEAD: you ran .orch finish. yourself: post the MANUAL TESTS list" <<<"$out" && [ "$(wc -l < "$FH/lead-wakes.log")" -eq "$nw" ]'
unset HERDR_PANE_ID; rm -f "$FH/lead.paneid"
cp .orchestrate/summary.md "$WORK/sum.bak"; python3 - .orchestrate/summary.md <<'PY'
import re,sys; p=sys.argv[1]; s=open(p).read()
s=s[:s.index("## Manual verification checklist")]+"**Manual verification checklist**\nNothing to check by hand: a CLI change, its tests cover it.\n"
open(p,"w").write(s)
PY
check "a checklist with nothing by hand says so (bold heading too)" '"$ORCH" manual | qgrep -q "^MANUAL TESTS: none. Nothing to check by hand: a CLI change"'
sed -i "/Manual verification checklist\*\*/,\$d" .orchestrate/summary.md
check "no checklist yet: orch manual says the lead has not written it (the Still-to-write line is not a list)" '"$ORCH" manual | qgrep -q "^MANUAL TESTS: not written yet"'
cp "$WORK/sum.bak" .orchestrate/summary.md
newrepo lgone; echo "$APP" > "$FH/lead.dir"; touch "$FH/lead.gone"
printf '# Plan: t\nBranch: feature/lg\nCheck command: true\nIsolation: worktree\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
ORCH_LEAD_WAIT_MIN=0 timeout 120 "$ORCH" autopilot > "$WORK/lgone.log" 2>&1; code=$?
check "a lead pane that is gone is reported once, and the run still finishes" '[ $code -eq 0 ] && [ "$(grep -c "is not in herdr" "$WORK/lgone.log")" -eq 1 ]'

newrepo lrec; echo "$APP" > "$FH/lead.dir"; touch "$FH/lead.missing"
echo "$APP" > "$FH/pane-w1:p99.cwd"; echo claude > "$FH/pane-w1:p99.kind"; echo claude > "$FH/pane-w1:p99.cmd"
printf '# Plan: t\nBranch: feature/lrec\nCheck command: true\nIsolation: worktree\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
ORCH_LEAD_WAIT_MIN=0 timeout 120 "$ORCH" autopilot > "$WORK/lrec.log" 2>&1; code=$?
check "when the lead pane lost its name (herdr restarted), autopilot reconnects and wakes it" '[ $code -eq 0 ] && grep -q "reconnected to the lead (lead) in herdr" "$WORK/lrec.log" && grep -q "^rename w1:p99 lead$" "$FH/team.log" && grep -q "ALL_DONE" "$FH/lead-events.log"'
touch "$FH/lead.missing"
out=$(HERDR_PANE_ID=w1:p99 "$ORCH" events 2>&1)
check "orch events from an unnamed lead pane re-registers it and surfaces pending events" 'grep -q "^NAMED   this pane (w1:p99) is now .lead." <<<"$out" && [ ! -f "$FH/lead.missing" ]'

newrepo lbase; echo "$APP" > "$FH/lead.dir"
printf '# Plan: t\nBranch: feature/lbase\nCheck command: echo "boom" && false\nIsolation: worktree\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" autopilot > "$WORK/lbase1.log" 2>&1; code=$?
check "baseline fails with reachable lead: blocks dispatch and notifies the lead" '[ $code -eq 3 ] && [ "$(status_of M5)" = pending ] && grep -q "new event(s) in the run" "$FH/lead-wakes.log" && out=$("$ORCH" events --peek) && grep -q "STOPPED: baseline check" <<<"$out" && grep -q "boom" <<<"$out" && grep -q "autopilot.log" <<<"$out" && grep -q "orch resume" <<<"$out"'
touch "$FH/lead.gone"; : > "$FH/lead-events.log"
"$ORCH" autopilot > "$WORK/lbase2.log" 2>&1; code=$?
check "baseline fails with unavailable lead: blocks dispatch and keeps event for orch events" '[ $code -eq 3 ] && [ "$(status_of M5)" = pending ] && "$ORCH" events --peek | grep -q "STOPPED: baseline check"'
rm -f "$FH/lead.gone"
sed -i 's/echo "boom" && false/true/' .orchestrate/plan.md
ORCH_LEAD_WAIT_MIN=0 timeout 120 "$ORCH" autopilot > "$WORK/lbase3.log" 2>&1; code=$?
check "baseline passes after a failed attempt: dispatches and lands M5 normally" '[ $code -eq 0 ] && [ "$(status_of M5)" = merged ]'

echo "26. the lead's dispatch starts the event manager when none is running"
newrepo as; echo "$APP" > "$FH/lead.dir"
printf '# Plan: t\nBranch: feature/as\nCheck command: true\nIsolation: worktree\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null
out=$(ORCH_NO_AUTOSTART=0 "$ORCH" dispatch M5 --to claude-1 2>&1)
check "dispatch starts it and says so" 'grep -q "started the event manager" <<<"$out"'
for _ in $(seq 60); do grep -q "ALL_DONE" .orchestrate/autopilot.log 2>/dev/null && break; sleep 1; done
check "the run it started finishes" '[ "$(status_of M5)" = merged ] && grep -q "ALL_DONE" .orchestrate/autopilot.log'
check "dispatch --to is recorded as the lead's choice (orch sentinel respects it)" '"$ORCH" sentinel 2>&1 | qgrep -q "ok  respected   M5: the lead chose the coder (claude-1)$"'

echo "28. a reviewer herdr can't find: the lead and the developer hear it at once, review resumes after a rename"
newrepo rl; echo "$APP" > "$FH/lead.dir"
printf '# Plan: t\nBranch: feature/rl\nCheck command: true\nIsolation: shared\nMax parallel: 1\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: reviewer (agy)\n\n## [x] M1: Model\nDepends on: none\nReview: yes\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null
python3 - "$APP" <<'PY'
import json, sys
p = sys.argv[1] + "/.orchestrate/state.json"; s = json.load(open(p))
s["tasks"]["M1"].update(status="awaiting-review", dir=sys.argv[1]); json.dump(s, open(p, "w"))
PY
touch "$FH/reviewer.missing" "$FH/reviewer.deaf"
out=$("$ORCH" review M1 2>&1); code=$?
check "an unreachable reviewer is reported with the rename fix (exit 5)" '[ $code -eq 5 ] && grep -q "REVIEWER_LOST reviewer (try 1)" <<<"$out" && grep -q "herdr agent rename <pane> reviewer" <<<"$out"'
check "the milestone keeps waiting for review" '[ "$(status_of M1)" = awaiting-review ]'
check "the lead gets an event on the first failure" '"$ORCH" events --peek | qgrep -qi "reviewer-lost M1 .*herdr agent rename <pane> reviewer"'
out=$("$ORCH" review M1 2>&1); code=$?
check "no new send while herdr still can't find the reviewer" '[ $code -eq 3 ] && grep -q "benched" <<<"$out"'
rm -f "$FH/reviewer.missing" "$FH/reviewer.deaf"
out=$("$ORCH" review M1 2>&1); code=$?
check "once the reviewer is found again the review goes out at once, no 2-minute wait" '[ $code -eq 0 ] && grep -q "SENT review M1 -> reviewer" <<<"$out"'

echo "11. installer puts the thin skills in every installed agent's folders"
SAFE_PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin"
HOME="$IH" PATH="$SAFE_PATH" bash "$ROOT/install.sh" --no-herdr-skill > "$WORK/install.log" 2>&1; code=$?
check "installer ran" '[ $code -eq 0 ]'
check "skills in each installed agent's folder" '(for d in .claude/skills .hermes/skills .gemini/config/skills .agents/skills; do [ -f "$IH/$d/orch-plan/SKILL.md" ] && [ -f "$IH/$d/orch-run/SKILL.md" ] || exit 1; done)'
check "orch-explain installed next to orch-plan and orch-run in each folder" '(for d in .claude/skills .hermes/skills .gemini/config/skills .agents/skills; do cmp -s "$ROOT/skills/orch-explain/SKILL.md" "$IH/$d/orch-explain/SKILL.md" || exit 1; done) && [ ! -e "$IH/.codex/skills/orch-explain" ]'
check "codex gets one copy (from the shared ~/.agents/skills), not a second in ~/.codex/skills" '[ ! -e "$IH/.codex/skills/orch-plan" ]'
check "no claude slash command next to the skill of the same name" '[ ! -e "$IH/.claude/commands/orch-plan.md" ]'
check "agents that aren't installed are skipped" '[ ! -e "$IH/.config/agents/skills" ]'
check "installed skills are thin wrappers" 'grep -q "Run \`orch lead plan\`" "$IH/.hermes/skills/orch-plan/SKILL.md"'
check "playbooks installed" '[ -f "$IH/.local/share/herdr-orchestra/current/playbooks/plan.md" ]'
check "installer ran orch agents sync" 'grep -q "synced .* agent(s)" "$WORK/install.log"'

# a new agent installed later — no need to re-run the installer
printf '#!/bin/sh\n' > "$FAKEBIN/amp"; chmod +x "$FAKEBIN/amp"
out=$(HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents sync 2>&1); code=$?
check "orch agents sync picks up a newly installed agent" '[ $code -eq 0 ] && grep -qE "^ +(NEW|ok) +amp" <<<"$out"'
check "amp reads the shared copy, so no second copy in its own folder" '[ -f "$IH/.agents/skills/orch-plan/SKILL.md" ] && [ ! -e "$IH/.config/agents/skills/orch-plan" ] && grep -qE "^ +(NEW|ok) +amp +skills: ~/.agents/skills" <<<"$out"'
check "manifest records them for --uninstall" 'grep -q ".agents/skills/orch-plan" "$IH/.local/share/herdr-orchestra/manifest.txt"'
check "agents check passes after sync" 'HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents check >/dev/null 2>&1'
out=$(HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents sync 2>&1)
check "second sync is idempotent (ok, nothing NEW)" '[ -z "$(grep NEW <<<"$out")" ] && grep -qE "^ +ok +amp" <<<"$out"'
rm -rf "$IH/.agents/skills"
check "orch agents hints to sync when skills go missing" 'HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents 2>&1 | qgrep -q "orch agents sync"'
HOME="$IH" PATH="$SAFE_PATH" bash "$ROOT/install.sh" --uninstall > /dev/null 2>&1
check "uninstall removes them all" '[ -z "$(find "$IH" -name "orch-*")" ] && [ ! -e "$IH/.local/bin/orch" ]'

echo "11b. updates replace the skills, never add a second copy"
IH="$WORK/home2"; mkdir -p "$IH"
for b in amp opencode hermes; do rm -f "$FAKEBIN/$b"; done           # claude, codex, agy installed
printf '#!/bin/sh\n' > "$FAKEBIN/opencode"; chmod +x "$FAKEBIN/opencode"
# the layout an older version left behind: the same skill in every folder, slash commands in both OpenCode folders
for d in .claude/skills .codex/skills .agents/skills; do for s in orch-plan orch-run; do mkdir -p "$IH/$d/$s"; cp "$ROOT/skills/$s/SKILL.md" "$IH/$d/$s/"; done; done
mkdir -p "$IH/.claude/commands" "$IH/.config/opencode/commands" "$IH/.config/opencode/command" "$IH/.agents/skills/orch-old" "$IH/.agents/skills/orch-mine" "$IH/.agents/skills/my-skill" "$IH/.local/share/herdr-orchestra"
cp "$ROOT"/claude-commands/orch-*.md "$IH/.claude/commands/"
cp "$ROOT"/opencode-commands/orch-*.md "$IH/.config/opencode/commands/"; cp "$ROOT"/opencode-commands/orch-*.md "$IH/.config/opencode/command/"
echo "Run \`orch lead old\`" > "$IH/.agents/skills/orch-old/SKILL.md"      # a skill an older version shipped, since renamed
printf -- '---\nname: orch-plan\ndescription: Orchestrator step 1 for a Herdr multi-agent team\n---\n\nYou are the LEAD of a Herdr agent team.\n' > "$IH/.codex/skills/orch-plan/SKILL.md"   # the first (4.0) skill: a full playbook, before the manifest
echo "the developer's own skill" > "$IH/.agents/skills/orch-mine/SKILL.md"
echo "not ours" > "$IH/.agents/skills/my-skill/SKILL.md"
echo "$IH/.agents/skills/orch-old" > "$IH/.local/share/herdr-orchestra/manifest.txt"
out=$(HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents check 2>&1); code=$?
check "agents check finds a skill a tool would list twice" '[ $code -ne 0 ] && grep -q "DUPLICATE codex .*orch-plan  twice: ~/.agents/skills and ~/.codex/skills" <<<"$out" && grep -q "DUPLICATE opencode .*orch-plan.md  twice" <<<"$out"'
check "…but not for a tool whose docs say one copy wins (opencode skills)" '! grep -q "DUPLICATE opencode .*skill " <<<"$out"'
count() { find "$IH" -path "$IH/.local" -prune -o \( -name "orch-plan" -o -name "orch-plan.md" \) -print | sort; }
for i in 1 2 3; do HOME="$IH" PATH="$SAFE_PATH" bash "$ROOT/install.sh" --no-herdr-skill > "$WORK/install$i.log" 2>&1 || break; count > "$WORK/copies$i"; done
check "update: no tool lists a skill twice (codex reads exactly one copy)" 'HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents check >/dev/null 2>&1'
check "codex keeps the copy in its documented folder, the extra copies were removed" '[ -f "$IH/.agents/skills/orch-plan/SKILL.md" ] && [ ! -e "$IH/.codex/skills/orch-plan" ] && [ ! -e "$IH/.config/opencode/command/orch-plan.md" ] && [ ! -e "$IH/.claude/commands/orch-plan.md" ] && grep -q "removed  old copy ~/.codex/skills/orch-plan" "$WORK/install1.log"'
check "a 4.0 skill (full playbook, not in the manifest) counts as orch's own and is removed" '[ ! -e "$IH/.codex/skills/orch-plan" ]'
check "a skill an older version shipped (in the manifest) is removed" '[ ! -e "$IH/.agents/skills/orch-old" ]'
check "the developer's own skills are left alone" '[ -f "$IH/.agents/skills/orch-mine/SKILL.md" ] && [ -f "$IH/.agents/skills/my-skill/SKILL.md" ]'
check "installing 3 times leaves the same files (one copy per tool)" 'cmp -s "$WORK/copies1" "$WORK/copies3" && [ "$(wc -l < "$WORK/copies3")" -eq 4 ] && grep -q "0 old copies removed" "$WORK/install3.log"'
HOME="$IH" PATH="$SAFE_PATH" bash "$ROOT/install.sh" --uninstall > /dev/null 2>&1
check "uninstall still removes every orch copy, not the developer's" '[ -z "$(find "$IH" -name "orch-p*" -o -name "orch-r*")" ] && [ -f "$IH/.agents/skills/orch-mine/SKILL.md" ]'
# a skills folder that is a symlink to another one is one folder: no copy is deleted from under the other name
IH="$WORK/home3"; mkdir -p "$IH/.agents/skills" "$IH/.claude"; ln -s "$IH/.agents/skills" "$IH/.claude/skills"
out=$(HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents sync 2>&1); code=$?
check "a symlinked .claude/skills -> .agents/skills: sync keeps one copy and deletes nothing" '[ $code -eq 0 ] && [ -f "$IH/.agents/skills/orch-plan/SKILL.md" ] && grep -q "0 old copies removed" <<<"$out"'
check "…and opencode, which reads both names, is not flagged as a duplicate" 'HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents check >/dev/null 2>&1'
# an agent that is only missing from PATH right now keeps its copy
IH="$WORK/home4"; mkdir -p "$IH"
printf '#!/bin/sh\n' > "$FAKEBIN/amp"; chmod +x "$FAKEBIN/amp"
HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents sync >/dev/null 2>&1
rm -f "$FAKEBIN/amp" "$FAKEBIN/opencode" "$FAKEBIN/codex"
out=$(HOME="$IH" PATH="$SAFE_PATH" "$ORCH" agents sync 2>&1)
check "a copy no installed agent reads is left alone (its agent may be off PATH)" '[ -f "$IH/.agents/skills/orch-plan/SKILL.md" ] && grep -q "0 old copies removed" <<<"$out"'
printf '#!/bin/sh\n' > "$FAKEBIN/codex"; chmod +x "$FAKEBIN/codex"

echo "12. one installed tool builds the whole team: orch team <kind>, orch team up"
out=$("$ORCH" team codex 2>&1)
check "team codex: 2 coders across the codex tiers + reviewer on the strongest" 'grep -q "^Workers: codex-1 (codex: gpt-6-luna@high), codex-2 (codex: gpt-6.2-sol@medium)$" <<<"$out" && grep -q "^Reviewer: reviewer (codex: gpt-6.2-sol@medium)$" <<<"$out"'
check "team codex has a high Codex level now (Sol on medium thinking), so no high-tier note" '! grep -q "strongest allowed codex model is" <<<"$out" && grep -q "gpt-6.2-sol@medium  (high tier)" <<<"$out"'
check "team codex prints the lead's own start command on the strongest level, with Codex's question picker on" 'grep -q "^  codex --approve-for-me .* --model gpt-6.2-sol -c model_reasoning_effort=medium -c features.default_mode_request_user_input=true$" <<<"$out"'
out=$("$ORCH" team claude --coders 1 --no-reviewer 2>&1)
check "team claude --coders 1: one coder on the strongest model, no reviewer" 'grep -q "^Workers: claude-1 (claude: opus)$" <<<"$out" && grep -q "^Reviewer: none$" <<<"$out"'
out=$("$ORCH" team codex --models gpt-6-astra 2>&1); code=$?
check "team refuses a denied model" '[ $code -ne 0 ] && grep -q "not allowed by the model policy" <<<"$out"'
check "team works outside a git repo" '(cd "$WORK" && "$ORCH" team codex >/dev/null 2>&1)'
newrepo team
cat > .orchestrate/plan.md <<'PLAN'
# Plan: solo tool
Branch: feature/solo
Check command: true
Isolation: worktree
Max parallel: 2
Lead: lead (codex: gpt-6.2-sol@medium)
Workers: codex-1 (codex: gpt-6-luna@high), codex-2 (codex: gpt-6.2-sol@low)
Reviewer: reviewer (codex: gpt-6.2-sol@medium)

## [x] M1: a
Depends on: none
Open questions:
- none
PLAN
"$ORCH" sync >/dev/null 2>&1
check "a plan with only codex panes (lead, 2 coders, reviewer) passes sync" '"$ORCH" sync 2>&1 | qgrep -q "^OK: 1 tasks"'
out=$("$ORCH" team up 2>&1); code=$?
check "team up before orch start asks for orch start (worktrees first)" '[ $code -ne 0 ] && grep -q "run \`orch start\` first" <<<"$out"'
touch "$FH/codex-2.missing" "$FH/reviewer.missing"
"$ORCH" start >/dev/null 2>&1
out=$("$ORCH" start 2>&1)
check "orch start shows the missing codex panes" 'grep -q "WORKER codex-2 .*herdr=NOT FOUND" <<<"$out" && grep -q "REVIEWER reviewer .*herdr=NOT FOUND" <<<"$out"'
out=$(printf '[codex]\nreview_launch = "codex --sandbox read-only"\n' > "$WORK/rev-agents.toml"; ORCH_AGENTS_FILE="$WORK/rev-agents.toml" "$ORCH" team up --dry-run 2>&1)
check "team up starts the reviewer with the kind's review_launch, the coders with launch" 'grep -q "^WOULD   reviewer: .*codex --sandbox read-only --model gpt-6.2-sol -c model_reasoning_effort=medium" <<<"$out" && grep -q "^WOULD   codex-2: .*codex --approve-for-me .* --model gpt-6.2-sol -c model_reasoning_effort=low" <<<"$out"'
out=$("$ORCH" team up --dry-run 2>&1)
check "team up --dry-run only prints the commands: a team tab, then the reviewer split beside the coder" 'grep -q "^WOULD   codex-2: new tab: .*tab create --workspace w1 --cwd .*app-wt/codex-2 --label team --no-focus" <<<"$out" && grep -q "^WOULD   reviewer: .*pane split .<codex-2>. --direction right --ratio 0.500 --cwd $APP --no-focus" <<<"$out" && [ ! -f "$FH/team.log" ]'
stpy "[t.update(seen={'round': 1}) for t in st['tasks'].values()]"
out=$(ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "a reviewer team up starts has an empty chat: its next review sends everything" '! grep -q "\"seen\"" .orchestrate/state.json'
check "team up skips the agent that already runs" 'grep -q "^ok      codex-1: already running" <<<"$out"'
check "team up opens the coder in its own worktree, on its plan model and thinking level" '[ $code -eq 0 ] && grep -q "^OPENED  codex-2: pane w1:p2 in .*app-wt/codex-2 running \`codex --approve-for-me .* --model gpt-6.2-sol -c model_reasoning_effort=low (no git push, no auto memory)\`" <<<"$out"'
check "…and the Codex pane can reach herdr and write the repo .git (its sandbox blocks both otherwise)" 'grep -q "^OPENED  codex-2: .*sandbox_workspace_write.network_access=true -c .sandbox_workspace_write.writable_roots=\[\"$APP/.git\"\]. --model" <<<"$out"'
check "the coder opens in a new herdr tab \"team\", the reviewer beside it (equal halves), in the repo, and is named" 'grep -q "^tab-create --workspace w1 --cwd .*app-wt/codex-2 --label team --no-focus" "$FH/team.log" && grep -q "split w1:p2 --direction right --ratio 0.500 --cwd $APP --no-focus" "$FH/team.log" && grep -q "rename w1:p3 reviewer" "$FH/team.log" && grep -q "^TAB     the team is in the herdr tab \"team\"" <<<"$out"'
out=$("$ORCH" start 2>&1)
check "after team up every agent is found" '! grep -q "NOT FOUND" <<<"$out"'
stpy "[t.update(seen={'round': 1}) for t in st['tasks'].values()]"
out=$("$ORCH" team up 2>&1)
check "a reviewer that keeps running keeps what it has seen" 'grep -q "\"seen\"" .orchestrate/state.json'
check "team up again is a no-op" 'grep -q "^TEAM UP: every agent in the plan is running" <<<"$out"'
touch "$FH/codex-2.missing" "$FH/nodetect"
out=$(ORCH_TEAM_WAIT_S=1 "$ORCH" team up 2>&1); code=$?
# its pane (w1:p2) is still there in its own folder, so the agent is started again in it, not in a second pane
check "an agent herdr never detects is reported with the rename command (exit 3)" '[ $code -eq 3 ] && grep -q "^WAITING codex-2: .*herdr agent rename w1:p2 codex-2" <<<"$out"'
check "…and a coder's pane that is still there is used again, no second pane next to it" '[ "$(grep -c "^split \|^tab-create " "$FH/team.log")" -eq 2 ] && [ "$(grep -c "^run w1:p2 " "$FH/team.log")" -eq 2 ]'
rm -f "$FH/nodetect"
check "playbook step 3 builds the team with orch team when the lead is alone" 'grep -q "orch team <your kind>" "$ROOT/playbooks/plan.md" && grep -q "orch team up" "$ROOT/playbooks/run.md"'

echo "29. estimate vs actual time, and why it took longer"
newrepo est
printf '# Plan: t\nBranch: feature/est\nEstimate: 1h30x\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M1: a\nDepends on: none\nEstimate: 40m\nOpen questions:\n- none\n\n## [x] M2: b\nDepends on: none\nWhy separate: parallel\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "a feature Estimate that is not a duration is an ERROR" '[ $code -eq 2 ] && grep -q "Estimate must look like" <<<"$out"'
sed -i 's/^Estimate: 1h30x/Estimate: 1h30m/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "a milestone without Estimate warns; estimates are stored" '[ $code -eq 0 ] && grep -q "M2 has no \`Estimate:\`" <<<"$out" && python3 -c "
import json; st = json.load(open(\".orchestrate/state.json\")); assert st[\"estimate_s\"] == 5400 and st[\"tasks\"][\"M1\"][\"estimate_s\"] == 2400 and st[\"tasks\"][\"M2\"][\"estimate_s\"] is None"'
check "durations: 45m, 1h30m, 1.5h, 90 min, 2 hours; junk is refused" 'python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
assert [m.parse_dur(x) for x in (\"45m\", \"1h30m\", \"1.5h\", \"90 min\", \"2 hours\", \"soon\", \"\", \"3\")] == [2700, 5400, 5400, 5400, 7200, None, None, None]"'
# a finished run with known times: M1 (estimate 40m) took 1h40m, M2 (estimate 30m) took 25m
python3 - <<'PY'
import json; p = ".orchestrate/state.json"; st = json.load(open(p)); T = 1_000_000
st["run"] = {"started": T, "ended": T + 7200}
m1, m2 = st["tasks"]["M1"], st["tasks"]["M2"]
m2["estimate_s"] = 1800
ev = lambda tid, ts, frm, to, why="", agent="claude-1": {"ts": T + ts, "task": tid, "from": frm, "to": to, "why": why, "agent": agent}
evs = [ev("M1", 0, "pending", "coding"), ev("M1", 1200, "coding", "verifying"), ev("M1", 1260, "verifying", "coding"),
       ev("M1", 2160, "coding", "paused", "which currency?"), ev("M1", 3360, "paused", "pending", "answered: INR"),
       ev("M1", 3360, "pending", "coding"), ev("M1", 4800, "coding", "pending", "claude-1 hit a usage/rate limit"),
       ev("M1", 5400, "pending", "coding", agent="codex-1"), ev("M1", 5940, "coding", "verifying", agent="codex-1"),
       ev("M1", 6000, "verifying", "merged", agent="codex-1"),
       ev("M2", 0, "pending", "coding", agent="codex-1"), ev("M2", 1500, "coding", "merged", agent="codex-1")]
open(".orchestrate/events.jsonl", "w").write("".join(json.dumps(e) + "\n" for e in evs))
a = lambda s, e, agent, f, out="done", model=None, **k: dict(kind="coder", agent=agent, file=f, start=T + s, end=T + e, secs=e - s, outcome=out, **({"model": model} if model else {}), **k)
m1["attempts"] = [a(0, 1200, "claude-1", "task.md", model="sonnet"), a(1260, 2160, "claude-1", "fix-1.md", model="sonnet", blocked_s=300),
                  a(3360, 4800, "claude-1", "task.md", "parked as pending: claude-1 hit a usage/rate limit", model="sonnet"),
                  a(5400, 5940, "codex-1", "task.md", model="gpt-6-sol")]
m1["checks"] = [{"where": "worktree", "ok": False, "secs": 60, "ts": T + 1260}, {"where": "worktree", "ok": True, "secs": 60, "ts": T + 6000}]
m2["attempts"] = [a(0, 1500, "codex-1", "task.md", model="gpt-6-sol")]
for t in (m1, m2):
    t["status"] = "merged"
json.dump(st, open(p, "w"))
PY
out=$("$ORCH" report 2>&1); code=$?
check "report: feature estimate vs actual, and how much longer" '[ $code -eq 0 ] && grep -q "Whole feature: estimated 1h30m, actual 1h40m, 10m longer than estimated" <<<"$out"'
check "report: one row per milestone with estimate, actual, difference and who built it" 'grep -q "| M1 | 40m | 1h40m | +1h00m | claude-1 (sonnet), codex-1 (gpt-6-sol) |" <<<"$out" && grep -q "| M2 | 30m | 25m | -5m | codex-1 (gpt-6-sol) |" <<<"$out"'
check "why M1 was late: fix round by its coder, the developer answer, the usage limit, the permission prompt" 'grep -q "Why M1 took 1h00m longer than its 40m estimate" <<<"$out" && grep -qF "20m developer / lead: paused, waiting for the lead or the developer (which currency?)" <<<"$out" && grep -qF "10m claude-1 (sonnet): fix rounds: the check command failed" <<<"$out" && grep -qF "5m claude-1: stopped at a permission prompt or question in its pane" <<<"$out" && grep -qF "24m claude-1 (sonnet): work cut short (claude-1 hit a usage/rate limit)" <<<"$out" && grep -qF "10m claude-1: agent hit a usage limit: benched, work waited for another coder" <<<"$out" && grep -qF "1m check command: checks run again after fixes" <<<"$out" && grep -qF "(M1)" <<<"$out"'
check "a milestone quicker than its estimate gets no why" '! grep -q "Why M2" <<<"$out"'
check "report --json carries the time account" '"$ORCH" report --json | python3 -c "import json,sys; t=json.load(sys.stdin)[\"time\"]; assert t[\"feature\"][\"actual_s\"] == 6000 and t[\"feature\"][\"over_s\"] == 600 and t[\"tasks\"][0][\"over_s\"] == 3600"'
check "the plan playbook asks for estimates and the summary has the time section" 'grep -q "^Estimate:" "$ROOT/playbooks/plan.md" && grep -q "Time: estimate vs actual" "$ORCH_SRC"'

echo "30. after a restart: time orch was down is not agent time"
newrepo dn; WT="$APP/../app-wt"
printf '%b' "${PRS/ISO/worktree}" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null && "$ORCH" prepare M9 codex-1 >/dev/null && "$ORCH" write-task M9 >/dev/null && "$ORCH" send M9 task.md >/dev/null
sleep 2; echo working > "$FH/codex-1.status"            # the coder is in the middle of M9
# the computer was off for about 2 hours: M9 was sent 2h05m ago, the event manager was last alive 2h ago
stpy "
w = st['tasks']['M9']['wait']; w['since'] -= 7500; w['started'] -= 7500
st['tasks']['M5']['go'] = True
st['run'].update(started=now - 8000, beat=now - 7200)"
out=$("$ORCH" status 2>&1)
check "status says loudly that the event manager is not running, since when, and what to run" 'head -1 <<<"$out" | qgrep -q "^!! EVENT MANAGER NOT RUNNING since .* (2h00m ago)" && grep -q "^!! Run \`orch resume\`" <<<"$out"'
"$ORCH" set M5 paused "kept out of this test" >/dev/null
timeout 12 "$ORCH" autopilot > "$WORK/dn.log" 2>&1
check "the 2 hours orch was down do not put the coder over its time budget" '! grep -q "over its time budget" "$WORK/dn.log" && [ "$(status_of M9)" = coding ]'
check "the event manager says it is back after a gap, and for how long" 'grep -q "back after a gap" "$WORK/dn.log" && grep -q "DOWN    orch was not running from .* (2h00m)" "$WORK/dn.log"'
check "a coder that is already working again is left alone (no second prompt)" 'grep -q "OK      M9: codex-1 is already working" "$WORK/dn.log" && [ "$(grep -c "M9/task.md" "$FH/prompts.log")" -eq 1 ]'
check "the gap is kept on the wait and in the run" 'python3 -c "
import json; st = json.load(open(\".orchestrate/state.json\")); w = st[\"tasks\"][\"M9\"][\"wait\"]
assert 7190 <= w[\"down_s\"] <= 7260, w; d = st[\"run\"][\"downs\"]; assert len(d) == 1 and 7190 <= d[0][\"to\"] - d[0][\"from\"] <= 7260, d"'
check "status has no warning for a run nobody has driven yet" '(newrepo dn0 && printf "%b" "${PRS/ISO/worktree}" > .orchestrate/plan.md && "$ORCH" sync >/dev/null && ! "$ORCH" status | qgrep -q "EVENT MANAGER")'
cd "$APP" && export FH="$WORK/dn/fh"
stpy "
w = st['tasks']['M9']['wait']; w['since'] -= 7200; w['started'] -= 7200     # 2 more hours went by, asleep
for d in st['run']['downs']:
    d['from'] -= 7200; d['to'] -= 7200"
out=$(ORCH_TEST_SLEPT_S=7200 "$ORCH" poll 1 2>&1)
check "a laptop that slept 2 hours while the event manager stayed up: the sleep is not working time either" '! grep -q TIMEOUT <<<"$out" && grep -q "^WAITING M9:coding" <<<"$out" && python3 -c "
import json; st = json.load(open(\".orchestrate/state.json\")); d = st[\"run\"][\"downs\"]
assert len(d) == 2 and 7195 <= d[1][\"to\"] - d[1][\"from\"] <= 7205, d; assert 14390 <= st[\"tasks\"][\"M9\"][\"wait\"][\"down_s\"] <= 14470"'
check "one sleep is taken out once, even when two processes notice it" 'python3 -c "
import importlib.machinery, importlib.util, json, time
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
st = json.load(open(\".orchestrate/state.json\")); n = len(st[\"run\"][\"downs\"])
assert m.account_downtime(st, 7200) == 0 and len(st[\"run\"][\"downs\"]) == n, st[\"run\"][\"downs\"]
st[\"run\"][\"downs\"] = []; assert m.account_downtime(st, 7200) == 7200"'
stpy "st['tasks']['M9']['wait']['since'] -= 46 * 60"
out=$("$ORCH" poll 1 2>&1)
check "real working time still counts: 46 more minutes is over the budget" 'grep -q "^TIMEOUT M9 agent=codex-1 after 5[0-9] min" <<<"$out"'
out=$("$ORCH" park M9 paused "codex-1 over its time budget" 2>&1)
check "a coder that is still working when its milestone is paused is told to stop" 'grep -q "^STOP_NOTE M9 -> codex-1" <<<"$out" && grep -q "^codex-1 <- STOP: M9 is paused (codex-1 over its time budget). orch interrupted you: stop working on it now" "$FH/prompts.log" && grep -q "^codex-1 keys esc$" "$FH/keys.log"'
check "the attempt is charged its working time, not the 2 hours down" 'python3 -c "
import json; a = json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M9\"][\"attempts\"][-1]
assert 14390 <= a[\"down_s\"] <= 14470 and 290 <= a[\"secs\"] <= 440, a"'
sleep 2
out=$("$ORCH" park M5 paused "again" 2>&1)
check "a milestone no coder is working on gets no stop note" '! grep -q STOP_NOTE <<<"$out"'

echo "31. unsaved work is always saved first: park, dispatch and prepare never refuse"
echo late > "$WT/codex-1/late.txt"                      # the paused coder kept writing after M9 was parked
out=$("$ORCH" dispatch M9 2>&1); code=$?
check "dispatch saves what the paused coder wrote meanwhile into the milestone's saved work" '[ $code -eq 0 ] && grep -q "^SAVED codex-1.s unsaved files into M9.s saved work (refs/orch/feature-rs/M9)" <<<"$out" && git show --stat refs/orch/feature-rs/M9 | qgrep -q late.txt && [ -z "$(git -C "$WT/codex-1" status --porcelain)" ]'
echo later > "$WT/codex-1/later.txt"; echo more >> "$WT/codex-1/late.txt"
out=$("$ORCH" park M9 pending "again" 2>&1)
check "orch park on an already parked milestone saves too (it used to print PARKED and save nothing)" 'grep -q "^SAVED codex-1" <<<"$out" && git show refs/orch/feature-rs/M9:late.txt | qgrep -q more && git show --stat refs/orch/feature-rs/M9 | qgrep -q later.txt'
echo last > "$WT/codex-1/last.txt"
out=$("$ORCH" prepare M9 codex-1 2>&1); code=$?
check "prepare with unsaved files in the folder saves them and goes on (no \"park or clean that worker first\")" '[ $code -eq 0 ] && grep -q "^SAVED codex-1" <<<"$out" && ! grep -q "park or clean" <<<"$out" && [ "$(status_of M9)" = coding ] && [ -f "$WT/codex-1/late.txt" ] && [ -f "$WT/codex-1/later.txt" ] && [ -f "$WT/codex-1/last.txt" ]'
echo whose > "$WT/claude-1/whose.txt"                   # files in a folder whose coder never had a milestone
"$ORCH" set M5 pending >/dev/null
out=$("$ORCH" prepare M5 claude-1 2>&1); code=$?
check "files orch can't give to a milestone go to a rescue ref, and the task still starts" '[ $code -eq 0 ] && grep -q "^RESCUED claude-1.s unsaved files: .* kept in refs/orch/feature-rs/rescue-claude-1-" <<<"$out" && [ "$(status_of M5)" = coding ] && [ ! -f "$WT/claude-1/whose.txt" ] && git show --stat "$(git for-each-ref --format="%(refname)" "refs/orch/feature-rs/rescue-claude-1-*")" | qgrep -q whose.txt'
# a milestone in review is never changed behind the reviewer's back: stray files there are rescued, not added
"$ORCH" park M5 pending >/dev/null; "$ORCH" prepare M5 claude-1 >/dev/null; echo e > "$WT/claude-1/e.txt"
"$ORCH" handoff M5 >/dev/null; stpy "st['tasks']['M5']['status'] = 'reviewing'"
echo sneaky > "$WT/claude-1/sneaky.txt"; before=$(git rev-parse refs/orch/feature-rs/M5)
stpy "st['tasks']['M9']['status'] = 'pending'; st['tasks']['M9']['worker'] = None; st['workers']['codex-1']['task'] = None"
out=$("$ORCH" prepare M9 claude-1 2>&1); code=$?
check "files written after a handoff do not slip into the work under review" '[ $code -eq 0 ] && grep -q "^RESCUED claude-1" <<<"$out" && [ "$(git rev-parse refs/orch/feature-rs/M5)" = "$before" ]'

newrepo dsh; echo "$APP" > "$FH/claude-1.dir"; echo "$APP" > "$FH/codex-1.dir"
printf '%b' "${PRS/ISO/shared}" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null && "$ORCH" prepare M9 codex-1 >/dev/null && "$ORCH" write-task M9 >/dev/null && "$ORCH" send M9 task.md >/dev/null
sleep 2; echo one > w1.txt; "$ORCH" park M9 paused "stopped" >/dev/null
echo two > w2.txt; echo changed >> shared.txt             # written after the pause, in the shared folder
out=$("$ORCH" dispatch M9 2>&1); code=$?
check "shared mode: files written after the pause are added to the milestone's saved work" '[ $code -eq 0 ] && grep -q "^SAVED the unsaved files in the main folder into M9" <<<"$out" && [ -z "$(git status --porcelain)" ]'
out=$("$ORCH" prepare M9 codex-1 2>&1); code=$?
check "shared mode: the coder gets the milestone back with all of it" '[ $code -eq 0 ] && [ "$(cat w1.txt)" = one ] && [ "$(cat w2.txt)" = two ] && grep -q changed shared.txt'
"$ORCH" park M9 paused "stopped again" >/dev/null
echo other > w1.txt                                       # clashes with the saved w1.txt
out=$("$ORCH" prepare M9 codex-1 2>&1); code=$?
check "shared mode: files that clash with the saved work are kept in a rescue ref, the saved work comes back" '[ $code -eq 0 ] && grep -q "^RESCUED the unsaved files in the main folder" <<<"$out" && [ "$(cat w1.txt)" = one ] && [ "$(cat w2.txt)" = two ] && [ -n "$(git for-each-ref "refs/orch/feature-rs/rescue-M9-*")" ]'
"$ORCH" park M9 pending >/dev/null; stpy "st['tree_task'] = None"; echo mine > dev.txt
out=$("$ORCH" prepare M9 codex-1 2>&1); code=$?
check "shared mode: the developer's own uncommitted files are still not touched" '[ $code -ne 0 ] && grep -q "can.t be restored" <<<"$out" && [ -f dev.txt ]'

echo "32. orch resume: one command after a restart"
newrepo rs; WT="$APP/../app-wt"
printf '%b' "${PRS/ISO/worktree}" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null && "$ORCH" prepare M9 codex-1 >/dev/null && "$ORCH" write-task M9 >/dev/null && "$ORCH" send M9 task.md >/dev/null
sleep 2
# (this folder's state.json is left from an earlier section, where claude-1 built M16: no /compact before M5 here)
ORCH_COMPACT=0 "$ORCH" prepare M5 claude-1 >/dev/null; echo half > "$WT/claude-1/half.txt"; "$ORCH" park M5 pending "claude-1 hit a usage/rate limit" >/dev/null
echo more > "$WT/claude-1/more.txt"                       # written after M5 was parked, before the power went
stpy "
w = st['tasks']['M9']['wait']; w['since'] -= 7500; w['started'] -= 7500
st['run'].update(started=now - 8000, beat=now - 7200)"
# herdr after the restart: the panes are back in their folders, the names are gone. codex-1's agent runs again
# (pane w1:p7), claude-1's pane is a plain shell (w1:p8), the reviewer's pane sits next to the developer's shell
touch "$FH/codex-1.missing" "$FH/claude-1.missing" "$FH/reviewer.missing"
echo "$WT/codex-1" > "$FH/pane-w1:p7.cwd"; echo codex > "$FH/pane-w1:p7.cmd"
echo "$WT/claude-1" > "$FH/pane-w1:p8.cwd"
echo "$APP" > "$FH/pane-w1:p20.cwd"; echo agy > "$FH/pane-w1:p20.cmd"; echo "$APP" > "$FH/pane-w1:p21.cwd"
out=$("$ORCH" start 2>&1)
check "orch start points at orch resume when herdr can't find an agent" 'grep -q "^HINT .*orch resume" <<<"$out"'
out=$("$ORCH" resume 2>&1); code=$?
check "resume says how long orch was down and what was in progress" '[ $code -eq 0 ] && grep -q "^DOWN    orch was not running from .* (2h00m). That time is not counted" <<<"$out" && grep -q "^WAS     M9 \"Stalls\": codex-1 was working on it" <<<"$out"'
check "resume gives a coder's pane its name back, found by its folder" 'grep -q "^NAMED   codex-1: pane w1:p7 " <<<"$out" && grep -q "^rename w1:p7 codex-1" "$FH/team.log" && [ ! -f "$FH/codex-1.missing" ]'
check "a pane with no agent in it: resume says how to start it and prints the rename command" 'grep -q "^LOST    claude-1: pane w1:p8 is in its folder .*orch team up.* starts it there.*herdr agent rename w1:p8 claude-1" <<<"$out"'
check "in the main folder a pane is only renamed when it shows the right kind; otherwise the command is printed" 'grep -q "^LOST    reviewer: can.t tell which pane is reviewer (w1:p20, w1:p21 are in .*herdr agent rename <pane> reviewer" <<<"$out" && ! grep -q "rename w1:p2[01]" "$FH/team.log"'
check "resume saves the unsaved files a coder left behind" 'grep -q "^SAVED claude-1.s unsaved files into M5" <<<"$out" && git show --stat refs/orch/feature-rs/M5 | qgrep -q more.txt'
check "resume sends the task in progress to its coder again, as a carry-on" 'grep -q "^RESENT  M9 -> codex-1" <<<"$out" && grep -q "^codex-1 <- orch was restarted .*carry on from there. Do not start over. Read .orch-task/M9/task.md .*done-1" "$FH/prompts.log"'
check "resume ends by starting the event manager (here: says it could not, autostart is off in tests)" 'grep -q "the event manager is NOT running" <<<"$out"'
check "the 2 hours are not on the coder's clock after resume" 'python3 -c "
import json, time; w = json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M9\"][\"wait\"]
assert time.time() - w[\"since\"] < 60 and 7190 <= w[\"down_s\"] <= 7260 and not w[\"delivering\"], w"'
echo agy > "$FH/pane-w1:p20.kind"; sleep 2; echo working > "$FH/codex-1.status"   # codex-1 is on M9 again
out=$("$ORCH" resume 2>&1); code=$?
check "running resume again is safe: the reviewer is named once herdr shows its kind, nothing is sent twice" '[ $code -eq 0 ] && grep -q "^NAMED   reviewer: pane w1:p20 " <<<"$out" && ! grep -q "^DOWN" <<<"$out" && [ "$(grep -c "M9/task.md" "$FH/prompts.log")" -eq 2 ]'
out=$(ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "team up starts the agent again in its old pane instead of opening a second one" '[ $code -eq 0 ] && grep -q "^OPENED  claude-1: pane w1:p8 " <<<"$out" && grep -q "^run w1:p8 cd .*app-wt/claude-1 && env .* claude --permission-mode" "$FH/team.log" && ! grep -q "^split" "$FH/team.log"'
touch "$FH/codex-1.missing"; rm -f "$FH"/pane-w1:p7.*; echo idle > "$FH/codex-1.status"
out=$("$ORCH" resume 2>&1); code=$?
check "an agent with work in progress that is really gone: resume stops (exit 3) and says what to do" '[ $code -eq 3 ] && grep -q "^LOST    codex-1: no pane is left in its folder .*orch team up" <<<"$out" && grep -q "^NOT SENT M9: codex-1 is not found" <<<"$out" && grep -q "^NOT STARTED: codex-1 (M9) must be running first" <<<"$out"'
touch "$FH/nolist"
out=$("$ORCH" resume 2>&1)
check "when herdr can't list panes, resume still prints the rename command to use" 'grep -q "^LOST    codex-1: .*herdr agent rename <pane> codex-1" <<<"$out"'
rm -f "$FH/nolist" "$FH/codex-1.missing"
"$ORCH" park M9 paused "kept" >/dev/null; "$ORCH" set M5 paused "kept" >/dev/null
newrepo rsm; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
{ printf '%b' "$P1"; printf '## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null
stpy "st['run'].update(started=now - 8000, beat=now - 7200)"
out=$(ORCH_NO_AUTOSTART=0 "$ORCH" resume 2>&1); code=$?
check "resume starts the event manager and the run carries on to the end" '[ $code -eq 0 ] && grep -q "started the event manager" <<<"$out"'
for _ in $(seq 60); do grep -q "ALL_DONE" .orchestrate/autopilot.log 2>/dev/null && break; sleep 1; done
check "…the run it started finishes" '[ "$(status_of M6)" = merged ] && grep -q "ALL_DONE" .orchestrate/autopilot.log'
out=$("$ORCH" resume 2>&1)
check "the time report leaves the time orch was down out" '(cd "$WORK/est/app" && python3 - <<PY && "$ORCH" report
import json; p = ".orchestrate/state.json"; st = json.load(open(p)); T = 1_000_000
st["run"]["downs"] = [{"from": T + 2400, "to": T + 3000}]      # 10 of the 20 minutes M1 sat paused
json.dump(st, open(p, "w"))
PY
) > "$WORK/est-down.txt" 2>&1 && grep -q "Whole feature: estimated 1h30m, actual 1h30m, on time" "$WORK/est-down.txt" && grep -q "^Not counted: 10m while orch was not running" "$WORK/est-down.txt" && grep -q "| M1 | 40m | 1h30m | +50m |" "$WORK/est-down.txt" && grep -qF "10m developer / lead: paused" "$WORK/est-down.txt"'
check "the playbook and the README tell what to do after a restart" 'grep -q "orch resume" "$ROOT/playbooks/run.md" && grep -q "orch resume" "$ROOT/README.md"'

echo "30. quick runs: a small change without the full ceremony"
newrepo qk; echo "$APP" > "$FH/claude-1.dir"
QK='# Plan: Small things\nMode: quick\nQuick because: g.txt already exists as a pattern; one file, no schema, auth or payment code\nBranch: feature/qk\nCheck command: echo x >> '"$WORK"'/qk-checks; true\nEstimate: 15m\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M6: G\nDepends on: none\nTier: small\nEstimate: 15m\nLikely files: g.txt\nAcceptance criteria:\n- g.txt exists\nOpen questions:\n- none\n'
printf "$QK" | sed '/^Quick because:/d' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "quick plan without a reason is refused" '[ $code -eq 2 ] && grep -q "needs .Quick because:" <<<"$out"'
{ printf "$QK"; printf '\n## [x] M7: H\nDepends on: none\nLikely files: h.txt\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "quick plan with two milestones is refused" '[ $code -eq 2 ] && grep -q "is one milestone, and this plan has 2" <<<"$out"'
printf "$QK" | sed 's#^Likely files: g.txt#Likely files: g.txt, db/migrations/001.sql, package.json#' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "quick plan that lists a migration or a dependency file is refused" '[ $code -eq 2 ] && grep -q "database migration: db/migrations/001.sql" <<<"$out" && grep -q "dependency file: package.json" <<<"$out"'
printf "$QK" | sed 's#^Likely files: g.txt#Likely files: g.txt, src/auth/login.ts#' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "quick plan that lists auth code warns" '[ $code -eq 0 ] && grep -q "WARN: M6 lists src/auth/login.ts, which looks like auth, payment or schema code" <<<"$out"'
printf "$QK" > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "quick plan: shared folder by default, mode shown" '[ $code -eq 0 ] && grep -q "^OK: 1 tasks, mode=quick, isolation=shared" <<<"$out" && "$ORCH" status | qgrep -q "^QUICK RUN because: g.txt already exists"'
rm -f "$WORK/qk-checks"
timeout 90 "$ORCH" autopilot > "$WORK/qk.log" 2>&1; code=$?
check "quick run lands" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ] && [ -f g.txt ] && [ ! -d "$APP/../app-wt" ]'
check "…the check ran twice (before and after the coder), the final check reused it" '[ "$(wc -l < "$WORK/qk-checks")" -eq 2 ] && grep -q "final check: the check already passed on exactly these files" "$WORK/qk.log"'
check "…short summary: the reason, what changed, no design notes" 'grep -q "^Quick run because: g.txt" .orchestrate/summary.md && grep -q "^- What changed" .orchestrate/summary.md && ! grep -q "Design decisions" .orchestrate/summary.md'
out=$("$ORCH" finish --no-push 2>&1); code=$?
check "finish reuses the green check on the same files" '[ $code -eq 0 ] && grep -q "^CHECK reused" <<<"$out" && [ "$(wc -l < "$WORK/qk-checks")" -eq 2 ]'
newrepo qk2; echo "$APP" > "$FH/claude-1.dir"
printf "$QK" | sed 's/feature\/qk/feature\/qk2/' > .orchestrate/plan.md
timeout 90 "$ORCH" autopilot > "$WORK/qk2.log" 2>&1
echo later > later.txt && git add later.txt && git commit -qm "a change by hand after the run"
out=$("$ORCH" finish --no-push 2>&1); code=$?
check "finish runs the check again when the files changed since it passed" '[ $code -eq 0 ] && ! grep -q "^CHECK reused" <<<"$out" && [ "$(wc -l < "$WORK/qk-checks")" -eq 5 ]'
check "the playbook explains quick runs and how the lead decides" 'grep -q "## 2b. Quick or full" "$ROOT/playbooks/plan.md" && grep -q "Quick because:" "$ROOT/playbooks/plan.md" && grep -q "QUICK RUN" "$ROOT/playbooks/run.md"'

echo "30b. feature planning is not changed by quick runs"
newrepo ff
FULL='# Plan: Discounts\nBranch: feature/disc\nCheck command: true\nSetup command: none\nEstimate: 1h10m\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: reviewer (agy)\n\n## Feature breakdown\n- a discount column, the API that applies it, and the checkout UI\n\n## [x] M1: Discount column\nDepends on: none\nWhy separate: a foundation the API and the UI build on\nTier: medium\nEstimate: 30m\nRole: database engineer: reversible migration\nReview: yes\nLikely files: db/migrations/002_discount.sql, src/models.py\nOpen questions:\n- none\n\n## [x] M2: Apply discount in the API\nDepends on: M1\nWhy separate: the API shape must be fixed before the UI\nTier: high\nEstimate: 40m\nRole: backend engineer\nReview: yes\nLikely files: src/orders.py, package.json\nOpen questions:\n- none\n\n## [x] M3: Checkout UI\nDepends on: M2\nWhy separate: built by another coder once the API is fixed\nTier: medium\nEstimate: 30m\nRole: frontend engineer\nReview: yes\nLikely files: web/checkout.tsx\nOpen questions:\n- none\n'
printf "$FULL" > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "a feature plan with no Mode line is a full plan: worktrees, reviewer, every milestone" '[ $code -eq 0 ] && grep -q "^OK: 3 tasks, isolation=worktree" <<<"$out" && grep -q "reviewer=reviewer" <<<"$out" && ! grep -q "mode=quick" <<<"$out"'
check "…none of the quick-run rules touch it (migration, package.json, models.py are fine)" '! grep -qi "quick" <<<"$out"'
check "…state: full mode, review on, role, tier and estimate kept per milestone" 'python3 -c "
import json,sys; st=json.load(open(\".orchestrate/state.json\")); t=st[\"tasks\"]
sys.exit(0 if st[\"mode\"]==\"full\" and st.get(\"quick_because\") is None and all(t[m][\"review\"] for m in (\"M1\",\"M2\",\"M3\"))
 and t[\"M1\"][\"role\"].startswith(\"database\") and t[\"M2\"][\"tier\"]==\"high\" and t[\"M2\"][\"deps\"]==[\"M1\"] and t[\"M3\"][\"estimate_s\"]==1800 else 1)"'
check "…status does not call it a quick run" '! "$ORCH" status | qgrep -q "QUICK RUN"'
printf "$FULL" | sed '/^Why separate:/d; /^Estimate: 30m/d' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "…a full plan still warns about a missing Why separate and Estimate" '[ "$(grep -c "has no .Why separate:" <<<"$out")" -eq 3 ] && grep -q "M1 has no .Estimate:" <<<"$out"'
printf "$FULL" | sed 's/^Branch: feature\/disc/Mode: full\nBranch: feature\/disc/' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "Mode: full is the same as no Mode line" '[ $code -eq 0 ] && grep -q "^OK: 3 tasks, isolation=worktree" <<<"$out"'
printf "$FULL" | sed 's/^Branch: feature\/disc/Mode: fast\nBranch: feature\/disc/' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "an unknown Mode is refused, never guessed" '[ $code -eq 2 ] && grep -q "Mode must be quick or full" <<<"$out"'
check "the playbook keeps the full feature steps and sends anything not clearly small to them" 'for h in "## 3. Discover the team" "## 4. Milestones: as many as the feature needs" "## 5. Decide dependencies" "## 6. Give every milestone a tier" "## 7. Choose the isolation mode" "## 8. Check and setup commands" "## 9. Write" "## 10. Validate and show the plan"; do grep -qF "$h" "$ROOT/playbooks/plan.md" || exit 1; done; grep -q "If any is false, use the full process" "$ROOT/playbooks/plan.md" && grep -q "Why separate:" "$ROOT/playbooks/plan.md" && grep -q "^Role:" "$ROOT/playbooks/plan.md" && grep -q "## 4. Milestones: as many as the feature needs" "$ROOT/playbooks/plan.md" && grep -q "plan or orchestrate a feature" "$ROOT/skills/orch-plan/SKILL.md"'
newrepo qk3; echo "$APP" > "$FH/claude-1.dir"
printf "$QK" | sed 's/feature\/qk/feature\/qk3/' > .orchestrate/plan.md
timeout 90 "$ORCH" autopilot > "$WORK/qk3.log" 2>&1
"$ORCH" fix M6 "make g.txt say hi" >/dev/null 2>&1
out=$("$ORCH" sync 2>&1); code=$?
check "a quick run with an orch fix follow-up still syncs (the fix is not a second planned milestone)" '[ $code -eq 0 ] && grep -q "^OK: 2 tasks, mode=quick" <<<"$out"'
printf '\n## [x] M9: Another\nDepends on: none\nLikely files: k.txt\nOpen questions:\n- none\n' >> .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "…but a second planned milestone is still refused" '[ $code -eq 2 ] && grep -q "is one milestone, and this plan has 2" <<<"$out"'

echo "33. a worker with no agent: dispatch --to refuses, status and READY tell the truth"
newrepo na; WT="$APP/../app-wt"
printf '%b' "${PRS/ISO/worktree}" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null
touch "$FH/codex-1.shell" "$FH/claude-1.missing"
out=$("$ORCH" dispatch M9 --to codex-1 2>&1); code=$?
check "dispatch --to a worker whose pane only holds a shell is refused, with the fix" '[ $code -ne 0 ] && grep -q "codex-1 has no agent in herdr (SHELL ONLY: only a plain shell is left in its pane). Run \`orch team up\`" <<<"$out"'
out=$("$ORCH" dispatch M5 --to claude-1 2>&1); code=$?
check "dispatch --to a worker herdr can't find is refused" '[ $code -ne 0 ] && grep -q "claude-1 has no agent in herdr (NO AGENT)" <<<"$out"'
check "…and nothing was dispatched" 'python3 -c "import json,sys;t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"];sys.exit(t[\"M9\"].get(\"go\") or t[\"M5\"].get(\"go\"))"'
out=$("$ORCH" status 2>&1)
check "status shows SHELL ONLY and NO AGENT, not free" 'grep -q "worker codex-1 .*herdr=SHELL ONLY .*orch team up" <<<"$out" && grep -q "worker claude-1 .*herdr=NO AGENT" <<<"$out" && ! grep -q "worker codex-1 .*herdr=ok" <<<"$out"'
out=$("$ORCH" ready 2>&1)
check "READY counts no free slot for coders herdr can't see, and names them" 'grep -q "^SLOTS 0" <<<"$out" && grep -q "^NOAGENT claude-1 codex-1" <<<"$out"'
out=$("$ORCH" dispatch M5 2>&1); code=$?
check "a plain dispatch warns when none of its coders is there" '[ $code -eq 0 ] && grep -q "WARN     none of them has an agent in herdr right now" <<<"$out"'
rm -f "$FH/codex-1.shell" "$FH/claude-1.missing"
out=$("$ORCH" status 2>&1)
check "once the agents are back, status says ok and free" 'grep -q "worker codex-1 .*herdr=ok state=free" <<<"$out" && grep -q "worker claude-1 .*herdr=ok state=free" <<<"$out"'
"$ORCH" prepare M9 codex-1 >/dev/null; "$ORCH" write-task M9 >/dev/null; "$ORCH" send M9 task.md >/dev/null; touch "$FH/codex-1.missing"
out=$("$ORCH" status 2>&1)
check "a milestone coding on a worker that vanished says nothing is working on it" 'grep -q "M9 .*coding .*!! but codex-1 has no agent in herdr (NO AGENT): nothing is working on it" <<<"$out"'
rm -f "$FH/codex-1.missing"; "$ORCH" park M9 pending "codex-1 hit a usage/rate limit" >/dev/null
check "the parked note shows while it waits" '"$ORCH" status | qgrep -q "M9 .*pending .*\[codex-1 hit a usage/rate limit\]"'
"$ORCH" prepare M9 claude-1 >/dev/null
check "a stale note is cleared once another coder works on it" '"$ORCH" status | grep "M9 " | qgrep -q coding && ! "$ORCH" status | qgrep -q "M9 .*hit a usage/rate limit"'
"$ORCH" park M9 pending "kept" >/dev/null

echo "34. orch bench <worker> off: a coder stays out until the developer says so"
"$ORCH" dispatch M5 --to claude-1 >/dev/null 2>&1
out=$("$ORCH" bench claude-1 off "developer: no Claude today" 2>&1)
check "bench off says what it does and frees milestones assigned to it" 'grep -q "^OFF     claude-1: gets no new work until \`orch bench claude-1 on\` (developer: no Claude today)" <<<"$out" && grep -q "M5 no longer wait for claude-1" <<<"$out"'
check "status shows the coder as OFF" '"$ORCH" status | qgrep -q "worker claude-1 .*state=OFF (developer: no Claude today)"'
check "pick skips it, even for a milestone that prefers it" '[ "$("$ORCH" pick M5)" = codex-1 ]'
out=$("$ORCH" dispatch M5 --to claude-1 2>&1); code=$?
check "dispatch --to an off coder is refused" '[ $code -ne 0 ] && grep -q "claude-1 is off (developer: no Claude today): \`orch bench claude-1 on\` first" <<<"$out"'
"$ORCH" sync >/dev/null
stpy "st['workers']['claude-1']['cooldown_until'] = 0"
check "off survives orch sync, resume and the end of any bench" '"$ORCH" status | qgrep -q "worker claude-1 .*state=OFF" && [ "$("$ORCH" pick M5)" = codex-1 ]'
"$ORCH" bench codex-1 off >/dev/null
out=$("$ORCH" pick M5 2>&1); code=$?
check "with every coder off, nothing is picked" '[ $code -eq 3 ] && grep -q NONE <<<"$out"'
out=$("$ORCH" bench claude-1 on 2>&1); "$ORCH" bench codex-1 on >/dev/null
check "bench on brings it back" 'grep -q "^ON      claude-1 takes work again" <<<"$out" && "$ORCH" status | qgrep -q "worker claude-1 .*state=free"'
out=$("$ORCH" bench reviewer off 2>&1); code=$?
check "the reviewer is not benched this way" '[ $code -ne 0 ] && grep -q "change \`Reviewer:\` in plan.md" <<<"$out"'

echo "35. orch team up checks the agent is still running a moment later"
newrepo tq
printf '# Plan: t\nBranch: feature/tq\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: codex-1 (codex: gpt-6-luna@high), codex-2 (codex: gpt-6.2-sol@low)\nReviewer: none (developer: test)\n\n## [x] M1: a\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null
touch "$FH/codex-2.missing" "$FH/codex-2.quits"; printf 'error: unknown option --approve-for-me\n$ ' > "$FH/codex-2.pane"
out=$(ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "an agent that quits right after it starts is reported (exit 3), not called OPENED and done" '[ $code -eq 3 ] && grep -q "^QUIT    codex-2: codex exited right after it started — only a plain shell is left in pane w1:p2, so nothing will be sent there" <<<"$out" && ! grep -q "^TEAM UP: done" <<<"$out"'
check "its last screen is kept in .orchestrate/crash/, with the project and run" 'f=$(ls .orchestrate/crash/codex-2-*.txt) && grep -q "^\[app feature/tq\] codex-2: codex quit" "$f" && grep -q "unknown option" "$f"'
check "the log says it too, with the project and run" 'grep -q "\[app feature/tq\] QUIT codex-2" .orchestrate/autopilot.log'
rm -f "$FH/codex-2.quits" "$FH/codex-2.shell"

echo "36. a coder that vanishes mid-run: the lead hears it at once, with the fix"
newrepo wl; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; echo "$APP" > "$FH/lead.dir"
printf '# Plan: t\nBranch: feature/wl\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: none (developer: test)\n\n## [x] M7: H\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" dispatch M7 >/dev/null 2>&1
timeout 90 "$ORCH" autopilot > "$WORK/wl.log" 2>&1; code=$?
check "the run still finishes once the coder is back" '[ $code -eq 0 ] && [ "$(status_of M7)" = merged ]'
check "the lead got a WORKER-LOST event with the exact fix" 'grep -q "WORKER-LOST M7 .*claude-1 is gone: herdr can.t find it .*Fix: run \`orch resume\` if herdr restarted" "$FH/lead-events.log" && grep -q "This is NOT routine" "$FH/lead-events.log"'
check "the log line names the project and run" 'grep -q "\[app feature/wl\] LOST claude-1" .orchestrate/autopilot.log'
check "the manager wrote its last line when it finished" 'tail -1 .orchestrate/autopilot.log | qgrep -q "\[app feature/wl\] STOPPED: the event manager finished the run (exit 0)"'

newrepo hr; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"; echo "$APP/../app-wt/codex-1" > "$FH/codex-1.dir"
printf '# Plan: t\nBranch: feature/hr\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M19: S\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
ORCH_VANISH_CHECK_S=0.5 timeout 90 "$ORCH" autopilot > "$WORK/hr.log" 2>&1; code=$?
check "most agents vanishing at once is called out as a likely herdr restart, once" '[ $code -eq 0 ] && [ "$(grep -c "HERDR RESTART? 2 of 2 agents vanished at once (claude-1, codex-1)" "$WORK/hr.log")" -eq 1 ] && grep -q "run \`orch resume\`" "$WORK/hr.log"'

echo "37. crash notes: the manager's last line, why it died, this run's processes only"
newrepo cr; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
printf '%b' "$P1" > .orchestrate/plan.md; printf '## [x] M20: L\nDepends on: none\nOpen questions:\n- none\n' >> .orchestrate/plan.md
"$ORCH" sync >/dev/null
timeout 60 "$ORCH" autopilot > "$WORK/cr.log" 2>&1 & ap=$!
for _ in $(seq 40); do grep -q "M20 -> claude-1" "$WORK/cr.log" 2>/dev/null && break; sleep 0.5; done
out=$("$ORCH" sync 2>&1); code=$?
check "while the manager runs, sync still refuses" '[ $code -ne 0 ] && grep -q "driven by" <<<"$out"'
out=$("$ORCH" stop 2>&1); code=$?; wait $ap
check "orch stop stops the manager cleanly and says how to go on" '[ $code -eq 0 ] && grep -q "^STOPPED the event manager (pid [0-9]*). Nothing is lost.*orch resume" <<<"$out"'
check "its last line says it was orch stop, with the project and run" 'grep -q "\[app feature/x\] STOPPED: orch stop — nothing is lost" .orchestrate/autopilot.log'
check "after orch stop, sync works" '"$ORCH" sync >/dev/null 2>&1'
check "a stop is not mistaken for a crash later" '! "$ORCH" status | qgrep -q CRASHED'
out=$("$ORCH" stop 2>&1)
check "orch stop with nothing running says so" 'grep -q "the event manager is not running" <<<"$out"'
# a manager killed without a word (memory guard): the next look finds it and says why, for this run only
mkfake(){ printf '#!/usr/bin/env bash\n[ "$1" = list ] && exit 0\nfor a in "$@"; do [ "$a" = -k ] && exit 0; done\nprintf "%%s\\n" %s\n' "$1" > "$WORK/journal-$2"; chmod +x "$WORK/journal-$2"; }
mkfake '"2026-11-15T14:36:02 host systemd-oomd[811]: Killed /user.slice/user-1000.slice/app-term-77.scope due to memory pressure"' oomd
stpy "st['run']['manager'] = {'pid': 999999, 'host': __import__('socket').gethostname(), 'started': now - 900, 'procs': {'4242': 'opencode'}, 'cgroups': ['/user.slice/user-1000.slice/app-term-77.scope/vte-spawn-1.scope']}; st['run']['beat'] = now - 600"
out=$(ORCH_JOURNALCTL="$WORK/journal-oomd" ORCH_BOOT_TIME=1 "$ORCH" status 2>&1)
check "status finds the manager that died without a word, and the memory guard as the reason" 'grep -q "^!! \[app feature/x\] CRASHED: the event manager (pid 999999) stopped without a word; last alive .* Reason: the memory guard (systemd-oomd) closed the terminal" <<<"$out" && grep -q "system log: .*systemd-oomd.*Killed /user.slice" <<<"$out"'
check "the note and the system log line are written to autopilot.log" 'grep -q "\[app feature/x\] CRASHED: .*memory guard" .orchestrate/autopilot.log && grep -q "\[app feature/x\]   system log: .*systemd-oomd" .orchestrate/autopilot.log'
out=$(ORCH_JOURNALCTL="$WORK/journal-oomd" ORCH_BOOT_TIME=1 "$ORCH" status 2>&1)
check "it is said once, not on every status" '! grep -q CRASHED <<<"$out"'
mkfake '"2026-11-15T14:36:02 host systemd-oomd[811]: Killed /user.slice/user-1000.slice/app-other-12.scope due to memory pressure"' other
stpy "st['run']['manager'].pop('ended')"
out=$(ORCH_JOURNALCTL="$WORK/journal-other" ORCH_BOOT_TIME=1 "$ORCH" doctor --crash 2>&1)
check "a kill of another project's terminal is not blamed on this run" 'grep -q "Reason: unknown — the system log shows 1 kill(s) then, but not of this run.s processes (another project or app)" <<<"$out"'
mkfake '"2026-11-15T14:36:02 host kernel: Out of memory: Killed process 4242 (opencode) total-vm:9000kB"' koom
stpy "st['run']['manager'].pop('ended')"
out=$(ORCH_JOURNALCTL="$WORK/journal-koom" ORCH_BOOT_TIME=1 "$ORCH" doctor --crash 2>&1)
check "the kernel killing one of this run's processes is named" 'grep -q "Reason: out of memory: the system killed opencode (pid 4242)" <<<"$out"'
check "doctor --crash lists the last crash notes" 'grep -q "^Last notes in .orchestrate/autopilot.log:" <<<"$out" && grep -q "STOPPED: orch stop" <<<"$out"'
stpy "st['run']['manager'].pop('ended')"
out=$(ORCH_BOOT_TIME=$(( $(date +%s) - 60 )) "$ORCH" doctor --crash 2>&1)
check "a reboot after the last heartbeat is named as the reason" 'grep -q "Reason: the computer was restarted (it booted at" <<<"$out"'
stpy "st['run']['manager'].pop('ended')"
out=$(ORCH_BOOT_TIME=1 "$ORCH" doctor --crash 2>&1)
check "when the system log can't be read, it says so" 'grep -q "Reason: unknown — the system log could not be read" <<<"$out"'
ORCH_FAULT=autopilot-error timeout 30 "$ORCH" autopilot > "$WORK/cr2.log" 2>&1; code=$?
check "a Python error in the manager is logged with its traceback, then raised" '[ $code -ne 0 ] && grep -q "\[app feature/x\] CRASHED: ValueError: test crash" .orchestrate/autopilot.log && grep -q "\[app feature/x\]   Traceback" .orchestrate/autopilot.log'
check "…and is not reported as a silent death later" '! "$ORCH" status | qgrep -q "stopped without a word"'

echo "38. logs stay small"
head -c 300000 /dev/zero | tr '\0' 'x' > .orchestrate/autopilot.log
stpy "st['run']['manager'].pop('ended', None); st['run']['manager']['pid'] = 999998"
ORCH_LOG_MAX_MB=0.1 ORCH_BOOT_TIME=1 "$ORCH" status >/dev/null 2>&1
check "past its size autopilot.log becomes autopilot.log.1 and starts again" '[ -f .orchestrate/autopilot.log.1 ] && [ "$(wc -c < .orchestrate/autopilot.log)" -lt 5000 ] && grep -q CRASHED .orchestrate/autopilot.log'
head -c 300000 /dev/zero | tr '\0' 'x' > .orchestrate/autopilot.log; echo old > .orchestrate/autopilot.log.1
stpy "st['run']['manager'].pop('ended', None)"
ORCH_LOG_MAX_MB=0.1 ORCH_BOOT_TIME=1 "$ORCH" status >/dev/null 2>&1
check "only one old copy is kept" '! grep -q "^old$" .orchestrate/autopilot.log.1 && [ ! -f .orchestrate/autopilot.log.2 ]'
echo "screen" > "$FH/claude-1.pane"
for i in 1 2 3; do python3 - "$ORCH" <<'PY'
import runpy, sys, time
from pathlib import Path
g = runpy.run_path(sys.argv[1], run_name="orch_test")
g["ROOT"] = Path("."); g["ORCH"] = Path(".orchestrate"); g["STATE"] = Path(".orchestrate/state.json")
g["save_screen"].__globals__.update(ROOT=Path(".").resolve(), ORCH=Path(".orchestrate"), STATE=Path(".orchestrate/state.json"), CRASH_KEEP=2)
g["save_screen"]("claude-1", "test"); time.sleep(1.1)
PY
done
check "only the newest saved screens are kept" '[ "$(ls .orchestrate/crash/claude-1-*.txt | wc -l)" -eq 2 ]'

echo "39. the event manager starts in its own scope when it can, plainly when it can't"
mkdir -p "$WORK/sdbin"; printf '#!/usr/bin/env bash\necho "$@" >> "%s/systemd-run.log"\nexit 1\n' "$WORK" > "$WORK/sdbin/systemd-run"; chmod +x "$WORK/sdbin/systemd-run"
newrepo scope; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
{ printf '%b' "$P1"; printf '## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
"$ORCH" sync >/dev/null
out=$(PATH="$WORK/sdbin:$PATH" ORCH_NO_SCOPE=0 ORCH_NO_AUTOSTART=0 "$ORCH" dispatch M6 2>&1)
check "it tries systemd-run --user --scope first, then starts it the plain way" 'grep -q "^--user --scope --quiet --collect --unit=orch-app-[0-9]* .*orch autopilot" "$WORK/systemd-run.log" && grep -q "started the event manager" <<<"$out"'
for _ in $(seq 60); do grep -q "ALL_DONE" .orchestrate/autopilot.log 2>/dev/null && break; sleep 1; done
check "…and that run finishes" '[ "$(status_of M6)" = merged ]'
check "the playbook, README and usage explain bench, stop, crash notes and logs" 'grep -q "orch bench" "$ROOT/playbooks/run.md" && grep -q "orch stop" "$ROOT/playbooks/run.md" && grep -q "WORKER-LOST" "$ROOT/playbooks/run.md" && grep -q "orch doctor --crash" "$ROOT/README.md" && "$ORCH" 2>&1 | qgrep -q "bench <worker> off"'

echo "40. installer asks about auto-update once (default on) and keeps the answer"
UH="$WORK/uhome"; USHARE="$UH/.local/share/herdr-orchestra"; UO="$UH/.local/bin/orch"; mkdir -p "$UH"
UPATH="/usr/local/bin:/usr/bin:/bin"
uinstall() { HOME="$UH" PATH="$UPATH" ORCH_PACKAGE=1 ORCH_SHARE="$USHARE" bash "$ROOT/install.sh" --no-herdr-skill "$@"; }
uset() { python3 -c "import json;print(json.load(open('$USHARE/settings.json')).get('$1'))" 2>/dev/null; }
V=$(cat "$ROOT/VERSION")
echo "" > "$WORK/tty-enter"; echo "n" > "$WORK/tty-no"
out=$(ORCH_TTY="$WORK/tty-enter" uinstall 2>&1); code=$?
check "first install asks, and Enter turns auto-update on" '[ $code -eq 0 ] && grep -q "Keep herdr-orchestra up to date automatically? \[Y/n\]" <<<"$out" && [ "$(uset auto_update)" = True ] && grep -q "auto-update: on" <<<"$out"'
check "the install ships the browser view and the herdr plugin (orch view finds its page)" '[ -f "$USHARE/current/view/index.html" ] && [ -f "$USHARE/current/view/herdr-plugin/herdr-plugin.toml" ] && [ -x "$USHARE/current/view/herdr-plugin/board.sh" ]'
out=$(ORCH_TTY="$WORK/tty-no" uinstall 2>&1)
check "a reinstall does not ask again and keeps the answer" '! grep -q "Keep herdr-orchestra up to date" <<<"$out" && [ "$(uset auto_update)" = True ]'
rm -f "$USHARE/settings.json"
out=$(ORCH_TTY="$WORK/tty-no" uinstall 2>&1)
check "an install with no saved answer (an older install) is asked, and n turns it off" 'grep -q "Keep herdr-orchestra up to date" <<<"$out" && [ "$(uset auto_update)" = False ] && grep -q "auto-update: off" <<<"$out"'
out=$(ORCH_TTY="$WORK/tty-no" uinstall --auto-update 2>&1)
check "--auto-update sets it without asking" '! grep -q "Keep herdr-orchestra up to date" <<<"$out" && [ "$(uset auto_update)" = True ]'
out=$(ORCH_TTY="$WORK/tty-enter" ORCH_AUTO_UPDATE=0 uinstall 2>&1)
check "ORCH_AUTO_UPDATE=0 sets it off without asking" '! grep -q "Keep herdr-orchestra up to date" <<<"$out" && [ "$(uset auto_update)" = False ]'
rm -f "$USHARE/settings.json"
if command -v setsid >/dev/null; then
  out=$(HOME="$UH" PATH="$UPATH" ORCH_PACKAGE=1 ORCH_TTY="" setsid -w bash "$ROOT/install.sh" --no-herdr-skill </dev/null 2>&1)
  check "with no keyboard it does not ask and turns auto-update on" '! grep -q "Keep herdr-orchestra up to date" <<<"$out" && [ "$(uset auto_update)" = True ] && grep -q "auto-update: on (turn it off with: orch config auto-update off)" <<<"$out"'
else
  uinstall --auto-update >/dev/null 2>&1
fi
check "the install ships the changelog and is a release install" '[ -f "$USHARE/current/CHANGELOG.md" ] && [ "$(readlink "$USHARE/current")" = "$USHARE/v$V" ]'

echo "41. orch config, orch update, and the new-version notice"
uo() { HOME="$UH" PATH="$UPATH" ORCH_SHARE="$USHARE" ORCH_NO_UPDATE_CHECK=0 ORCH_UPDATE_SOURCE="$WORK/usrc" "$UO" "$@"; }
mkrel() {  # mkrel <X.Y.Z>: a fake release of this checkout with that version number
  mkdir -p "$WORK/usrc/v$1"
  (cd "$ROOT" && cp -r bin skills opencode-commands claude-commands playbooks agents.default.toml models.default.toml CHANGELOG.md install.sh "$WORK/usrc/v$1/")
  echo "$1" > "$WORK/usrc/v$1/VERSION"
  printf '# Changelog\n\n## [%s] - 2026-01-01\n\n### Added\n- **A thing new in %s.** Details.\n\n### Tests\n- a test line\n\n## [0.0.1] - 2025-01-01\n- **old**\n' "$1" "$1" > "$WORK/usrc/v$1/CHANGELOG.md"
}
IFS=. read -r VMAJ VMIN VPAT <<<"$V"; N1="$VMAJ.$VMIN.$((VPAT+1))"; N2="$VMAJ.$VMIN.$((VPAT+2))"; N3="$VMAJ.$VMIN.$((VPAT+3))"; NMAJ="$((VMAJ+1)).0.0"
mkdir -p "$WORK/usrc"; mkrel "$N1"; mkrel "$V"; echo "v$V" > "$WORK/usrc/latest"
out=$(uo config auto-update off 2>&1)
check "orch config auto-update off saves it" 'grep -q "^auto-update: off" <<<"$out" && [ "$(uset auto_update)" = False ]'
out=$(uo config 2>&1)
check "orch config shows the setting, the version and the settings file" 'grep -q "^auto-update: off" <<<"$out" && grep -q "^installed: $V$" <<<"$out" && grep -q "settings.json" <<<"$out"'
check "ORCH_AUTO_UPDATE overrides the saved setting for that shell" 'ORCH_AUTO_UPDATE=1 uo config | qgrep -q "^auto-update: on (ORCH_AUTO_UPDATE=1 overrides"'
check "an unknown config is refused" '! uo config auto-update maybe >/dev/null 2>&1'
out=$(uo update --check 2>&1)
check "orch update --check: already the latest" 'grep -q "herdr-orchestra $V is the latest version" <<<"$out"'
out=$(uo version 2>&1)
check "no notice when nothing newer is out" '[ "$out" = "herdr-orchestra $V" ]'
echo "v$N1" > "$WORK/usrc/latest"
out=$(uo version 2>&1)
check "the latest release is asked for at most once a day" '[ "$out" = "herdr-orchestra $V" ]'
python3 - "$USHARE/settings.json" <<'PY'
import json, sys
p = sys.argv[1]; s = json.load(open(p)); s["last_check"] = 0; json.dump(s, open(p, "w"))
PY
out=$(uo version 2>&1)
check "a day later the notice names the new version and the command" 'grep -qx "herdr-orchestra $N1 is out (you have $V). Run \`orch update\`." <<<"$out"'
mkdir -p "$WORK/urepo" && (cd "$WORK/urepo" && git init -q -b main && git config user.email t@t && git config user.name t && echo x > f && git add . && git commit -qm init && mkdir .orchestrate && printf '%b' "$P1" > .orchestrate/plan.md && printf '## [x] M6: G\nDepends on: none\nOpen questions:\n- none\n' >> .orchestrate/plan.md)
out=$(cd "$WORK/urepo" && uo sync >/dev/null 2>&1; uo status 2>&1)
check "orch status shows the notice from the last check" 'grep -q "herdr-orchestra $N1 is out" <<<"$out"'
out=$(cd "$WORK/urepo" && HOME="$UH" PATH="$UPATH" ORCH_SHARE="$USHARE" ORCH_NO_UPDATE_CHECK=1 "$UO" version 2>&1; HOME="$UH" PATH="$UPATH" ORCH_SHARE="$USHARE" ORCH_NO_UPDATE_CHECK=1 "$UO" status 2>&1)
check "ORCH_NO_UPDATE_CHECK=1: no notice anywhere" '! grep -q "is out" <<<"$out"'
out=$(cd "$WORK" && uo lead plan 2>&1)
check "auto-update off: a new plan only shows the notice, nothing is installed" 'grep -q "herdr-orchestra $N1 is out (you have $V). Run \`orch update\`." <<<"$out" && grep -q "lead playbook: plan" <<<"$out" && [ "$(cat "$USHARE/current/VERSION")" = "$V" ]'
out=$("$ORCH" version 2>&1; cd "$WORK" && HOME="$UH" ORCH_SHARE="$USHARE" ORCH_NO_UPDATE_CHECK=0 ORCH_AUTO_UPDATE=1 ORCH_UPDATE_SOURCE="$WORK/usrc" "$ORCH" lead plan 2>&1 | head -3)
check "a git checkout never checks or updates itself" '! grep -q "is out\|UPDATED" <<<"$out" && [ "$(cat "$USHARE/current/VERSION")" = "$V" ]'
out=$(uo update --check 2>&1)
check "orch update --check says a new version is out and installs nothing" 'grep -q "herdr-orchestra $N1 is out" <<<"$out" && [ "$(cat "$USHARE/current/VERSION")" = "$V" ]'
out=$(uo update 2>&1); code=$?
check "orch update installs the new version and shows what is new" '[ $code -eq 0 ] && grep -q "^UPDATED herdr-orchestra $V -> $N1" <<<"$out" && grep -q "  - A thing new in $N1" <<<"$out" && ! grep -q "a test line" <<<"$out" && [ "$(uo version)" = "herdr-orchestra $N1" ]'
check "…keeps the auto-update answer, and says how to go back" '[ "$(uset auto_update)" = False ] && grep -q "orch update --version v$V" <<<"$out"'
out=$(uo update 2>&1)
check "orch update with nothing newer does nothing" 'grep -q "is the latest version. Nothing to do" <<<"$out"'
out=$(uo update --version "v$V" 2>&1); code=$?
check "orch update --version goes back to an older version" '[ $code -eq 0 ] && [ "$(HOME="$UH" PATH="$UPATH" ORCH_SHARE="$USHARE" "$UO" version)" = "herdr-orchestra $V" ]'
out=$(uo update --version v0.0.9 2>&1); code=$?
check "an unknown version fails and the old one stays active" '[ $code -ne 0 ] && grep -q "update failed, herdr-orchestra $V is still active" <<<"$out" && [ "$(cat "$USHARE/current/VERSION")" = "$V" ]'
out=$(HOME="$UH" PATH="$UPATH" ORCH_SHARE="$USHARE" ORCH_NO_UPDATE_CHECK=0 ORCH_UPDATE_SOURCE="$WORK/nowhere" "$UO" update 2>&1); code=$?
check "orch update with no network says so" '[ $code -ne 0 ] && grep -q "could not reach GitHub" <<<"$out"'
python3 - "$USHARE/settings.json" <<'PY'
import json, sys
p = sys.argv[1]; s = json.load(open(p)); s["last_check"] = 0; s.pop("latest_seen", None); json.dump(s, open(p, "w"))
PY
out=$(HOME="$UH" PATH="$UPATH" ORCH_SHARE="$USHARE" ORCH_NO_UPDATE_CHECK=0 ORCH_UPDATE_SOURCE="$WORK/nowhere" "$UO" version 2>&1)
check "the daily check with no network is silent, and waits a day before the next try" '[ "$out" = "herdr-orchestra $V" ] && [ "$(uset last_check)" != 0 ]'

echo "42. auto-update at the start of a new plan, never during a run"
uo config auto-update on >/dev/null
reset_check() { python3 - "$USHARE/settings.json" <<'PY'
import json, sys
p = sys.argv[1]; s = json.load(open(p)); s["last_check"] = 0; s.pop("last_auto_fail", None); json.dump(s, open(p, "w"))
PY
}
# a run going in another repo: its event manager holds the lease and has signed in
mkdir -p "$WORK/busy/.orchestrate" "$USHARE/active"
python3 - "$WORK/busy/.orchestrate/driver.lock" <<'PY' &
import fcntl, sys, time
f = open(sys.argv[1], "a+"); fcntl.flock(f, fcntl.LOCK_EX); time.sleep(600)
PY
holder=$!
printf '{"pid": %s, "root": "%s"}' "$holder" "$WORK/busy" > "$USHARE/active/$holder.json"
sleep 1; reset_check
out=$(cd "$WORK" && uo lead plan 2>&1)
check "a run going anywhere on the machine: not installed, and the plan still starts" 'grep -q "Not installed now: a run is going ($WORK/busy)" <<<"$out" && grep -q "lead playbook: plan" <<<"$out" && [ "$(cat "$USHARE/current/VERSION")" = "$V" ]'
kill "$holder" 2>/dev/null; wait "$holder" 2>/dev/null
mkdir -p "$WORK/pinned" && echo "v$V" > "$WORK/pinned/.orch-version"
out=$(cd "$WORK/pinned" && uo lead plan 2>&1)
check "a repo pinned with .orch-version is left alone" 'grep -q "this repo pins its version in .orch-version" <<<"$out" && [ "$(cat "$USHARE/current/VERSION")" = "$V" ]'
echo "v$NMAJ" > "$WORK/usrc/latest"; reset_check
out=$(cd "$WORK" && uo lead plan 2>&1)
check "a major version is not installed by itself" 'grep -q "herdr-orchestra $NMAJ is out (you have $V). It is a major version" <<<"$out" && grep -q "lead playbook: plan" <<<"$out" && [ "$(cat "$USHARE/current/VERSION")" = "$V" ]'
mkdir -p "$WORK/usrc/v$N3"; printf '#!/usr/bin/env bash\necho "download cut" >&2; exit 1\n' > "$WORK/usrc/v$N3/install.sh"
echo "v$N3" > "$WORK/usrc/latest"; reset_check
out=$(cd "$WORK" && uo lead plan 2>&1)
check "a failed update keeps the old version, warns once, and the plan still starts" 'grep -q "WARN auto-update to $N3 failed, $V is still active" <<<"$out" && grep -q "download cut" <<<"$out" && grep -q "lead playbook: plan" <<<"$out" && [ "$(uo version | head -1)" = "herdr-orchestra $V" ] && grep -q "FAILED" "$USHARE/update.log"'
out=$(cd "$WORK" && uo lead plan 2>&1)
check "…and it is not tried again on every plan that day" 'grep -q "Auto-update failed earlier today" <<<"$out" && ! grep -q "^WARN" <<<"$out"'
# a run started on the old version...
(cd "$WORK/urepo" && HOME="$UH" ORCH_SHARE="$USHARE" "$UO" sync >/dev/null 2>&1 && HOME="$UH" ORCH_SHARE="$USHARE" "$UO" start > "$WORK/urepo-start.log" 2>&1)
mkrel "$N2"; echo "v$N2" > "$WORK/usrc/latest"; reset_check
out=$(cd "$WORK" && uo lead plan 2>&1)
check "auto-update installs the new version when a plan starts" 'grep -q "^UPDATED herdr-orchestra $V -> $N2 (auto-update" <<<"$out" && grep -q "  - A thing new in $N2" <<<"$out" && [ "$(cat "$USHARE/current/VERSION")" = "$N2" ]'
check "…and that plan already runs on the new version" 'grep -q "herdr-orchestra $N2 — lead playbook: plan" <<<"$out" && [ "$(grep -c "lead playbook: plan" <<<"$out")" -eq 1 ]'
out=$(cd "$WORK" && uo lead plan 2>&1)
check "the next plan has nothing to install" '! grep -q "^UPDATED\|^WARN\|^herdr-orchestra .* is out" <<<"$out" && grep -q "herdr-orchestra $N2 — lead playbook: plan" <<<"$out"'
# ...finishes on the new one
export FH="$WORK/ufh"; mkdir -p "$FH"; echo "$WORK/urepo-wt/claude-1" > "$FH/claude-1.dir"
(cd "$WORK/urepo" && HOME="$UH" ORCH_SHARE="$USHARE" ORCH_BIN="$UO" timeout 120 "$UO" autopilot > "$WORK/urepo.log" 2>&1); code=$?
check "a run started on the old version finishes on the new one" '[ $code -eq 0 ] && grep -q "ALL_DONE" "$WORK/urepo.log" && (cd "$WORK/urepo" && HOME="$UH" ORCH_SHARE="$USHARE" "$UO" status | qgrep -q "M6 .*merged")'
check "the event manager signs out of the active list when it stops" '[ -z "$(ls "$USHARE/active" 2>/dev/null)" ]'
HOME="$UH" PATH="$UPATH" bash "$ROOT/install.sh" --uninstall >/dev/null 2>&1
check "uninstall removes the settings too" '[ ! -e "$USHARE" ]'
check "README, usage and the plan playbook explain updating" 'grep -q "orch update" "$ROOT/README.md" && grep -q "orch config auto-update off" "$ROOT/README.md" && "$ORCH" 2>&1 | qgrep -q "update \[--check\]" && grep -q "orch update" "$ROOT/playbooks/plan.md"'

echo "43. a criterion the developer approved deferring costs no fix rounds and no escalation"
newrepo df; echo "$APP" > "$FH/lead.dir"
echo "Build the rest; defer the watch sync until the API exists" > "$FH/lead-answer"; echo AC2 > "$FH/lead-defer"
DPLAN='# Plan: t\nBranch: feature/df\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet), codex-1 (codex: gpt-6-luna@high)\nReviewer: reviewer (agy)\n\n## [x] M21: Watch\nDepends on: none\nTier: small\nModel why: small.\nReview: yes\nAcceptance criteria:\n- the watch shows the steps\n- the watch syncs with the phone API\nOpen questions:\n- none\n'
printf "$DPLAN" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" dispatch M21 >/dev/null
timeout 180 "$ORCH" autopilot > "$WORK/df.log" 2>&1; code=$?
check "the coder asked, the lead answered with --defer, and M21 landed (exit 0)" '[ $code -eq 0 ] && [ "$(status_of M21)" = merged ] && grep -q "^DEFERRED M21 AC2" "$FH/lead-events.log"'
check "the deferred AC2 reported met:false started no fix round" '! ls "$APP"/../app-wt/*/.orch-task/M21/criteria-fix-* >/dev/null 2>&1 && ! grep -q "M21: the coder reports .* not met -> fix round" "$WORK/df.log" && grep -q "M21: AC2 not met, deferred with the developer.s approval -> no fix round" "$WORK/df.log" && [ "$(python3 -c "import json;print(json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M21\"][\"fix\"])")" = 0 ]'
check "…and no escalation to a stronger model" '! grep -q "M21: .*gets one fresh round" "$WORK/df.log" && python3 -c "import json,sys;sys.exit(bool(json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M21\"].get(\"escalated\")))"'
check "the reviewer was told about the deferral, and its AC2 met:false was not a blocker" 'grep -q "DEFERRED by the developer .*AC2 \"the watch syncs with the phone API\"" .orchestrate/review/M21/review-task-1.md && [ "$(python3 -c "import json;print(json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M21\"][\"review_round\"])")" = 1 ]'
check "task.json and plan.md keep the approval and the reason" 'python3 -c "
import json; c=json.load(open(\"$APP/../app-wt/codex-1/.orch-task/M21/task.json\"))[\"acceptance_criteria\"]
assert \"deferred\" not in c[0] and c[1][\"deferred\"][\"approved_by\"] == \"developer\" and \"API exists\" in c[1][\"deferred\"][\"reason\"], c" && grep -q "^- Deferred with the developer.s approval (NOT built in this milestone, a follow-up): AC2" .orchestrate/plan.md'
check "the summary says AC2 was NOT done and names a follow-up" 'grep -q "^## Deferred: not done, follow-ups" .orchestrate/summary.md && grep -q "^- M21 AC2 \"the watch syncs with the phone API\": NOT done. Approved by the developer: Build the rest; defer the watch sync until the API exists. Follow-up:" .orchestrate/summary.md && grep -q "AC2 the watch syncs with the phone API — DEFERRED, NOT done" .orchestrate/summary.md'
check "the log says how long the lead took to read its events, and dispatch to start" 'grep -q "picked up its events (read [0-9]*s after the first wake-up, [0-9]*s after the oldest event" "$WORK/df.log" && grep -q "M21 -> codex-1 ([0-9]*s after the lead.s dispatch or answer)" "$WORK/df.log" && grep -q "woke the lead (lead): .*oldest event [0-9]*s old" "$WORK/df.log"'
# without a deferral, an honest met:false still gets its fix rounds (nothing else changed)
newrepo dg; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
{ printf '%b' "$P1"; printf '## [x] M22: V\nDepends on: none\nAcceptance criteria:\n- v syncs\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/dg.log" 2>&1
check "with no deferral, met:false still goes to fix rounds and then fails" 'grep -q "M22: the coder reports AC1 not met -> fix round" "$WORK/dg.log" && [ "$(status_of M22)" = failed ]'
check "the criteria-fix job says to ask instead of retrying what can't be met" 'grep -q "set status .question., say which criterion and why" "$APP/../app-wt/claude-1/.orch-task/M22/criteria-fix-1.md"'
out=$("$ORCH" defer M22 AC9 "x" 2>&1); code=$?
check "defer refuses a criterion the milestone does not have" '[ $code -eq 2 ] && grep -q "has no acceptance criterion .AC9." <<<"$out"'
out=$("$ORCH" defer M22 ac1 "the sync API ships next quarter" 2>&1); code=$?
check "defer on a failed milestone records it and says to dispatch" '[ $code -eq 0 ] && grep -q "^DEFERRED M22 AC1" <<<"$out" && grep -q "orch dispatch M22" <<<"$out" && python3 -c "import json,sys;d=json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M22\"][\"deferred\"];sys.exit(d[\"AC1\"][\"reason\"]!=\"the sync API ships next quarter\")"'
check "the deferral survives orch sync" '"$ORCH" sync >/dev/null 2>&1; python3 -c "import json,sys;sys.exit(\"AC1\" not in json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M22\"].get(\"deferred\",{}))"'
"$ORCH" set M22 pending >/dev/null 2>&1
timeout 120 "$ORCH" autopilot > "$WORK/dg2.log" 2>&1; code=$?
check "sent on again, the same honest result lands with no more fix rounds" '[ $code -eq 0 ] && [ "$(status_of M22)" = merged ] && grep -q "M22: AC1 not met, deferred" "$WORK/dg2.log" && ! grep -q "M22: the coder reports" "$WORK/dg2.log"'
out=$("$ORCH" defer M22 AC1 "x" 2>&1); code=$?
check "defer refuses a milestone that already landed" '[ $code -eq 2 ] && grep -q "is merged" <<<"$out"'
check "usage and the run playbook explain defer" '"$ORCH" 2>&1 | qgrep -q "defer <Mn> <AC2,AC3> <reason>" && grep -q "orch defer" "$ROOT/playbooks/run.md" && grep -q -- "--defer" "$ROOT/playbooks/run.md"'

echo "44. the lead is named automatically, or the run refuses to start without it (bug: lead never named, never woken)"
LNPLAN='# Plan: t\nBranch: feature/ln\nCheck command: true\nIsolation: worktree\nLead: lead (claude: sonnet)\nWorkers: claude-1 (claude: sonnet)\nReviewer: none (developer: test)\n\n## [x] M1: e\nDepends on: none\nOpen questions:\n- none\n'
newrepo ln; printf "$LNPLAN" > .orchestrate/plan.md; touch "$FH/lead.missing"
"$ORCH" sync >/dev/null
out=$(env -u HERDR_PANE_ID "$ORCH" dispatch M1 2>&1); code=$?
check "dispatch refuses when herdr has no agent named lead, with the exact rename command" '[ $code -eq 2 ] && grep -q "NO LEAD: the lead .lead. can.t be woken (herdr has no agent with this name)" <<<"$out" && grep -q "herdr agent rename w1:p1 lead .*FOCUSED pane" <<<"$out" && grep -q "Lead mode: off" <<<"$out"'
check "…and changed nothing: M1 is not dispatched" 'python3 -c "import json,sys;sys.exit(bool(json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M1\"].get(\"go\")))"'
out=$(env -u HERDR_PANE_ID "$ORCH" start 2>&1); code=$?
check "orch start refuses too, before it makes the branch" '[ $code -eq 2 ] && grep -q "orch start was refused" <<<"$out" && ! git rev-parse -q --verify feature/ln >/dev/null'
check "orch status shows LEAD NOT FOUND with the fix" '"$ORCH" status | qgrep -q "^!! LEAD NOT FOUND: .*herdr agent rename <its pane id> lead" && "$ORCH" status | qgrep -q "lead lead: .*!! LEAD NOT FOUND"'
echo "$APP" > "$FH/pane-w1:p9.cwd"; echo claude > "$FH/pane-w1:p9.cmd"        # the lead's own pane, an agent runs in it
out=$(HERDR_PANE_ID=w1:p9 "$ORCH" start 2>&1); code=$?
check "run from the lead's own pane, orch start names it lead and goes on" '[ $code -eq 0 ] && grep -q "^NAMED   this pane (w1:p9) is now .lead." <<<"$out" && grep -q "^rename w1:p9 lead" "$FH/team.log" && grep -q "^LEAD lead kind=claude herdr=found" <<<"$out" && git rev-parse -q --verify feature/ln >/dev/null'
check "status no longer warns" '! "$ORCH" status | qgrep -q "LEAD NOT FOUND"'
out=$(HERDR_PANE_ID=w1:p9 "$ORCH" dispatch M1 2>&1); code=$?
check "once named, dispatch goes ahead without renaming again" '[ $code -eq 0 ] && grep -q "^DISPATCH M1" <<<"$out" && [ "$(grep -c "^rename w1:p9 lead" "$FH/team.log")" -eq 1 ]'
rm -f "$FH/lead.paneid"; touch "$FH/lead.missing"; echo "$APP" > "$FH/pane-w1:p8.cwd"   # a plain shell pane: no agent
out=$(HERDR_PANE_ID=w1:p8 "$ORCH" dispatch M1 2>&1); code=$?
check "a pane with no agent in it is not named lead: refused, with herdr's reason" '[ $code -eq 2 ] && grep -q "herdr agent rename w1:p8 lead. failed: no agent detected" <<<"$out" && grep -q "name your own pane, then run it again:  herdr agent rename w1:p8 lead$" <<<"$out"'
echo w1:p5 > "$FH/claude-1.paneid"; echo claude > "$FH/pane-w1:p5.cmd"; echo "$APP" > "$FH/pane-w1:p5.cwd"
out=$(HERDR_PANE_ID=w1:p5 "$ORCH" dispatch M1 2>&1); code=$?
check "a coder's pane is never renamed to lead" '[ $code -eq 2 ] && grep -q "this pane (w1:p5) is claude-1, not the lead" <<<"$out" && ! grep -q "^rename w1:p5" "$FH/team.log"'
rm -f "$FH/claude-1.paneid"
# orch lead plan / run name the pane they run in, from the plan's Lead line; a wake-up's --section does not
newrepo lp; printf "${LNPLAN/Lead: lead/Lead: boss}" > .orchestrate/plan.md; touch "$FH/boss.missing"
echo "$APP" > "$FH/pane-w1:p9.cwd"; echo claude > "$FH/pane-w1:p9.cmd"
out=$(HERDR_PANE_ID=w1:p9 "$ORCH" lead plan 2>&1)
check "orch lead plan names its own pane with the plan's lead name" 'grep -q "^NAMED   this pane (w1:p9) is now .boss." <<<"$out" && grep -q "^rename w1:p9 boss" "$FH/team.log" && grep -q "You are the LEAD" <<<"$out"'
out=$(HERDR_PANE_ID=w1:p9 "$ORCH" lead run 2>&1)
check "orch lead run sees it is named already" 'grep -q "^LEAD    this pane (w1:p9) is .boss." <<<"$out" && [ "$(grep -c "^rename" "$FH/team.log")" -eq 1 ]'
HERDR_PANE_ID=w1:p9 "$ORCH" lead run --section FAILED >/dev/null 2>&1; HERDR_PANE_ID=w1:p9 "$ORCH" lead plan quick >/dev/null 2>&1
check "a wake-up's playbook section and the plan parts ask herdr nothing" '[ "$(grep -c "^rename" "$FH/team.log")" -eq 1 ]'
echo w1:p4 > "$FH/boss.paneid"
out=$(HERDR_PANE_ID=w1:p9 "$ORCH" lead plan 2>&1)
check "the name is never taken from another pane that runs an agent" 'grep -q "pane w1:p4 already has the name .boss. and runs an agent" <<<"$out" && [ "$(grep -c "^rename" "$FH/team.log")" -eq 1 ]'
rm -f "$FH/lead.missing"
out=$(HERDR_PANE_ID=w1:p9 "$ORCH" lead whoami 2>&1)
check "orch lead whoami keeps the plan's lead name (boss), never renames the pane to lead" 'grep -q "pane w1:p4 already has the name .boss." <<<"$out" && grep -q "Name it:  herdr agent rename .* boss$" <<<"$out" && ! grep -q "rename w1:p9 lead$" "$FH/team.log"'
# a run that starts without its lead (the developer ran `orch autopilot` by hand) says so at once and at the end
newrepo lnv; echo "$APP" > "$FH/lead.dir"; touch "$FH/lead.missing"; printf "$LNPLAN" > .orchestrate/plan.md
ORCH_LEAD_WAIT_MIN=0 timeout 120 "$ORCH" autopilot > "$WORK/lnv.log" 2>&1; code=$?
check "the event manager warns at its start that the lead can't be woken" '[ $code -eq 0 ] && grep -q "!! LEAD NOT FOUND: the lead (lead) can.t be woken (herdr has no agent with this name)" "$WORK/lnv.log"'
check "ALL_DONE says loudly the lead was never woken" 'grep -q "ALL_DONE, but the lead (lead) was NEVER WOKEN" "$WORK/lnv.log"'
check "the last line no longer reads like a normal finish: the lead was never woken" 'tail -1 .orchestrate/autopilot.log | qgrep -q "STOPPED: the event manager finished the run (exit 0) — but the lead .lead. was never woken (herdr has no agent with this name): [0-9] event(s) wait for it (.*ALL_DONE"'
rm -f "$FH/lead.missing"

echo "45. faster handoffs: checks in the background, no double check, early review, auto dispatch, wait times"
BGPLAN='# Plan: t\nBranch: feature/bg\nCheck command: sleep 3\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: reviewer (agy)\n\n## [x] M5: e\nDepends on: none\nReview: yes\nOpen questions:\n- none\n\n## [x] M6: g\nDepends on: none\nReview: yes\nOpen questions:\n- none\n'
newrepo bgc; printf "$BGPLAN" > .orchestrate/plan.md
( for _ in $(seq 1 40); do "$ORCH" status 2>/dev/null | grep "check running" >> "$WORK/bgc-status.txt"; sleep 0.5; done ) &
spy=$!
timeout 180 "$ORCH" autopilot > "$WORK/bgc.log" 2>&1; code=$?; kill $spy 2>/dev/null; wait $spy 2>/dev/null
L=.orchestrate/autopilot.log
task_is(){ python3 -c "import json,sys; t=json.load(open('.orchestrate/state.json'))['tasks']['$1']; sys.exit(0 if ($2) else 1)"; }
line(){ grep -n "$1" $L | head -1 | cut -d: -f1; }
check "both land; the run ends normally" '[ $code -eq 0 ] && [ "$(status_of M5)$(status_of M6)" = mergedmerged ]'
check "the manager keeps going while a check runs: both reviews come back before M5's 3-second check ends" '[ "$(line "M6 reviewed")" -lt "$(line "M5 check passed")" ]'
check "early review: the review is sent alongside the check" 'grep -q "SENT review M5 -> reviewer (round 1) (alongside its check: .Early review: on.)" $L'
check "one check at a time by default: M6 waits for the check of M5, and the log says so" 'grep -q "M6 waited 0m0[0-9]s for M5.s check" $L'
check "orch status shows a running check" 'grep -q "M5 .*\[check running [0-9]m[0-9]*s in its folder\]" "$WORK/bgc-status.txt"'
check "the first milestone to land is not checked twice (nothing else landed)" 'grep -q "^.*SKIPPED_CHECK M5: the branch gets exactly the files whose check passed" $L && ! task_is M5 "any(c[\"where\"] == \"branch\" for c in t[\"checks\"])"'
check "the second one is checked again on the branch, because M5 landed in between" '! grep -q "SKIPPED_CHECK M6" $L && task_is M6 "any(c[\"where\"] == \"branch\" and c[\"ok\"] for c in t[\"checks\"])"'
check "the summary has a Waiting table with the wait of M6" 'grep -q "^## Waiting: time milestones sat still" .orchestrate/summary.md && grep -q "^| M6 | a free check slot 0m0[0-9]s |" .orchestrate/summary.md'
newrepo pch; printf "${BGPLAN/Max parallel: 2/Max parallel: 2\\nParallel checks: 2}" > .orchestrate/plan.md
timeout 180 "$ORCH" autopilot > "$WORK/pch.log" 2>&1; code=$?
check "Parallel checks: 2 runs both checks at once: nobody waits for a check" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ] && ! grep -q "waited .* check" .orchestrate/autopilot.log'
newrepo ero; printf "${BGPLAN/Max parallel: 2/Max parallel: 2\\nEarly review: off}" > .orchestrate/plan.md
timeout 180 "$ORCH" autopilot > "$WORK/ero.log" 2>&1; code=$?; L=.orchestrate/autopilot.log
check "Early review: off sends the review only after the check passed" '[ $code -eq 0 ] && [ "$(status_of M5)" = merged ] && [ "$(line "M5 check passed")" -lt "$(line "SENT review M5")" ] && ! grep -q "alongside its check" $L'
newrepo erf
printf '# Plan: t\nBranch: feature/erf\nCheck command: sleep 1; ! grep -qx b b.txt\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M2: Endpoint\nDepends on: none\nReview: yes\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 180 "$ORCH" autopilot > "$WORK/erf.log" 2>&1; code=$?; L=.orchestrate/autopilot.log; F="$APP/../app-wt/claude-1/.orch-task/M2"
check "a failed check and a review blocker on the same version make ONE fix round" '[ $code -eq 0 ] && [ "$(status_of M2)" = merged ] && grep -q "M2 checks failed -> fix round 1 (with the reviewer.s 1 blocker(s))" $L && [ ! -e "$F/review-fix-1.md" ] && [ ! -e "$F/fix-2.md" ]'
check "that fix job names both the check and the blocker" 'grep -q "^# Checks failing for M2" "$F/fix-1.md" && grep -q "BLOCKER: b.txt:1 — b.txt must say validated" "$F/fix-1.md"'
check "the review of the failing version does not count against the review cap" 'task_is M2 "t.get(\"review_base\", 0) == 1"'
newrepo adp; echo "$APP" > "$FH/lead.dir"
printf '# Plan: t\nBranch: feature/ad\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet), codex-1 (codex: gpt-6-luna@high)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n\n## [x] M6: g\nDepends on: M5 (needs e)\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 180 "$ORCH" autopilot > "$WORK/adp.log" 2>&1; code=$?; L=.orchestrate/autopilot.log
check "auto dispatch: M6 starts as soon as M5 lands, without waiting for the lead" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ] && grep -q "M6: M5 landed, so it starts now (auto dispatch); the lead is told" $L && ! grep -q "orch dispatch M6" "$FH/lead-events.log"'
check "the lead is told with AUTO-DISPATCHED and the reason" 'grep -q "AUTO-DISPATCHED M6 \"g\": started by the event manager as soon as M5 landed (.Auto dispatch: on. in plan.md)" "$FH/lead-events.log"'
check "the first milestone still waits for the lead's go" 'grep -q "waiting for the lead: dispatch M5" $L && grep -q "M5 -> claude-1 .*it waited [0-9]m[0-9]*s for the lead.s dispatch" $L'

echo "46. plain words: the plan as cards, a SAY line per event, the run diary"
newrepo pw; echo "$APP" > "$FH/lead.dir"; echo "INR only" > "$FH/lead-answer"
printf '# Plan: Totals\nBranch: feature/pw\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nEstimate: 1h10m\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet), codex-1 (codex: gpt-6-luna@high)\nReviewer: reviewer (agy)\n\n## [x] M5: e\nDepends on: none\nWhy separate: the totals build on it\nPlain: the page that lists every expense\nReview: yes\nEstimate: 30m\nOpen questions:\n- none\n\n## [x] M4: Totals\nDepends on: M5 (needs the expense list)\nWhy separate: needs the list first\nEstimate: 40m\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1; out=$("$ORCH" plan show 2>&1)
check "orch plan show: one card per milestone, in the plan's plain words" 'grep -q "^PLAN in plain words: Totals — 2 milestone(s) on feature/pw, about 1h10m in all" <<<"$out" && grep -q "^M5 e — the page that lists every expense$" <<<"$out" && grep -q "^   Why its own step: the totals build on it" <<<"$out"'
check "each card says what it waits for and why, who builds it on which model, how long, and the review" 'grep -q "^   Waits for: nothing, it can start first" <<<"$out" && grep -q "^   Waits for: M5 (needs the expense list)" <<<"$out" && grep -q "^   Built by: claude-1 (sonnet) or codex-1 (gpt-6-luna@high) · about 30m · reviewed by reviewer" <<<"$out"'
check "the order is spelled out" 'grep -q "^  1. M5$" <<<"$out" && grep -q "^  2. M4 (after M5)$" <<<"$out"'
check "a milestone with no Plain: line is named, with the fix" 'grep -q "^WARN no .Plain:. line for M4" <<<"$out"'
timeout 180 "$ORCH" autopilot > "$WORK/pw.log" 2>&1 & ap=$!
sleep 3; out=$("$ORCH" plan show 2>&1); code=$?; sout=$("$ORCH" story 2>&1); scode=$?
wait $ap; code_ap=$?
check "plan show and story work while the event manager runs" '[ $code -eq 0 ] && [ $scode -eq 0 ] && grep -q "^PLAN in plain words" <<<"$out" && grep -q "^RUN DIARY" <<<"$sout"'
check "the run still lands everything" '[ $code_ap -eq 0 ] && [ "$(status_of M5)$(status_of M4)" = mergedmerged ]'
E="$FH/lead-events.log"
check "Plain: is for the developer: it is not in the coder's task file" 'f=$(ls "$APP"/../app-wt/*/.orch-task/M5/task.md | head -1); [ -n "$f" ] && grep -q "^# " "$f" && ! grep -q "Plain:\|lists every expense" "$f"'
check "every event in orch events has a SAY line in plain words" 'grep -q "^    SAY: Ready to start: M5 (e)\.$" "$E" && grep -q "^    SAY: M5 (e) is done: its check passed and the reviewer approved it, and it is on feature/pw\.$" "$E" && grep -q "^    SAY: M4 (Totals) has started by itself, because M5 landed\.$" "$E" && grep -q "^    SAY: M4 (Totals) is paused: the coder asks: which currency should totals use, INR or multi?$" "$E" && grep -q "^    SAY: Every milestone is done: final check PASS on feature/pw\.$" "$E"'
check "each wake-up tells the lead to say them before it stops" '[ "$(grep -c "^BEFORE YOU STOP, tell the developer in your chat, one short line per event" "$E")" -eq "$(grep -c "^EVENTS for the lead" "$E")" ] && grep -q "^7\. \*\*Never end a wake-up silently\.\*\*" "$E"'
out=$("$ORCH" story 2>&1)
check "orch story: what happened and what the lead did, in time order" 'grep -q "what happened: Ready to start: M5 (e)\." <<<"$out" && grep -q "the lead did: M5 (e) was sent to start$" <<<"$out" && grep -qE "the lead did: M4 \(Totals\) got the answer \"INR only\" and goes back to (claude-1|codex-1)" <<<"$out" && [ "$(grep -n "is paused" <<<"$out" | cut -d: -f1)" -lt "$(grep -n "got the answer" <<<"$out" | cut -d: -f1)" ]'
"$ORCH" sync >/dev/null 2>&1
check "orch sync keeps the diary (the plan is synced again after every answer)" '"$ORCH" story | qgrep -q "the lead did: M5 (e) was sent to start$"'
check "the diary is saved in .orchestrate/story.md" 'grep -q "^# Run diary: Totals (feature/pw)" .orchestrate/story.md && grep -q "^- .*what happened: Every milestone is done" .orchestrate/story.md'
check "the summary has one line per milestone with its Plain: words, for the lead to say at ALL_DONE" 'grep -q "^- M5 e: the page that lists every expense" .orchestrate/summary.md && grep -q "^- M4 Totals" .orchestrate/summary.md'
check "the ALL_DONE step tells the lead to say those lines in its chat" '"$ORCH" lead run --section ALL_DONE | qgrep -q "then the lines under \"Tasks\" in summary.md, word for word"'
out=$("$ORCH" plan show 2>&1)
check "after the run, the cards say each milestone is done" '[ "$(grep -c "^   Now: done, on the branch$" <<<"$out")" -eq 2 ]'
"$ORCH" fix M5 "the list shows newest first" >/dev/null 2>&1
check "orch fix is in the diary too" '"$ORCH" story | qgrep -q "the lead did: M6 added: a follow-up to M5 (\"the list shows newest first\")"'
pkill -f -- "$APP" 2>/dev/null; sleep 1

echo "47. the run's PR carries no AI tool's credit"
newrepo prc
printf '# Plan: t\nBranch: feature/prc\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/prc.log" 2>&1; code=$?
check "orch's own commits credit nobody but the developer" '[ $code -eq 0 ] && [ "$(status_of M5)" = merged ] && ! git log main..feature/prc --format="%an%n%B" | qgrep -qi "claude\|co-authored-by\|generated with"'
printf '\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n🤖 Generated with [Claude Code](https://claude.com/claude-code)\nhttps://claude.ai/code/session_01XYZ\nCo-authored-by: Jane <1+jane@users.noreply.github.com>\n' >> .orchestrate/summary.md
echo x > by-agent.txt; git add by-agent.txt
git -c user.name=Claude -c user.email=noreply@anthropic.com commit -qm "chore: by an agent" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
git init -q --bare "$WORK/prc-remote.git"; git remote add origin https://github.com/acme/app.git
git config url."$WORK/prc-remote.git".pushInsteadOf https://github.com/acme/app.git
mkdir -p "$WORK/ghbin"; printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$@" > "%s/gh-args.txt"\nwhile [ $# -gt 0 ]; do [ "$1" = --body-file ] && cp "$2" "%s/gh-body.txt"; shift; done\necho https://github.com/acme/app/pull/7\n' "$WORK" "$WORK" > "$WORK/ghbin/gh"; chmod +x "$WORK/ghbin/gh"
out=$(PATH="$WORK/ghbin:$PATH" "$ORCH" finish 2>&1); code=$?
check "finish opens the PR with gh, from .orchestrate/pr-body.md" '[ $code -eq 0 ] && grep -q "^PR https://github.com/acme/app/pull/7" <<<"$out" && grep -qx -- "--body-file" "$WORK/gh-args.txt" && grep -q "pr-body.md" "$WORK/gh-args.txt"'
check "the PR text is the summary without AI credit lines; a person's co-author stays" 'grep -q "Final check on the branch" "$WORK/gh-body.txt" && ! grep -qi "noreply@anthropic\|generated with\|claude.ai/code/session" "$WORK/gh-body.txt" && grep -q "Co-authored-by: Jane" "$WORK/gh-body.txt"'
check "the summary itself is left as written (finish moved the run to .orchestrate/drafts/)" 'grep -q "Generated with \[Claude Code\]" .orchestrate/drafts/*/summary.md'
check "a commit an agent made with its own credit is named, and only that one" 'grep -q "^WARN 1 commit(s) on feature/prc credit an AI tool" <<<"$out" && grep -q "chore: by an agent" <<<"$out"'
git remote remove origin; git init -q --bare "$WORK/prc-remote2.git"; git remote add origin "$WORK/prc-remote2.git"
out=$("$ORCH" finish 2>&1)
check "without gh, finish names the title and the PR text to use, and says to add no credit line" 'grep -q "^OPEN A PR from feature/prc into main — title: .t., text: .orchestrate/pr-body.md (use them as they are: add no \"Generated with\" or Co-Authored-By line)" <<<"$out"'

echo "48. Pi: panes stays the default and unchanged; subagent mode runs in one Pi window"
newrepo pim
printf '# Plan: t\nBranch: feature/pim\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
check "no config: the mode is panes (default)" '[ "$("$ORCH" mode)" = "mode: panes (this repo'"'"'s run)" ] && (cd "$WORK" && [ "$("$ORCH" mode)" = "mode: panes (default)" ])'
check "a run synced with no config is recorded as panes" '[ "$(python3 -c "import json;print(json.load(open(\".orchestrate/state.json\"))[\"orch_mode\"])")" = panes ]'
python3 -c "import json;p='.orchestrate/state.json';d=json.load(open(p));d.pop('orch_mode');json.dump(d,open(p,'w'))"
check "a run from before 6.2.0 (no orch_mode) is a panes run" '[ "$("$ORCH" mode)" = "mode: panes (this repo'"'"'s run)" ]'
out=$("$ORCH" lead run 2>&1)
check "panes: orch lead run prints the same run playbook as before" 'grep -q "lead playbook: run$" <<<"$out" && grep -qF "$(head -1 "$ROOT/playbooks/run.md")" <<<"$out" && ! grep -q "subagent" <<<"$out"'
out=$("$ORCH" lead plan 2>&1)
check "panes: orch lead plan has no subagent note" '! grep -q "SUBAGENT MODE" <<<"$out"'
out=$("$ORCH" setup 2>&1)
check "orch setup in panes mode changes nothing" 'grep -q "^mode panes: nothing to set up here" <<<"$out" && [ ! -e "$ORCH_CONFIG_FILE" ] && [ ! -e "$PI_CODING_AGENT_DIR" ]'
check "orch setup refuses an unknown mode" '! "$ORCH" setup --mode tabs >/dev/null 2>&1 && ! "$ORCH" mode tabs >/dev/null 2>&1'
mkdir -p "$WORK/pibin"; printf '#!/usr/bin/env bash\necho "$*" >> "%s/pi.log"\n[ "$1" = list ] && cat "%s/pi.list" 2>/dev/null\n[ "$1" = install ] && echo "$2" >> "%s/pi.list"\nexit 0\n' "$WORK/pibin" "$WORK/pibin" "$WORK/pibin" > "$WORK/pibin/pi"; chmod +x "$WORK/pibin/pi"
mkdir -p "$WORK/config"; printf '{"subagent": {"coder": {"model": "anthropic/claude-sonnet-4-5", "thinking": "medium", "max_turns": 80}}}\n' > "$ORCH_CONFIG_FILE"
out=$(cd "$WORK" && "$ORCH" setup --mode subagent 2>&1); code=$?
check "setup --mode subagent saves it for Pi only and keeps the rest of the config" '[ $code -eq 0 ] && python3 -c "import json,sys;d=json.load(open(sys.argv[1]));assert d[\"modes\"]=={\"pi\":\"subagent\"} and \"mode\" not in d and d[\"subagent\"][\"coder\"][\"thinking\"]==\"medium\"" "$ORCH_CONFIG_FILE"'
check "it writes coder.md with the config model, and reviewer.md that cannot edit" 'grep -qx "model: anthropic/claude-sonnet-4-5" "$PI_CODING_AGENT_DIR/agents/coder.md" && grep -qx "thinking: medium" "$PI_CODING_AGENT_DIR/agents/coder.md" && grep -qx "name: reviewer" "$PI_CODING_AGENT_DIR/agents/reviewer.md" && grep -qx "tools: read, bash, grep, find, ls" "$PI_CODING_AGENT_DIR/agents/reviewer.md" && ! grep -q "^model:" "$PI_CODING_AGENT_DIR/agents/reviewer.md"'
check "the reviewer subagent checks secrets, authorization and input validation" 'grep -q "Security, check all three every time; each problem is a BLOCKER" "$PI_CODING_AGENT_DIR/agents/reviewer.md" && grep -q "^  - authorization:" "$PI_CODING_AGENT_DIR/agents/reviewer.md" && grep -q "^  - input validation:" "$PI_CODING_AGENT_DIR/agents/reviewer.md" && grep -q "^  - secrets:" "$PI_CODING_AGENT_DIR/agents/reviewer.md"'
check "both agents say they are only for orch runs; the reviewer denies edit and write; max_turns only where set" 'grep -q "^description: Only for a herdr-orchestra run" "$PI_CODING_AGENT_DIR/agents/coder.md" && grep -q "^description: Only for a herdr-orchestra run" "$PI_CODING_AGENT_DIR/agents/reviewer.md" && grep -qx "disallowed_tools: edit, write" "$PI_CODING_AGENT_DIR/agents/reviewer.md" && grep -qx "max_turns: 80" "$PI_CODING_AGENT_DIR/agents/coder.md" && ! grep -q "^max_turns" "$PI_CODING_AGENT_DIR/agents/reviewer.md"'
check "it installs pi-subagents with pi, once" 'grep -qx "install npm:@tintinweb/pi-subagents" "$WORK/pibin/pi.log" && (cd "$WORK" && "$ORCH" setup --mode subagent | qgrep -q "^ok      npm:@tintinweb/pi-subagents is installed") && [ "$(grep -c "^install" "$WORK/pibin/pi.log")" -eq 1 ]'
printf -- '---\nname: coder\n---\nmy own coder\n' > "$PI_CODING_AGENT_DIR/agents/coder.md"
check "a coder.md the developer wrote is never overwritten" '(cd "$WORK" && "$ORCH" setup | qgrep -q "^KEPT .*coder.md: you edited it") && grep -qx "my own coder" "$PI_CODING_AGENT_DIR/agents/coder.md"'
rm "$PI_CODING_AGENT_DIR/agents/coder.md"
printf '{"mode": "subagent", "subagent": {"reviewer": {"model": "claude-fable-5"}}}\n' > "$ORCH_CONFIG_FILE"
out=$(cd "$WORK" && "$ORCH" setup 2>&1); code=$?
check "a model the policy denies is refused for a subagent" '[ $code -ne 0 ] && grep -q "^REFUSED reviewer" <<<"$out" && [ -e "$PI_CODING_AGENT_DIR/agents/coder.md" ]'
printf '{"mode": "subagent"}\n' > "$ORCH_CONFIG_FILE"
# bug (6.13.0): that machine-wide "mode" gave every lead (Antigravity, Claude Code, Codex) Pi's subagent steps
out=$(cd "$WORK" && AI_AGENT=antigravity "$ORCH" lead plan 2>&1)
check "an old config's \"mode\": \"subagent\" no longer reaches another agent: Antigravity plans in panes mode" '! grep -q "SUBAGENT MODE" <<<"$out" && grep -q "## 1. Preflight" <<<"$out"'
out=$(cd "$WORK" && CLAUDECODE=1 "$ORCH" lead plan 2>&1)
check "…nor Claude Code (found from CLAUDECODE)" '! grep -q "SUBAGENT MODE" <<<"$out"'
out=$(cd "$WORK" && CODEX_SANDBOX=seatbelt "$ORCH" lead plan 2>&1)
check "…nor Codex (found from CODEX_*)" '! grep -q "SUBAGENT MODE" <<<"$out"'
out=$(cd "$WORK" && "$ORCH" lead plan 2>&1)
check "…nor an agent orch cannot tell" '! grep -q "SUBAGENT MODE" <<<"$out"'
out=$(cd "$WORK" && PI_CODING_AGENT=true "$ORCH" lead plan 2>&1)
check "…but Pi still gets it (the old setting is read as Pi's)" 'grep -q "^SUBAGENT MODE" <<<"$out"'
check "orch mode: another agent sees panes, and Pi's saved mode and the old setting are named" '[ "$(cd "$WORK" && AI_AGENT=agy "$ORCH" mode | head -1)" = "mode: panes (agy: subagent mode is only for Pi)" ] && (cd "$WORK" && AI_AGENT=agy "$ORCH" mode | grep -q "^saved per agent: pi=subagent") && (cd "$WORK" && "$ORCH" mode | grep -q "^NOTE .*old machine-wide")'
check "Pi reads the old setting as its own" '[ "$(cd "$WORK" && AI_AGENT=pi "$ORCH" mode | head -1)" = "mode: subagent (pi, in $ORCH_CONFIG_FILE)" ] || [ "$(cd "$WORK" && AI_AGENT=pi "$ORCH" mode | head -1)" = "mode: subagent (pi, in ${ORCH_CONFIG_FILE/#$HOME/~})" ]'
check "subagent is refused for an agent that has none, by flag or by ORCH_MODE" '! (cd "$WORK" && "$ORCH" mode subagent --agent claude >/dev/null 2>&1) && ! (cd "$WORK" && AI_AGENT=agy ORCH_MODE=subagent "$ORCH" lead plan >/dev/null 2>&1) && grep -q "only for Pi" <<<"$(cd "$WORK" && AI_AGENT=agy ORCH_MODE=subagent "$ORCH" lead plan 2>&1)"'
out=$(cd "$WORK" && PI_CODING_AGENT=true ORCH_MODE=panes "$ORCH" lead plan 2>&1)
check "ORCH_MODE=panes overrides Pi's saved mode for one command" '! grep -q "SUBAGENT MODE" <<<"$out"'
out=$(cd "$WORK" && "$ORCH" lead plan --agent pi 2>&1)
check "--agent pi says which agent leads when orch cannot tell" 'grep -q "^SUBAGENT MODE" <<<"$out"'
printf '{"mode": "subagent", "subagent": {"coder": {"thinking": "low"}}}\n' > "$WORK/legacy.json"
out=$(cd "$WORK" && ORCH_CONFIG_FILE="$WORK/legacy.json" "$ORCH" mode subagent 2>&1)
check "saving a mode moves the old machine-wide setting to Pi's and keeps the rest" 'grep -q "^MOVED" <<<"$out" && python3 -c "import json,sys;d=json.load(open(sys.argv[1]));assert d[\"modes\"]=={\"pi\":\"subagent\"} and \"mode\" not in d and d[\"subagent\"][\"coder\"][\"thinking\"]==\"low\"" "$WORK/legacy.json"'
export PI_CODING_AGENT=true     # the rest of this section is Pi leading
check "the old panes run keeps panes after the machine switched to subagent" '[ "$("$ORCH" mode | head -1)" = "mode: panes (this repo'"'"'s run)" ]'
out=$("$ORCH" team up --dry-run 2>&1)
check "team up in a panes run still looks for panes" '! grep -q "mode subagent" <<<"$out"'
newrepo pis
printf '# Plan: t\nBranch: feature/pis\nCheck command: test ! -f broken.txt\nSetup command: none\nIsolation: shared\nLead: lead (pi)\nLead mode: off\nWorkers: coder (pi)\nReviewer: reviewer (pi)\n\n## [x] M1: one\nDepends on: none\nReview: yes\nLikely files: one.txt\nOpen questions:\n- none\n\n## [x] M2: two\nDepends on: M1 (needs one)\nLikely files: two.txt\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
check "a new run follows the machine's mode (subagent)" '[ "$("$ORCH" mode | head -1)" = "mode: subagent (this repo'"'"'s run)" ]'
out=$("$ORCH" lead run 2>&1)
check "subagent: orch lead run prints the subagent playbook" 'grep -q "lead playbook: run (subagent mode)" <<<"$out" && grep -q "subagent_type: \"coder\"" <<<"$out"'
out=$("$ORCH" lead plan 2>&1)
check "subagent: orch lead plan starts with the subagent team note, then the usual playbook" 'grep -q "^SUBAGENT MODE" <<<"$out" && grep -q "Workers: coder (pi)" <<<"$out" && grep -q "## 1. Preflight" <<<"$out"'
"$ORCH" start >/dev/null 2>&1
check "subagent: dispatch is refused (no event manager)" '! "$ORCH" dispatch M1 >/dev/null 2>&1 && [ "$(status_of M1)" = pending ]'
out=$("$ORCH" sub next 2>&1)
check "orch sub next starts M1 and prints its task file" 'grep -q "^NEXT M1: one" <<<"$out" && grep -q "^REVIEW yes" <<<"$out" && [ -f "$(sed -n "s/^TASK //p" <<<"$out")" ] && [ "$(status_of M1)" = coding ]'
check "orch sub next again names the same milestone, unsaved" '"$ORCH" sub next | qgrep -q "^CURRENT M1"'
echo 1 > one.txt; touch broken.txt
out=$("$ORCH" check M1 2>&1); code=$?
check "orch check fails with exit 1 when the check fails" '[ $code -eq 1 ] && grep -q "^CHECK FAIL M1" <<<"$out"'
rm broken.txt
check "orch check passes" '"$ORCH" check M1 | qgrep -q "^CHECK PASS M1"'
out=$("$ORCH" sub "done" M1 2>&1)
check "orch sub done commits M1 on the branch" 'grep -q "^MERGED M1" <<<"$out" && [ "$(status_of M1)" = merged ] && git log -1 --format=%s | qgrep -q . && git show --stat HEAD | qgrep -q one.txt && [ -z "$(git status --porcelain)" ]'
"$ORCH" sub next >/dev/null 2>&1; echo 2 > two.txt
out=$("$ORCH" sub "done" M2 2>&1)
check "the last one prints ALL_DONE" 'grep -q "^ALL_DONE" <<<"$out" && "$ORCH" sub next | qgrep -q "^ALL_DONE"'
out=$("$ORCH" finish --no-push 2>&1); code=$?
check "orch finish works on a subagent run, reusing the passing check" '[ $code -eq 0 ] && grep -q "^CLEAN feature/pis" <<<"$out"'
check "subagent finish tells the lead to post the manual tests in its chat" 'grep -q "^LEAD: post the MANUAL TESTS list above in your chat" <<<"$out"'
out=$(AI_AGENT=agy "$ORCH" lead run 2>&1)
check "this repo's last run was Pi's subagent run, yet Antigravity's orch lead run gets the panes playbook" 'grep -q "lead playbook: run$" <<<"$out" && ! grep -q "subagent" <<<"$out"'
cp .orchestrate/drafts/*/plan.md "$WORK/pis-plan.md"; cp "$WORK/pis-plan.md" .orchestrate/plan.md
sed -i 's/^Branch: feature\/pis$/Branch: feature\/pis-agy/; s/^Lead: lead (pi)$/Lead: lead (agy)/; s/^Workers: coder (pi)$/Workers: agy-1 (agy)/; s/^Reviewer: reviewer (pi)$/Reviewer: none (developer: test)/; s/^Review: yes$/Review: no/' .orchestrate/plan.md
AI_AGENT=agy "$ORCH" sync >/dev/null 2>&1
check "a new Antigravity-led plan synced over Pi's subagent run is a panes run" '[ "$(python3 -c "import json;print(json.load(open(\".orchestrate/state.json\"))[\"orch_mode\"])")" = panes ] && [ "$(AI_AGENT=agy "$ORCH" mode | head -1)" = "mode: panes (this repo'"'"'s run)" ]'
out=$("$ORCH" mode subagent 2>&1)
check "orch mode subagent from Pi: saved for Pi, and a run whose lead is not Pi stays panes" 'grep -q "^mode: subagent for pi" <<<"$out" && grep -q "stays panes: its lead is agy" <<<"$out" && [ "$(python3 -c "import json;print(json.load(open(\".orchestrate/state.json\"))[\"orch_mode\"])")" = panes ]'
cp "$WORK/pis-plan.md" .orchestrate/plan.md; sed -i 's/^Branch: feature\/pis$/Branch: feature\/pis-two/' .orchestrate/plan.md
AI_AGENT=agy "$ORCH" sync >/dev/null 2>&1
check "a new Pi-led plan follows Pi's saved mode (new \"modes\" format), whoever syncs it" '[ "$(python3 -c "import json;print(json.load(open(\".orchestrate/state.json\"))[\"orch_mode\"])")" = subagent ]'
out=$("$ORCH" mode panes 2>&1)
check "orch mode panes switches Pi and this run" 'grep -q "this repo.s run: panes" <<<"$out" && [ "$("$ORCH" mode)" = "mode: panes (this repo'"'"'s run)" ] && python3 -c "import json,sys;d=json.load(open(sys.argv[1]));assert d[\"modes\"]=={} and \"mode\" not in d" "$ORCH_CONFIG_FILE"'
check "orch sub refuses a panes run" '! "$ORCH" sub next >/dev/null 2>&1'
check "the Pi copy of orch-plan says exactly what skills/orch-plan says" 'python3 -c "
import json,re,sys
a=open(sys.argv[1]).read(); b=open(sys.argv[2]).read()
q=re.search(r\"^description: (.*)$\",b,re.M).group(1)
assert re.sub(r\"^description: .*$\",\"description: \"+json.loads(q),b,count=1,flags=re.M)==a
" "$ROOT/skills/orch-plan/SKILL.md" "$ROOT/pi/skills/orch-plan/SKILL.md"'
check "package.json: the pi block names files that exist" 'python3 -c "
import json,os,sys
r=sys.argv[1]; d=json.load(open(r+\"/package.json\")); p=d[\"pi\"]
assert \"pi-package\" in d[\"keywords\"]
assert all(os.path.exists(os.path.join(r,x,\"SKILL.md\")) for x in p[\"skills\"])
assert all(os.path.exists(os.path.join(r,x)) for x in p[\"extensions\"])
assert {\"extensions\",\"pi\"} <= set(d[\"files\"])
" "$ROOT"'
echo "48b. Pi: /orch-mode subagent sets subagent mode up inside Pi (no terminal step)"
if node -e 'process.exit(process.features && process.features.typescript ? 0 : 1)' 2>/dev/null; then
  PX(){ (cd "$WORK" && NODE_NO_WARNINGS=1 PATH="$WORK/orchbin:$PATH" node "$ROOT/tests/pi-extension.mjs" "$@" 2>&1); }
  mkdir -p "$WORK/orchbin"; ln -sf "$ORCH" "$WORK/orchbin/orch"
  export PI_CODING_AGENT_DIR="$WORK/pi-agent2"; rm -f "$WORK/pibin/pi.list" "$WORK/pibin/pi.log"
  printf '{"mode": "panes"}\n' > "$ORCH_CONFIG_FILE"
  export AI_AGENT=pi; unset PI_CODING_AGENT     # what Pi sets for the commands it runs
  out=$(PX orch-mode subagent)
  check "/orch-mode subagent saves the mode for Pi, writes both agents and installs pi-subagents" 'python3 -c "import json,sys;d=json.load(open(sys.argv[1]));assert d[\"modes\"]=={\"pi\":\"subagent\"} and \"mode\" not in d" "$ORCH_CONFIG_FILE" && [ -f "$PI_CODING_AGENT_DIR/agents/coder.md" ] && [ -f "$PI_CODING_AGENT_DIR/agents/reviewer.md" ] && grep -qx "install npm:@tintinweb/pi-subagents" "$WORK/pibin/pi.log"'
  check "…says it is done, shows what it wrote, never says to use a terminal, and reloads Pi" 'grep -q "Done: subagent mode is ready" <<<"$out" && grep -q "WROTE .*coder.md" <<<"$out" && ! grep -q "NEXT" <<<"$out" && [ "$(tail -1 <<<"$out")" = RELOAD ] && grep -q "^STATUS orch orch: subagent" <<<"$out"'
  out=$(PX orch-mode subagent)
  check "…run again: everything is already there, no second install, no reload" 'grep -q "Done: subagent mode is ready" <<<"$out" && grep -q "ok      npm:@tintinweb/pi-subagents is installed" <<<"$out" && ! grep -q RELOAD <<<"$out" && [ "$(grep -c "^install" "$WORK/pibin/pi.log")" -eq 1 ]'
  rm -rf "$PI_CODING_AGENT_DIR"
  out=$(ORCH_PI="$WORK/no-such-pi" PX orch-mode subagent)
  check "…without pi on PATH it says what failed and to try again, with no reload" 'grep -q "^NOTIFY error" <<<"$out" && grep -q "NO PI" <<<"$out" && grep -q "type /orch-mode subagent again" <<<"$out" && ! grep -q "Done:" <<<"$out" && ! grep -q RELOAD <<<"$out"'
  out=$(PX orch-mode panes)
  check "/orch-mode panes is unchanged: it only switches the mode" 'grep -q "^NOTIFY info mode: panes" <<<"$out" && ! grep -q "WROTE\|RELOAD" <<<"$out" && python3 -c "import json,sys;d=json.load(open(sys.argv[1]));assert \"pi\" not in d[\"modes\"]" "$ORCH_CONFIG_FILE"'
  out=$(PX orch-setup --mode tabs)
  check "/orch-setup refuses an unknown mode" 'grep -q "^NOTIFY error Usage: /orch-setup \[--mode panes|subagent\]" <<<"$out"'
  check "the terminal NEXT hint names the Pi slash command too" '(cd "$WORK" && rm -rf "$PI_CODING_AGENT_DIR" && "$ORCH" mode subagent | qgrep -q "^NEXT .*orch setup --mode subagent. (in Pi, ./orch-mode subagent. does it for you)")'
else
  echo "  skip: this node cannot run TypeScript (needs 22.6+)"
fi
unset ORCH_CONFIG_FILE PI_CODING_AGENT_DIR ORCH_PI AI_AGENT PI_CODING_AGENT
echo "48d. Pi: /orch-board opens the board popup in herdr, else the browser page (orch view)"
if node -e 'process.exit(process.features && process.features.typescript ? 0 : 1)' 2>/dev/null; then
  PB(){ (cd "$WORK" && NODE_NO_WARNINGS=1 PATH="$WORK/orchbin:$PATH" node "$ROOT/tests/pi-extension.mjs" "$@" 2>&1); }
  mkdir -p "$WORK/orchbin" "$WORK/fakeherdr"; ln -sf "$ORCH" "$WORK/orchbin/orch"
  printf '#!/bin/sh\necho "$@" >> "%s/fakeherdr/calls"\n' "$WORK" > "$WORK/fakeherdr/herdr"; chmod +x "$WORK/fakeherdr/herdr"
  rm -f "$WORK/fakeherdr/calls"
  out=$(env -u HERDR_ENV -u HERDR_PANE_ID bash -c "cd '$WORK' && NODE_NO_WARNINGS=1 HERDR_ENV=1 HERDR_BIN_PATH='$WORK/fakeherdr/herdr' PATH='$WORK/orchbin:$PATH' node '$ROOT/tests/pi-extension.mjs' orch-board 2>&1")
  check "/orch-board inside herdr opens the board popup in this repo and does not start the browser page" 'grep -q "^NOTIFY info Board opened" <<<"$out" && grep -q "plugin pane open --plugin herdr-orchestra.board --entrypoint board --placement popup --cwd $WORK" "$WORK/fakeherdr/calls"'
  printf '#!/bin/sh\necho "no such plugin" >&2; exit 1\n' > "$WORK/fakeherdr/herdr"
  out=$(env -u HERDR_PANE_ID bash -c "cd '$WORK' && NODE_NO_WARNINGS=1 HERDR_ENV=1 HERDR_BIN_PATH='$WORK/fakeherdr/herdr' PATH='$WORK/orchbin:$PATH' node '$ROOT/tests/pi-extension.mjs' orch-board 2>&1")
  check "…when herdr refuses, it says why, names \`orch view plugin link\` and falls back to the browser page" 'grep -q "^NOTIFY warning Herdr could not open the board popup: no such plugin" <<<"$out" && grep -q "orch view plugin link" <<<"$out"'
  "$ORCH" view stop >/dev/null 2>&1 || true
fi
echo "48c. native question pickers: the lead asks in its agent's own picker (Pi: orch_ask), chat stays the fallback"
out=$("$ORCH" lead plan 2>&1)
check "the plan playbook has the native question rule: a picker when there is one, for every agent" 'grep -q "native question rule" <<<"$out" && for t in AskUserQuestion "\`question\` (OpenCode)" request_user_input orch_ask Antigravity; do grep -q "$t" <<<"$out" || { echo "missing $t"; exit 1; }; done'
check "…answers go to questions.md under ## Answers, and planning goes straight on" 'grep -q "under \`## Answers\` in \`.orchestrate/questions.md\` (skip this when the \`QUESTION PICKER\` line says your picker saves the file itself), then go straight on" <<<"$out" && AI_AGENT=pi "$ORCH" lead plan 2>&1 | qgrep -q "^QUESTION PICKER you are Pi: .*it saves .orchestrate/questions.md itself"'
check "…a closed picker pauses planning instead of guessing" 'grep -q "closed the picker without answering.*don.t guess and don.t plan" <<<"$out"'
check "…no picker: the chat questions as before, all in one message, and grill: is still one at a time" 'grep -q "No picker, or it can.t show here" <<<"$out" && grep -q "all in one message" <<<"$out" && grep -q "Answer by number" <<<"$out" && grep -q "one picker call per question" <<<"$out"'
newrepo nq
check "a Codex lead starts with its question picker on; coders and the reviewer never get it (unattended panes)" '"$ORCH" agents launch codex --role lead | qgrep -q " -c features.default_mode_request_user_input=true$" && ! "$ORCH" agents launch codex | qgrep -q request_user_input && ! "$ORCH" agents launch codex --role reviewer | qgrep -q request_user_input && [ "$("$ORCH" agents launch claude --role lead)" = "claude --permission-mode acceptEdits" ]'
check "a lead started on a model keeps the picker after the model and thinking options" '[ "$("$ORCH" agents launch codex --role lead --model gpt-6.2-sol@high)" = "$("$ORCH" agents launch codex --model gpt-6.2-sol@high) -c features.default_mode_request_user_input=true" ]'
if node -e 'process.exit(process.features && process.features.typescript ? 0 : 1)' 2>/dev/null; then
  PT(){ NODE_NO_WARNINGS=1 node "$ROOT/tests/pi-extension.mjs" "$@" 2>&1; }
  NQ='{"title":"Decisions before planning","questions":[{"id":"q1","question":"Discount on the whole order or each item?","options":[{"key":"a","label":"Whole order","recommended":true},{"key":"b","label":"Each item"}]},{"id":"q2","question":"Can a discount bring the total to zero?","options":[{"key":"a","label":"No"},{"key":"b","label":"Yes","description":"free orders"}],"allow_custom":true}]}'
  out=$(PICKS=0,1 PT tool orch_ask "$NQ")
  check "Pi orch_ask shows one picker per question, the suggestion marked [Recommended], with a custom answer" 'grep -q "^SELECT Decisions before planning (1 of 2) / Discount on the whole order or each item? | (a) Whole order \[Recommended\] | (b) Each item | Custom answer...$" <<<"$out" && grep -q "^SELECT Decisions before planning (2 of 2) / .* | (b) Yes - free orders | Custom answer...$" <<<"$out"'
  check "…returns the answers to the lead, who goes straight on" 'grep -q "^status: answered" <<<"$out" && grep -q "^1. q1: (a) Whole order$" <<<"$out" && grep -q "^2. q2: (b) Yes$" <<<"$out" && grep -q "carry on from step 2b" <<<"$out" && grep -q "^RESULT {\"status\":\"answered\"" <<<"$out"'
  check "…and saves questions, choices and answers to .orchestrate/questions.md" 'grep -q "^# Decisions before planning$" .orchestrate/questions.md && grep -q "^   (a) Whole order \[Recommended\]$" .orchestrate/questions.md && grep -q "^## Answers$" .orchestrate/questions.md && grep -q "^2. (b) Yes$" .orchestrate/questions.md'
  out=$(PICKS=custom,"Only on weekdays" PT tool orch_ask '{"questions":[{"id":"q3","question":"When?","options":[{"key":"a","label":"Always"}]}]}')
  check "…a custom answer is typed in and saved; a second round in the same planning adds to the file" 'grep -q "^INPUT When?$" <<<"$out" && grep -q "^1. q3: custom: Only on weekdays$" <<<"$out" && grep -q "^1. Only on weekdays$" .orchestrate/questions.md && grep -q "^# Decisions before planning$" .orchestrate/questions.md'
  echo "# Plan" > .orchestrate/plan.md; touch -d "+1 minute" .orchestrate/plan.md
  PICKS=0 PT tool orch_ask '{"questions":[{"id":"q1","question":"New feature?","options":[{"key":"a","label":"Yes"}]}]}' >/dev/null
  check "…questions from an earlier plan are replaced, not added to" '! grep -q "Whole order" .orchestrate/questions.md && grep -q "^1. New feature?$" .orchestrate/questions.md'
  rm -f .orchestrate/questions.md .orchestrate/plan.md
  out=$(PICKS=0,esc PT tool orch_ask "$NQ")
  check "…Escape stops it: status cancelled, the lead is told not to guess, nothing saved" 'grep -q "^status: cancelled at question 2 of 2 (q2)" <<<"$out" && grep -q "Don.t guess" <<<"$out" && [ ! -e .orchestrate/questions.md ]'
  out=$(PICKS=custom,esc PT tool orch_ask "$NQ")
  check "…an empty or cancelled custom answer is a cancel too" 'grep -q "^status: cancelled at question 1" <<<"$out"'
  out=$(NO_UI=1 PT tool orch_ask "$NQ")
  check "…without a screen (Pi print mode) it says no_ui and the lead asks in chat" 'grep -q "^status: no_ui" <<<"$out" && ! grep -q "^SELECT" <<<"$out" && [ ! -e .orchestrate/questions.md ]'
  git worktree add -q ../nq-wt -b nqwt 2>/dev/null
  (cd ../nq-wt && PICKS=1,0 PT tool orch_ask "$NQ" >/dev/null)
  check "…from a worktree the file goes to the main checkout's .orchestrate (like state.json)" '[ -f .orchestrate/questions.md ] && [ ! -e ../nq-wt/.orchestrate/questions.md ] && grep -q "^1. (b) Each item$" .orchestrate/questions.md'
  out=$(PT prompt)
  check "Pi's lead is told orch_ask is there for /orch-plan decisions; coders are told not to use it" 'grep -q "When you lead /orch-plan and need decisions only the developer can make, ask them with the orch_ask tool" <<<"$out" && grep -q "A coder or reviewer never uses it" <<<"$out" && grep -q "^herdr-orchestra (orch) mode:" <<<"$out"'
  check "orch_ask's parameters are plain JSON Schema (no typebox import: Pi validates JSON Schema)" '! grep -q "from \"typebox\"\|@sinclair/typebox" "$ROOT/extensions/orch-mode.ts" && grep -q "maxItems: 8" "$ROOT/extensions/orch-mode.ts"'
else
  echo "  skip: this node cannot run TypeScript (needs 22.6+)"
fi
cd "$WORK" || exit

echo "49. a coder moved off its milestone is really stopped (bug: STOP note queued, coder shown free while it still worked)"
HPLAN='# Plan: t\nBranch: feature/halt\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M20: long job\nDepends on: none\nAcceptance criteria:\n- it works\nOpen questions:\n- none\n\n## [x] M8: next job\nDepends on: none\nOpen questions:\n- none\n'
newrepo halt; printf "$HPLAN" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null && "$ORCH" prepare M20 codex-1 >/dev/null && "$ORCH" write-task M20 >/dev/null && "$ORCH" send M20 task.md >/dev/null
sleep 1.5; pkill -f -- "behave.sh codex-1 $WORK/halt" 2>/dev/null    # the fake coder never finishes by itself here
touch "$FH/codex-1.ignores-esc"; echo working > "$FH/codex-1.status"   # like agy: busy with a long step
# plan.md edited while codex-1 works on M20: its task.md is not rewritten, and sync says so
sed -i 's/^- it works$/- it works\n- it is fast/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "sync warns when a running milestone changed in plan.md, and says how to send the new text" 'grep -q "^WARN: M20 changed in plan.md, but codex-1 is already working from its old task.md" <<<"$out" && grep -q "orch set M20 paused., then .orch dispatch M20" <<<"$out"'
sed -i 's/^## \[x\] M8: next job$/## [x] M8: next job, renamed/' .orchestrate/plan.md
check "a change to a milestone nobody works on gives no warning" '! "$ORCH" sync 2>&1 | qgrep -q "M8 changed"'
out=$(ORCH_HALT_WAIT_S=1 ORCH_HALT_SETTLE_S=3 "$ORCH" set M20 paused "moving it to claude-1" 2>&1); code=$?
check "pausing a milestone whose coder still works presses its interrupt key (Esc) before the STOP note" '[ $code -eq 0 ] && grep -q "^codex-1 keys esc$" "$FH/keys.log" && grep -q "^STOP_NOTE M20 -> codex-1: interrupted (esc) and told to stop" <<<"$out" && grep -q "^codex-1 <- STOP: M20 is paused (moving it to claude-1). orch interrupted you" "$FH/prompts.log"'
check "…and it is not marked free: it stays busy (stopping) while herdr shows it working" 'grep -q "^STOPPING codex-1: herdr still shows it working; it stays busy" <<<"$out"'
out=$("$ORCH" status 2>&1)
check "orch status shows the coder as stopping M20, not free" 'grep -q "worker codex-1 .*state=stopping M20 (told to stop" <<<"$out" && ! grep -q "worker codex-1 .*state=free" <<<"$out"'
out=$("$ORCH" dispatch M20 --to claude-1 2>&1)
check "the milestone itself moves on to the other coder" 'grep -q "^DISPATCH M20 -> claude-1" <<<"$out"'
"$ORCH" bench claude-1 off "test" >/dev/null
out=$("$ORCH" pick M8 2>&1); code=$?
check "a stopping coder is never picked for new work (bug: M8 went to it)" '[ $code -eq 3 ] && grep -q "^NONE" <<<"$out"'
out=$("$ORCH" prepare M8 codex-1 2>&1); code=$?
check "…and can't be given work by hand either" '[ $code -eq 3 ] && grep -q "^BUSY codex-1 is still stopping M20" <<<"$out" && [ "$(status_of M8)" = pending ]'
out=$("$ORCH" ready 2>&1)
check "ready counts no free coder while it stops" 'grep -q "^SLOTS 0" <<<"$out"'
# the event manager presses the key again when it keeps going
ORCH_HALT_REPEAT_S=0 timeout 20 "$ORCH" autopilot > "$WORK/halt.log" 2>&1
check "the event manager interrupts it again when it is still working, and says so" '[ "$(grep -c "^codex-1 keys esc$" "$FH/keys.log")" -ge 2 ] && grep -q "codex-1 is still working .* after it was told to stop M20: pressed esc again" "$WORK/halt.log"'
check "…and still hands it no work" '[ "$(status_of M8)" = pending ] && ! grep -q "M8 -> codex-1" "$WORK/halt.log"'
rm -f "$FH/codex-1.ignores-esc"; echo idle > "$FH/codex-1.status"; sleep 1.2
out=$("$ORCH" status 2>&1)
check "once herdr shows it idle (and it stayed idle a moment), it is free again" 'grep -q "worker codex-1 .*state=free" <<<"$out"'
out=$("$ORCH" pick M8 2>&1)
check "…and it can take new work" '[ "$out" = codex-1 ]'
stpy "st['workers']['codex-1']['stopping'] = {'task': 'M20', 'ts': now}"
echo working > "$FH/codex-1.status"
out=$("$ORCH" free codex-1 2>&1)
check "orch free: you looked at its pane, it has stopped; it is free at once" 'grep -q "^FREE    codex-1: no longer waits to stop M20" <<<"$out" && python3 -c "import json,sys;sys.exit(\"stopping\" in json.load(open(\".orchestrate/state.json\"))[\"workers\"][\"codex-1\"])"'
echo idle > "$FH/codex-1.status"
check "every agent kind has an interrupt key; OpenCode needs Esc twice" 'python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
assert m.interrupt_keys(\"opencode\") == [\"esc\", \"esc\"], m.interrupt_keys(\"opencode\")
for k in (\"claude\", \"codex\", \"agy\", \"amp\", \"hermes\", \"pi\", \"unknown-kind\"): assert m.interrupt_keys(k) == [\"esc\"], k"'

# team up never names the lead's pane (or the pane it runs in) as the reviewer (bug: lead pane became rs-reviewer)
TPLAN='# Plan: t\nBranch: feature/tl\nCheck command: true\nIsolation: worktree\nLead: rs-lead (claude)\nWorkers: claude-1 (claude)\nReviewer: rs-reviewer (claude)\n\n## [x] M1: e\nDepends on: none\nOpen questions:\n- none\n'
newrepo tl; printf "$TPLAN" > .orchestrate/plan.md
echo "$APP" > "$FH/pane-w1:p1.cwd"; echo claude > "$FH/pane-w1:p1.kind"; echo claude > "$FH/pane-w1:p1.cmd"; echo w1:p1 > "$FH/rs-lead.paneid"
echo 1 > "$FH/pane-seq"; touch "$FH/rs-reviewer.missing"
"$ORCH" sync >/dev/null && HERDR_PANE_ID=w1:p1 "$ORCH" start >/dev/null 2>&1
out=$(env -u HERDR_PANE_ID ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "team up does not give the lead's pane (same kind, same folder) the reviewer's name" '! grep -q "rename w1:p1 rs-reviewer" "$FH/team.log" && grep -q "^OPENED  rs-reviewer: pane w1:p2 in " <<<"$out"'
check "the reviewer is started inside the repo folder, whatever folder the split starts in" "grep -q \"^run w1:p2 cd $APP && env .* claude --permission-mode\" \"\$FH/team.log\""
check "orch start still finds the lead afterwards" 'HERDR_PANE_ID=w1:p1 "$ORCH" start 2>&1 | qgrep -q "^LEAD rs-lead kind=claude herdr=found"'
newrepo tl2; printf "$TPLAN" | grep -v "^Lead:" > .orchestrate/plan.md
echo "$APP" > "$FH/pane-w1:p1.cwd"; echo claude > "$FH/pane-w1:p1.kind"; echo claude > "$FH/pane-w1:p1.cmd"
echo 1 > "$FH/pane-seq"; touch "$FH/rs-reviewer.missing"
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null 2>&1
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1)
check "with no lead in the plan, the pane team up runs in is never renamed either" '! grep -q "rename w1:p1 " "$FH/team.log" && grep -q "^OPENED  rs-reviewer: pane w1:p2" <<<"$out"'

# the lead's pane keeps the plan's lead name (bug: lead whoami / lead run renamed it to `lead`)
newrepo lw; printf "$TPLAN" > .orchestrate/plan.md; "$ORCH" sync >/dev/null
sed -i 's/^Lead: rs-lead/Lead: rs-boss/' .orchestrate/plan.md           # changed after the last sync
touch "$FH/rs-boss.missing"; echo "$APP" > "$FH/pane-w1:p9.cwd"; echo claude > "$FH/pane-w1:p9.cmd"
out=$(HERDR_PANE_ID=w1:p9 "$ORCH" lead whoami 2>&1)
check "orch lead whoami names the pane with the plan's Lead name, not lead" 'grep -q "^NAMED   this pane (w1:p9) is now .rs-boss." <<<"$out" && grep -q "Lead: rs-boss" <<<"$out" && ! grep -q "rename w1:p9 lead$" "$FH/team.log"'
touch "$FH/rs-boss.missing"
out=$(HERDR_PANE_ID=w1:p9 "$ORCH" lead run 2>&1)
check "orch lead run uses plan.md's Lead name even before orch sync" 'grep -q "^NAMED   this pane (w1:p9) is now .rs-boss." <<<"$out" && [ "$(grep -c "^rename w1:p9 lead$" "$FH/team.log")" -eq 0 ]'

# --help prints help and never runs the command (bug: `orch team up --help` opened panes)
rm -f "$FH/team.log"; touch "$FH/rs-reviewer.missing"
out=$(ORCH_TEAM_WAIT_S=1 "$ORCH" team up --help 2>&1); code=$?
check "orch team up --help prints the team up help and opens nothing" '[ $code -eq 0 ] && grep -q "^  team up \[--dry-run\]" <<<"$out" && [ ! -f "$FH/team.log" ]'
out=$("$ORCH" set M1 paused -h 2>&1); code=$?
check "orch set ... -h changes nothing" '[ $code -eq 0 ] && grep -q "^  set <Mn> <status>" <<<"$out" && [ "$(status_of M1)" = pending ]'
check "orch --help exits 0" '"$ORCH" --help >/dev/null 2>&1'

echo "50. house rules: the repo's words, decisions and coding rules reach the coder and the reviewer; two-question review"
newrepo hrules
mkdir -p docs/adr
printf '# Glossary\n\n- **Discount**: money taken off an order total, in paise. Avoid: coupon, promo\n- **Refund**: money sent back to a customer.\n' > docs/glossary.md
printf '# Money is whole paise\n\nWe store money as whole paise, never decimals.\n' > docs/adr/0001-money-in-paise.md
printf '# Coding rules\n- No floats for money.\n' > docs/coding-standards.md
git add docs && git commit -qm docs
HRPLAN='# Plan: Discounts\nBranch: feature/hr\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M23: Discount\nDepends on: none\nReview: yes\nLikely files: dd.txt\nGoal: orders can have a WORD off the total\nAcceptance criteria:\n- an order shows its discount\nOpen questions:\n- none\n'
printf "$HRPLAN" | sed 's/WORD/discount/' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "a plan that uses the glossary's word gets no word warning" '! grep -q "glossary.md says to use" <<<"$out"'
printf "$HRPLAN" | sed 's/WORD/coupon/' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "orch sync warns when the plan uses a word the glossary says to avoid" "grep -q \"^WARN: M23 says 'coupon', but docs/glossary.md says to use 'Discount' instead\" <<<\"\$out\""
printf "$HRPLAN" | sed 's/WORD/discount/' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/hrules.log" 2>&1; code=$?
T=$(ls "$APP"/../app-wt/claude-1/.orch-task/M23/task.md 2>/dev/null)
check "the run lands" '[ $code -eq 0 ] && [ "$(status_of M23)" = merged ]'
check "the coder's task file has the Project rules: only the words its milestone uses, every decision, the coding rules" '[ -n "$T" ] && grep -q "^## Project rules" "$T" && grep -q "^- \*\*Discount\*\*: money taken off an order total, in paise. Avoid: coupon, promo" "$T" && ! grep -q "Refund" "$T" && grep -q "^- docs/adr/0001-money-in-paise.md: Money is whole paise" "$T" && grep -q "^Coding rules: docs/coding-standards.md" "$T"'
check "task.json names the same rules" 'python3 -c "import json,sys; r=json.load(open(sys.argv[1]))[\"project_rules\"]; assert r[\"glossary\"]==[\"Discount\"] and r[\"decisions\"]==[\"docs/adr/0001-money-in-paise.md\"] and r[\"coding_rules\"]==\"docs/coding-standards.md\", r" "$(dirname "$T")/task.json"'
R=.orchestrate/review/M23/review-task-1.md
check "the reviewer answers two questions: spec and rules, with the repo's rules and the check named" 'grep -q "^Answer two questions, separately" $R && grep -q "^1. .spec.: did it build what the task asks, no more and no less" $R && grep -q "^2. .rules.: does it follow the project.s own written rules: docs/coding-standards.md, the decisions listed above, the words listed above" $R && grep -q "^## Project rules" $R && grep -q "runs on this work by itself: don.t report what lint" $R && grep -q "Report PROBLEMS, not solutions" $R'
check "the review format asks for axis and rule" 'grep -q "\"axis\": \"spec | rules\"" $R && grep -q "\"rule\":" $R'
S=.orchestrate/summary.md
check "the summary lists the findings by question, and the rules broken" 'grep -q "^## Review findings: spec and rules" $S && grep -q "^Spec (1):" $S && grep -q "^- M23 round 1, suggestion: dd.txt:1 — no test for a zero discount" $S && grep -q "^Rules (1):" $S && grep -q "^- M23 round 1, suggestion: \[ADR 0001: money is whole paise\] dd.txt:1 — discount kept as a decimal" $S && grep -q "^Rules broken most often: ADR 0001: money is whole paise (1x)" $S'
check "suggestions not applied carry their question" 'grep -q "^- M23: SUGGESTION: \[rules: ADR 0001: money is whole paise\] dd.txt:1" $S && grep -q "^- M23: SUGGESTION: \[spec\] dd.txt:1" $S'
out=$("$ORCH" report 2>&1)
check "orch report counts findings by question and each broken rule" 'grep -q "^review findings: 1 spec (built what was asked?), 1 rules" <<<"$out" && grep -q "^  rule broken 1x: ADR 0001: money is whole paise" <<<"$out" && "$ORCH" report --json | python3 -c "import json,sys; r=json.load(sys.stdin)[\"review_axes\"]; assert r[\"spec\"]==1 and r[\"rules\"]==1, r"'
newrepo norules; printf '# Plan: t\nBranch: feature/nd\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M5: e\nDepends on: none\nReview: yes\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/norules.log" 2>&1; code=$?
check "a repo without these files: no Project rules block, no review section (same as before)" '[ $code -eq 0 ] && f=$(ls "$APP"/../app-wt/claude-1/.orch-task/M5/task.md) && ! grep -q "Project rules" "$f" && ! grep -q "Project rules" .orchestrate/review/M5/review-task-1.md && grep -q "rules.: does it follow the project.s own written rules: AGENTS.md / CLAUDE.md when the repo has them?" .orchestrate/review/M5/review-task-1.md && ! grep -q "Review findings: spec and rules\|Undo and blast" .orchestrate/summary.md' 
APP="$WORK/hrules/app"; cd "$APP" || exit 1
check "an old review file without axis is read as before (no tag)" 'python3 - "$ORCH" <<PY
import importlib.machinery, importlib.util, sys, json, tempfile, pathlib
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
d = pathlib.Path(tempfile.mkdtemp()); (d / "review" / "M2").mkdir(parents=True)
(d / "review" / "M2" / "review-1.json").write_text(json.dumps({"findings": [{"severity": "blocker", "file": "b.txt", "line": 1, "problem": "p", "why": "w"}]}))
m.ORCH = d; m.load = lambda: {"tasks": {}}
b, s, k = m.review_findings("M2", 1)
assert b == ["BLOCKER: b.txt:1 — p — w"], b
PY'
mkdir -p docs2; printf '## Voucher\nA code a customer types to get a discount.\n' > docs2/glossary.md
check "a glossary with headings instead of bold words, in another Docs: folder, works too" 'python3 - "$ORCH" "$APP" <<PY
import importlib.machinery, importlib.util, sys, pathlib
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
m.ROOT = pathlib.Path(sys.argv[2])
g = m.glossary({"docs": "docs2"})
assert g == [{"term": "Voucher", "text": "A code a customer types to get a discount.", "avoid": []}], g
assert m.glossary()[0]["avoid"] == ["coupon", "promo"], m.glossary()
PY'

echo "51. ask first: questions before the plan, new words and decisions get written down"
out=$("$ORCH" lead plan 2>&1)
check "the plan playbook asks before planning, in one message, and grill: asks one at a time" 'grep -q "^## 2a. Ask before you plan" <<<"$out" && grep -q "all in one message" <<<"$out" && grep -q "started the request with .grill:.: ask \*\*one question at a time\*\*" <<<"$out" && grep -q "docs/glossary.md defines Discount" <<<"$out"'
newrepo askfirst; mkdir -p docs/adr; printf -- '- **Discount**: money off. Avoid: coupon\n' > docs/glossary.md; git add docs && git commit -qm docs
AFPLAN='# Plan: t\nBranch: feature/af\nCheck command: true\nIsolation: shared\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## Glossary additions\n- **Voucher**: a code a customer types\n\n## [x] M5: e\nDepends on: none\nLikely files: e.txt FILES\nAcceptance criteria:\n- docs/adr/0002-vouchers.md records why vouchers expire\nOpen questions:\n- none\n'
printf "$AFPLAN" | sed 's/ FILES//' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "orch sync warns when a new word or decision record has no milestone that writes it" 'grep -q "^WARN: .## Glossary additions. lists 1 new word(s), but no milestone has docs/glossary.md in its Likely files" <<<"$out" && grep -q "^WARN: M5.s acceptance criteria name docs/adr/0002-vouchers.md, which is not in its Likely files" <<<"$out"'
printf "$AFPLAN" | sed 's| FILES|, docs/glossary.md, docs/adr/|' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "…and is quiet once a milestone lists those files" '! grep -q "Glossary additions\|acceptance criteria name" <<<"$out"'
out=$("$ORCH" plan show 2>&1)
check "orch plan show lists the new words" 'grep -q "^New words this feature adds to docs/glossary.md:" <<<"$out" && grep -q "^  - \*\*Voucher\*\*: a code a customer types" <<<"$out"'
printf 'Before I plan, 1 question\n' > .orchestrate/questions.md; touch -d "-1 minute" .orchestrate/plan.md
out=$("$ORCH" lead run 2>&1)
check "the answer to a question asked before the plan never starts a run from an old plan" 'grep -q "^PLANNING, NOT A RUN" <<<"$out" && ! grep -q "How a run works" <<<"$out"'
touch .orchestrate/plan.md
out=$("$ORCH" lead run 2>&1)
check "…once the plan is written after the questions, orch lead run is the run playbook again" '! grep -q "PLANNING, NOT A RUN" <<<"$out" && grep -q "How a run works" <<<"$out"'
rm -f .orchestrate/questions.md

echo "52. risky-change label: hard to undo waits for your OK with proof; how much it could break; the PR table"
newrepo door1; echo "$APP/../app-wt/claude-1" > "$FH/claude-1.dir"
DRPLAN='# Plan: Discounts\nBranch: feature/dr\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M24: Discount column\nDepends on: none\nDOOR\nLikely files: col.txt\nOpen questions:\n- none\n\n## [x] M25: Badge\nDepends on: M24 (shows the column)\nLikely files: badge.txt\nOpen questions:\n- none\n'
printf "$DRPLAN" | sed 's/DOOR/Door: maybe/' > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1)
check "a Door line that is not one-way or two-way is named" 'grep -q "^WARN: M24: .Door: maybe. — write .Door: one-way" <<<"$out"'
printf "$DRPLAN" | sed 's/DOOR/Door: one-way/' > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1)
check "one-way without a reason is named" 'grep -q "^WARN: M24 is .Door: one-way. without a reason" <<<"$out"'
printf "$DRPLAN" | sed 's/DOOR/Door: one-way (adds a column to orders, 2M rows)/; s/^\(Reviewer: none.*\)$/\1\nRisk hold: off/' > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1)
check "Risk hold: off with a one-way milestone is named" 'grep -q "^WARN: M24 is .Door: one-way., but .Risk hold: off. lets it land" <<<"$out"'
printf '# Plan: t\nMode: quick\nQuick because: one file\nBranch: feature/dq\nCheck command: true\nSetup command: none\nIsolation: shared\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M24: x\nDepends on: none\nDoor: one-way (drops a table)\nLikely files: col.txt\nOpen questions:\n- none\n' > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1); code=$?
check "a quick run is never hard to undo" '[ $code -ne 0 ] && grep -q "^ERROR: M24 is .Door: one-way. (hard to undo) — a quick run never is" <<<"$out"'
printf "$DRPLAN" | sed 's/DOOR/Door: one-way (adds a column to orders, 2M rows)/' > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1)
check "the plan syncs; the card says it is hard to undo and waits for your OK" '! grep -q "^ERROR\|Door" <<<"$out" && "$ORCH" plan show | qgrep -q "^   Hard to undo: adds a column to orders, 2M rows. It waits for your OK (.orch approve M24.) before it lands"'
timeout 120 "$ORCH" autopilot > "$WORK/door1.log" 2>&1; code=$?
T=$(ls "$APP"/../app-wt/claude-1/.orch-task/M24/task.md 2>/dev/null)
check "the coder is asked for proof, and does not see the Door line" '[ -n "$T" ] && grep -q "^## Hard to undo: show proof" "$T" && grep -q "hard to undo once it runs (adds a column to orders, 2M rows)" "$T" && ! grep -q "^Door:" "$T" && python3 -c "import json,sys; assert json.load(open(sys.argv[1]))[\"door\"][\"kind\"]==\"one-way\"" "$(dirname "$T")/task.json"'
check "a hard-to-undo milestone is held although no file looks risky, with how much it could break and the proof" '[ $code -eq 3 ] && [ "$(status_of M24)" = held ] && grep -q "M24 is HELD for your approval: hard to undo: adds a column to orders, 2M rows\. Could break: medium (M25 builds on it)\. Proof from the coder: migration ran on a copy: 2M rows in 14s, no lock\." "$WORK/door1.log"'
check "orch status shows the proof with the hold" '"$ORCH" status | qgrep -q "M24.*held.*could break: medium · proof: migration ran on a copy"'
"$ORCH" approve M24 >/dev/null 2>&1; timeout 120 "$ORCH" autopilot > "$WORK/door1b.log" 2>&1; code=$?
S=.orchestrate/summary.md
check "after orch approve, both land" '[ $code -eq 0 ] && [ "$(status_of M24)$(status_of M25)" = mergedmerged ]'
check "the summary (and so the PR) has the undo and blast radius table" 'grep -q "^## Undo and blast radius" $S && grep -q "^| M24 Discount column | \*\*hard\*\*: adds a column to orders, 2M rows | medium: M25 builds on it | migration ran on a copy: 2M rows in 14s, no lock |$" $S && grep -q "^| M25 Badge | easy | small: 1 file(s), 1 lines, nothing else builds on it | - |$" $S'
out=$("$ORCH" report 2>&1)
check "orch report lists it too" 'grep -q "^undo and blast radius" <<<"$out" && grep -q "^  M24 Discount column — undo: hard: adds a column to orders, 2M rows — could break: medium: M25 builds on it — proof: migration ran" <<<"$out"'
newrepo door2; echo "$APP" > "$FH/claude-1.dir"
printf '# Plan: t\nBranch: feature/d2\nCheck command: true\nIsolation: shared\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M24: Discount column\nDepends on: none\nDoor: one-way (adds a column)\nLikely files: col.txt\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/door2.log" 2>&1; code=$?
"$ORCH" approve M24 >/dev/null 2>&1; timeout 60 "$ORCH" autopilot > "$WORK/door2b.log" 2>&1; code2=$?
check "shared mode: held with its proof, lands after approve" '[ $code -eq 3 ] && grep -q "M24 is HELD for your approval: hard to undo: adds a column\. Could break: small" "$WORK/door2.log" && [ $code2 -eq 0 ] && [ "$(status_of M24)" = merged ]'

echo "53. Pi gets the 6.6.0 changes too: same plan playbook, project rules and proof in task files, refreshed subagents"
check "Pi's orch-plan skill runs the same command as the main skill (Pi only quotes its description)" '[ "$(sed "1,/^---$/d" "$ROOT/skills/orch-plan/SKILL.md" | sed "1,/^---$/d")" = "$(sed "1,/^---$/d" "$ROOT/pi/skills/orch-plan/SKILL.md" | sed "1,/^---$/d")" ] && [ "$(grep "^description:" "$ROOT/skills/orch-plan/SKILL.md" | cut -d" " -f2- | sed "s/^\"//; s/\"$//; s/\\\\\"/\"/g")" = "$(grep "^description:" "$ROOT/pi/skills/orch-plan/SKILL.md" | cut -d" " -f2- | sed "s/^\"//; s/\"$//; s/\\\\\"/\"/g")" ]'
newrepo pi66; mkdir -p docs/adr
printf -- '- **Discount**: money off an order total, in paise. Avoid: coupon\n' > docs/glossary.md
printf '# Money is whole paise\n' > docs/adr/0001-money.md; git add docs && git commit -qm docs
export ORCH_CONFIG_FILE="$WORK/config66/config.json" PI_CODING_AGENT_DIR="$WORK/pi-agent66"; mkdir -p "$WORK/config66"
printf '{"mode": "subagent"}\n' > "$ORCH_CONFIG_FILE"
export AI_AGENT=pi
printf '# Plan: t\nBranch: feature/pi66\nCheck command: true\nSetup command: none\nIsolation: shared\nLead: lead (pi)\nLead mode: off\nWorkers: coder (pi)\nReviewer: reviewer (pi)\n\n## [x] M1: Discount column\nDepends on: none\nDoor: one-way (adds a column to orders)\nReview: yes\nLikely files: one.txt\nGoal: orders get a discount\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
out=$("$ORCH" lead plan 2>&1)
check "subagent: orch lead plan has the subagent note and the ask-first step" 'grep -q "^SUBAGENT MODE" <<<"$out" && grep -q "^## 2a. Ask before you plan" <<<"$out"'
mkdir -p "$PI_CODING_AGENT_DIR/agents"
printf -- '---\nname: reviewer\n---\n\n%s\n\nold reviewer text\n' "<!-- written by \`orch setup\` (herdr-orchestra). orch rewrites this file; delete this line to keep your own edits. -->" > "$PI_CODING_AGENT_DIR/agents/reviewer.md"
printf -- '---\nname: coder\n---\nmy own coder\n' > "$PI_CODING_AGENT_DIR/agents/coder.md"
out=$("$ORCH" lead run 2>&1)
check "an orch-written reviewer subagent from an older orch is refreshed with the two questions" 'grep -q "^UPDATED .*reviewer.md: the reviewer subagent now has this orch.s instructions" <<<"$out" && grep -q "BLOCKER: \[rules: <the rule>\]" "$PI_CODING_AGENT_DIR/agents/reviewer.md" && ! grep -q "old reviewer text" "$PI_CODING_AGENT_DIR/agents/reviewer.md"'
check "…a subagent file the developer wrote is left alone" 'grep -qx "my own coder" "$PI_CODING_AGENT_DIR/agents/coder.md" && ! grep -q "coder.md" <<<"$out"'
out=$("$ORCH" lead run 2>&1)
check "…and nothing is rewritten when it is current" '! grep -q "^UPDATED" <<<"$out"'
"$ORCH" start >/dev/null 2>&1; out=$("$ORCH" sub next 2>&1); T=$(sed -n "s/^TASK //p" <<<"$out")
check "subagent: the task file has the project rules and asks for proof on a hard-to-undo milestone" '[ -f "$T" ] && grep -q "^## Project rules" "$T" && grep -q "^- \*\*Discount\*\*" "$T" && grep -q "^- docs/adr/0001-money.md: Money is whole paise" "$T" && grep -q "^## Hard to undo: show proof" "$T"'
echo 1 > one.txt; "$ORCH" check M1 >/dev/null 2>&1; out=$("$ORCH" sub "done" M1 2>&1); code=$?
check "subagent: a hard-to-undo milestone is held, and the proof is the coder's PROOF line" '[ $code -eq 7 ] && grep -q "^HELD M1 for approval — hard to undo: adds a column to orders" <<<"$out" && grep -q "^Proof from the coder: the coder.s PROOF: line, in the lead.s chat" <<<"$out"'
unset ORCH_CONFIG_FILE PI_CODING_AGENT_DIR AI_AGENT

echo "54. an all-Codex team: sandbox doors, thinking levels, models found by asking Codex"
CX="$WORK/cxbin"; mkdir -p "$CX"
cat > "$CX/codex" <<'FAKE'
#!/bin/sh
case "$*" in
  "debug models")
    [ -f "$CODEX_FAKE_FAIL" ] && { echo "boom" >&2; exit 1; }
    echo "WARNING: some noise first" >&2
    cat <<'JSON'
{"models": [
 {"slug": "gpt-6.3-sol", "description": "Fast, go-to model for coding and everyday work.", "visibility": "list", "upgrade": null, "priority": 1},
 {"slug": "gpt-7-astra", "description": "Our most capable model.", "visibility": "list", "upgrade": null, "priority": 2},
 {"slug": "gpt-6.2-sol", "description": "Previous generation model for coding.", "visibility": "list", "upgrade": null, "priority": 3},
 {"slug": "gpt-6-luna", "description": "Fast and affordable model for easier tasks.", "visibility": "list", "upgrade": null, "priority": 7},
 {"slug": "gpt-5.6-luna", "description": "Legacy fast model.", "visibility": "list", "upgrade": {"model": "gpt-6-luna"}, "priority": 10},
 {"slug": "gpt-x-luna", "description": "Secret.", "visibility": "hide", "upgrade": null, "priority": 0}
]}
JSON
    ;;
  --help|-h) echo "Usage: codex [OPTIONS]"; echo "  -c, --config <key=value>"; echo "  -m, --model <MODEL>"; echo "      --approve-for-me";;
  --version) echo "codex-cli 0.172.0";;
esac
FAKE
chmod +x "$CX/codex"
export CODEX_FAKE_FAIL="$WORK/cx-fail"
DSH="$WORK/share-dx"
out=$(ORCH_MODELS_DISCOVER=1 ORCH_SHARE="$DSH" PATH="$CX:$PATH" "$ORCH" models 2>&1)
check "orch models asks codex: the newest Sol fills medium (low thinking) and high (medium thinking), Luna small (high thinking)" 'grep -qE "^gpt-6.3-sol@medium +high +codex" <<<"$out" && grep -qE "^gpt-6.3-sol@low +medium +codex" <<<"$out" && grep -qE "^gpt-6-luna@high +small +codex" <<<"$out"'
check "…the shipped Codex entries make way, hidden, legacy and Astra models are not used" '! grep -qE "^(gpt-6.2-sol|gpt-x-luna|gpt-5.6|gpt-7-astra)" <<<"$out" && grep -q "codex models found by \`codex debug models\`: gpt-6-luna, gpt-6.3-sol (not used, the tool calls them legacy: gpt-5.6-luna, gpt-6.2-sol)" <<<"$out"'
check "…the answer is cached in the share folder" 'grep -q "gpt-6.3-sol" "$DSH/models-codex.json"'
touch "$CODEX_FAKE_FAIL"
out=$(ORCH_MODELS_DISCOVER=1 ORCH_SHARE="$DSH" PATH="$CX:$PATH" "$ORCH" models 2>&1)
check "a fresh cached answer is used without asking again" 'grep -qE "^gpt-6.3-sol@medium +high" <<<"$out"'
out=$(ORCH_MODELS_DISCOVER=1 ORCH_MODELS_TTL_S=0 ORCH_SHARE="$DSH" PATH="$CX:$PATH" "$ORCH" models 2>&1)
check "when codex fails, the older cached answer still counts" 'grep -qE "^gpt-6.3-sol@medium +high" <<<"$out"'
out=$(ORCH_MODELS_DISCOVER=1 ORCH_SHARE="$WORK/share-dx2" PATH="$CX:$PATH" "$ORCH" models 2>&1)
check "when codex fails and nothing is cached, the shipped Codex entries are used" 'grep -qE "^gpt-6.2-sol@medium +high" <<<"$out" && grep -qE "^gpt-6.2-sol@low +medium" <<<"$out" && grep -qE "^gpt-6-luna@high +small" <<<"$out" && ! grep -q "found by" <<<"$out"'
rm -f "$CODEX_FAKE_FAIL"
out=$(ORCH_MODELS_DISCOVER=0 ORCH_SHARE="$WORK/share-dx3" PATH="$CX:$PATH" "$ORCH" models 2>&1)
check "ORCH_MODELS_DISCOVER=0 keeps the shipped list" 'grep -qE "^gpt-6.2-sol@medium +high" <<<"$out" && [ ! -f "$WORK/share-dx3/models-codex.json" ]'
printf '[discover.codex]\nsmall = { family = "sol", effort = "low" }\n' > "$ORCH_MODELS_FILE"
out=$(ORCH_MODELS_DISCOVER=1 ORCH_SHARE="$DSH" PATH="$CX:$PATH" "$ORCH" models 2>&1)
check "your models.toml can change which family and thinking level fills a tier" 'grep -qE "^gpt-6.3-sol@low +(small|medium)" <<<"$out" && ! grep -q "^gpt-6-luna" <<<"$out"'
rm -f "$ORCH_MODELS_FILE"
out=$(ORCH_MODELS_DISCOVER=1 ORCH_SHARE="$DSH" PATH="$CX:$PATH" "$ORCH" team codex 2>&1)
check "orch team codex uses the models codex reported" 'grep -q "^Workers: codex-1 (codex: gpt-6-luna@high), codex-2 (codex: gpt-6.3-sol@medium)$" <<<"$out" && grep -q "^Reviewer: reviewer (codex: gpt-6.3-sol@medium)$" <<<"$out"'
newrepo cx
out=$("$ORCH" agents launch codex --model gpt-6.2-sol@low)
check "a Codex pane starts with herdr's socket and this repo's .git opened, on Sol with low thinking" '[ "$out" = "codex --approve-for-me -c sandbox_workspace_write.network_access=true -c '"'"'sandbox_workspace_write.writable_roots=[\"$APP/.git\"]'"'"' --model gpt-6.2-sol -c model_reasoning_effort=low" ]'
out=$(cd "$WORK" && "$ORCH" agents launch codex)
check "outside a repo the .git setting is left out and the command still starts" '[ "$out" = "codex --approve-for-me -c sandbox_workspace_write.network_access=true" ]'
check "a kind with no thinking option keeps the whole id as its model (no change for others)" '[ "$("$ORCH" agents launch claude --model sonnet@x)" = "claude --permission-mode acceptEdits --model sonnet@x" ]'
check "a denied model is refused with a thinking level too" '! "$ORCH" agents launch codex --model gpt-6.2-astra@low >/dev/null 2>&1'
printf '# Plan: t\nBranch: feature/cx\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nLead: lead (codex: gpt-6.2-sol@medium)\nWorkers: codex-1 (codex: gpt-6-luna@high @pane:w1:p7), codex-2 (codex: gpt-6.2-sol@medium)\nReviewer: reviewer (codex: gpt-6.2-sol@medium)\n\n## [x] M1: a\nDepends on: none\nTier: high\nModel why: a contract.\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "an all-Codex plan with thinking levels syncs clean: every model rated, high tier reachable" '[ $code -eq 0 ] && ! grep -qiE "WARN.*(high-tier|not in the model catalog|policy)" <<<"$out"'
check "…the model keeps its level and the pane id is still read after it" 'python3 -c "import json,sys;s=json.load(open(\".orchestrate/state.json\"));w=s[\"workers\"];sys.exit(not (w[\"codex-1\"][\"model\"]==\"gpt-6-luna@high\" and \"w1:p7\" in str(w[\"codex-1\"].get(\"pane\")) and w[\"codex-2\"][\"tier\"]==\"high\" and s[\"reviewer_info\"][\"model\"]==\"gpt-6.2-sol@medium\"))"'
check "the high milestone goes to the Sol coder, not the Luna one" '[ "$("$ORCH" pick M1)" = codex-2 ]'
out=$(CODEX_SANDBOX_NETWORK_DISABLED=1 "$ORCH" lead check 2>&1)
check "a lead in Codex's sandbox with the network off is warned, with the command to restart it" 'grep -q "^WARN this pane runs in Codex.s sandbox with the network off" <<<"$out" && grep -q "^    codex --approve-for-me -c sandbox_workspace_write.network_access=true" <<<"$out"'
out=$(CODEX_SANDBOX_NETWORK_DISABLED=1 "$ORCH" lead plan 2>&1 | head -5)
check "…orch lead plan says it at the top too" 'grep -q "^WARN this pane runs in Codex.s sandbox" <<<"$out"'
check "a normal pane gets no sandbox warning" '! "$ORCH" lead check 2>&1 | qgrep -q "Codex.s sandbox"'
out=$(PATH="$CX:$PATH" "$ORCH" doctor codex 2>&1)
check "doctor: the shipped Codex launch keeps both settings and its flags are in --help" '! grep -q "BAD launch" <<<"$out" && [ "$(grep -c "launch flag -c is listed" <<<"$out")" -eq 1 ] && grep -q "launch flag -c is listed" <<<"$out"'
printf '[codex]\nlaunch = "codex --approve-for-me"\n' > "$WORK/cx-agents.toml"
out=$(ORCH_AGENTS_FILE="$WORK/cx-agents.toml" PATH="$CX:$PATH" "$ORCH" doctor codex 2>&1); code=$?
check "doctor: your own Codex launch without the two settings is BROKEN, and says why" '[ $code -ne 0 ] && grep -q "BAD launch has no \`sandbox_workspace_write.network_access=true\`" <<<"$out" && grep -q "BAD launch has no \`sandbox_workspace_write.writable_roots\`" <<<"$out"'
unset CODEX_FAKE_FAIL

echo "orch-explain skill"
check "orch-explain: frontmatter parses as strict YAML (Pi loads it as is) with its name and description" 'python3 -c "
import sys,yaml
f=yaml.safe_load(open(sys.argv[1]).read().split(\"---\")[1])
assert f[\"name\"]==\"orch-explain\" and f[\"description\"].startswith(\"Explain any concept\")
" "$ROOT/skills/orch-explain/SKILL.md"'
check "orch-explain: the 4-part playbook and the 65-char flowchart rule" 'f="$ROOT/skills/orch-explain/SKILL.md"; for h in "Plain-English Summary" "Key Parts Involved" "Visual Flow" "Why It Matters" "under 65 chars wide" "one consistent example"; do grep -qF "$h" "$f" || exit 1; done'
check "orch-explain: the OpenCode and Claude commands carry the same playbook as the skill" 'body=$(sed "1,/^---$/d" "$ROOT/skills/orch-explain/SKILL.md" | sed "1{/^\$/d}"); for c in claude-commands opencode-commands; do [ "$(sed "1,/^---$/d" "$ROOT/$c/orch-explain.md" | sed "/^What to explain: /,\$d" | sed "\${/^\$/d}")" = "$body" ] && grep -q "^What to explain: \$ARGUMENTS" "$ROOT/$c/orch-explain.md" || exit 1; done'
check "orch-explain: the Pi package lists it and npm packs it" 'grep -q "\"./skills/orch-explain\"" "$ROOT/package.json" && python3 -c "import json;import sys;sys.exit(\"./skills/orch-explain\" not in json.load(open(sys.argv[1]))[\"pi\"][\"skills\"])" "$ROOT/package.json"'
check "orch-explain: uninstall and the old-Python fallback name it" '[ "$(grep -c orch-explain "$ROOT/install.sh")" -ge 4 ]'
XH="$WORK/explain-home"; mkdir -p "$XH"
HOME="$XH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" bash "$ROOT/install.sh" --no-herdr-skill >/dev/null 2>&1
check "orch-explain: a fresh install puts it in ~/.agents/skills and the OpenCode command folder" '[ -f "$XH/.agents/skills/orch-explain/SKILL.md" ] && [ -f "$XH/.config/opencode/commands/orch-explain.md" ] && grep -q "orch-explain" "$XH/.local/share/herdr-orchestra/manifest.txt"'
check "orch-explain: agents check sees it once per agent" 'HOME="$XH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" "$XH/.local/bin/orch" agents check >/dev/null 2>&1'
HOME="$XH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" bash "$ROOT/install.sh" --uninstall >/dev/null 2>&1
check "orch-explain: --uninstall removes every copy" '[ -z "$(find "$XH" -name "orch-explain*" -print -quit)" ]'

echo "55. no agent pushes to main: the pre-push guard, plans on main refused, doctor and status report it"
newrepo grd
git init -q --bare "$WORK/grd-remote.git"; git remote add origin "$WORK/grd-remote.git"; git push -q origin main 2>/dev/null
printf '# Plan: t\nBranch: main\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "a plan on main is refused by sync, with the rule" '[ $code -ne 0 ] && grep -q "Branch main is a protected branch" <<<"$out" && grep -q "No agent ever pushes to main" <<<"$out"'
sed -i 's/^Branch: main$/Branch: master/' .orchestrate/plan.md
check "…and so is master" '! "$ORCH" sync >/dev/null 2>&1'
sed -i 's/^Branch: master$/Branch: feature\/grd/' .orchestrate/plan.md
check "no guard before orch runs in the repo" '[ ! -e .git/hooks/pre-push ]'
timeout 120 "$ORCH" autopilot > "$WORK/grd.log" 2>&1; code=$?
check "a run installs the guard by itself (orch start)" '[ $code -eq 0 ] && [ "$(status_of M1)" = merged ] && [ -x .git/hooks/pre-push ] && grep -q "herdr-orchestra main guard v1" .git/hooks/pre-push'
out=$("$ORCH" finish 2>&1); code=$?
check "orch finish still pushes the run's branch with the guard on" '[ $code -eq 0 ] && git --git-dir="$WORK/grd-remote.git" rev-parse -q --verify feature/grd >/dev/null'
before=$(git --git-dir="$WORK/grd-remote.git" rev-parse main)
out=$(git push origin feature/grd:main 2>&1); code=$?
check "git push <branch>:main is refused, with the reason" '[ $code -ne 0 ] && grep -q "orch guard: REFUSED push to main" <<<"$out" && grep -q "no agent pushes to main, even when asked" <<<"$out"'
out=$(git push origin HEAD:main 2>&1); code=$?
check "git push origin HEAD:main is refused" '[ $code -ne 0 ] && grep -q "REFUSED push to main" <<<"$out"'
out=$(git push --force origin HEAD:refs/heads/main 2>&1); code=$?
check "a force push to refs/heads/main is refused" '[ $code -ne 0 ] && grep -q "REFUSED push to main" <<<"$out"'
git switch -q main; git merge -q --ff-only feature/grd
out=$(git push origin main 2>&1); code=$?
check "a plain git push origin main from main is refused" '[ $code -ne 0 ] && grep -q "REFUSED" <<<"$out"'
out=$(git push --all origin 2>&1); code=$?
check "git push --all is refused while it includes main" '[ $code -ne 0 ] && grep -q "REFUSED push to main" <<<"$out"'
out=$(git push origin HEAD:master 2>&1); code=$?
check "master is protected too" '[ $code -ne 0 ] && grep -q "REFUSED push to master" <<<"$out"'
out=$(git push origin :main 2>&1); code=$?
check "deleting main on the remote is refused" '[ $code -ne 0 ] && grep -q "REFUSED push to main" <<<"$out"'
check "…and the remote's main never moved" '[ "$(git --git-dir="$WORK/grd-remote.git" rev-parse main)" = "$before" ]'
git worktree add -q --detach "$WORK/grd-wt" HEAD
out=$(cd "$WORK/grd-wt" && git push origin HEAD:main 2>&1); code=$?
check "a coder's worktree shares the guard" '[ $code -ne 0 ] && grep -q "REFUSED push to main" <<<"$out"'
git switch -q -c fix/ok
check "pushing any other branch still works" 'git push -q origin fix/ok 2>/dev/null && git --git-dir="$WORK/grd-remote.git" rev-parse -q --verify fix/ok >/dev/null'
git push -q --no-verify origin HEAD:trunk; git fetch -q origin; git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/trunk
echo more > grd.txt; git add grd.txt; git commit -qm more     # something new, so git runs the hook
out=$(git push origin HEAD:trunk 2>&1); code=$?
check "the remote's default branch is protected even when it is not called main" '[ $code -ne 0 ] && grep -q "REFUSED push to trunk" <<<"$out"'
git config --add orch.protected release
out=$(git push origin HEAD:release 2>&1); code=$?
check "git config orch.protected adds a branch to the list" '[ $code -ne 0 ] && grep -q "REFUSED push to release" <<<"$out"'
out=$("$ORCH" guard status 2>&1); code=$?
check "orch guard status: on, names every protected branch, exit 0" '[ $code -eq 0 ] && grep -q "No agent ever pushes to main" <<<"$out" && grep -q "ok  pre-push guard is on" <<<"$out" && grep -q "main, master, release, trunk" <<<"$out"'
out=$("$ORCH" guard 2>&1)
check "orch guard again changes nothing" 'grep -q "^GUARD on:" <<<"$out" && [ ! -e .git/hooks/pre-push.orch-orig ]'
printf '#!/bin/sh\ncat > "%s"\nexit 0\n' "$WORK/grd-own-hook.txt" > .git/hooks/pre-push; chmod +x .git/hooks/pre-push
out=$("$ORCH" guard status 2>&1); code=$?
check "status: someone else's pre-push hook means the guard is missing (exit 1)" '[ $code -ne 0 ] && grep -q "BAD pre-push guard is missing" <<<"$out" && grep -q "another pre-push hook is there" <<<"$out"'
out=$("$ORCH" doctor 2>&1); code=$?
check "plain orch doctor reports the missing guard and fails" '[ $code -ne 0 ] && grep -q "^BROKEN  main guard" <<<"$out" && grep -q "BAD pre-push guard is missing" <<<"$out"'
out=$("$ORCH" guard 2>&1)
check "orch guard keeps your own hook and runs it after its check" 'grep -q "your own pre-push hook still runs after it" <<<"$out" && [ -x .git/hooks/pre-push.orch-orig ] && git push -q origin HEAD:fix/ok2 2>/dev/null && grep -q "refs/heads/fix/ok2" "$WORK/grd-own-hook.txt"'
check "…while a push to main is still refused" '! git push origin HEAD:main >/dev/null 2>&1'
out=$("$ORCH" doctor 2>&1)
check "plain orch doctor: guard ok" 'grep -q "^ok      main guard" <<<"$out"'
sed -i 's/main guard v1/main guard v0/' .git/hooks/pre-push
check "a guard from an older orch is updated by orch guard" '"$ORCH" guard status >/dev/null 2>&1; [ $? -ne 0 ] && "$ORCH" guard 2>&1 | qgrep -q "^GUARD updated" && grep -q "main guard v1" .git/hooks/pre-push'
check "orch guard --print gives the hook script" '"$ORCH" guard --print | head -1 | qgrep -q "^#!/bin/sh" && "$ORCH" guard --print | qgrep -q "herdr-orchestra main guard v1"'
check "orch guard --help names the command" '"$ORCH" guard --help 2>&1 | qgrep -q "guard \[status|--print\]"'
mkdir -p .husky; git config core.hooksPath .husky
out=$("$ORCH" guard 2>&1); code=$?
check "hooks kept inside the project (husky): orch writes nothing there and says what to do" '[ $code -ne 0 ] && grep -q "WARN GUARD not installed" <<<"$out" && grep -q "orch guard --print" <<<"$out" && [ ! -e .husky/pre-push ]'
git config --unset core.hooksPath
check "orch guard outside a git repo says so" '! (cd "$WORK" && "$ORCH" guard >/dev/null 2>&1)'
check "orch lead plan outside a git repo still prints the playbook (no guard to install)" '(cd "$WORK" && "$ORCH" lead plan >/dev/null 2>&1)'
newrepo grd2
out=$("$ORCH" lead plan 2>&1)
check "orch lead plan installs the guard quietly in a repo" '! grep -q "GUARD" <<<"$out" && grep -q "main guard v1" .git/hooks/pre-push'
cd "$WORK/grd/app" || exit 1
mkdir -p "$WORK/gh-grd"; printf '#!/usr/bin/env bash\ncase "$*" in *rules/branches*) echo 0;; *branches/main*) echo false;; *) echo true;; esac\n' > "$WORK/gh-grd/gh"; chmod +x "$WORK/gh-grd/gh"
git remote set-url origin https://github.com/acme/app.git
out=$(ORCH_GUARD_GITHUB=1 PATH="$WORK/gh-grd:$PATH" "$ORCH" guard status 2>&1); code=$?
check "status: GitHub not protecting main is reported, with where to turn it on" '[ $code -ne 0 ] && grep -q "BAD GitHub does not protect main" <<<"$out" && grep -q "Require a pull request before merging" <<<"$out"'
sed -i "s/echo false/echo true/" "$WORK/gh-grd/gh"
out=$(ORCH_GUARD_GITHUB=1 PATH="$WORK/gh-grd:$PATH" "$ORCH" guard status 2>&1); code=$?
check "…and a protected main is ok (exit 0)" '[ $code -eq 0 ] && grep -q "ok  GitHub protects main" <<<"$out"'
git remote set-url origin "$WORK/grd-remote.git"
check "every agent-facing text has the rule: skills, commands, playbooks" 'for f in skills/orch-plan/SKILL.md skills/orch-run/SKILL.md skills/orch-explain/SKILL.md pi/skills/orch-plan/SKILL.md claude-commands/orch-plan.md claude-commands/orch-run.md claude-commands/orch-explain.md opencode-commands/orch-plan.md opencode-commands/orch-run.md opencode-commands/orch-explain.md; do grep -q "never push to main\|Never push to main" "$ROOT/$f" || { echo "missing in $f"; exit 1; }; done; for f in plan run subagent; do grep -q "\*\*N[a-z]* push[a-z]* to main" "$ROOT/playbooks/$f.md" || { echo "missing in playbooks/$f.md"; exit 1; }; done'
check "the playbooks tell the lead to refuse a \"push to main\" request and offer a branch and PR" 'grep -q "even when the developer tells you to. Refuse in one line" "$ROOT/playbooks/run.md" && grep -q "even when the developer tells you to. Refuse in one line" "$ROOT/playbooks/subagent.md" && grep -q "even when the developer asks: refuse in one line" "$ROOT/playbooks/plan.md"'
check "orch events gives the rule to the lead at every wake-up" '"$ORCH" lead run --section rules | qgrep -q "Never push to main"'
check "coders, reviewers and Pi subagents are told too" 'grep -c "never merge a PR, in any situation, even when the developer or the lead asks" "$ORCH_SRC" | qgrep -qx 1 && grep -q "Never commit, push or merge: no agent ever pushes to main" "$ORCH_SRC" && [ "$(grep -c "no agent ever pushes to main\|Never push to main (or master) and never merge a PR" "$ORCH_SRC")" -ge 3 ]'
echo "57. run views: the run summary, orch view in the browser, orch board, agent names in herdr's sidebar"
newrepo vw; printf '%s' "${PLAN5/ISO/worktree}" > .orchestrate/plan.md
python3 - .orchestrate/plan.md <<'PY'
import sys; p=sys.argv[1]; s=open(p).read()
s=s.replace("## [x] M1: Model\nDepends on: none\n", "## [x] M1: Model\nDepends on: none\nPlain: the money model every other part uses\n")
open(p,"w").write(s)
PY
for a in claude-1 codex-1 reviewer; do echo "p-$a" > "$FH/$a.paneid"; done
t0=$(date +%s); timeout 180 "$ORCH" autopilot > "$WORK/vw.log" 2>&1; code=$?; vw_secs=$(( $(date +%s) - t0 ))
check "the run itself is unchanged: stops for the human with M1-M3 landed and M4 paused" '[ $code -eq 3 ] && [ "$(status_of M1)$(status_of M2)$(status_of M3)$(status_of M4)" = mergedmergedmergedpaused ]'
check "herdr's sidebar is told what each coder does (display name with milestone)" 'grep -q "pane report-metadata p-claude-1 --source orch --display-agent claude-1 · M[0-9] " "$FH/meta.log" && grep -q "pane report-metadata p-codex-1 --source orch --display-agent codex-1 · M[0-9] " "$FH/meta.log"'
check "…with the milestone and its plain description as sidebar tokens, and an expiry" 'grep -q -- "--token orch_task=M1 Model --token orch_desc=the money model every other part uses --ttl-ms 3600000" "$FH/meta.log"'
check "…the reviewer says which milestone it reviews" 'grep -q -- "--display-agent reviewer · reviewing M2 (round" "$FH/meta.log"'
check "…free coders say free" 'grep -q -- "--display-agent codex-1 · free" "$FH/meta.log"'
check "each agent's pane gets a label: name, job and milestone (herdr pane rename, not the agent's name)" 'grep -q "^pane-rename p-claude-1 claude-1 · coder · M[0-9]$" "$FH/team.log" && grep -q "^pane-rename p-reviewer reviewer · reviewer$" "$FH/team.log" && ! grep -q "^rename p-" "$FH/team.log"'
check "…a coder moving on gets a new label, a freed one loses its milestone, and only changes are sent" 'grep -q "^pane-rename p-codex-1 codex-1 · coder$" "$FH/team.log" && [ "$(grep -c "^pane-rename p-claude-1 claude-1 · coder · M1$" "$FH/team.log")" -le 1 ] && [ "$(grep "^pane-rename p-claude-1 " "$FH/team.log" | sort -u | wc -l)" -ge 2 ]'
n0=$(grep -c "^pane-rename" "$FH/team.log"); ORCH_PANE_LABELS=0 "$ORCH" team up >/dev/null 2>&1; "$ORCH" status >/dev/null 2>&1
check "…ORCH_PANE_LABELS=0 turns labels off; a save with nothing changed sends none" '[ "$(grep -c "^pane-rename" "$FH/team.log")" -eq "$n0" ]'
"$ORCH" team up >/dev/null 2>&1
check "…orch team up gives every label again (a restart loses them)" '[ "$(grep -c "^pane-rename" "$FH/team.log")" -ge $((n0 + 3)) ]'
check "…the Space line counts the run, with who needs you" 'grep -q "workspace report-metadata w1 --source orch --token orch=orch: 3/4 landed · 1 needs you" "$FH/meta.log"'
check "only changes are sent: never the same name twice in a row for one agent" 'python3 - "$FH/meta.log" <<PY
import sys
last = {}
for l in open(sys.argv[1]):
    k = l.split()[2]
    if last.get(k) == l: sys.exit(1)
    last[k] = l
PY'
out=$("$ORCH" status --json); code=$?
check "orch status --json: the stable run summary (view 1) with counts" '[ $code -eq 0 ] && python3 -c "import json,sys;d=json.loads(sys.argv[1]);c=d[\"counts\"];sys.exit(not (d[\"view\"]==1 and c==dict(total=4,landed=3,needs_you=1,active=0,waiting=0)))" "$out"'
check "…each milestone has its plain description, or its title when the plan has none" 'python3 -c "import json,sys;m={x[\"id\"]:x for x in json.loads(sys.argv[1])[\"milestones\"]};sys.exit(not (m[\"M1\"][\"desc\"]==\"the money model every other part uses\" and m[\"M2\"][\"desc\"]==\"Endpoint\" and m[\"M4\"][\"group\"]==\"needs_you\" and m[\"M3\"][\"deps\"]==[\"M1\",\"M2\"]))" "$out"'
check "…the agents and the recent status changes are in it" 'python3 -c "import json,sys;d=json.loads(sys.argv[1]);sys.exit(not ({a[\"name\"] for a in d[\"agents\"]}=={\"claude-1\",\"codex-1\",\"reviewer\"} and d[\"recent\"] and d[\"recent\"][0][\"ts\"]>=d[\"recent\"][-1][\"ts\"]))" "$out"'
out=$("$ORCH" board --once --no-color)
check "orch board draws the milestones with their descriptions and who needs you" 'grep -q "M4 Totals .*NEEDS YOU" <<<"$out" && grep -q "the money model every other part uses" <<<"$out" && grep -q "3 of 4 landed · 1 needs you" <<<"$out" && grep -q "^AGENTS" <<<"$out"'
out=$("$ORCH" board --once --no-color --tab agents)
check "orch board --tab agents: the top lines, the tab bar and only the agents" 'grep -q "3 of 4 landed · 1 needs you" <<<"$out" && grep -qF "[2 Agents]" <<<"$out" && grep -qE "^ [^ ]+ reviewer " <<<"$out" && ! grep -q "M4 Totals" <<<"$out" && grep -qF "[enter] details ([j] there: jump to that agent)" <<<"$out"'
out=$("$ORCH" board --once --no-color --tab tokens)
check "…--tab tokens: only the token part; milestones show on the Milestones tab" 'grep -qF "[3 Tokens]" <<<"$out" && grep -q "3 of 4 landed" <<<"$out" && ! grep -q "M4 Totals" <<<"$out" && ! grep -q "^ [^ ]+ reviewer " <<<"$out"'
out=$("$ORCH" board --once --no-color --tab milestones)
check "…--tab milestones: the milestones and the last events, no agents" 'grep -qF "[1 Milestones]" <<<"$out" && grep -q "M4 Totals .*NEEDS YOU" <<<"$out" && ! grep -qE "^ [^ ]+ reviewer " <<<"$out"'
out=$("$ORCH" board --once --no-color --tab nope 2>&1); code=$?
check "…an unknown tab is refused with the usage" '[ $code -ne 0 ] && grep -q "usage: orch board" <<<"$out"'
python3 -c "import json;p='.orchestrate/state.json';d=json.load(open(p));d['workers']['a-really-long-coder-name']=dict(d['workers']['codex-1'], task=None);json.dump(d,open(p,'w'))"
out=$("$ORCH" board --once --no-color --tab agents)
check "…long agent names show in full, never cut" 'grep -q "a-really-long-coder-name " <<<"$out" && ! grep -q "a-really-long-cod…" <<<"$out"'
python3 -c "import json;p='.orchestrate/state.json';d=json.load(open(p));d['workers'].pop('a-really-long-coder-name');json.dump(d,open(p,'w'))"
# the live board as herdr's popup runs it: in a terminal. Herdr closes a popup the moment its program ends
INPTY="python3 -I $ROOT/tests/sim/inpty.py"; BSH="$ROOT/view/herdr-plugin/board.sh"
out=$(PATH="$ROOT/bin:$PATH" $INPTY q 2 4 sh "$BSH")
check "the board popup stays open in a terminal and draws the run until q" '[[ "$out" == *"M4 Totals"* && "$out" == *"EXIT 0" ]] && grep -q "closed by .q. after" "$ORCH_SHARE/board-last-close.log"'
# ...and as herdr itself starts it: the manifest's command, in the repo given with --cwd, not in the plugin folder
mkdir -p "$APP/sub"; HPOP="python3 -I $ROOT/tests/sim/herdr_popup.py $ROOT/view/herdr-plugin board"
out=$(PATH="$ROOT/bin:$PATH" $HPOP "$APP" q 2 4)
check "the board popup started the way herdr starts it (in the repo, manifest command) stays open until q" '[[ "$out" == *"M4 Totals"* && "$out" == *"EXIT 0" && "$out" != *"cannot open"* ]]'
out=$(PATH="$ROOT/bin:$PATH" $HPOP "$APP/sub" "" 0 2.5)
check "…also from a folder inside the repo" '[[ "$out" == *"M4 Totals"* && "$out" == *RUNNING ]]'
: > "$FH/team.log"; out=$(PATH="$ROOT/bin:$PATH" $HPOP "$APP" '2|k|\r|j' 1.5 7)
check "Enter on an agent in the board popup opens its details; j there jumps to it and closes the popup" '[[ "$out" == *"orch board · agent"* && "$out" == *"[j] jump to its pane"* && "$out" == *"EXIT 0" ]] && grep -q "^focus reviewer" "$FH/team.log" && grep -q "closed by j (jumped to reviewer)" "$ORCH_SHARE/board-last-close.log"'
: > "$FH/team.log"; out=$(PATH="$ROOT/bin:$PATH" $INPTY '2|k|\r' 1.5 4 "$ORCH" board)
check "…Enter alone no longer jumps: it only opens the details" '[[ "$out" == *"orch board · agent"* && "$out" == *RUNNING ]] && ! grep -q "^focus" "$FH/team.log"'
: > "$FH/team.log"; out=$(PATH="$ROOT/bin:$PATH" $INPTY '2|k|\r|j' 1.5 5 "$ORCH" board)
check "…in a pane of its own (not the popup) j jumps and the board stays open" '[[ "$out" == *RUNNING && "$out" == *"jumped to reviewer"* ]] && grep -q "^focus reviewer" "$FH/team.log"'
out=$(PATH="$ROOT/bin:$PATH" $INPTY '2|k|\r|\x7f|q' 1.5 6 "$ORCH" board)
check "…Backspace goes back from the details to the Agents tab, q then closes the board" 'python3 - "$out" <<PY
import re, sys
o = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", sys.argv[1])
i = o.rfind("orch board · agent")
sys.exit(0 if i >= 0 and "[2 Agents]" in o[i:] and o.rstrip().endswith("EXIT 0") else 1)
PY'
out=$(PATH="$ROOT/bin:$PATH" $INPTY '3|\x1b[B|\r|\x1b|q' 1.5 6 "$ORCH" board)
check "…on the Tokens tab ↓ picks an agent and Enter opens its details; Esc goes back to the Tokens tab" 'python3 - "$out" <<PY
import re, sys
o = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", sys.argv[1])
i = o.rfind("orch board · agent")
sys.exit(0 if i >= 0 and "›" in o and "[3 Tokens]" in o[i:] and o.rstrip().endswith("EXIT 0") else 1)
PY'
out=$(PATH="$ROOT/bin:$PATH" $INPTY '3|\t|\x1b[D|\x1b[D|q' 1.5 6 "$ORCH" board)
check "the live board opens on Milestones; 3 shows Tokens, Tab goes on to Skills, ← back to Tokens and Agents" 'python3 - "$out" <<PY
import re, sys
o = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", sys.argv[1])
seen = [m.group(1) for m in re.finditer(r"\[(\d) (?:Milestones|Agents|Tokens|Skills)\]", o)]
order = [s for i, s in enumerate(seen) if i == 0 or seen[i - 1] != s]
sys.exit(0 if order[:5] == ["1", "3", "4", "3", "2"] and o.rstrip().endswith("EXIT 0") else 1)
PY'
out=$(PATH="$ROOT/bin:$PATH" $INPTY '2|\x1b[C|1|f|q|q' 1.5 7 "$ORCH" board)
check "…→ moves to the next tab; f still opens the changed files from any tab, q comes back" '[[ "$out" == *"[3 Tokens]"* && "$out" == *"[1 Milestones]"* && "$out" == *"orch board · changed files"* && "$out" == *"EXIT 0" ]]'
out=$(PATH="$ROOT/bin:$PATH" $INPTY "\\x1b[I" 0.1 2.5 sh "$BSH")
check "…what a terminal sends as the popup opens does not close it" '[[ "$out" == *RUNNING ]]'
cp .orchestrate/state.json "$WORK/state.keep"
python3 -c "import json;p='.orchestrate/state.json';d=json.load(open(p));d['lead']='oops';json.dump(d,open(p,'w'))"
out=$(PATH="$ROOT/bin:$PATH" $INPTY "" 0 2.5 sh "$BSH")
check "…a run it cannot draw: the board stays open, names the error and saves the traceback" '[[ "$out" == *"could not draw this run: TypeError"* && "$out" == *RUNNING ]] && grep -q "Traceback" "$ORCH_SHARE/board-error.log"'
cp "$WORK/state.keep" .orchestrate/state.json
mkdir -p "$WORK/crashbin"; printf '#!/bin/sh\necho "Traceback: boom" >&2; exit 1\n' > "$WORK/crashbin/orch"; chmod +x "$WORK/crashbin/orch"
out=$(PATH="$WORK/crashbin:$PATH" $INPTY "" 0 2.5 sh "$BSH")
check "…orch board ending with an error keeps the popup open with the error and where it is saved" '[[ "$out" == *"orch board stopped by itself (exit 1"* && "$out" == *"Traceback: boom"* && "$out" == *"Press any key to close"* && "$out" == *RUNNING ]] && grep -q "boom" "$ORCH_SHARE/board-error.log"'
out=$(PATH="$WORK/crashbin:$PATH" $INPTY x 1 3 sh "$BSH")
check "…and a key closes it" '[[ "$out" == *"EXIT 1" ]]'
# what each milestone changed (orch changes, the board's [f] screen): read-only git
out=$("$ORCH" changes M1 --json)
check "orch changes: a landed milestone shows the files its commit added to the branch, with +/- and A/M" 'python3 -c "
import json,sys; d=json.loads(sys.argv[1]); f={x[\"path\"]:x for x in d[\"files\"]}
sys.exit(not (d[\"kind\"]==\"landed\" and f[\"a.txt\"][\"status\"]==\"A\" and f[\"a.txt\"][\"add\"]==1 and f[\"shared.txt\"][\"status\"]==\"M\" and (f[\"shared.txt\"][\"add\"],f[\"shared.txt\"][\"del\"])==(1,1) and d[\"totals\"]=={\"files\":2,\"add\":2,\"del\":1}))" "$out"'
m1c=$(git log --format=%H -E --grep="^Milestone: M1$" feature/cat)
check "…the commit it landed as is saved when it merges" '[ -n "$m1c" ] && [ "$(python3 -c "import json;print(json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M1\"][\"landed\"])")" = "$m1c" ]'
cp .orchestrate/state.json "$WORK/state.ch"
stpy 'for t in st["tasks"].values(): t.pop("landed", None)'
check "…a run from an older orch (nothing saved) finds it by its Milestone line" '"$ORCH" changes M1 --json | python3 -c "import json,sys;d=json.load(sys.stdin);sys.exit(d[\"commit\"]!=sys.argv[1])" "$m1c"'
cp "$WORK/state.ch" .orchestrate/state.json
out=$("$ORCH" changes M1 shared.txt --no-color)
check "orch changes M1 <file>: that file's diff" 'grep -q "^-base$" <<<"$out" && grep -q "^@@ " <<<"$out" && grep -q "^diff --git a/shared.txt b/shared.txt" <<<"$out"'
out=$("$ORCH" changes M1 ../../etc/passwd 2>&1); code=$?
check "…only a file the milestone changed: nothing else can be read through it" '[ $code -ne 0 ] && grep -q "is not one of M1.s changed files" <<<"$out" && ! grep -q "root:" <<<"$out"'
out=$("$ORCH" changes --no-color)
check "orch changes: one line per milestone, and the ones not started say so" 'grep -q "^M1 .* 2 files  +2 −1  (landed)" <<<"$out" && grep -q "^M3 .* 1 file  +1 −0  (landed)" <<<"$out" && grep -q "^M4 .*no changes yet" <<<"$out"'
# a coder at work on M4: its worktree as `orch prepare` leaves it, then files changed, added (not in git yet), deleted
WT="$APP/../app-wt/claude-1"; git -C "$WT" switch -q --detach feature/cat
stpy 'st["tasks"]["M4"].update(status="coding", worker="claude-1", dir="'"$WT"'"); st["workers"]["claude-1"]["task"]="M4"'
printf 'base\nedited\n' > "$WT/shared.txt"; mkdir -p "$WT/lib/hooks"; printf 'one\ntwo\nthree\n' > "$WT/lib/hooks/use-totals.ts"
git -C "$WT" rm -q b.txt; printf 'plain\n\033[31mRED\033]0;title\007\n' > "$WT/evil.txt"
before=$(GIT_OPTIONAL_LOCKS=0 git -C "$WT" status --porcelain; md5sum < "$(git -C "$WT" rev-parse --git-dir)/index"; find .git/objects -type f | wc -l; ls -l --time-style=full-iso "$(git -C "$WT" rev-parse --git-dir)/index")
out=$("$ORCH" changes M4 --json)
check "a milestone being built shows the coder's changes so far: changed, new (not in git yet) and deleted files" 'python3 -c "
import json,sys; d=json.loads(sys.argv[1]); f={x[\"path\"]:x for x in d[\"files\"]}
sys.exit(not (d[\"kind\"]==\"live\" and d[\"worker\"]==\"claude-1\" and f[\"shared.txt\"][\"status\"]==\"M\" and f[\"shared.txt\"][\"add\"]>=1
  and f[\"lib/hooks/use-totals.ts\"][\"status\"]==\"A\" and f[\"lib/hooks/use-totals.ts\"][\"untracked\"] and f[\"lib/hooks/use-totals.ts\"][\"add\"]==3
  and f[\"b.txt\"][\"status\"]==\"D\" and \"c.txt\" not in f and not any(p.startswith(\".orch\") for p in f)))" "$out"'
out=$("$ORCH" changes M4 --no-color)
check "…as a folder tree with +/- counts and A/M/D marks" 'grep -q "^lib/hooks/$" <<<"$out" && grep -qE "^ +use-totals.ts +\+3 −0  U$" <<<"$out" && grep -qE "^ +b.txt +\+0 −1  D$" <<<"$out"'
out=$("$ORCH" changes M4 lib/hooks/use-totals.ts --no-color)
check "…a new file nobody added to git yet shows as all added lines" 'grep -q "not added to git yet" <<<"$out" && grep -q "^+three$" <<<"$out"'
out=$("$ORCH" changes M4 evil.txt --no-color)
check "…escape codes inside a file never reach the terminal" '! grep -q $'"'"'\x1b'"'"' <<<"$out" && ! grep -q $'"'"'\x07'"'"' <<<"$out" && grep -q "RED" <<<"$out"'
INPTY="python3 -I $ROOT/tests/sim/inpty.py"
out=$(PATH="$ROOT/bin:$PATH" $INPTY 'f|\r|q|q|q' 1 8 sh "$ROOT/view/herdr-plugin/board.sh")
check "the board popup: f shows the changed files of the milestone being built, Enter a file's diff, q goes back" '[[ "$out" == *"orch board · changed files"* && "$out" == *"M4 Totals"* && "$out" == *"use-totals.ts"* && "$out" == *"orch board · diff"* && "$out" == *"EXIT 0" ]]'
out=$(PATH="$ROOT/bin:$PATH" $INPTY 'f\rqqq' 1 10 sh "$ROOT/view/herdr-plugin/board.sh")
check "…f and Enter arriving together (typed while the board was busy) still open the files, then the diff" '[[ "$out" == *"orch board · changed files"* && "$out" == *"orch board · diff"* && "$out" == *"EXIT 0" ]]'
out=$(PATH="$ROOT/bin:$PATH" $INPTY 'f\rqqq' 0 10 sh "$ROOT/view/herdr-plugin/board.sh")
check "…keys typed before the board has started (a slow start on a busy machine) are kept, not thrown away" '[[ "$out" == *"orch board · changed files"* && "$out" == *"orch board · diff"* && "$out" == *"EXIT 0" ]]'
out=$(PATH="$ROOT/bin:$PATH" $INPTY '\x1b[B|\r|\x1b[C|q|q' 1 6 sh "$ROOT/view/herdr-plugin/board.sh")
check "…↓ picks a milestone and Enter opens its files; → moves to the next milestone" '[[ "$out" == *"M1 Model"*"a.txt"* && "$out" == *"M2 Endpoint"* && "$out" == *"EXIT 0" ]]'
out=$(PATH="$ROOT/bin:$PATH" $INPTY '\x1b[B\r\x1b[Cqq' 1 10 sh "$ROOT/view/herdr-plugin/board.sh")
check "…the same keys arriving all at once (typed while the board was busy) still count one by one" '[[ "$out" == *"M1 Model"*"a.txt"* && "$out" == *"M2 Endpoint"* && "$out" == *"EXIT 0" ]]'
after=$(GIT_OPTIONAL_LOCKS=0 git -C "$WT" status --porcelain; md5sum < "$(git -C "$WT" rev-parse --git-dir)/index"; find .git/objects -type f | wc -l; ls -l --time-style=full-iso "$(git -C "$WT" rev-parse --git-dir)/index")
check "…looking never changes the coder's folder: same files, same git index, no new git objects" '[ "$before" = "$after" ]'
# saved work between steps (waiting for review): the hidden ref, then the coder's folder is not read any more
git -C "$WT" add -A && git -C "$WT" commit -qm "orch wip M4: for review" && git -C "$WT" update-ref refs/orch/feature-cat/M4 HEAD
stpy 'st["tasks"]["M4"].update(status="awaiting-review"); st["workers"]["claude-1"]["task"]=None'
echo later > "$WT/later.txt"
check "saved work waiting for review shows what was handed in" '"$ORCH" changes M4 --json | python3 -c "import json,sys;d=json.load(sys.stdin);f={x[\"path\"] for x in d[\"files\"]};sys.exit(not (d[\"kind\"]==\"saved\" and \"lib/hooks/use-totals.ts\" in f and \"later.txt\" not in f))"'
git update-ref -d refs/orch/feature-cat/M4; git -C "$WT" reset -q --hard feature/cat; git -C "$WT" clean -qfd
# shared folder (subagent mode, Isolation: shared): the main folder against the branch head
cp "$WORK/state.ch" .orchestrate/state.json
stpy 'st["isolation"]="shared"; st["tasks"]["M4"].update(status="coding", worker=None, dir="'"$APP"'"); st["tree_task"]="M4"'
echo sub > sub-new.txt
check "shared folder (subagent mode): the milestone at work shows the main folder's unsaved files" '"$ORCH" changes M4 --json | python3 -c "import json,sys;d=json.load(sys.stdin);f={x[\"path\"] for x in d[\"files\"]};sys.exit(not (d[\"kind\"]==\"live\" and f=={\"sub-new.txt\"}))"'
rm -f sub-new.txt; cp "$WORK/state.ch" .orchestrate/state.json
check "orch status says the live view is off and how to start it" '"$ORCH" status | qgrep -q "^live view: off — \`orch view\`"'
out=$(ORCH_VIEW_PORT=47900 "$ORCH" view --bg 2>&1); code=$?
VU=$(python3 -c "import json;print(json.load(open('.orchestrate/view.json'))['url'])" 2>/dev/null)
check "orch view --bg starts the page on this computer only and prints its link" '[ $code -eq 0 ] && grep -q "^orch view: http://127.0.0.1:479" <<<"$out" && [ -n "$VU" ]'
check "…the page, the summary and the history are served" 'curl -sf "$VU" | qgrep -q "<title>orch view</title>" && curl -sf "${VU}api/state" | python3 -c "import json,sys;sys.exit(json.load(sys.stdin)[\"counts\"][\"landed\"]!=3)" && curl -sf "${VU}api/history" | python3 -c "import json,sys;sys.exit(len(json.load(sys.stdin)[\"events\"])<4)"'
check "…the changed files of a milestone and one file's diff are served" 'curl -sf "${VU}api/changes?m=M1" | python3 -c "import json,sys;d=json.load(sys.stdin);sys.exit(not (d[\"kind\"]==\"landed\" and d[\"totals\"][\"files\"]==2))" && curl -sf "${VU}api/diff?m=M1&f=shared.txt" | python3 -c "import json,sys;d=json.load(sys.stdin);sys.exit(\"-base\" not in d[\"lines\"])"'
check "…no other file can be read through it, and an unknown milestone is refused" 'curl -sf "${VU}api/diff?m=M1&f=../../etc/passwd" | python3 -c "import json,sys;d=json.load(sys.stdin);sys.exit(not (d[\"lines\"]==[] and \"not one of\" in d[\"error\"]))" && [ "$(curl -s -o /dev/null -w "%{http_code}" "${VU}api/changes?m=M99")" = 404 ]'
sse=$(timeout 3 curl -sN "${VU}api/stream" 2>/dev/null)
check "…the live stream sends the run at once" 'grep -q "^event: state" <<<"$sse" && grep -q "^data: {\"view\": 1" <<<"$sse"'
check "…orch status and orch view status show its link" '"$ORCH" status | qgrep -q "^live view: http://127.0.0.1:" && "$ORCH" view status | qgrep -q "orch view is running: http://127.0.0.1:"'
check "…a second orch view does not start another server" '"$ORCH" view --bg | qgrep -q "already running"'
check "…another site can't reach it through a name it controls (only 127.0.0.1 or localhost)" '[ "$(curl -s -o /dev/null -w "%{http_code}" -H "Host: evil.example:80" "${VU}api/state")" = 403 ] && curl -sf -H "Host: localhost" "${VU}api/state" >/dev/null'
check "…it never changes the run: state.json is the same after a page load" 'a=$(md5sum < .orchestrate/state.json); curl -sf "${VU}api/state" >/dev/null; [ "$(md5sum < .orchestrate/state.json)" = "$a" ]'
python3 - <<'PY'
import json; p=".orchestrate/state.json"; s=json.load(open(p))
s["lead"]={"name":"lead","kind":"claude"}; s["lead_mode"]="events"
s["lead_events"]=[{"id":1,"ts":1,"kind":"paused","task":"M4","text":"which currency?","read":None}]
json.dump(s,open(p,"w"))
PY
out=$("$ORCH" events --peek 2>&1)
check "the lead's \"needs you\" event carries the page link to that milestone" 'grep -q "SEE: http://127.0.0.1:[0-9]*/#M4" <<<"$out"'
"$ORCH" view stop >/dev/null
check "orch view stop stops it, and status says so" '"$ORCH" view status | qgrep -q "not running" && ! curl -sf "$VU" >/dev/null'
check "…and the lead's line has no link when the page is off" '! "$ORCH" events --peek 2>&1 | qgrep -q "SEE:"'
python3 - <<'PY'
import json; p=".orchestrate/state.json"; s=json.load(open(p)); s.pop("lead"); s["lead_mode"]="off"; s["lead_events"]=[]; json.dump(s,open(p,"w"))
PY
out=$(ORCH_VIEW_PORT=47930 "$ORCH" view --bg --lan 2>&1)
LU=$(python3 -c "import json;print(json.load(open('.orchestrate/view.json'))['url'])")
check "orch view --lan: a phone link with a secret token, and the page refuses without it" 'grep -q "from your phone: http://.*?t=" <<<"$out" && [ "$(curl -s -o /dev/null -w "%{http_code}" "${LU%%\?*}api/state")" = 403 ] && curl -sf "${LU%%\?*}api/state?t=${LU##*t=}" >/dev/null'
"$ORCH" view stop >/dev/null
out=$("$ORCH" view herdr-config)
check "orch view herdr-config prints the sidebar rows and the popup key" 'grep -q "^\[ui.sidebar.agents\]" <<<"$out" && grep -q "orch_desc" <<<"$out" && grep -q "herdr-orchestra.board.open" <<<"$out"'
linkout=$("$ORCH" view plugin link 2>&1)
check "orch view plugin link prints the key lines to paste into herdr's config" 'grep -q "herdr-orchestra.board.open" <<<"$linkout" && grep -q "prefix+a" <<<"$linkout" && grep -q "plugin_action" <<<"$linkout"'
# herdr 0.9.x default prefix keys (src/main.rs sample config); the board key must not be one of them
check "…and its key is not one of herdr's default keys (prefix+o is herdr's notification key)" '! grep -qE "key = \"prefix\+(\?|s|q|shift\+r|o|w|g|shift\+n|shift\+g|shift\+w|shift\+d|c|shift\+t|p|n|[1-9]|shift\+x|shift\+p|e|h|j|k|l|tab|shift\+tab|v|minus|x|z|r|b|\[)\"" <<<"$linkout"'
check "orch view plugin link links the shipped herdr plugin" 'grep -q "^plugin link .*/view/herdr-plugin$" "$FH/team.log"'
check "…the plugin manifest is valid TOML with the board popup and its action" 'python3 -c "
import tomllib,sys
m=tomllib.load(open(\"$ROOT/view/herdr-plugin/herdr-plugin.toml\",\"rb\"))
sys.exit(not (m[\"id\"]==\"herdr-orchestra.board\" and m[\"min_herdr_version\"]==\"0.7.4\" and m[\"panes\"][0][\"placement\"]==\"popup\" and m[\"actions\"][0][\"id\"]==\"open\"))"'
"$ORCH" view plugin unlink >/dev/null 2>&1
check "…and unlinks it" 'grep -q "^plugin unlink herdr-orchestra.board$" "$FH/team.log"'
# an installed orch links the stable `current` folder, not its own version folder (which updates leave behind)
PS="$WORK/pshare"; mkdir -p "$PS/6.0.0"; cp -r "$ROOT/bin" "$ROOT/view" "$ROOT/VERSION" "$PS/6.0.0/"; ln -sfn "$PS/6.0.0" "$PS/current"
pso(){ ORCH_SHARE="$PS" "$PS/current/bin/orch" "$@"; }
: > "$FH/team.log"; pso view plugin link >/dev/null 2>&1
check "an installed orch links the board plugin at current/view/herdr-plugin, so updates reach the popup" 'grep -q "^plugin link $PS/current/view/herdr-plugin$" "$FH/team.log" && ! grep -q "6.0.0/view" "$FH/team.log"'
check "…it unlinks first, so a link to another folder is replaced, not refused" '[ "$(head -1 "$FH/team.log")" = "plugin unlink herdr-orchestra.board" ]'
pso view plugin unlink >/dev/null 2>&1; : > "$FH/team.log"; rm -f "$FH/plugins"
out=$(pso view plugin refresh 2>&1)
check "orch view plugin refresh does nothing when the plugin was never linked" '[ -z "$out" ] && ! grep -q "^plugin link" "$FH/team.log"'
echo "herdr-orchestra.board  $PS/5.0.0/view/herdr-plugin" > "$FH/plugins"
out=$(pso view plugin refresh 2>&1)
check "…a link made by an older version (herdr lists it, orch left no note) is moved to current" 'grep -q "^plugin link $PS/current/view/herdr-plugin$" "$FH/team.log" && grep -q "re-linked" <<<"$out"'
rm -f "$FH/plugins"; : > "$FH/team.log"; pso view plugin refresh >/dev/null 2>&1
check "…after that orch remembers the link and refreshes it on its own" 'grep -q "^plugin link $PS/current/view/herdr-plugin$" "$FH/team.log"'
# when herdr is unavailable during update/refresh, refresh exits non-zero, marks plugin_refresh_needed, and auto-heals inside herdr
: > "$FH/team.log"
out=$(HERDR=/nonexistent-herdr-bin pso view plugin refresh 2>&1); rc=$?
check "orch view plugin refresh exits non-zero and marks plugin_refresh_needed when herdr fails" '[ "$rc" -ne 0 ] && grep -q "WARN could not re-link" <<<"$out" && grep -q "\"plugin_refresh_needed\": true" "$PS/settings.json"'
env -u HERDR_ENV -u HERDR_PANE_ID ORCH_SHARE="$PS" "$PS/current/bin/orch" config >/dev/null 2>&1
check "…auto-refresh does not run outside herdr" '! grep -q "^plugin link" "$FH/team.log" && grep -q "\"plugin_refresh_needed\": true" "$PS/settings.json"'
HERDR_ENV=1 ORCH_SHARE="$PS" "$PS/current/bin/orch" config >/dev/null 2>&1
check "…auto-refresh re-links the board plugin and clears the flag next time orch runs inside herdr" 'grep -q "^plugin link $PS/current/view/herdr-plugin$" "$FH/team.log" && ! grep -q "plugin_refresh_needed" "$PS/settings.json"'
# unlink clears plugin_refresh_needed too
HERDR=/nonexistent-herdr-bin pso view plugin refresh >/dev/null 2>&1 || true
pso view plugin unlink >/dev/null 2>&1
check "orch view plugin unlink clears plugin_refresh_needed" '! grep -q "plugin_refresh_needed" "$PS/settings.json"'
# board_key_add / transfer_key_add warn cleanly (no NameError) and set plugin_refresh_needed when herdr plugin link fails
pso view plugin link >/dev/null 2>&1
KCFG="$WORK/kcfg"; mkdir -p "$KCFG/herdr"
out=$(XDG_CONFIG_HOME="$KCFG" HERDR=/nonexistent-herdr-bin pso view plugin key 2>&1); rc=$?
check "orch view plugin key warns cleanly without crashing when herdr plugin link fails" '[ "$rc" -eq 0 ] && grep -q "WARN could not refresh" <<<"$out" && grep -q "\"plugin_refresh_needed\": true" "$PS/settings.json"'
# herdr_key_bound ignores comments and handles brackets in preceding fields
cat > "$KCFG/herdr/config.toml" <<'TOML'
[[keys.command]]
key = "prefix+a"
description = "board [popup]"
# command = "herdr-orchestra.board.transfer"
command = "herdr-orchestra.board.open"
TOML
check "herdr_key_bound handles brackets and ignores commented-out command lines" 'XDG_CONFIG_HOME="$KCFG" python3 -c "import sys; sys.path.insert(0, \"$ROOT/bin\"); import orch_main as m; sys.exit(0 if m.herdr_key_bound(\"herdr-orchestra.board.open\") and not m.herdr_key_bound(\"herdr-orchestra.board.transfer\") else 1)"'
pso view plugin unlink >/dev/null 2>&1
check "the installer refreshes the board plugin link after every install and update" 'grep -q "orch\" view plugin refresh" "$ROOT/install.sh"'
# the popup must start in the repo of the pane you were in (herdr starts it in the plugin's own folder otherwise)
OPEN="$ROOT/view/herdr-plugin/open.sh"; mkdir -p "$APP/sub" "$WORK/elsewhere"
popen(){ : > "$FH/team.log"; HERDR_BIN_PATH="$HERDR" HERDR_PLUGIN_CONTEXT_JSON="$1" sh "$OPEN" >/dev/null 2>&1; grep "^plugin pane open" "$FH/team.log"; }
check "board key: the popup opens in the focused pane's folder (herdr's own context field names)" '[[ "$(popen "{\"focused_pane_cwd\":\"$APP\",\"workspace_cwd\":\"$WORK/elsewhere\"}")" == *"--placement popup --cwd $APP" ]]'
check "…a pane in a folder inside the repo keeps that folder" '[[ "$(popen "{\"focused_pane_cwd\":\"$APP/sub\"}")" == *"--cwd $APP/sub" ]]'
check "…a pane outside any repo falls back to the space's folder" '[[ "$(popen "{\"focused_pane_cwd\":\"$WORK/elsewhere\",\"workspace_cwd\":\"$APP\"}")" == *"--cwd $APP" ]]'
check "…a pane outside any repo and a space with a worktree: the worktree's folder" '[[ "$(popen "{\"focused_pane_cwd\":\"$WORK/elsewhere\",\"worktree\":{\"path\":\"$APP\"}}")" == *"--cwd $APP" ]]'
git -C "$APP" worktree add -q --detach "$WORK/wt-board" 2>/dev/null
check "…a coder's worktree pane finds the run in the main repo and keeps the worktree folder" '[[ "$(popen "{\"focused_pane_cwd\":\"$WORK/wt-board\",\"workspace_cwd\":\"$WORK/elsewhere\"}")" == *"--cwd $WORK/wt-board" ]]'
git -C "$APP" worktree remove --force "$WORK/wt-board" 2>/dev/null
check "…the repo with the run is chosen over another repo (the pane's folder is not the run's repo)" '[[ "$(popen "{\"focused_pane_cwd\":\"$ROOT\",\"workspace_cwd\":\"$APP\"}")" == *"--cwd $APP" ]]'
check "…no folder in the context: it still opens, without --cwd" 'o=$(popen "{}"); [[ "$o" == *"--placement popup" && "$o" != *"--cwd"* ]]'
check "the popup program names the folder it is in when that is not a repo" 'o=$(cd "$WORK/elsewhere" && ORCH_BOARD_HOLD_S=0 PATH="$ROOT/bin:$PATH" sh "$ROOT/view/herdr-plugin/board.sh" 2>&1 | head -1); [[ "$o" == "This folder ($WORK/elsewhere) is not a git repo"* ]]'
python3 - <<'PY'
import json; p=".orchestrate/state.json"; s=json.load(open(p)); s["orch_mode"]="subagent"; json.dump(s,open(p,"w"))
PY
check "subagent mode: the summary says there is no event manager, and the board still draws the run" '"$ORCH" status --json | python3 -c "import json,sys;m=json.load(sys.stdin)[\"manager\"];sys.exit(m[\"applies\"] is not False)" && "$ORCH" board --once --no-color | qgrep -q "M4 Totals"'
python3 - <<'PY'
import json; p=".orchestrate/state.json"; s=json.load(open(p)); s["orch_mode"]="panes"; json.dump(s,open(p,"w"))
PY
out=$("$ORCH" doctor 2>&1)
check "orch doctor says which views this herdr supports" 'grep -q "^views   ok  herdr 0.9.5: sidebar names, sidebar rows" <<<"$out"'
echo 0.6.5 > "$FH/version"
out=$("$ORCH" doctor 2>&1)
check "…an older herdr gets names only, and the rest is said" 'grep -q "^views   ok  herdr 0.6.5: sidebar names; the extra sidebar rows and the board popup need herdr 0.7.4+" <<<"$out"'
rm -f "$FH/version"
python3 - "$APP/.orchestrate/plan.md" <<'PY'
import sys; p=sys.argv[1]; s=open(p).read()
s=s.replace("## [x] M4: Totals\nDepends on: none\nOpen questions:\n- none\n","## [x] M4: Totals\nDepends on: none\nOpen questions:\n- none\nNotes from user:\nINR only.\n")
open(p,"w").write(s)
PY
"$ORCH" set M4 pending >/dev/null
timeout 120 "$ORCH" autopilot > "$WORK/vw2.log" 2>&1; code=$?
check "the run finishes as before (ALL_DONE)" '[ $code -eq 0 ] && [ "$(status_of M4)" = merged ]'
check "…the board says all done" '"$ORCH" board --once --no-color | qgrep -q "ALL DONE"'
: > "$FH/meta.log"
out=$("$ORCH" finish --no-push 2>&1); code=$?
check "orch finish works as before and gives every agent its own name back in herdr" '[ $code -eq 0 ] && grep -q "pane report-metadata p-claude-1 --source orch --clear-display-agent --clear-token orch_task --clear-token orch_desc" "$FH/meta.log" && grep -q "workspace report-metadata w1 --source orch --clear-token orch" "$FH/meta.log" && ! grep -q -- "--display-agent" "$FH/meta.log"'

echo "58. the sidebar names never slow the event manager (herdr slow to answer them)"
ONE='# Plan: one
Branch: feature/one
Check command: true
Setup command: none
Isolation: worktree
Max parallel: 1
Workers: claude-1 (claude)
Reviewer: none (developer: test)

## [x] M1: Model
Depends on: none
Open questions:
- none
'
landing_secs(){ python3 -c "
import json
ev=[json.loads(l) for l in open('.orchestrate/events.jsonl')]
print(max(e['ts'] for e in ev if e['to']=='merged') - min(e['ts'] for e in ev))"; }
newrepo fast; printf '%s' "$ONE" > .orchestrate/plan.md; echo p-claude-1 > "$FH/claude-1.paneid"
timeout 120 "$ORCH" autopilot > "$WORK/fast.log" 2>&1; c1=$?; fast=$(landing_secs)
newrepo slow; printf '%s' "$ONE" > .orchestrate/plan.md; echo p-claude-1 > "$FH/claude-1.paneid"; echo 4 > "$FH/slowmeta"
timeout 120 "$ORCH" autopilot > "$WORK/slow.log" 2>&1; c2=$?; slow=$(landing_secs)
check "with herdr taking 4s per sidebar name, the milestone lands as fast as without ($fast s vs $slow s from start to landed)" '[ $c1 -eq 0 ] && [ $c2 -eq 0 ] && [ "$slow" -le $((fast + 2)) ] && [ -s "$FH/meta.log" ]'
check "…and still lands the milestone" '[ "$(status_of M1)" = merged ]'
newrepo off; printf '%s' "$ONE" > .orchestrate/plan.md; echo p-claude-1 > "$FH/claude-1.paneid"
ORCH_SIDEBAR=0 timeout 120 "$ORCH" autopilot > "$WORK/off.log" 2>&1; c3=$?
check "ORCH_SIDEBAR=0 turns the sidebar names off" '[ $c3 -eq 0 ] && [ ! -s "$FH/meta.log" ]'

echo "59. old runs are labelled, and a plan orch does not read is pointed out"
cd "$APP" || exit        # the finished 'off' run: all merged, no event manager
vm=$("$ORCH" status --json)
check "a finished run with nothing going says it is the last run, in the summary, the board and orch status" 'python3 -c "import json,sys;d=json.loads(sys.argv[1]);k=[n[\"kind\"] for n in d[\"notices\"]];sys.exit(0 if k==[\"old_run\"] else 1)" "$vm" && "$ORCH" board --once --no-color | qgrep -q "^! This is the last run" && "$ORCH" status | qgrep -q "^note: This is the last run"'
printf '# Plan: other\n' > .orchestrate/csv-import.md
vm=$("$ORCH" status --json)
check "a plan file with another name is pointed out: orch reads plan.md only" 'python3 -c "import json,sys;d=json.loads(sys.argv[1]);k=[n[\"kind\"] for n in d[\"notices\"]];sys.exit(0 if k==[\"old_run\",\"other_plan\"] else 1)" "$vm" && "$ORCH" board --once --no-color | qgrep -q "csv-import.md is not used: orch only reads .orchestrate/plan.md"'
check "…the files orch writes itself (summary, story, pr-body...) and the lead's questions.md are never mistaken for a plan" 'for f in summary.md summary.prev.md story.md pr-body.md manual-tests.md questions.md; do printf x > .orchestrate/$f; done; ! "$ORCH" status --json | qgrep -q "summary.md is not used"; ! "$ORCH" status --json | qgrep -q "story.md is not used" && ! "$ORCH" status --json | qgrep -q "questions\.md"'
sleep 1; touch .orchestrate/plan.md
check "a plan.md changed after the run says to run orch sync" '"$ORCH" status --json | qgrep -q "\"plan_unsynced\""'
cp .orchestrate/state.json "$WORK/state.keep"
python3 - <<'PY'
import json
p=".orchestrate/state.json"; st=json.load(open(p)); st["tasks"]["M1"]["status"]="coding"; json.dump(st,open(p,"w"))
PY
check "while a milestone is being worked on there is no old-run note and no plan note" '[ "$("$ORCH" status --json | python3 -c "import json,sys;print(len(json.load(sys.stdin)[\"notices\"]))")" = 0 ]'
cp "$WORK/state.keep" .orchestrate/state.json
mv .orchestrate/plan.md "$WORK/plan.keep"
out=$("$ORCH" sync 2>&1); code=$?
check "orch sync with no plan.md names the other plan file and says to rename it" '[ $code -ne 0 ] && grep -q "missing .orchestrate/plan.md (found csv-import.md, but orch only reads plan.md" <<<"$out"'
mv "$WORK/plan.keep" .orchestrate/plan.md
newrepo wp; printf '%s' "$ONE" > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
out=$("$ORCH" sync 2>&1)
check "orch sync with only plan.md has no plan-name warning" '! grep -q "newer than plan.md" <<<"$out"'
sleep 1; printf '# Plan: other\n' > .orchestrate/csv-import.md
out=$("$ORCH" sync 2>&1)
check "orch sync warns when another plan file is newer than plan.md" 'grep -q "csv-import.md is newer than plan.md, but orch only reads plan.md" <<<"$out"'
check "…and still loads plan.md as before" '[ "$(status_of M1)" = pending ]'
check "the empty summary (no run yet) also points out the unread plan" 'rm -f .orchestrate/state.json; "$ORCH" status --json | qgrep -q "\"other_plan\""'

echo "60. a coder's and the reviewer's chat is compacted (/compact) between milestones, never mid-work, never the lead"
CPLAN='# Plan: c
Branch: feature/compact
Check command: true
Setup command: none
Isolation: worktree
Max parallel: 1
Workers: claude-1 (claude)
Reviewer: none (developer: test)

## [x] M1: First
Depends on: none
Open questions:
- none

## [x] M5: Second
Depends on: M1
Open questions:
- none

## [x] M6: Third
Depends on: M5
Open questions:
- none
'
newrepo cmp; printf '%s' "$CPLAN" > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/cmp.log" 2>&1; code=$?
order=$(grep -oE '^claude-1 <- (/compact|Read \.orch-task/M[0-9]+)' "$FH/prompts.log" | sed 's/claude-1 <- //; s/Read .orch-task\///' | tr '\n' ' ')
check "the run lands every milestone" '[ $code -eq 0 ] && [ "$(status_of M1)$(status_of M5)$(status_of M6)" = mergedmergedmerged ]'
check "the coder gets /compact after M1 and after M5, before the next milestone, and never twice in a row ($order)" '[ "$order" = "M1 /compact M5 /compact M6 " ] || [ "$order" = "M1 /compact M5 /compact M6 /compact " ]'
check "the event manager says so, and orch story has a line for it" 'grep -qE "claude-1 finished M1 and is idle: sent /compact so its chat does not keep growing|BUSY claude-1 is compacting its chat after M1 first" "$WORK/cmp.log" && story=$("$ORCH" story) && grep -q "the event manager did: claude-1 finished M1: orch sent /compact so its chat does not keep growing" <<<"$story" && [ "$(grep -c "the event manager did: claude-1.s chat after M1 is now a short summary (/compact)" <<<"$story")" = 1 ] && [ "$(grep -c "the event manager did: claude-1.s chat after M5 is now a short summary (/compact)" <<<"$story")" = 1 ]'
# the "compact is over" line is written by whichever step notices first: the event manager, or the next job sent
newrepo cmprace; printf '%s' "$CPLAN" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null
stpy "st['workers']['claude-1'].update(ctx='M1', compacting={'ts': now - 30, 'after': 'M1', 'cmd': '/compact', 'before': 'M5'})"
"$ORCH" prepare M5 claude-1 >/dev/null && "$ORCH" write-task M5 >/dev/null && "$ORCH" send M5 task.md >/dev/null
check "a compact that ended before the event manager looked still gets its one line in orch story (bug: it was lost about 1 run in 10)" '[ "$(grep -c "claude-1.s chat after M1 is now a short summary (/compact)" <<<"$("$ORCH" story)")" = 1 ] && python3 -c "import json,sys; w=json.load(open(\".orchestrate/state.json\"))[\"workers\"][\"claude-1\"]; sys.exit(0 if \"compacting\" not in w and w[\"ctx\"] == \"M5\" else 1)"'
newrepo cmpoff; printf '%s' "$CPLAN" > .orchestrate/plan.md
ORCH_COMPACT=0 timeout 120 "$ORCH" autopilot > "$WORK/cmpoff.log" 2>&1; code=$?
check "ORCH_COMPACT=0: the same run, no /compact at all" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ] && ! grep -q "/compact" "$FH/prompts.log"'
newrepo cmpcfg; printf '%s' "$CPLAN" > .orchestrate/plan.md
out=$("$ORCH" config compact off 2>&1)
check "orch config compact off is saved and shown" 'grep -q "^compact: off" <<<"$out" && grep -q "^compact: off" <<<"$("$ORCH" config)"'
timeout 120 "$ORCH" autopilot > "$WORK/cmpcfg.log" 2>&1; code=$?
check "…and the run then sends no /compact" '[ $code -eq 0 ] && [ "$(status_of M6)" = merged ] && ! grep -q "/compact" "$FH/prompts.log"'
"$ORCH" config compact on >/dev/null
check "orch config compact on turns it back on and names the tools" 'grep -q "^compact: on — coders and the reviewer on claude, codex, agy, pi get /compact between milestones" <<<"$("$ORCH" config)"'
# the rules, by hand
newrepo cmpr; printf '%s' "${PLAN5/ISO/worktree}" > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" start >/dev/null
stpy "st['workers']['claude-1']['ctx'] = 'M1'; st['tasks']['M1']['status'] = 'needs-fix'"
out=$("$ORCH" prepare M1 claude-1 2>&1); code=$?
check "a fix round of the SAME milestone keeps the chat (no /compact)" '[ $code -eq 0 ] && ! grep -q "/compact" "$FH/prompts.log" 2>/dev/null'
stpy "st['workers']['claude-1']['task'] = None; st['tasks']['M1']['status'] = 'pending'; st['tasks']['M1']['worker'] = None"
echo working > "$FH/claude-1.status"
out=$("$ORCH" prepare M4 claude-1 2>&1); code=$?
check "a coder herdr shows working is never sent /compact" '! grep -q "claude-1 <- /compact" "$FH/prompts.log" 2>/dev/null'
stpy "st['workers']['claude-1']['task'] = None; st['tasks']['M4'].update(status='pending', worker=None)"
echo idle > "$FH/claude-1.status"; echo 3 > "$FH/compact-secs"
out=$("$ORCH" prepare M4 claude-1 2>&1); code=$?
check "another milestone for an idle coder: /compact first, the job waits (exit 3)" '[ $code -eq 3 ] && grep -q "^BUSY claude-1 is compacting its chat after M1 first (/compact); M4 starts there once herdr shows it idle" <<<"$out" && grep -q "^claude-1 <- /compact$" "$FH/prompts.log" && [ "$(status_of M4)" = pending ]'
out=$("$ORCH" status 2>&1)
check "orch status shows it compacting, not free" 'grep -q "worker claude-1 .*state=compacting its chat after M1 (/compact" <<<"$out"'
out=$("$ORCH" pick M4 2>&1); code=$?
check "…it is not picked for work while it compacts" '[ "$out" != claude-1 ]'
out=$("$ORCH" status --json 2>&1)
check "orch status --json (the views) says compacting" 'python3 -c "import json,sys; d=json.loads(sys.argv[1]); a=[x for x in d[\"agents\"] if x[\"name\"]==\"claude-1\"][0]; assert a[\"state\"]==\"compacting\", a" "$out"'
for _ in $(seq 20); do [ "$(cat "$FH/claude-1.status")" = idle ] && break; sleep 0.5; done; sleep 1.2
stpy "st['workers']['claude-1'].pop('compacting'); st['workers']['claude-1']['ctx'] = None"
out=$("$ORCH" prepare M4 claude-1 2>&1); code=$?
check "once compacted it takes the job, with no second /compact" '[ $code -eq 0 ] && [ "$(grep -c "^claude-1 <- /compact$" "$FH/prompts.log")" = 1 ]'
rm -f "$FH/compact-secs"
# the reviewer (agy here, 1.5): compacted before it reviews another milestone
mkdir -p "$WORK/agybin"; printf '#!/bin/sh\necho "Antigravity CLI v1.5.0"\n' > "$WORK/agybin/agy"; chmod +x "$WORK/agybin/agy"
stpy "st['reviewer_info']['ctx'] = 'M9'; st['tasks']['M2']['status'] = 'verifying'"
out=$(PATH="$WORK/agybin:$PATH" "$ORCH" review M2 2>&1); code=$?
check "the reviewer gets /compact before it reviews another milestone; the review waits (awaiting-review)" '[ $code -eq 3 ] && grep -q "^reviewer <- /compact$" "$FH/prompts.log" && [ "$(status_of M2)" = awaiting-review ]'
# AGY: only from 1.2.15
printf '#!/bin/sh\necho "agy 1.2.4"\n' > "$WORK/agybin/agy"
check "AGY older than 1.2.15 is not compacted, and orch says why" 'PATH="$WORK/agybin:$PATH" python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
cmd, why = m.compact_command({}, \"agy\")
assert cmd is None and \"agy 1.2.4 is older than 1.2.15\" in why, why"'
printf '#!/bin/sh\necho "Antigravity CLI v1.5.0"\n' > "$WORK/agybin/agy"
check "AGY 1.5, Claude Code, Codex and Pi get /compact; OpenCode, amp and Hermes never" 'PATH="$WORK/agybin:$PATH" python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
for k in (\"agy\", \"claude\", \"codex\", \"pi\"): assert m.compact_command({}, k)[0] == \"/compact\", k
for k in (\"opencode\", \"amp\", \"hermes\"): assert m.compact_command({}, k)[0] is None, k"'
check "the lead is never compacted" 'python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
st = {\"workers\": {\"c\": {}}, \"reviewer\": \"r\", \"reviewer_info\": {}, \"lead\": {\"name\": \"lead\", \"kind\": \"claude\"}}
assert [n for n, _, _ in m.compact_agents(st)] == [\"c\", \"r\"]"'

echo "61. frontend and backend: a check per side, names two runs can share a machine with, a workspace of several repos"
# a monorepo's sides: `Check web:` + `Side: web` checks only that side; the whole check still runs before finish
newrepo sides
printf '# Plan: t\nBranch: feature/sd\nCheck command: test ! -f broken.txt\nCheck web: test -f shared.txt\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: UI\nSide: web\nDepends on: none\nOpen questions:\n- none\n\n## [x] M4: Totals\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "a plan with a side syncs; the side is saved on the milestone" '[ $code -eq 0 ] && python3 -c "import json; st=json.load(open(\".orchestrate/state.json\")); assert st[\"sides\"]=={\"web\":\"test -f shared.txt\"} and st[\"tasks\"][\"M1\"][\"side\"]==\"web\" and st[\"tasks\"][\"M4\"][\"side\"] is None"'
out=$("$ORCH" check M1 2>&1)
check "orch check M1 runs only its side's check" 'grep -q "^CHECK PASS M1 .*: test -f shared.txt$" <<<"$out"'
check "...and a side's pass is not taken as the whole check (orch finish runs that one)" 'python3 -c "import json; assert not json.load(open(\".orchestrate/state.json\")).get(\"green_tree\")"'
out=$("$ORCH" check M4 2>&1)
check "a milestone with no side gets the whole check" 'grep -q "^CHECK PASS M4 .*: test ! -f broken.txt$" <<<"$out" && python3 -c "import json; assert json.load(open(\".orchestrate/state.json\")).get(\"green_tree\")"'
"$ORCH" start >/dev/null 2>&1; "$ORCH" prepare M1 claude-1 >/dev/null 2>&1; "$ORCH" write-task M1 >/dev/null 2>&1
check "the coder's task names its side's check command" 'grep -q "\"check\": \"test -f shared.txt\"" "$APP/../app-wt/claude-1/.orch-task/M1/task.json" && grep -q "test -f shared.txt" "$APP/../app-wt/claude-1/.orch-task/M1/task.md" && ! grep -q "^Side:" "$APP/../app-wt/claude-1/.orch-task/M1/task.md"'
sed -i 's/^Side: web/Side: mobile/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "an unknown side is refused with the sides there are" '[ $code -ne 0 ] && grep -q "M1 has .Side: mobile., but the plan has no .Check mobile:. line (sides: web)" <<<"$out"'
# two runs on one machine: agent names another going run uses are refused; orch team picks names with the repo's name
newrepo other; OTHER=$APP
printf "$P1" > .orchestrate/plan.md; printf '## [x] M1: a\nDepends on: none\nOpen questions:\n- none\n' >> .orchestrate/plan.md
sed -i 's/^Workers: claude-1 (claude)/Lead: lead (claude)\nWorkers: claude-1 (claude)/' .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
export ORCH_NAME_CHECK=1 ORCH_SHARE_KEEP="$ORCH_SHARE" ORCH_SHARE="$WORK/share61"   # only the run this section starts
mkdir -p "$ORCH_SHARE/active"; printf '{"root": "%s"}' "$OTHER" > "$ORCH_SHARE/active/other.json"
flock "$OTHER/.orchestrate/driver.lock" sleep 60 & HOLDER=$!
sleep 0.3
newrepo clash
printf "$P1" > .orchestrate/plan.md; printf '## [x] M1: a\nDepends on: none\nOpen questions:\n- none\n' >> .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "a name another going run uses is refused, with the folder of that run and a new name to use" '[ $code -ne 0 ] && grep -q "claude-1: this name is already used by the run in $OTHER, which is going now" <<<"$out" && grep -q "e.g. .app-claude-1." <<<"$out"'
sed -i 's/^Workers: claude-1 (claude)/Workers: app-claude-1 (claude)/' .orchestrate/plan.md
check "...a name of its own is fine" '"$ORCH" sync >/dev/null 2>&1'
sed -i 's/^Workers: app-claude-1 (claude)/Lead: lead (claude)\nWorkers: app-claude-1 (claude)/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "two separate runs can't share a lead name either" '[ $code -ne 0 ] && grep -q "^ERROR.*lead: this name is already used" <<<"$out"'
out=$(PATH="$FAKEBIN:$PATH" "$ORCH" team claude --coders 1 2>&1)
check "orch team names the team after the repo while another run uses the plain names" 'grep -q "^NOTE: another run ($OTHER) is going" <<<"$out" && grep -q "^Workers: app-claude-1 (claude: opus)$" <<<"$out" && grep -q "^Reviewer: app-reviewer (claude: opus)$" <<<"$out" && grep -q "^Lead: app-lead (claude" <<<"$out"'
out=$(PATH="$FAKEBIN:$PATH" "$ORCH" team claude --coders 1 --prefix web 2>&1)
check "orch team --prefix picks the names" 'grep -q "^Workers: web-claude-1 (claude: opus)$" <<<"$out"'
kill $HOLDER 2>/dev/null; wait $HOLDER 2>/dev/null; rm -f "$ORCH_SHARE/active/other.json"
out=$(PATH="$FAKEBIN:$PATH" "$ORCH" team claude --coders 1 2>&1)
check "with no other run going, orch team keeps the plain names" 'grep -q "^Workers: claude-1 (claude: opus)$" <<<"$out" && ! grep -q "^NOTE: another run" <<<"$out"'
export ORCH_NAME_CHECK=0 ORCH_SHARE="$ORCH_SHARE_KEEP"
# a workspace: two repos in one folder, one plan, each repo its own run, worktrees, branch, check and PR
W="$WORK/shop"; export FH="$WORK/shop-fh"; mkdir -p "$W/.orchestrate" "$FH"
for r in frontend backend; do mkdir -p "$W/$r"; (cd "$W/$r" && git init -q -b main && git config user.email t@t && git config user.name t && echo base > shared.txt && git add . && git commit -qm init)
  echo "$W/$r-wt/$r-claude-1" > "$FH/$r-claude-1.dir"; echo "$W/$r" > "$FH/$r-reviewer.dir"; done
WSPLAN='# Plan: Discounts
Branch: feature/disc
Repos: frontend, backend
Check command: true
Check backend: test ! -f broken.txt
Check frontend: test -f shared.txt
Isolation: worktree
Max parallel: 1
Workers: claude-1 (claude)
Reviewer: none (developer: test)

## Global instructions
Use INR.

## [x] M5: API
Repo: backend
Depends on: none
Open questions:
- none

## [x] M6: UI
Repo: frontend
Depends on: M5 (the endpoint)
Open questions:
- none
'
printf '%s' "${WSPLAN/Repo: frontend/}" > "$W/.orchestrate/plan.md"
cd "$W" || exit
out=$("$ORCH" sync 2>&1); code=$?
check "in a workspace every milestone needs its repo" '[ $code -ne 0 ] && grep -q "M6 needs .Repo: <one of frontend, backend>." <<<"$out"'
printf '%s' "${WSPLAN/Repo: frontend/Repo: mobile}" > "$W/.orchestrate/plan.md"
out=$("$ORCH" sync 2>&1); code=$?
check "...one of the repos the plan names" '[ $code -ne 0 ] && grep -q "M6 has .Repo: mobile., but .Repos:. names only frontend, backend" <<<"$out"'
printf '%s' "$WSPLAN" > "$W/.orchestrate/plan.md"
out=$("$ORCH" sync 2>&1); code=$?
check "orch sync in the workspace writes one plan per repo and syncs each" '[ $code -eq 0 ] && grep -q "^== frontend ($W/frontend): M6" <<<"$out" && grep -q "^== backend ($W/backend): M5" <<<"$out" && [ "$(grep -c "^OK: 1 tasks" <<<"$out")" = 2 ]'
check "each repo's plan has its milestones, its check, its coders (named after the repo) and the shared sections" 'grep -q "^Workspace: $W$" frontend/.orchestrate/plan.md && grep -q "^Check command: test -f shared.txt$" frontend/.orchestrate/plan.md && grep -q "^Check command: test ! -f broken.txt$" backend/.orchestrate/plan.md && grep -q "^Workers: frontend-claude-1 (claude)$" frontend/.orchestrate/plan.md && grep -q "^Use INR.$" backend/.orchestrate/plan.md && ! grep -q "M5: API" frontend/.orchestrate/plan.md && ! grep -q "^Repos:" frontend/.orchestrate/plan.md'
check "a dependency on another repo's milestone is written repo:Mn" 'grep -q "^Depends on: backend:M5 (the endpoint)$" frontend/.orchestrate/plan.md'
out=$("$ORCH" check M5 2>&1)
check "a command for a milestone goes to its repo" 'grep -q "^CHECK PASS M5 .*: test ! -f broken.txt$" <<<"$out"'
out=$("$ORCH" ready 2>&1)
check "orch ready in the workspace asks every repo; the UI waits for the API" 'grep -q "^== frontend" <<<"$out" && grep -q "^WAIT M6 waits for another repo: backend M5 (pending)$" <<<"$out" && grep -q "^READY M5 API$" <<<"$out"'
timeout 120 "$ORCH" autopilot > "$WORK/ws.log" 2>&1; code=$?
check "orch autopilot in the workspace runs every repo's event manager until all is done" '[ $code -eq 0 ] && [ "$(grep -c "ALL_DONE on feature/disc" "$WORK/ws.log")" = 2 ]'
check "the UI started only after the API landed in the backend" 'grep -q "waiting for another repo: M6 waits for backend M5" "$WORK/ws.log" && python3 -c "
import json; h = lambda r, m: json.load(open(\"$W/\" + r + \"/.orchestrate/state.json\"))[\"tasks\"][m][\"history\"]
landed = min(e[\"ts\"] for e in h(\"backend\", \"M5\") if e[\"to\"] == \"merged\")
started = min(e[\"ts\"] for e in h(\"frontend\", \"M6\") if e[\"to\"] == \"coding\")
assert landed <= started, (landed, started)"'
check "each repo's milestone landed on that repo's own feature branch, checked with its own check" 'git -C backend log --format=%s feature/disc | qgrep -qx API && git -C frontend log --format=%s feature/disc | qgrep -qx UI && ! git -C frontend log --format=%s feature/disc | qgrep -qx API && grep -q "M6 check passed .*(test -f shared.txt)" "$WORK/ws.log" && grep -q "M5 check passed .*(test ! -f broken.txt)" "$WORK/ws.log"'
check "each side's coder worked in its own worktree of its own repo" '[ -f "$W/backend-wt/backend-claude-1/e.txt" ] && [ -f "$W/frontend-wt/frontend-claude-1/g.txt" ] && [ ! -f "$W/frontend-wt/frontend-claude-1/e.txt" ]'
out=$("$ORCH" status 2>&1)
check "orch status in the workspace shows every repo" 'grep -q "^== frontend" <<<"$out" && grep -q "^== backend" <<<"$out" && grep -q "M6 .*merged .*deps=backend:M5" <<<"$out"'
out=$("$ORCH" finish --no-push 2>&1)
check "orch finish in the workspace finishes every repo and removes its coder folders" '[ ! -e "$W/frontend-wt" ] && [ ! -e "$W/backend-wt" ] && [ "$(grep -c "^== " <<<"$out")" = 2 ]'
out=$(cd "$W/frontend" && "$ORCH" status 2>&1)
check "inside one repo, orch works on that repo's run only" '! grep -q "^== " <<<"$out" && grep -q "^  M6 " <<<"$out" && ! grep -q "^  M5 " <<<"$out"'
# a repo with its own run still going is not overwritten
printf '# Plan: own\nBranch: feature/own\nCheck command: true\nIsolation: shared\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: a\nDepends on: none\nOpen questions:\n- none\n' > "$W/backend/.orchestrate/plan.md"
(cd "$W/backend" && "$ORCH" sync >/dev/null 2>&1)
out=$("$ORCH" sync 2>&1); code=$?
check "a workspace sync never overwrites a repo's own run that is still going" '[ $code -ne 0 ] && grep -q "repo backend has its own run going (M1 not landed)" <<<"$out" && grep -q "^# Plan: own" "$W/backend/.orchestrate/plan.md"'
check "the playbook tells the lead about sides and workspaces" 'grep -q "Check <side>:" "$ROOT/playbooks/plan.md" && grep -q "Repos:" "$ROOT/playbooks/plan.md" && grep -q "backend:M" "$ROOT/playbooks/plan.md"'
cd "$WORK" || exit

echo "62. the developer picks the model and thinking level of each milestone and of the reviewer, after the plan"
newrepo mp
printf '%b' '# Plan: Discount\nBranch: feature/mp\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: codex-1 (codex: gpt-6-luna@high), codex-2 (codex: gpt-6.2-sol@medium)\nReviewer: reviewer (codex: gpt-6.2-sol@medium)\n\n## [x] M1: Discount in API\nDepends on: none\nTier: high\nModel why: a contract.\nReview: yes\nOpen questions:\n- none\n\n## [x] M2: Update docs\nDepends on: none\nTier: small\nModel why: docs only.\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
out=$("$ORCH" plan team 2>&1); code=$?
check "orch plan team: a row per milestone and the reviewer, with coder, model and thinking level" '[ $code -eq 0 ] && grep -q "^Step  *What  *Coder  *Model  *Thinking  *Chosen$" <<<"$out" && grep -q "^M1  *Discount in API  *codex-2  *gpt-6.2-sol  *medium  *by level (high)$" <<<"$out" && grep -q "^Reviewer  *checks the reviewed steps  *reviewer  *gpt-6.2-sol  *medium$" <<<"$out"'
check "…and what the developer can pick: the models and thinking levels of the tool, never a denied one" 'grep -q "^You can pick (codex): models gpt-6-luna, gpt-6.2-sol · thinking low, medium, high, xhigh, max$" <<<"$out" && grep -q "^Never allowed: .*\*astra\*" <<<"$out" && ! grep -q "astra," <<<"$out"'
check "orch plan team ends with the question for the picker, the team in one line" 'grep -q "^ASK: Keep this team? (M1 codex-2 gpt-6.2-sol medium; M2 codex-1 or codex-2 gpt-6-luna high; Reviewer reviewer gpt-6.2-sol medium)" <<<"$out"'
out=$("$ORCH" plan show 2>&1)
check "before the run, orch plan show prints the cards, then the team table and its question, then tells the lead to write them in chat" 'c=$(grep -n "^M1 Discount in API" <<<"$out" | cut -d: -f1); t=$(grep -n "^TEAM for Discount" <<<"$out" | cut -d: -f1); a=$(grep -n "^ASK: Keep this team?" <<<"$out" | cut -d: -f1); w=$(grep -n "^SHOW IN CHAT: the developer does not see this output" <<<"$out" | cut -d: -f1); [ -n "$c" ] && [ "$c" -lt "$t" ] && [ "$t" -lt "$a" ] && [ "$a" -lt "$w" ] && grep -q "Write these cards and the team table in your own reply, as they are, before you ask anything" <<<"$out"'
out=$("$ORCH" plan model M2 gpt-6.2-sol low 2>&1); code=$?
check "orch plan model locks a milestone; no coder ran that model, so a new one joins the team" '[ $code -eq 0 ] && grep -q "^LOCKED  M2 to gpt-6.2-sol on low thinking: only codex-3 takes it" <<<"$out" && grep -q "^NEW     coder codex-3 (codex: gpt-6.2-sol@low) joins the team for M2: .orch team up. opens its panel when the run starts" <<<"$out" && grep -q "^Workers: codex-1 (codex: gpt-6-luna@high), codex-2 (codex: gpt-6.2-sol@medium), codex-3 (codex: gpt-6.2-sol@low)$" .orchestrate/plan.md && grep -A1 "^Tier: small" .orchestrate/plan.md | qgrep -qx "Model: gpt-6.2-sol@low"'
out=$("$ORCH" plan team 2>&1)
check "the table shows the choice as locked by the developer" 'grep -q "^M2  *Update docs  *codex-3  *gpt-6.2-sol  *low  *locked by you$" <<<"$out"'
check "orch plan show: only the coder on that model builds it" '"$ORCH" plan show | qgrep -q "^   Built by: codex-3 (gpt-6.2-sol@low) · locked by you to gpt-6.2-sol@low"'
check "the coder's task never gets the Model line (orch's own)" 'grep -q "\"model\", \"tier\"" "$ORCH_SRC"'
out=$("$ORCH" plan model M1 gpt-6.2-sol@medium 2>&1)
check "a model a coder already runs: locked to that coder, nobody new" 'grep -q "^LOCKED  M1 to gpt-6.2-sol on medium thinking: only codex-2 takes it" <<<"$out" && ! grep -q "^NEW" <<<"$out"'
out=$("$ORCH" plan model M1 gpt-6-astra@low 2>&1); code=$?
check "a denied model is refused" '[ $code -ne 0 ] && grep -q "gpt-6-astra@low is not allowed by the model policy" <<<"$out" && ! grep -q astra .orchestrate/plan.md'
out=$("$ORCH" plan model M1 gpt-6-luna@huge 2>&1); code=$?
check "a thinking level the tool doesn't have is refused" '[ $code -ne 0 ] && grep -q "codex has no thinking level .huge.: pick one of low, medium, high, xhigh, max" <<<"$out"'
out=$("$ORCH" plan model reviewer gpt-6-luna high 2>&1); code=$?
check "orch plan model reviewer changes the reviewer's model" '[ $code -eq 0 ] && grep -q "^REVIEWER reviewer now runs gpt-6-luna on high thinking" <<<"$out" && grep -q "^Reviewer: reviewer (codex: gpt-6-luna@high)$" .orchestrate/plan.md'
"$ORCH" start >/dev/null 2>&1
out=$("$ORCH" escalate M2 "out of rounds" 2>&1); code=$?
check "a locked milestone is never escalated to another model" '[ $code -eq 3 ] && grep -q "^NO_ESCALATION M2 (the developer locked it to gpt-6.2-sol@low" <<<"$out"'
out=$("$ORCH" dispatch M2 --to codex-1 2>&1); code=$?
check "dispatch --to a coder on another model is refused for a locked milestone" '[ $code -ne 0 ] && grep -q "M2 is locked to gpt-6.2-sol@low by the developer, and codex-1 runs gpt-6-luna@high" <<<"$out"'
out=$("$ORCH" dispatch M2 --tier high 2>&1); code=$?
check "…and so is --tier" '[ $code -ne 0 ] && grep -q "so --tier does not apply" <<<"$out" && ! python3 -c "import json,sys;sys.exit(not json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M2\"].get(\"go\"))"'
out=$("$ORCH" plan model M2 gpt-6-luna@high 2>&1)
check "the developer changes it later: another lock, and the coder added for the old one is pointed out" 'grep -q "^LOCKED  M2 to gpt-6-luna on high thinking: only codex-1 takes it" <<<"$out" && grep -q "^NOTE    codex-3 (gpt-6.2-sol@low) stays in the team" <<<"$out" && [ "$(grep -c "^Model:" .orchestrate/plan.md)" = 2 ]'
out=$("$ORCH" plan model M2 auto 2>&1); code=$?
check "auto gives the milestone back to its level" '[ $code -eq 0 ] && grep -q "^UNLOCKED M2" <<<"$out" && [ "$(grep -c "^Model:" .orchestrate/plan.md)" = 1 ]'
python3 - <<'PY'
import re; p = ".orchestrate/plan.md"; s = open(p).read()
open(p, "w").write(s.replace("Model: gpt-6.2-sol@medium", "Model: gpt-6-luna@low"))
PY
out=$("$ORCH" sync 2>&1); code=$?
check "a Model line by hand that no coder runs stops sync, with the command that fixes it" '[ $code -eq 2 ] && grep -q "M1 has .Model: gpt-6-luna@low., but no coder in Workers runs gpt-6-luna@low — .orch plan model M1 gpt-6-luna@low. adds one" <<<"$out"'
out=$("$ORCH" lead plan quick 2>&1)
check "the plan playbook asks about models only after the plan is shown, in quick runs too" 'grep -q "^## Let the developer choose the models (from step 10)" <<<"$out" && grep -q "Keep this team?" <<<"$out" && grep -q "M3 sol low" <<<"$out" && grep -q "orch plan model reviewer" <<<"$out"'
check "the playbook says to write the plan and the team in chat first (command output is folded away), then ask, with the team in the question" 'grep -q "Running the command is not showing it" "$ROOT/playbooks/plan.md" && grep -q "Order: plan cards, then the team table, then the question" <<<"$out" && grep -q "the .ASK:. line of the table" <<<"$out" && grep -q "five lines at most in your chat as text" "$ROOT/playbooks/plan.md"'
check "the run playbook keeps the developer's choices and says how to change them" '"$ORCH" lead run --section rules | qgrep -q "The developer.s model choices stay" && grep -q "M3 use luna high" "$ROOT/playbooks/run.md"'
cd "$WORK" || exit

echo "63. the lead is told its own question picker by name (Antigravity: ask_question), or that it has none"
newrepo pk
PK(){ env -u HERDR_PANE_ID "$@" "$ORCH" lead plan 2>&1 | sed -n '/^QUESTION PICKER/p'; }
check "Claude Code: AskUserQuestion, with its limits, for every planning question incl. Keep this team?" 'PK AI_AGENT=claude-code_2-1 | qgrep -q "^QUESTION PICKER you are Claude Code: ask .* your \`AskUserQuestion\` tool (1 to 4 questions per call, 2 to 4 choices each" && PK AI_AGENT=claude | qgrep -q "Keep this team?\" / \"Which step?\" / \"Which model?\" after the plan"'
check "Antigravity (also AI_AGENT=antigravity): ask_question by name, never the choices as plain text" 'PK AI_AGENT=agy | qgrep -q "^QUESTION PICKER you are Antigravity: .*built-in \`ask_question\` tool (the one /grill-me uses" && PK AI_AGENT=antigravity | qgrep -q "Do not write the choices as plain text when you have this tool"'
check "Pi: orch_ask, and how to add it when the package is missing; OpenCode: question" 'PK AI_AGENT=pi | qgrep -q "^QUESTION PICKER you are Pi: .*\`orch_ask\` tool.*pi install npm:herdr-orchestra" && PK AI_AGENT=opencode | qgrep -q "^QUESTION PICKER you are OpenCode: .*your \`question\` tool"'
check "an agent with no known picker asks in chat; an agent orch can't tell gets every name" 'PK AI_AGENT=amp | qgrep -q "^QUESTION PICKER you are amp, and orch knows no question picker for it: ask your planning questions in chat" && PK | qgrep -q "^QUESTION PICKER orch can.t tell which agent you are.*\`ask_question\` (Antigravity)"'
check "…every line says what to do when the tool is missing or refuses: ask in chat (step 2a, point 3)" 'PK AI_AGENT=agy | qgrep -q "If the tool is missing or refuses .* ask in chat instead (step 2a, point 3)"'
echo "$APP" > "$FH/pane-w5:p1.cwd"; echo agy > "$FH/pane-w5:p1.kind"
check "Antigravity leaves no mark in its shell: orch asks herdr which agent runs in this pane" 'HERDR_PANE_ID=w5:p1 "$ORCH" lead plan 2>&1 | qgrep -q "^QUESTION PICKER you are Antigravity: "'
rm -f "$FH/pane-w5:p1.cwd" "$FH/pane-w5:p1.kind"
CXH="$WORK/pk-codex"; mkdir -p "$CXH"
check "Codex, started some way orch can't see: try request_user_input once, then chat and how to turn it on" 'PK CODEX_HOME="$CXH" CODEX_THREAD_ID=t | qgrep -q "^QUESTION PICKER you are Codex (orch can.t see how this Codex was started): try your \`request_user_input\` tool (1 to 3 questions per call.*once. If it answers \"unavailable in Default mode\", the picker is off: ask in chat.*default_mode_request_user_input = true\` under \`\[features\]\` in ~/.codex/config.toml"'
printf '[features]\ndefault_mode_request_user_input = true\n' > "$CXH/config.toml"
check "Codex with the picker on in config.toml: use it" 'PK CODEX_HOME="$CXH" CODEX_THREAD_ID=t | qgrep -q "^QUESTION PICKER you are Codex and its picker is on (turned on in $CXH/config.toml): ask with your \`request_user_input\` tool"'
rm "$CXH/config.toml"; mkdir -p "$WORK/pk-bin"; printf '#!/bin/sh\nexec "$ORCH" lead plan\n' > "$WORK/pk-bin/codex"; chmod +x "$WORK/pk-bin/codex"
PKC(){ env -u HERDR_PANE_ID CODEX_HOME="$CXH" CODEX_THREAD_ID=t ORCH="$ORCH" sh -c "\"$WORK/pk-bin/codex\" $1 2>&1 | sed -n \"/^QUESTION PICKER/p\""; }
check "Codex started by orch's lead command (-c features...=true or --enable): the picker is on" 'PKC "-c features.default_mode_request_user_input=true" | qgrep -q "picker is on (turned on in the command that started this Codex)" && PKC "--enable default_mode_request_user_input" | qgrep -q "picker is on"'
check "Codex opened by hand (no flag): OFF, ask in chat, and tell the developer how to get the picker" 'PKC "--approve-for-me" | qgrep -q "^QUESTION PICKER OFF: you are Codex and its picker is off (this Codex was started without it.*would only answer \"unavailable in Default mode\". Ask your planning questions in chat.*let orch open the lead (\`orch team codex\`)" && PKC "-c features.default_mode_request_user_input=false" | qgrep -q "^QUESTION PICKER OFF"'
check "the picker line comes with the start of the playbook only, not with the quick or full parts" '! AI_AGENT=agy "$ORCH" lead plan full 2>&1 | qgrep -q "^QUESTION PICKER" && ! AI_AGENT=agy "$ORCH" lead plan quick 2>&1 | qgrep -q "^QUESTION PICKER"'
out=$("$ORCH" lead plan 2>&1; "$ORCH" lead plan full 2>&1)
check "the playbook points to the picker line, and Keep this team? uses the same picker" 'grep -q "The \`QUESTION PICKER\` line at the top of this playbook names yours" <<<"$out" && grep -q "Never write the choices as plain text when you have a picker" <<<"$out" && grep -q "Keep this team?.*" <<<"$out" && grep -q "the tool the \`QUESTION PICKER\` line at the top of \`orch lead plan\` named)" <<<"$out"'
check "the shared lead playbooks name no agent and no agent's picker tool: only the QUESTION PICKER line does" '! grep -nE "AskUserQuestion|request_user_input|ask_question|orch_ask|Antigravity|Claude Code|OpenCode|Hermes|grill-me|in Codex|Codex.s \"" "$ROOT/playbooks/plan.md" "$ROOT/playbooks/run.md"'
for k in claude:AskUserQuestion agy:ask_question pi:orch_ask opencode:question; do
  check "…and each agent still gets its own picker by name (${k%%:*})" 'env -u HERDR_PANE_ID AI_AGENT='"${k%%:*}"' "$ORCH" lead plan 2>&1 | qgrep -q "^QUESTION PICKER you are .*\`'"${k#*:}"'\` tool"'
done
cd "$WORK" || exit

echo "64. project setup (orch onboard): what each agent sees, only what is missing, only on this machine or as a PR"
newrepo onb
OBH="$WORK/onb-home"; mkdir -p "$OBH"
OB(){ HOME="$OBH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" "$ORCH" "$@"; }
printf '{"scripts":{"dev":"next dev","test":"vitest","lint":"eslint ."},"dependencies":{"next":"15","@supabase/supabase-js":"2"},"devDependencies":{"vitest":"1"}}\n' > package.json
git add package.json && git commit -qm pkg
out=$(OB onboard --json)
check "a repo with no skills: the stack and commands from its files, and a full setup offered" 'python3 -c "import json,sys; r=json.loads(sys.argv[1]); assert r[\"decide\"]==\"full\" and \"Next.js\" in r[\"stack\"] and \"Supabase\" in r[\"stack\"] and \"Vitest\" in r[\"stack\"] and r[\"commands\"]==[\"npm run dev\",\"npm test\",\"npm run lint\"], r" "$out"'
out=$(OB lead plan 2>&1)
check "orch lead plan starts the setup by itself: PROJECT SETUP points to orch lead onboard, after preflight" 'grep -q "^PROJECT SETUP: this project has no skills for its agents yet" <<<"$out" && grep -q "run \`orch lead onboard\` and follow it" <<<"$out" && grep -q "right after step 1 (preflight)" <<<"$out" && grep -q "You are the LEAD" <<<"$out"'
check "…but never in the quick or full parts, and ORCH_ONBOARD=0 turns it off" '! OB lead plan full 2>&1 | qgrep -q "^PROJECT SETUP" && ! ORCH_ONBOARD=0 OB lead plan 2>&1 | qgrep -q "^PROJECT SETUP"'
out=$(OB lead onboard 2>&1)
check "orch lead onboard: what orch found, then the playbook: gaps only, one picker, only for me or share" 'grep -q "lead playbook: onboard" <<<"$out" && grep -q "^WHAT ORCH FOUND" <<<"$out" && grep -q "^  Stack: Next.js, Supabase, Vitest" <<<"$out" && grep -q "^QUESTION PICKER" <<<"$out" && grep -q "Nothing is written without the developer.s tick" <<<"$out" && grep -q "No outside skill packs" <<<"$out" && grep -q "\*\*Only for me\*\*" <<<"$out" && grep -q "\*\*Share with the repo\*\*" <<<"$out" && grep -q "Never edit, move or delete a skill or rule file the developer already has" <<<"$out"'
mkdir -p .agent/skills/frontend-developer .agent/skills/using-git-worktrees
printf -- '---\nname: frontend-developer\ndescription: Use when building screens\n---\nx\n' > .agent/skills/frontend-developer/SKILL.md
printf -- '---\nname: using-git-worktrees\ndescription: "Use when starting feature work: creates isolated git worktrees"\n---\nx\n' > .agent/skills/using-git-worktrees/SKILL.md
printf '# Agents\nUse the app router.\n' > AGENTS.md
git add -A && git commit -qm skills
out=$(OB onboard --json)
check "skills already there: only the real gaps (Codex can't see them, no commands written down), clash listed" 'python3 -c "import json,sys; r=json.loads(sys.argv[1]); ids=[g[\"id\"] for g in r[\"gaps\"]]; assert r[\"decide\"]==\"gaps\" and \"link:codex\" in ids and \"link:agy\" not in ids and \"commands\" in ids and \"skills\" not in ids and \"agents-md\" not in ids and list(r[\"clash\"])==[\"using-git-worktrees\"] and r[\"agents\"][\"agy\"][\"sees\"]==2 and r[\"agents\"][\"codex\"][\"sees\"]==0, r" "$out"'
OBT(){ OB onboard --json "$@" | python3 -c "import json,sys; r=json.load(sys.stdin); print(sorted(r['agents']), sorted(g['id'] for g in r['gaps']), r['not_in_team'])"; }
check "a Codex lead with no other agent open: only Codex is checked and named, Antigravity (installed) left out" '[ "$(ORCH_AGENT=codex OBT)" = "['"'"'codex'"'"'] ['"'"'clash'"'"', '"'"'commands'"'"', '"'"'empty-skills'"'"', '"'"'link:codex'"'"'] ['"'"'agy'"'"', '"'"'claude'"'"', '"'"'hermes'"'"']" ]'
check "an Antigravity lead that already sees the skills: no link offered for Codex, which is not in the team" 'out=$(ORCH_AGENT=agy OBT); grep -q "^\[.agy.\] " <<<"$out" && ! grep -q "link:" <<<"$out"'
out=$(ORCH_AGENT=agy OB lead onboard 2>&1)
check "orch lead onboard says which agents are in the team and which were left out, and the playbook forbids naming others" 'grep -q "^  Agents in this team: agy (only these are checked and named; installed but not in this team, left out: claude, codex, hermes" <<<"$out" && ! grep -q "^  codex reads" <<<"$out" && ! grep -q "codex can.t see" <<<"$out" && grep -q "Name only the agents in this team" <<<"$out"'
check "orch onboard --all checks every installed agent again" 'ORCH_AGENT=agy OBT --all | qgrep -q "link:codex" && ORCH_AGENT=agy OBT --all | qgrep -q "\[\]$"'
mkdir -p "$FH"; rm -f "$FH"/pane-*.cwd "$FH"/pane-*.kind
echo "$PWD" > "$FH/pane-w7:p1.cwd"; echo codex > "$FH/pane-w7:p1.kind"
echo "$WORK/elsewhere" > "$FH/pane-w7:p2.cwd"; echo agy > "$FH/pane-w7:p2.kind"
check "inside herdr: the agents open on this repo are the team, an agent open on another folder is not" '[ "$(HERDR_ENV=1 OBT | cut -d" " -f1)" = "['"'"'codex'"'"']" ]'
echo "$PWD/src" > "$FH/pane-w7:p2.cwd"
check "…and an Antigravity pane in this repo joins it" 'HERDR_ENV=1 OBT | qgrep -q "^\[.agy., .codex.\]"'
rm -f "$FH"/pane-w7*
check "orch onboard skills lists them with what each is for, the clash marked" 'OB onboard skills | qgrep -q "^using-git-worktrees (.agent/skills/using-git-worktrees) \[clashes with orch in a run\]: Use when starting feature work: creates isolated git worktrees" && OB onboard skills | qgrep -q "^frontend-developer (.agent/skills/frontend-developer) \[empty\]: Use when building screens"'
out=$(OB onboard link .agents/skills .agent/skills 2>&1)
check "orch onboard link: one relative folder link, so Codex sees the same skills (no copy)" 'grep -q "^LINKED .agents/skills -> .agent/skills" <<<"$out" && [ "$(readlink .agents/skills)" = "../.agent/skills" ] && OB onboard --json | python3 -c "import json,sys; r=json.load(sys.stdin); assert r[\"agents\"][\"codex\"][\"sees\"]==2 and len(r[\"skills\"])==2 and not any(g[\"id\"]==\"link:codex\" for g in r[\"gaps\"]), r"'
check "…and never replaces a folder that is already there" '! OB onboard link .agents/skills .agent/skills >/dev/null 2>&1'
mkdir -p "$OBH/.agents/skills/frontend-developer"; printf -- '---\nname: frontend-developer\ndescription: d\n---\n' > "$OBH/.agents/skills/frontend-developer/SKILL.md"
out=$(OB onboard check 2>&1); code=$?
check "orch onboard check: a skill Codex sees twice (repo and home folder) is reported, exit 1" '[ $code -eq 1 ] && grep -q "^TWICE codex sees frontend-developer twice" <<<"$out" && grep -q "^OK agy sees 2 project skill(s), each once" <<<"$out"'
rm -rf "$OBH/.agents"
mkdir -p .agent/skills/supabase-changes; printf -- '---\nname: supabase-changes\ndescription: Use when adding a table\n---\nmigrations live in supabase/migrations\n' > .agent/skills/supabase-changes/SKILL.md
printf 'Tests: npm test\n' >> AGENTS.md
out=$(OB onboard "done" --mode local AGENTS.md .agent/skills/supabase-changes 2>&1); code=$?
check "only for me: a tracked file without the orch-onboard block is refused and nothing changes" '[ $code -ne 0 ] && grep -q "orch never changes a tracked file quietly" <<<"$out" && ! grep -q "supabase-changes" "$(git rev-parse --git-common-dir)/info/exclude" && grep -q "^Tests: npm test" AGENTS.md'
git checkout -q AGENTS.md; printf '<!-- orch-onboard -->\nTests: npm test (Vitest)\n<!-- /orch-onboard -->\n' >> AGENTS.md
out=$(OB onboard "done" --mode local AGENTS.md .agent/skills/supabase-changes 2>&1); code=$?
EX="$(git rev-parse --git-common-dir)/info/exclude"
check "only for me: new files hidden by .git/info/exclude (no .gitignore), the tracked AGENTS.md as git has it, its block kept for coders" '[ $code -eq 0 ] && grep -qx "/.agent/skills/supabase-changes" "$EX" && grep -qx "/.agents/skills" "$EX" && [ ! -e .gitignore ] && [ -z "$(git status --porcelain)" ] && ! grep -q "orch-onboard" AGENTS.md && grep -q "^Tests: npm test (Vitest)" .orchestrate/onboard-notes.md && grep -q "^DONE project setup (only on this machine)" <<<"$out"'
check "set up once: orch lead plan says nothing more about setup, but still lists the skills" 'out=$(OB lead plan 2>&1); ! grep -q "^PROJECT SETUP" <<<"$out" && grep -q "^PROJECT SKILLS (3, .*frontend-developer, supabase-changes, using-git-worktrees" <<<"$out" && grep -q "Never give a milestone these (orch does their job in a run): using-git-worktrees" <<<"$out" && OB onboard status | qgrep -q "^done .*, mode local"'
OPL='# Plan: t\nBranch: feature/onb\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: Screen\nDepends on: none\nSkills: SKILLS\nLikely files: dd.txt\nGoal: a screen\nAcceptance criteria:\n- it shows\nOpen questions:\n- none\n'
printf "$OPL" | sed 's/SKILLS/frontend-developer, using-git-worktrees, nope-skill/' > .orchestrate/plan.md
out=$(OB sync 2>&1)
check "orch sync warns about a Skills: name the repo doesn't have, and one that does orch's job" 'grep -q "M1 Skills: using-git-worktrees does orch.s job in a run" <<<"$out" && grep -q "M1 Skills: nope-skill is not a skill in this repo" <<<"$out" && ! grep -q "frontend-developer is not" <<<"$out"'
printf "$OPL" | sed 's/SKILLS/frontend-developer, supabase-changes/' > .orchestrate/plan.md
HOME="$OBH" timeout 120 "$ORCH" autopilot > "$WORK/onb.log" 2>&1; code=$?
WT="$APP/../app-wt/claude-1"; T="$WT/.orch-task/M1/task.md"
check "the run lands" '[ $code -eq 0 ] && [ "$(status_of M1)" = merged ]'
check "the coder's folder gets what stayed on this machine (links), and git there stays clean of it" '[ -L "$WT/.agent/skills/supabase-changes" ] && [ -f "$WT/.agent/skills/supabase-changes/SKILL.md" ] && [ "$(readlink "$WT/.agents/skills")" = "../.agent/skills" ] && [ -z "$(git -C "$WT" status --porcelain -- .agent .agents)" ] && ! git log --all --name-only --format= | qgrep -q "supabase-changes"'
check "task file: the milestone's skills with what each is for, the clash note, the onboard notes; Skills line not repeated" 'grep -q "^## Skills for this step" "$T" && grep -q "^- frontend-developer (.agent/skills/frontend-developer/SKILL.md): Use when building screens" "$T" && grep -q "^- supabase-changes (.agent/skills/supabase-changes/SKILL.md): Use when adding a table" "$T" && grep -q "^## Skills orch does for you" "$T" && grep -q "^- using-git-worktrees: it makes its own git worktree" "$T" && grep -q "^## Project notes (orch onboard)" "$T" && grep -q "^Tests: npm test (Vitest)" "$T" && ! grep -q "^Skills:" "$T" && python3 -c "import json,sys; assert json.load(open(sys.argv[1]))[\"skills\"]==[\"frontend-developer\",\"supabase-changes\"]" "$WT/.orch-task/M1/task.json"'
newrepo onb2
printf '{"devDependencies":{"vitest":"1"},"scripts":{"test":"vitest"}}\n' > package.json; git add -A; git commit -qm pkg
OB onboard skip >/dev/null
check "skip: remembered, orch lead plan stops offering the setup" '! OB lead plan 2>&1 | qgrep -q "^PROJECT SETUP" && OB onboard status | qgrep -q "^skipped"'
newrepo onb3
git init -q --bare "$WORK/onb3/origin.git"; git remote add origin "$WORK/onb3/origin.git"; git push -q origin main 2>/dev/null
printf '# Agents\nUse pnpm.\n<!-- orch-onboard -->\nTests: pnpm test\n<!-- /orch-onboard -->\n' > AGENTS.md
mkdir -p .agents/skills/db-changes; printf -- '---\nname: db-changes\ndescription: Use when changing tables\n---\nx\n' > .agents/skills/db-changes/SKILL.md
out=$(OB onboard "done" --mode shared AGENTS.md .agents/skills/db-changes 2>&1); code=$?
check "share with the repo: its own branch orch/onboard, pushed, with the files; your branch and folder unchanged" '[ $code -eq 0 ] && grep -q "^COMMITTED 2 path(s) on branch orch/onboard" <<<"$out" && grep -q "^PUSHED orch/onboard to origin" <<<"$out" && git --git-dir="$WORK/onb3/origin.git" show orch/onboard:AGENTS.md | qgrep -q "^Tests: pnpm test" && git --git-dir="$WORK/onb3/origin.git" show orch/onboard:.agents/skills/db-changes/SKILL.md | qgrep -q "db-changes" && [ "$(git rev-parse --abbrev-ref HEAD)" = main ] && [ "$(git rev-list --count main)" = 1 ] && [ -z "$(git status --porcelain)" ] && [ -f .agents/skills/db-changes/SKILL.md ] && git check-ignore -q AGENTS.md'
check "orch-onboard skill: strict YAML front matter, runs orch lead onboard, the main rule; same in both command flavours" 'python3 -c "
import sys,yaml
f=yaml.safe_load(open(sys.argv[1]).read().split(\"---\")[1])
assert f[\"name\"]==\"orch-onboard\" and f[\"description\"].startswith(\"Set a project up for its AI agents\")
" "$ROOT/skills/orch-onboard/SKILL.md" && for f in skills/orch-onboard/SKILL.md claude-commands/orch-onboard.md opencode-commands/orch-onboard.md; do grep -q "^Run \`orch lead onboard\`" "$ROOT/$f" && grep -q "never push to main" "$ROOT/$f" || exit 1; done && grep -q "Never push to main" "$ROOT/playbooks/onboard.md"'
check "orch-onboard: the Pi package lists it, install and uninstall name it" 'python3 -c "import json,sys;sys.exit(\"./skills/orch-onboard\" not in json.load(open(sys.argv[1]))[\"pi\"][\"skills\"])" "$ROOT/package.json" && [ "$(grep -c orch-onboard "$ROOT/install.sh")" -ge 4 ]'
OXH="$WORK/onboard-home"; mkdir -p "$OXH"
HOME="$OXH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" bash "$ROOT/install.sh" --no-herdr-skill >/dev/null 2>&1
check "orch-onboard: a fresh install puts it next to the others once per agent; --uninstall removes it" '[ -f "$OXH/.agents/skills/orch-onboard/SKILL.md" ] && [ -f "$OXH/.config/opencode/commands/orch-onboard.md" ] && HOME="$OXH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" "$OXH/.local/bin/orch" agents check >/dev/null 2>&1 && HOME="$OXH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" bash "$ROOT/install.sh" --uninstall >/dev/null 2>&1 && [ -z "$(find "$OXH" -name "orch-onboard*" -print -quit)" ]'
echo "65. tokens per milestone, read from each agent's own log (Claude Code, Codex, Pi, agy)"
newrepo tk
TH="$WORK/tk/logs"
printf '# Plan: t\nBranch: feature/tk\nCheck command: true\nIsolation: shared\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: Goals\nDepends on: none\nOpen questions:\n- none\n\n## [x] M2: Card\nDepends on: none\nWhy separate: parallel\nOpen questions:\n- none\n\n## [x] M3: Codex step\nDepends on: none\nWhy separate: parallel\nOpen questions:\n- none\n\n## [x] M4: Pi step\nDepends on: none\nWhy separate: parallel\nOpen questions:\n- none\n\n## [x] M5: agy step\nDepends on: none\nWhy separate: parallel\nOpen questions:\n- none\n\n## [x] M6: old agy\nDepends on: none\nWhy separate: parallel\nOpen questions:\n- none\n\n## [x] M7: lost log\nDepends on: none\nWhy separate: parallel\nOpen questions:\n- none\n\n## [x] M8: agy no cache\nDepends on: none\nWhy separate: parallel\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
ORCH_TOKEN_HOME="$TH" python3 - "$TH" <<'PY'
import datetime, json, os, sys
H = sys.argv[1]; T = 1_700_000_000
iso = lambda s: datetime.datetime.fromtimestamp(T + s, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
def w(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write("".join(json.dumps(r) + "\n" for r in rows))
    os.utime(path, (T + 5000, T + 5000))
P = lambda tid, k: f"Read .orch-task/{tid}/task.md and carry it out exactly. When completely finished, write .orch-task/{tid}/result-{k}.json ..."
R = lambda tid, k: f"Read .orchestrate/review/{tid}/review-task-{k}.md and do exactly what it says."
WAKE = "orch: 1 new event(s) in the run on feature/tk need the lead. Run `orch events` and handle what it prints, then stop."
# Claude Code: M1 then M2 in ONE chat (each reply written twice), a /compact between them, a sub-agent's own log
cu = lambda s, i, cr, o, mid: {"type": "assistant", "requestId": "r" + mid, "timestamp": iso(s), "message": {"id": mid, "role": "assistant", "usage": {"input_tokens": i, "cache_creation_input_tokens": 0, "cache_read_input_tokens": cr, "output_tokens": o}}}
user = lambda s, text: {"type": "user", "timestamp": iso(s), "message": {"role": "user", "content": text}}
w(f"{H}/claude/projects/-app/s1.jsonl", [
    user(0, P("M1", 1)), cu(10, 1000, 9000, 500, "a"), cu(10, 1000, 9000, 500, "a"), cu(200, 2000, 18000, 1500, "b"),
    {"type": "user", "timestamp": iso(210), "toolUseResult": {"x": 1}, "message": {"role": "user", "content": [{"type": "tool_result", "content": P("M7", 1)}]}},
    user(650, "/compact"), cu(660, 4000, 0, 1000, "c"),
    user(700, P("M2", 1)), cu(710, 500, 4500, 1000, "d")])
w(f"{H}/claude/projects/-app/s1/subagents/agent-1.jsonl", [cu(300, 100, 900, 0, "s")])
# Codex: running totals; a total from before the job, a token_count with no info, user turns as response_item
tc = lambda s, i, c, o: {"timestamp": iso(s), "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": i, "cached_input_tokens": c, "output_tokens": o, "reasoning_output_tokens": 10, "total_tokens": i + o}, "last_token_usage": {}}}}
w(f"{H}/codex/sessions/2027/01/15/rollout-a.jsonl", [
    {"timestamp": iso(-100), "type": "session_meta", "payload": {"cwd": "/app"}}, tc(-50, 5000, 4000, 100),
    {"timestamp": iso(0), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": P("M3", 1)}]}},
    {"timestamp": iso(5), "type": "event_msg", "payload": {"type": "token_count", "info": None}},
    tc(100, 25000, 20000, 1100), tc(400, 65000, 50000, 3100), tc(900, 99999, 99999, 9999)])
# the reviewer (codex) and the lead (codex), each in its own chat
w(f"{H}/codex/sessions/2027/01/15/rollout-rev.jsonl", [
    {"timestamp": iso(610), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": R("M1", 1)}]}},
    tc(620, 8000, 6000, 1000)])
w(f"{H}/codex/sessions/2027/01/15/rollout-lead.jsonl", [
    {"timestamp": iso(1), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": WAKE}]}},
    tc(2, 30000, 20000, 2000), tc(3000, 50000, 30000, 4000)])
# Pi: assistant usage, a usage entry (cache warm) and an errored reply with zeros
pu = lambda s, i, o, cr: {"type": "message", "timestamp": iso(s), "message": {"role": "assistant", "usage": {"input": i, "output": o, "cacheRead": cr, "cacheWrite": 0, "totalTokens": i + o + cr}}}
w(f"{H}/pi/sessions/--app--/2027_x.jsonl", [
    {"type": "session", "cwd": "/app"},
    {"type": "message", "timestamp": iso(0), "message": {"role": "user", "content": [{"type": "text", "text": P("M4", 1)}]}},
    pu(30, 3000, 700, 6000), {"type": "usage", "timestamp": iso(40), "kind": "cache_warm", "usage": {"input": 0, "output": 0, "cacheRead": 1000, "cacheWrite": 0}},
    pu(50, 0, 0, 0), pu(100.6, 500, 50, 0)])     # written in the job's last second, after orch's whole-second end
# agy: a new one with token counts per step, an old one with none
st = lambda s, i, cr, o: {"step_index": s, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": iso(s), "input_tokens": i, "cache_read_tokens": cr, "output_tokens": o}
w(f"{H}/agy/brain/c1/.system_generated/logs/transcript_full.jsonl", [
    {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": iso(0), "content": f"<USER_REQUEST>{P('M5', 1)}</USER_REQUEST>"},
    st(20, 3000, 12000, 800), st(90, 1000, 15000, 200)])
w(f"{H}/agy/brain/c2/.system_generated/logs/transcript_full.jsonl", [
    {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": iso(0), "content": f"<USER_REQUEST>{P('M6', 1)}</USER_REQUEST>"},
    {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": iso(30)}])
w(f"{H}/agy/brain/c3/.system_generated/logs/transcript_full.jsonl", [     # counts, but no cached number
    {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": iso(0), "content": f"<USER_REQUEST>{P('M8', 1)}</USER_REQUEST>"},
    {"step_index": 20, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": iso(20), "input_tokens": 4000, "output_tokens": 300}])
p = ".orchestrate/state.json"; s = json.load(open(p))
s["run"] = {"started": T, "ended": T + 3600}
s["workers"] = {n: {"kind": k} for n, k in (("claude-1", "claude"), ("codex-1", "codex"), ("pi-1", "pi"), ("agy-1", "agy"), ("agy-2", "agy"), ("agy-3", "agy"))}
s["reviewer"], s["reviewer_info"] = "rev-1", {"kind": "codex"}
s["lead"] = {"name": "lead-1", "kind": "codex"}
a = lambda agent, st_, en, mk, kind="coder", f="task.md": {"kind": kind, "agent": agent, "file": f, "start": T + st_, "end": T + en, "secs": en - st_, "outcome": "done", "tok_marker": mk}
s["tasks"]["M1"]["attempts"] = [a("claude-1", 0, 600, ".orch-task/M1/result-1.json"), a("rev-1", 610, 640, ".orchestrate/review/M1/review-task-1.md", "reviewer")]
s["tasks"]["M2"]["attempts"] = [a("claude-1", 700, 800, ".orch-task/M2/result-1.json")]
s["tasks"]["M3"]["attempts"] = [a("codex-1", 0, 500, ".orch-task/M3/result-1.json")]
s["tasks"]["M4"]["attempts"] = [a("pi-1", 0, 100, ".orch-task/M4/result-1.json")]
s["tasks"]["M5"]["attempts"] = [a("agy-1", 0, 100, ".orch-task/M5/result-1.json")]
s["tasks"]["M6"]["attempts"] = [a("agy-2", 0, 100, ".orch-task/M6/result-1.json")]
s["tasks"]["M7"]["attempts"] = [a("claude-1", 900, 950, ".orch-task/M7/result-1.json")]
s["tasks"]["M8"]["attempts"] = [a("agy-3", 0, 100, ".orch-task/M8/result-1.json")]
for t in s["tasks"].values():
    t["status"] = "merged"
json.dump(s, open(p, "w"))
PY
J=$(ORCH_TOKEN_HOME="$TH" "$ORCH" tokens --json 2>&1)
TJ(){ python3 -c "import json,sys; a=json.loads(sys.argv[1]); r={x['task']: x for x in a['tasks']}; $1" "$J"; }
check "Claude Code: a reply written twice counts once; the sub-agent's log counts; only replies inside the job" 'TJ "c=r[\"M1\"][\"coder\"]; assert (c[\"in\"], c[\"cached\"], c[\"out\"]) == (31000, 27900, 2000), c"'
check "one coder, two milestones in the same chat: M2 gets only its own replies; the /compact between them is not M2s" 'TJ "c=r[\"M2\"][\"coder\"]; assert (c[\"in\"], c[\"out\"]) == (5000, 1000), c"'
check "Codex: the job's share of its running total (end minus start), a token_count with no info skipped" 'TJ "c=r[\"M3\"][\"coder\"]; assert (c[\"in\"], c[\"cached\"], c[\"out\"]) == (60000, 46000, 3000), c"'
check "Pi: reply usage and usage entries (cache warm) count; an errored reply with zeros adds nothing" 'TJ "c=r[\"M4\"][\"coder\"]; assert (c[\"in\"], c[\"cached\"], c[\"out\"]) == (10500, 7000, 750), c"'
check "a reply written in the job's last second counts (orch's clock has whole seconds, the log has fractions)" 'TJ "assert r[\"M4\"][\"coder\"][\"out\"] == 750"'
check "agy: token counts per step are added up" 'TJ "c=r[\"M5\"][\"coder\"]; assert (c[\"in\"], c[\"cached\"], c[\"out\"]) == (31000, 27000, 1000), c"'
check "an old agy without token counts: not available, and why (never a guess)" 'TJ "c=r[\"M6\"][\"coder\"]; assert c[\"known\"] == 0 and \"saves no token counts\" in c[\"na\"][0] and r[\"M6\"][\"partial\"], c"'
check "a job whose prompt is in no log: not available; a tool result quoting the prompt does not count" 'TJ "c=r[\"M7\"][\"coder\"]; assert c[\"known\"] == 0 and \"no claude log has this job\" in c[\"na\"][0], c"'
check "the review round is counted for its milestone, the lead from the run's start to its end" 'TJ "v=r[\"M1\"][\"review\"]; assert (v[\"in\"], v[\"out\"]) == (8000, 1000), v; l=a[\"lead\"]; assert (l[\"in\"], l[\"out\"]) == (50000, 4000), l"'
check "between jobs: the /compact and anything else outside every job, so the total adds up" 'TJ "b=a[\"between\"]; assert b and b[\"in\"] >= 4000 and b[\"out\"] >= 1000, b; assert a[\"partial\"] and a[\"total\"] > 0"'
out=$(ORCH_TOKEN_HOME="$TH" "$ORCH" tokens 2>&1)
check "orch tokens: one row per milestone with coder, review, total; the lead; + when some jobs are not available" 'grep -qF "| M1 Goals | claude-1 | 33k (in 31k, of which 28k cached; out 2k) | 9k (in 8k, of which 6k cached; out 1k) (rev-1) | 42k |" <<<"$out" && grep -q "| Lead (whole run) | | 54k" <<<"$out" && grep -q "not available (this agy version saves no token counts" <<<"$out" && grep -qE "\*\*[0-9.]+k\+\*\*" <<<"$out" && grep -q "Between jobs" <<<"$out"'
check "the numbers are saved in state.json, so they stay after the tool deletes its old logs" 'mv "$TH" "$TH.gone" && ORCH_TOKEN_HOME="$TH" "$ORCH" tokens --json | python3 -c "import json,sys; r={x[\"task\"]: x for x in json.load(sys.stdin)[\"tasks\"]}; assert r[\"M3\"][\"coder\"][\"in\"] == 60000"; mv "$TH.gone" "$TH"'
out=$(ORCH_TOKEN_HOME="$TH" "$ORCH" board --once --no-color 2>&1)
check "the board shows tokens per milestone and the run's total with the lead" 'grep -qE "M1 Goals .* 42k tok" <<<"$out" && grep -q "M6 old agy.*tokens n/a" <<<"$out" && grep -qE "^tokens [0-9.]+k\+ so far · fresh [0-9.]+k\+ · lead 54k" <<<"$out"'
check "the board's TOKENS part: lead, each coder and the reviewer with in, cached, fresh (in minus cached) and out" 'grep -qE "^ +in +cached +fresh +out$" <<<"$out" && grep -qE "^◆ lead-1 \(lead\) +codex +50k +30k +20k +4k" <<<"$out" && grep -qE "^○ claude-1 \(coder\) +claude +36k +32k +4k +3k .*1 job\(s\) n/a" <<<"$out" && grep -qE "^○ rev-1 \(reviewer\) +codex +8k +6k +2k +1k" <<<"$out" && grep -qE "^○ agy-2 \(coder\) +agy +n/a: this agy version saves no token counts" <<<"$out" && grep -qE "^  total +[0-9.]+k +[0-9.]+k +[0-9.]+k\+ +[0-9.]+k" <<<"$out"'
check "…a tool log with no cached number: fresh is n/a (never a guess), and the total fresh reads \"at least\"" 'grep -qE "^○ agy-3 \(coder\) +agy +4k +0 +n/a +300" <<<"$out" && ORCH_TOKEN_HOME="$TH" "$ORCH" board --once --no-color --agent agy-3 2>&1 | qgrep -qE "^  M8 +4k +0 +n/a +300"'
# a job running now: codex-1 builds M2 again (a fix), with a role and two skills, one its tool can't see
mkdir -p .claude/skills/frontend-developer && printf -- '---\nname: frontend-developer\ndescription: pages\n---\n' > .claude/skills/frontend-developer/SKILL.md
python3 - "$TH" <<'PY2'
import datetime, json, sys, time
H = sys.argv[1]; T = int(time.time()) - 60
iso = lambda s: datetime.datetime.fromtimestamp(T + s, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
prompt = "Read .orch-task/M2/fix-1.md and carry it out exactly. When completely finished, write .orch-task/M2/result-2.json ..."
tc = lambda s, i, c, o: {"timestamp": iso(s), "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": i, "cached_input_tokens": c, "output_tokens": o}}}}
open(f"{H}/codex/sessions/2027/01/15/rollout-live.jsonl", "w").write("".join(json.dumps(r) + "\n" for r in [
    tc(-30, 1000, 0, 10),
    {"timestamp": iso(0), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}},
    tc(10, 13000, 8000, 2010)]))
p = ".orchestrate/state.json"; s = json.load(open(p))
t = s["tasks"]["M2"]; t["status"], t["worker"], t["role"] = "coding", "codex-1", "senior frontend engineer"
t["wait"] = {"agent": "codex-1", "kind": "coder", "started": T, "since": T, "prompt": prompt, "file": "fix-1.md"}
s["workers"]["codex-1"]["task"] = "M2"
json.dump(s, open(p, "w"))
pl = open(".orchestrate/plan.md").read().replace("## [x] M2: Card\n", "## [x] M2: Card\nSkills: frontend-developer, ghost-skill\n")
open(".orchestrate/plan.md", "w").write(pl)
PY2
out=$(ORCH_TOKEN_HOME="$TH" "$ORCH" board --once --no-color 2>&1)
check "a running job's tokens show live: its log from the job's start to now (here 12k in, 2k out so far)" 'grep -qE "^● codex-1 \(coder\) +codex +72k +54k +18k +5k +M2 now 14k" <<<"$out" && grep -qE "M2 Card .* \+14k now" <<<"$out"'
check "each busy coder shows its step's role and skills; a skill its tool can't see or the repo lacks is marked" 'grep -q "^    role: senior frontend engineer" <<<"$out" && grep -qF "    skills: frontend-developer (codex can'"'"'t see its folder), ghost-skill (not in this repo)" <<<"$out"'
python3 - "$TH" <<'PY2'
import datetime, json, sys, time
f = sys.argv[1] + "/codex/sessions/2027/01/15/rollout-live.jsonl"
ts = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
open(f, "a").write(json.dumps({"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 41000, "cached_input_tokens": 30000, "output_tokens": 4010}}}}) + "\n")
PY2
J=$(ORCH_TOKEN_HOME="$TH" "$ORCH" status --json 2>&1)
check "the next reply in the log moves the numbers (orch status --json carries the same agent_tokens)" 'python3 -c "import json,sys; r={x[\"name\"]: x for x in json.loads(sys.argv[1])[\"agent_tokens\"]}[\"codex-1\"]; assert r[\"task\"] == \"M2\" and (r[\"now\"][\"in\"], r[\"now\"][\"out\"]) == (40000, 4000), r" "$J"'
python3 -c "import json; p='.orchestrate/state.json'; s=json.load(open(p)); s['workers']['oc-1']={'kind': 'opencode'}; json.dump(s, open(p, 'w'))"
out=$(ORCH_TOKEN_HOME="$TH" "$ORCH" board --once --no-color 2>&1)
check "an agent whose tool orch can't read says so plainly (OpenCode), never a guessed number" 'grep -qE "^○ oc-1 \(coder\) +opencode +n/a: orch can.t read opencode.s logs yet" <<<"$out"'
AD(){ ORCH_TOKEN_HOME="$TH" "$ORCH" board --once --no-color --agent "$1" 2>&1; }
out=$(AD claude-1)
check "agent details (Claude Code): tool, its total, and its tokens per milestone; a job with no log is n/a with why" 'grep -qE "^  tool: +claude" <<<"$out" && grep -qE "^  +in +cached +fresh +out$" <<<"$out" && grep -qE "^  total +36k +32k +4k +3k +\+ 1 job\(s\) n/a" <<<"$out" && grep -qE "^  M1 +31k +28k +3k +2k" <<<"$out" && grep -qE "^  M2 +5k " <<<"$out" && grep -qE "^  M7 +n/a: no claude log has this job" <<<"$out"'
check "…its milestones with the time on each, how many landed, and its pane" 'grep -qE "^  ✔ M1 Goals +landed +10m" <<<"$out" && grep -qE "^  ✔ M7 .* landed +0m" <<<"$out" && grep -q "^MILESTONES  [0-9]* landed of 3" <<<"$out" && grep -qE "^  pane: +claude-1 · coder" <<<"$out" && grep -qF "[j] jump to its pane" <<<"$out"'
out=$(AD codex-1)
check "…a coder at work (Codex): what it builds, its step role and skills, and what it uses right now" 'grep -qE "^  state: +M2 · building" <<<"$out" && grep -qE "^  step role: +senior frontend engineer" <<<"$out" && grep -q "^  skills: .*ghost-skill (not in this repo)" <<<"$out" && grep -qE "^  now \(M2\) +40k +30k +10k +4k" <<<"$out" && grep -qE "^  M3 +60k +46k +14k +3k" <<<"$out"'
out=$(AD pi-1); o2=$(AD agy-1)
check "…Pi and agy: their numbers per milestone" 'grep -qE "^  M4 +1[01]k +7k +4k +750" <<<"$out" && grep -qE "^  M5 +31k +27k +4k +1k" <<<"$o2"'
out=$(AD agy-2); o2=$(AD oc-1)
check "…an old agy with no counts and OpenCode: n/a and why, never a guessed number" 'grep -qE "^  total +n/a: this agy version saves no token counts" <<<"$out" && grep -qE "^  M6 +n/a: this agy version" <<<"$out" && grep -q "^  n/a: orch can.t read opencode.s logs yet" <<<"$o2" && grep -q "^  none yet" <<<"$o2"'
out=$(AD lead-1); o2=$(AD rev-1)
check "…the lead: its whole run, no count per milestone; the reviewer: the milestones it reviewed" 'grep -qE "^  whole run +50k +30k +20k +4k" <<<"$out" && grep -q "no count per milestone" <<<"$out" && grep -qE "^  ✔ M1 Goals +landed +0m · reviewed" <<<"$o2" && grep -qE "^  M1 +8k +6k +2k +1k" <<<"$o2"'
out=$(ORCH_TOKEN_HOME="$TH" "$ORCH" board --once --no-color 2>&1)
check "every agent name on the board has its job in brackets: milestones, agents, tokens and the details" 'grep -qE "M2 Card .*codex-1 \(coder\)" <<<"$out" && grep -qE "^ ◆ lead-1 \(lead\) +codex" <<<"$out" && grep -qE "^○ rev-1 \(reviewer\) " <<<"$out" && AD rev-1 | qgrep -q "^○ rev-1 (reviewer)$"'
out=$(AD nobody); code=$?
check "…an agent the run does not have is refused and says where the names are" '[ $code -ne 0 ] && grep -q "no agent named nobody" <<<"$out"'
out=$(ORCH_TOKEN_HOME="$TH" "$ORCH" board --once --no-color --tab tokens 2>&1); a=$(ORCH_TOKEN_HOME="$TH" "$ORCH" board --once --no-color --tab agents 2>&1)
check "the Tokens tab has the token table and each milestone's total; the Agents tab has no token table" 'grep -qE "^◆ lead-1 \(lead\) +codex +50k" <<<"$out" && grep -qE "^Per milestone:  M1 42k · " <<<"$out" && ! grep -q "read live" <<<"$a" && grep -qE "codex-1 \(coder\) +codex" <<<"$a"'
out=$(ORCH_TOKEN_HOME="$TH" "$ORCH" report 2>&1)
check "orch report prints the token table; the coder is no longer asked to report usage it can't see" 'grep -q "^Tokens per milestone" <<<"$out" && ! grep -q "\`usage\` if your tool shows tokens" "$ORCH_SRC" && ! grep -q "\"usage\": {\"input_tokens\"" "$ORCH_SRC"'
check "the browser view shows tokens on each milestone card, its details and the time and tokens card" 'grep -q "tokShort(m.tokens)" "$ROOT/view/index.html" && grep -q "Time and tokens" "$ROOT/view/index.html" && grep -q "lead (whole run)" "$ROOT/view/index.html"'
check "the browser view shows the same: tokens per agent (live), and each busy coder's role and skills" 'grep -q "Tokens per agent (live)" "$ROOT/view/index.html" && grep -q "a.step_role" "$ROOT/view/index.html" && python3 -c "import json,sys; v=json.loads(sys.argv[1]); a={x[\"name\"]: x for x in v[\"agents\"]}[\"codex-1\"]; assert a[\"step_role\"] == \"senior frontend engineer\" and [x[\"name\"] for x in a[\"skills\"]] == [\"frontend-developer\", \"ghost-skill\"], a" "$(ORCH_TOKEN_HOME="$TH" "$ORCH" status --json)"'
check "…and the fresh part (in minus cached), n/a for a log with no cached number" 'grep -q "cached, \" + (r.nocache ? \"n/a\" : tk(r.in - r.cached)) + \" fresh" "$ROOT/view/index.html" && python3 -c "import json,sys; a={x[\"name\"]: x for x in json.loads(sys.argv[1])[\"agent_tokens\"]}; assert a[\"agy-3\"].get(\"nocache\") and not a[\"agy-1\"].get(\"nocache\"), a" "$(ORCH_TOKEN_HOME="$TH" "$ORCH" status --json)"'
cd "$WORK" || exit

echo "66. Antigravity: orch asks agy for its models (plain list) and the lead picks per step, nothing fixed"
AG="$WORK/agbin"; mkdir -p "$AG"
cat > "$AG/agy" <<'FAKE'
#!/bin/sh
case "$*" in
  models) [ -f "$AGY_FAKE_FAIL" ] && { echo "Please sign in to view available models."; exit 1; }; cat "$AGY_LIST";;
  --version) echo "Antigravity CLI v1.5.9";;
esac
FAKE
chmod +x "$AG/agy"
export AGY_FAKE_FAIL="$WORK/ag-fail" AGY_LIST="$WORK/ag-list"
printf 'Available models:\ngemini-3.8-flash-high\ngemini-3.8-flash-medium\ngemini-3.8-flash-low\ngemini-3.5-flash-low\ngemini-4-hydrogen-high\ngemini-4-hydrogen-medium\ngemini-4-hydrogen-low\ngemini-3.1-pro-high\nclaude-opus-4.6-thinking\ngpt-oss-120b-medium\n' > "$AGY_LIST"
AGM(){ ORCH_MODELS_DISCOVER=1 ORCH_SHARE="$1" PATH="$AG:$PATH" "$ORCH" "${@:2}" 2>&1; }
out=$(AGM "$WORK/share-ag" models)
check "agy ids with the level at the end: Hydrogen fills high (high thinking) and medium (low), the newest Flash small" 'grep -qE "^gemini-4-hydrogen@high +high +agy" <<<"$out" && grep -qE "^gemini-4-hydrogen@low +medium +agy" <<<"$out" && grep -qE "^gemini-3.8-flash@low +small +agy" <<<"$out"'
check "…older Flash, Pro, Claude and GPT in agy are not put in a level; the header line is not a model" '! grep -qE "^(gemini-3.5|gemini-3.1|claude-opus-4.6|gpt-oss|available)" <<<"$out" && grep -q "agy models found by \`agy models\`: gemini-3.8-flash, gemini-4-hydrogen" <<<"$out"'
check "…ratings are borrowed from a model of the same level and say so" 'AGM "$WORK/share-ag" models show gemini-4-hydrogen@high | qgrep -q "Ratings copied from opus (same level, another tool)"'
printf 'Gemini 3.5 Flash (Medium)\nGemini 3.5 Flash (High)\nGemini 3.5 Flash (Low)\nGemini 3.1 Pro (Low)\nGemini 3.1 Pro (High)\nClaude Sonnet 4.6 (Thinking)\n' > "$AGY_LIST"
out=$(AGM "$WORK/share-ag2" models)
check "an older agy that prints names (Gemini 3.1 Pro (High)): no Hydrogen, so Pro fills medium and high" 'grep -qE "^gemini-3.1-pro@high +high +agy" <<<"$out" && grep -qE "^gemini-3.1-pro@low +medium +agy" <<<"$out" && grep -qE "^gemini-3.5-flash@low +small +agy" <<<"$out"'
printf 'gemini-3.8-flash-high\ngemini-3.8-flash-low\n' > "$AGY_LIST"
out=$(AGM "$WORK/share-ag3" models)
check "only Flash on the account: each level once, small on low and high on high thinking" 'grep -qE "^gemini-3.8-flash@low +small +agy" <<<"$out" && grep -qE "^gemini-3.8-flash@high +high +agy" <<<"$out" && [ "$(grep -c "^gemini-3.8-flash@low" <<<"$out")" -eq 1 ]'
touch "$AGY_FAKE_FAIL"
out=$(AGM "$WORK/share-ag4" models)
check "agy not signed in: no agy models, nothing breaks" '! grep -q "agy" <<<"$out" && grep -qE "^opus +high" <<<"$out"'
rm -f "$AGY_FAKE_FAIL"
printf 'gemini-4-hydrogen-high\ngemini-4-hydrogen-low\ngemini-3.8-flash-low\n' > "$AGY_LIST"
out=$(AGM "$WORK/share-ag5" team agy)
check "orch team agy writes the found models into the plan header" 'grep -q "^Workers: agy-1 (agy: gemini-3.8-flash@low), agy-2 (agy: gemini-4-hydrogen@high)$" <<<"$out" && grep -q "^Reviewer: reviewer (agy: gemini-4-hydrogen@high)$" <<<"$out"'
check "an agy pane starts on the model with --model and the thinking level with --effort" '[ "$("$ORCH" agents launch agy --model gemini-4-hydrogen@high)" = "agy --mode accept-edits --model gemini-4-hydrogen --effort high" ]'
check "with no model agy still starts on its saved model, as before" '[ "$("$ORCH" agents launch agy)" = "agy --mode accept-edits" ]'
printf '[discover.agy]\nhigh = { family = ["flash"], effort = "medium" }\n' > "$ORCH_MODELS_FILE"
out=$(AGM "$WORK/share-ag5" models)
check "your models.toml can change which family fills a level; a level agy does not list falls back to the nearest" 'grep -qE "^gemini-3.8-flash@low +small" <<<"$out" && ! grep -q "^gemini-4-hydrogen@high" <<<"$out"'
rm -f "$ORCH_MODELS_FILE"
printf 'opencode/sonnet-5\nanthropic/claude-sonnet-5  Claude Sonnet 5\n' > "$WORK/oc-list"
printf '#!/bin/sh\n[ "$1" = models ] && cat "%s"\n' "$WORK/oc-list" > "$AG/opencode"; chmod +x "$AG/opencode"
printf '[discover.opencode]\ncmd = "opencode models"\nhigh = { family = ["sonnet"] }\n' > "$ORCH_MODELS_FILE"
check "any other tool with a plain list works the same way from your models.toml (OpenCode provider/model ids)" 'AGM "$WORK/share-ag6" models | qgrep -qE "^(opencode/sonnet-5|anthropic/claude-sonnet-5) +high +opencode"'
rm -f "$ORCH_MODELS_FILE" "$AG/opencode"
unset AGY_FAKE_FAIL AGY_LIST
echo "67. orch fix after a finished run whose panes lost their names: orch fix says so, and the lead is woken"
newrepo flp; echo "$APP" > "$FH/lead.dir"; echo "$APP" > "$FH/claude-1.dir"
printf '# Plan: t\nBranch: feature/flp\nCheck command: true\nIsolation: shared\nMax parallel: 1\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet)\nReviewer: reviewer (agy)\n\n## [x] M1: e\nDepends on: none\nReview: yes\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" dispatch M1 >/dev/null
timeout 120 "$ORCH" autopilot > "$WORK/flp.log" 2>&1; code=$?
check "the first run finishes (ALL_DONE)" '[ $code -eq 0 ] && [ "$(status_of M1)" = merged ]'
"$ORCH" events >/dev/null 2>&1
# the developer closes and reopens the coder's and the reviewer's panes: they come back without their names, both in
# the main folder, and herdr does not say which agent runs in which
touch "$FH/claude-1.missing" "$FH/reviewer.missing"
echo "$APP" > "$FH/pane-w1:p7.cwd"; echo "$APP" > "$FH/pane-w1:p8.cwd"
out=$("$ORCH" fix M1 "say hello too" 2>&1); code=$?
echo "$out" | sed 's/^/    | /'
check "orch fix says the coder it sends to is not found, with the rename command" 'grep -q "^LOST    claude-1: can.t tell which pane is claude-1" <<<"$out" && grep -q "herdr agent rename <pane> claude-1" <<<"$out"'
check "...and the reviewer the fix needs, too" 'grep -q "^LOST    reviewer:" <<<"$out"'
check "...and says the fix waits for them, exit 3, while the milestone is still added" '[ $code -eq 3 ] && grep -q "^WAITS   M2" <<<"$out" && [ "$(status_of M2)" = pending ]'
: > "$FH/lead-wakes.log"
timeout 30 "$ORCH" autopilot > "$WORK/fl2.log" 2>&1; code=$?
sed 's/^/    | /' "$WORK/fl2.log" | tail -20
check "the event manager wakes the lead at once: M2's coder is not in herdr, with the rename command" 'grep -q "LOST M2 is ready but can.t start: herdr has no agent for claude-1 (NO AGENT)" "$WORK/fl2.log" && grep -q "WORKER-LOST M2" "$FH/lead-events.log" && grep -q "herdr agent rename <its pane id> claude-1" "$FH/lead-events.log" && grep -q "woke the lead" "$WORK/fl2.log"'
check "...said once, not on every loop" '[ "$(grep -c "LOST M2 is ready" "$WORK/fl2.log")" -eq 1 ]'
check "the diary says it in plain words" '"$ORCH" story | qgrep -q "M2 (Fix for M1: say hello too) can.t start, because its coder is not in herdr"'
# the developer names the panes again: the fix goes on by itself
echo claude > "$FH/pane-w1:p7.cmd"; echo agy > "$FH/pane-w1:p8.cmd"
"$HERDR" agent rename w1:p7 claude-1 >/dev/null; "$HERDR" agent rename w1:p8 reviewer >/dev/null
timeout 120 "$ORCH" autopilot > "$WORK/fl3.log" 2>&1; code=$?
check "once herdr finds them again the fix is built, reviewed and lands (exit 0)" '[ $code -eq 0 ] && [ "$(status_of M2)" = merged ] && grep -q "^claude-1 <- .*M2/task.md" "$FH/prompts.log"'
out=$("$ORCH" fix M1 "and goodbye" 2>&1); code=$?
check "orch fix with every agent found prints no LOST or WAITS line (exit 0)" '[ $code -eq 0 ] && ! grep -qE "^(LOST|WAITS)" <<<"$out"'
cd "$WORK" || exit

echo "68. two kinds of hold: the lead may approve a migration file with its reason; deleted files need the developer"
newrepo ha
{ printf '%b' "$P1"; printf '## [x] M26: Add column\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/ha.log" 2>&1; code=$?
check "a new migration file is held, and orch says the lead may approve it" '[ $code -eq 3 ] && [ "$(status_of M26)" = held ] && grep -q "M26 is HELD for your approval: database migration: migrations/0001_add_col.sql" "$WORK/ha.log" && "$ORCH" status | qgrep -q "M26.*held.*the lead may approve after reading the change"'
out=$("$ORCH" approve M26 --lead 2>&1); code=$?
check "the lead must give its reason" '[ $code -ne 0 ] && grep -q "say what you read in the change and why it is safe" <<<"$out" && [ "$(status_of M26)" = held ]'
out=$("$ORCH" approve M26 --lead "only adds a nullable deleted_at column, no data changed" 2>&1); code=$?
check "orch approve --lead lets it land, and the reason is kept" '[ $code -eq 0 ] && grep -q "^APPROVED M26 by the lead" <<<"$out" && python3 -c "import json;a=json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M26\"][\"approved_by\"];assert a[\"who\"]==\"lead\" and a[\"reason\"].startswith(\"only adds\"),a" && "$ORCH" story | qgrep -q "the lead approved its risky change: only adds a nullable"'
timeout 60 "$ORCH" autopilot > "$WORK/ha2.log" 2>&1; code=$?
check "it lands; the summary (and so the PR) lists what the lead approved" '[ $code -eq 0 ] && [ "$(status_of M26)" = merged ] && grep -q "^## Risky changes the lead approved" .orchestrate/summary.md && grep -q "^| M26 Add column | database migration: migrations/0001_add_col.sql | only adds a nullable deleted_at column, no data changed |$" .orchestrate/summary.md'
check "orch report lists it too" '"$ORCH" report | qgrep -q "^approved by the lead: M26 Add column — held for: database migration: migrations/0001_add_col.sql — reason: only adds"'
newrepo hd
{ printf '%b' "$P1"; printf '## [x] M16: Remove a file\nDepends on: none\nOpen questions:\n- none\n'; } > .orchestrate/plan.md
timeout 60 "$ORCH" autopilot > "$WORK/hd.log" 2>&1; code=$?
check "a deleted file is held for the developer only" '[ $code -eq 3 ] && [ "$(status_of M16)" = held ] && grep -q "Only you can approve it: look at it, then run .orch approve M16. (or tell the lead \"approve M16\")" "$WORK/hd.log" && "$ORCH" status | qgrep -q "M16.*held.*only the developer may approve"'
out=$("$ORCH" approve M16 --lead "looks fine" 2>&1); code=$?
check "the lead's approve is refused for it, with what to do instead" '[ $code -ne 0 ] && grep -q "M16 needs the developer.s OK, not the lead.s: deletes shared.txt" <<<"$out" && grep -q "when they tell you \"approve M16\", run .orch approve M16. for them" <<<"$out" && [ "$(status_of M16)" = held ]'
out=$("$ORCH" approve M16 2>&1); timeout 60 "$ORCH" autopilot > "$WORK/hd2.log" 2>&1; code=$?
check "the developer's approve lets it land, recorded as the developer's, and the summary has no lead section" 'grep -q "^APPROVED M16:" <<<"$out" && [ $code -eq 0 ] && [ "$(status_of M16)" = merged ] && python3 -c "import json;assert json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M16\"][\"approved_by\"][\"who\"]==\"developer\"" && ! grep -q "Risky changes the lead approved" .orchestrate/summary.md'
newrepo hl; echo "$APP" > "$FH/lead.dir"; echo "only adds a nullable column" > "$FH/lead-approve"
printf '# Plan: t\nBranch: feature/hl\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nLead: lead (claude: opus)\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M26: Add column\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null && "$ORCH" dispatch M26 >/dev/null
timeout 120 "$ORCH" autopilot > "$WORK/hl.log" 2>&1; code=$?
check "with a lead, the run does not stop for you: the lead is told it may approve, approves, and it lands (ALL_DONE)" '[ $code -eq 0 ] && [ "$(status_of M26)" = merged ] && grep -q "HELD M26 .*the lead may approve" "$FH/lead-events.log" && grep -q "orch approve M26 --lead" "$FH/lead-events.log" && grep -q "the lead reads it before it lands" "$FH/lead-events.log" && grep -q "^APPROVED M26 by the lead" "$FH/lead-events.log"'
cd "$WORK" || exit

echo "69. a finished run's plan.md is archived when a new plan starts; orch sync stops on a new plan under another name; the board key"
ONEP='# Plan: one
Branch: feature/one
Check command: true
Isolation: shared
Workers: claude-1 (claude)
Reviewer: none (developer: test)

## [x] M1: Model
Depends on: none
Open questions:
- none
'
newrepo arch; printf '%s' "$ONEP" > .orchestrate/plan.md; "$ORCH" sync >/dev/null 2>&1
sleep 1; stpy 'st["tasks"]["M1"]["status"] = "merged"'
check "the run is finished and plan.md is its plan (the board says it is the last run)" '"$ORCH" status --json | qgrep -q "\"old_run\""'
sleep 1; printf '# Plan: sap\nBranch: feature/sap\n' > .orchestrate/sap-plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "orch sync stops when plan.md is the finished run's plan and a newer plan sits under another name, and says what to do" '[ $code -ne 0 ] && grep -q "plan.md is still the plan of the finished run (feature/one), and .orchestrate/sap-plan.md is newer" <<<"$out" && grep -q "copy the new plan to .orchestrate/plan.md" <<<"$out" && grep -q "mkdir -p .orchestrate/archive" <<<"$out"'
check "…and changes nothing: the old run stays as it was" '[ "$(status_of M1)" = merged ] && [ -f .orchestrate/plan.md ]'
rm -f .orchestrate/sap-plan.md
out=$("$ORCH" lead plan 2>&1)
af=$(ls .orchestrate/archive/ 2>/dev/null)
check "orch lead plan moves the finished run's plan.md to .orchestrate/archive/<date>-<branch>-plan.md and says so" '[ ! -e .orchestrate/plan.md ] && grep -qx "[0-9-]*-one-plan.md" <<<"$af" && grep -q "Branch: feature/one" ".orchestrate/archive/$af" && grep -q "^ARCHIVED the finished run.s plan (.*): .orchestrate/plan.md -> .orchestrate/archive/$af" <<<"$out" && grep -q "Write the new plan in .orchestrate/plan.md. Never use another file name" <<<"$out"'
check "…and the plan playbook tells the lead: one plan file, never another name" 'grep -q "One plan file: .*.orchestrate/plan.md" <<<"$out" && grep -q "Never write a plan under another name" <<<"$out"'
printf '%s' "$ONEP" > .orchestrate/plan.md; sleep 1; stpy 'pass'
out=$("$ORCH" lead plan 2>&1)
check "a second archive of a plan with the same date and branch gets its own name, nothing is overwritten" '[ "$(ls .orchestrate/archive | wc -l)" -eq 2 ] && ls .orchestrate/archive | qgrep -q "one-plan-2.md"'
printf '%s' "$ONEP" > .orchestrate/plan.md; sleep 1; stpy 'st["tasks"]["M1"]["status"] = "coding"'
out=$("$ORCH" lead plan 2>&1)
check "a plan.md whose run is still going is never moved" '[ -f .orchestrate/plan.md ] && ! grep -q "^ARCHIVED" <<<"$out"'
stpy 'st["tasks"]["M1"]["status"] = "merged"'; sleep 1; printf '%s' "${ONEP/feature\/one/feature/two}" > .orchestrate/plan.md
out=$("$ORCH" lead plan 2>&1)
check "a new plan.md written after the run (not loaded yet) is never moved" '[ -f .orchestrate/plan.md ] && grep -q "feature/two" .orchestrate/plan.md && ! grep -q "^ARCHIVED" <<<"$out"'
sleep 1; printf '# Plan: other\n' > .orchestrate/other-plan.md
out=$("$ORCH" sync 2>&1)
check "orch sync with a new plan in plan.md only warns about another newer file, as before" '! grep -q "is still the plan of the finished run" <<<"$out"'
export XDG_CONFIG_HOME="$WORK/xdg"; : > "$FH/team.log"
out=$("$ORCH" view plugin link 2>&1)
check "orch view plugin link says linking gives no key and names orch view plugin key" 'grep -q "Linking adds the popup, not a key. Next, run .orch view plugin key." <<<"$out" && grep -q "herdr server reload-config" <<<"$out"'
out=$("$ORCH" view plugin key 2>&1)
check "orch view plugin key adds the prefix+a lines to herdr's config.toml and reloads herdr" 'grep -q "added the board key prefix+a" <<<"$out" && grep -q "^key = \"prefix+a\"$" "$XDG_CONFIG_HOME/herdr/config.toml" && grep -q "^command = \"herdr-orchestra.board.open\"$" "$XDG_CONFIG_HOME/herdr/config.toml" && grep -q "^reload-config$" "$FH/team.log" && grep -q "herdr reloaded its config" <<<"$out"'
out=$("$ORCH" view plugin key 2>&1)
check "…run again it adds nothing (the lines are there once)" 'grep -q "already in" <<<"$out" && [ "$(grep -c "herdr-orchestra.board.open" "$XDG_CONFIG_HOME/herdr/config.toml")" = 1 ]'
printf '[keys]\nnew_tab = "prefix+a"\n' > "$XDG_CONFIG_HOME/herdr/config.toml"
out=$("$ORCH" view plugin key 2>&1); code=$?
check "a key the config already uses is refused, with a free one to pick" '[ $code -ne 0 ] && grep -q "prefix+a is already used" <<<"$out" && grep -q "orch view plugin key prefix+i" <<<"$out" && ! grep -q "board.open" "$XDG_CONFIG_HOME/herdr/config.toml"'
touch "$FH/noserver"; out=$("$ORCH" view plugin key prefix+i 2>&1); rm -f "$FH/noserver"
check "another key is added; when herdr can't reload, it says to restart herdr" 'grep -q "^key = \"prefix+i\"$" "$XDG_CONFIG_HOME/herdr/config.toml" && grep -q "new_tab" "$XDG_CONFIG_HOME/herdr/config.toml" && grep -q "restart herdr" <<<"$out"'
rm -f "$XDG_CONFIG_HOME/herdr/config.toml"; out=$("$ORCH" view plugin key prefix+o 2>&1)
check "a key herdr uses by default gets a warning" 'grep -q "WARN herdr uses prefix+o by default" <<<"$out"'
out=$("$ORCH" view app link 2>&1)
M="$XDG_CONFIG_HOME/herdr-app/mods/orch-board"
check "orch view app link puts the board mod in the Herdr desktop app's mods folder and says how to open it" '[ -f "$M/mod.json" ] && [ -f "$M/main.js" ] && grep -q "orch: run board" <<<"$out" && grep -q "mod.open:orch-board" <<<"$out"'
check "…the mod's palette entry opens it, and it starts orch board through herdr-core in a window" 'python3 -c "import json,sys;d=json.load(open(sys.argv[1]));e=d[\"palette\"][0];sys.exit(0 if d[\"place\"]==\"none\" and e[\"command\"]==\"mod.open\" and e[\"args\"]=={\"name\":\"orch-board\"} else 1)" "$M/mod.json" && grep -q "\"run\", \"--bg\", \"--json\"" "$M/main.js" && grep -q "exec orch board" "$M/main.js" && grep -q "openOverlay" "$M/main.js"'
if command -v node >/dev/null; then check "…its main.js parses as JavaScript" 'node --check "$M/main.js"'; fi
echo "// old" > "$M/main.js"; "$ORCH" view plugin refresh >/dev/null 2>&1
check "orch view plugin refresh (run by every install) updates an installed app mod" 'grep -q "exec orch board" "$M/main.js"'
out=$("$ORCH" view app unlink 2>&1)
check "orch view app unlink removes it" '[ ! -e "$M" ] && grep -q "removed" <<<"$out"'
"$ORCH" view plugin refresh >/dev/null 2>&1
check "…and refresh never puts it back" '[ ! -e "$M" ]'
"$ORCH" view plugin unlink >/dev/null 2>&1; unset XDG_CONFIG_HOME
cd "$WORK" || exit

echo "70. orch team up opens the team in a herdr tab of its own, as a grid of equal panes; orch team tidy"
check "the grid: 1 full, 2 side by side, 3 = two on top + one full width, 4 = 2x2; at most 4 a tab, fewer on a small screen" 'python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
g = m.team_grid
assert [g(n, 190, 48)[1] for n in (1, 2, 3, 4)] == [[1], [2], [2, 1], [2, 2]], [g(n, 190, 48) for n in (1, 2, 3, 4)]
assert g(6, 190, 48) == (4, [2, 2]), g(6, 190, 48)
assert g(3, 100, 30) == (1, [1]), g(3, 100, 30)
assert g(2, 100, 48) == (2, [1, 1]), g(2, 100, 48)
assert g(3, 330, 48)[1] == [3] and g(4, 330, 48)[1] == [4], g(4, 330, 48)
assert g(4, None, None) == (4, [2, 2]), g(4, None, None)
assert g(3, 190, 48, lead=True) == (4, [1, 2]) and g(4, 190, 48, lead=True) == (4, [2, 2]), g(3, 190, 48, lead=True)
assert g(5, 330, 48, lead=True) == (5, [2, 3]) and g(4, 100, 30, lead=True)[0] == 1, g(5, 330, 48, lead=True)
calls = []
def split(cur, d, r, slot):
    calls.append((cur, d, round(r, 3), slot)); return f\"p{slot}\"
assert m.build_grid([2, 1], lambda: \"p0\", split) == [\"p0\", \"p1\", \"p2\"]
assert calls == [(\"p0\", \"down\", 0.5, 2), (\"p0\", \"right\", 0.5, 1)], calls
calls.clear(); m.build_grid([3], lambda: \"p0\", split)
assert calls == [(\"p0\", \"right\", 0.333, 1), (\"p1\", \"right\", 0.5, 2)], calls
calls.clear(); assert m.build_grid([2, 2], lambda: None, split) == [None] * 4 and not calls
import pathlib; m.ROOT = pathlib.Path(\"/w/backend\")
assert m.team_tab_label(0, {}) == \"team\" and m.team_tab_label(1, {}) == \"team 2\"
assert m.team_tab_label(0, {\"workspace\": \"/w\"}) == \"backend team\", m.team_tab_label(0, {\"workspace\": \"/w\"})
"'
GPLAN='# Plan: t\nBranch: feature/gr\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nLead: lead (codex: gpt-6.2-sol@medium)\nWorkers: WORKERS\nReviewer: reviewer (codex: gpt-6.2-sol@medium)\n\n## [x] M1: a\nDepends on: none\nOpen questions:\n- none\n'
gteam(){  # gteam <repo> <n coders>: a codex team, every coder and the reviewer not open yet, the lead in pane w1:p1
  newrepo "$1"; local ws="" i; for i in $(seq 1 "$2"); do ws="$ws${ws:+, }codex-$i (codex: gpt-6.2-sol@low)"; touch "$FH/codex-$i.missing"; done
  printf "$GPLAN" | sed "s/WORKERS/$ws/" > .orchestrate/plan.md; touch "$FH/reviewer.missing"
  echo "$APP" > "$FH/pane-w1:p1.cwd"; echo codex > "$FH/pane-w1:p1.kind"; echo codex > "$FH/pane-w1:p1.cmd"; echo w1:p1 > "$FH/lead.paneid"; echo 1 > "$FH/pane-seq"
  "$ORCH" sync >/dev/null 2>&1; HERDR_PANE_ID=w1:p1 "$ORCH" start >/dev/null 2>&1; : > "$FH/team.log"
}
gteam gr3 2
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "3 agents: the lead's pane moves into a new tab \"team\" (focused), then a 2x2 grid: lead top left, all named" '[ $code -eq 0 ] && [ "$(grep -c "^move w1:p1 --new-tab --workspace w1 --label team$" "$FH/team.log")" = 1 ] && ! grep -q "^tab-create" "$FH/team.log" && grep -q "^split w1:p1 --direction down --ratio 0.500 --cwd .*app-wt/codex-2 --no-focus" "$FH/team.log" && grep -q "^split w1:p1 --direction right --ratio 0.500 --cwd .*app-wt/codex-1 --no-focus" "$FH/team.log" && grep -q "^split w1:p2 --direction right --ratio 0.500 --cwd $APP --no-focus" "$FH/team.log" && grep -q "^rename w1:p3 codex-1" "$FH/team.log" && grep -q "^rename w1:p2 codex-2" "$FH/team.log" && grep -q "^rename w1:p4 reviewer" "$FH/team.log"'
check "…the lead keeps running: nothing is started, renamed or closed in its pane, it only moved" '! grep -q "^run w1:p1\|^rename w1:p1\|^move w1:p1 .*--tab" "$FH/team.log" && grep -q "^TAB     the lead and the team are in the herdr tab \"team\", the lead top left" <<<"$out"'
gteam gr6 5
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "6 agents: the lead and 3 coders as a 2x2 grid in \"team\", the other 3 in \"team 2\" (the reviewer last)" '[ $code -eq 0 ] && grep -q "^move w1:p1 --new-tab --workspace w1 --label team$" "$FH/team.log" && grep -q "^tab-create .*app-wt/codex-4 --label team 2 --no-focus" "$FH/team.log" && [ "$(grep -c "^tab-create" "$FH/team.log")" = 1 ] && [ "$(grep -c "^split .* --direction down --ratio 0.500" "$FH/team.log")" = 2 ] && [ "$(grep -c "^split .* --direction right --ratio 0.500" "$FH/team.log")" = 3 ] && grep -q "^split w1:p5 --direction down --ratio 0.500 --cwd $APP " "$FH/team.log" && grep -q "the herdr tabs \"team\", \"team 2\"" <<<"$out" && [ "$(grep -c "^OPENED  " <<<"$out")" = 6 ]'
gteam grs 2; echo "100 30" > "$FH/area"
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1)
check "a small screen (100x30): one agent per tab, so each stays readable; the lead stays and says why" '[ "$(grep -c "^tab-create " "$FH/team.log")" = 3 ] && ! grep -q "^split \|^move " "$FH/team.log" && grep -q "\"team\", \"team 2\", \"team 3\"" <<<"$out" && grep -q "^NOTE    the lead stays in its own tab: this screen (100x30) fits one agent a tab" <<<"$out"'
rm -f "$FH/area"; gteam grm 1; touch "$FH/nomove"
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "herdr can't move the lead: it stays where it is (a NOTE), the team still opens in its tab" '[ $code -eq 0 ] && grep -q "^NOTE    the lead stays in its own tab: herdr could not move pane w1:p1 (pane move failed)" <<<"$out" && grep -q "^tab-create .*--label team --no-focus" "$FH/team.log" && grep -q "^TAB     the team is in the herdr tab \"team\" (" <<<"$out" && grep -q "^OPENED  reviewer" <<<"$out"'
rm -f "$FH/nomove"; gteam grw 1; rm -f "$FH/codex-1.missing"; echo w1:p7 > "$FH/codex-1.paneid"; echo '{"pane_id":"w1:p1"},{"pane_id":"w1:p7"}' > "$FH/tab-panes"
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "the lead already sits with a running coder: it is not moved away from it" '[ $code -eq 0 ] && ! grep -q "^move " "$FH/team.log" && grep -q "^tab-create .*--label team --no-focus" "$FH/team.log"'
rm -f "$FH/tab-panes"; gteam grx 1; rm -f "$FH/lead.paneid"
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "herdr can't find the lead's pane: a NOTE, the team opens in its tab as before" '[ $code -eq 0 ] && grep -q "^NOTE    the lead stays in its own tab: herdr can.t find the lead.s pane" <<<"$out" && ! grep -q "^move " "$FH/team.log" && grep -q "^tab-create" "$FH/team.log"'
gteam grh 1
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up --here 2>&1); code=$?
check "team up --here splits next to the lead as before, no tab" '[ $code -eq 0 ] && ! grep -q "^tab-create" "$FH/team.log" && grep -q "^split --direction right --cwd .*app-wt/codex-1 --no-focus" "$FH/team.log" && grep -q "^split w1:p2 --direction down --cwd $APP --no-focus" "$FH/team.log"'
gteam grn 1; touch "$FH/notabs"
out=$(HERDR_PANE_ID=w1:p1 ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1); code=$?
check "a herdr that can't make a tab: a NOTE, then the panes open next to this one, nothing lost" '[ $code -eq 0 ] && grep -q "^NOTE    the lead stays in its own tab" <<<"$out" && grep -q "^NOTE    herdr could not open a tab for the team (unknown command: tab)" <<<"$out" && grep -q "^split --direction right " "$FH/team.log" && grep -q "^OPENED  codex-1" <<<"$out" && grep -q "^OPENED  reviewer" <<<"$out"'
rm -f "$FH/notabs"
# tidy: the agents are open next to the lead (old layout); move them into the team tab
gteam grt 2; rm -f "$FH"/*.missing
echo w1:p2 > "$FH/codex-1.paneid"; echo w1:p3 > "$FH/codex-2.paneid"; echo w1:p4 > "$FH/reviewer.paneid"
out=$(HERDR_PANE_ID=w1:p1 "$ORCH" team tidy --dry-run 2>&1)
check "orch team tidy --dry-run prints the moves and moves nothing" 'grep -q "^WOULD   lead: .*pane move w1:p1 --new-tab --workspace w1 --label team$" <<<"$out" && grep -q "^WOULD   reviewer: .*pane move w1:p4 --tab .<tab team>. --split right --target-pane .<codex-2>. --ratio 0.500 --no-focus" <<<"$out" && ! grep -q "^move" "$FH/team.log"'
out=$(HERDR_PANE_ID=w1:p1 "$ORCH" team tidy 2>&1); code=$?
check "orch team tidy moves the lead into a new \"team\" tab, the coders and the reviewer beside it as a 2x2 grid" '[ $code -eq 0 ] && grep -q "^move w1:p1 --new-tab --workspace w1 --label team$" "$FH/team.log" && grep -q "^move w1:p2 --tab w1:t9 --split right --target-pane w1:p1 --ratio 0.500 --no-focus" "$FH/team.log" && grep -q "^move w1:p3 --tab w1:t9 --split down --target-pane w1:p1 --ratio 0.500 --no-focus" "$FH/team.log" && grep -q "^move w1:p4 --tab w1:t9 --split right --target-pane w1:p3 --ratio 0.500 --no-focus" "$FH/team.log" && grep -q "^TEAM TIDY: done; the lead and the team are in the herdr tab \"team\"" <<<"$out"'
touch "$FH/codex-2.missing"; out=$(HERDR_PANE_ID=w1:p2 "$ORCH" team tidy 2>&1)
check "tidy skips an agent herdr can't find and the pane it runs in" 'grep -q "^skip    codex-2: herdr can.t find it" <<<"$out" && grep -q "^skip    codex-1: pane w1:p2 is the lead.s (or this) pane" <<<"$out"'
check "orch team --help shows team up --here and team tidy" '"$ORCH" help 2>&1 | qgrep -q "team tidy \[--dry-run\]" && "$ORCH" help 2>&1 | qgrep -q "team up \[--dry-run\] \[--here\]"'
cd "$WORK" || exit

echo "71. fewer tokens for the lead: orch lead run in parts, short rules on later wake-ups, news waits for a real wake-up, one compact after go"
newrepo tk; echo "$APP" > "$FH/lead.dir"; PB="$ROOT/playbooks/run.md"
go=$("$ORCH" lead run 2>&1)
check "at go, orch lead run prints the start and the hard rules, not the event table, the developer's part or ALL_DONE" 'grep -q "^## 1. Start the run" <<<"$go" && grep -q "^## Hard rules" <<<"$go" && grep -q "^## Later in the run" <<<"$go" && ! grep -q "^## 2. When you are woken" <<<"$go" && ! grep -q "^## 2b\." <<<"$go" && ! grep -q "^## 3. ALL_DONE" <<<"$go" && ! grep -q "^## Rules in short" <<<"$go"'
check "at go, the lead records where test services run and tells worktree coders to look in the original checkout, never a credential's value" 'grep -q "Tests that need running services.*where they run and where their test settings are.*check the original checkout (<path>) for runtime settings (.\.env.) before pausing; still missing: name it, never its value" <<<"$go"'
check "size budget: orch lead run at go stays under 10,000 characters (the whole playbook is over 22,000)" '[ ${#go} -lt 10000 ] && [ "$(wc -c < "$PB")" -gt 22000 ]'
check "nothing lost: every line of run.md reaches the lead (go, a wake-up part, the developer part or ALL_DONE)" 'GO="$go" python3 - "$PB" "$ORCH" <<'"'"'PY'"'"'
import os, re, subprocess, sys
pb, orch = sys.argv[1], sys.argv[2]
seen = os.environ["GO"]
for part in ["rules", "short", "developer", "ALL_DONE", "STOPPED", "READY", "MERGED", "PAUSED", "FAILED", "HELD", "WORKER-LOST",
             "HERDR-RESTART", "NEEDS-ANSWER", "ESCALATED", "AUTO-DISPATCHED", "FINISHED"]:
    seen += subprocess.run([orch, "lead", "run", "--section", part], capture_output=True, text=True).stdout
text = open(pb).read()
sec2 = re.search(r"(?ms)^## 2\. When you are woken.*?\n\n", text).group(0)   # it describes orch events, which prints itself
skip = set(sec2.splitlines()) | {"| Event | What you do |", "|---|---|", "| `ALL_DONE` | Section 3. |"}   # section 3 is printed whole
missing = [l for l in text.splitlines() if l.strip() and l not in skip and l not in seen.splitlines()]
print("\n".join(missing[:5]), file=sys.stderr)
sys.exit(1 if missing else 0)
PY'
printf "${MPLAN/LEADLINE/Lead: lead (claude: opus)}" > .orchestrate/plan.md; "$ORCH" sync >/dev/null
"$ORCH" dispatch M1 >/dev/null 2>&1; "$ORCH" set M4 paused "which currency should totals use?" >/dev/null
mid=$("$ORCH" lead run 2>&1)
check "during a run, orch lead run prints the rules, the developer's part and the steps for the open events only" 'grep -q "^RUN IN PROGRESS on feature/md" <<<"$mid" && grep -q "^## Hard rules" <<<"$mid" && grep -q "^## 2b. When the developer writes" <<<"$mid" && grep -q "orch bench <worker> off" <<<"$mid" && grep -qF "$(grep "^| \`PAUSED Mn\` with a coder" "$PB")" <<<"$mid" && ! grep -q "^| \`HELD" <<<"$mid" && ! grep -q "^## 1. Start the run" <<<"$mid" && ! grep -q "^## 3. ALL_DONE" <<<"$mid"'
check "size budget: orch lead run during a run stays under 14,000 characters" '[ ${#mid} -lt 14000 ]'
ev=$("$ORCH" events --peek 2>&1)
check "after orch lead run gave the full rules, a wake-up prints the short form" 'grep -q "^## Rules in short" <<<"$ev" && ! grep -q "^## Hard rules" <<<"$ev"'
check "…in which rule 4 (approvals) and rule 8 (never push to main) are word for word" 'for r in "4. Never answer a worker" "8. \*\*Never push to main"; do [ "$(grep -c "^$r" "$PB")" = 2 ] && [ "$(grep "^$r" "$PB" | sort -u | wc -l)" = 1 ] && grep -q "^$r" <<<"$ev" || exit 1; done'
check "size budget: the short rules are under 2,300 characters (the full ones are over 2,800)" '[ "$("$ORCH" lead run --section short | wc -c)" -lt 2300 ] && [ "$("$ORCH" lead run --section rules | wc -c)" -gt 2800 ]'
stpy 'st["lead_rules"] = None'
ev=$("$ORCH" events 2>&1); ev2=$("$ORCH" events --peek 2>&1)
check "a lead that was not given the rules (or was compacted) gets the full rules once, then the short form" 'grep -q "^## Hard rules" <<<"$ev" && grep -q "^## Rules in short" <<<"$ev2" && ! grep -q "^## Hard rules" <<<"$ev2"'
out=$("$ORCH" lead run --section auto-dispatched)
check "orch lead run --section finds a row that names several events (AUTO-DISPATCHED shares ESCALATED's row)" 'grep -q "^| \`ESCALATED Mn\`, \`AUTO-DISPATCHED Mn\`" <<<"$out"'
check "orch config lead-compact and news-wake are saved and shown" '"$ORCH" config lead-compact off | qgrep -q "never compacts the lead" && "$ORCH" config | qgrep -q "^lead-compact: off" && "$ORCH" config lead-compact on >/dev/null && "$ORCH" config news-wake on | qgrep -q "wake the lead at once" && "$ORCH" config | qgrep -q "^news-wake: on" && "$ORCH" config news-wake off >/dev/null && "$ORCH" config | qgrep -q "^news-wake: off"'
# a real run with a lead: news waits, and the lead gets /compact once after go, before its next wake-up
TKP='# Plan: t\nBranch: feature/tkr\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nLead: lead (claude: opus)\nWorkers: claude-1 (claude: sonnet), codex-1 (codex: gpt-6-luna@high)\nReviewer: reviewer (agy)\n\n## [x] M5: e\nDepends on: none\nReview: yes\nOpen questions:\n- none\n\n## [x] M4: Totals\nDepends on: M5 (needs e)\nOpen questions:\n- none\n'
newrepo tkr; echo "$APP" > "$FH/lead.dir"; echo "INR only" > "$FH/lead-answer"; touch "$FH/slow-review"; printf "$TKP" > .orchestrate/plan.md
ORCH_LEAD_COMPACT_IDLE_S=1 timeout 180 "$ORCH" autopilot > "$WORK/tkr.log" 2>&1; code=$?
check "the run lands everything" '[ $code -eq 0 ] && [ "$(status_of M5)$(status_of M4)" = mergedmerged ]'
check "news never woke the lead on its own: every wake-up had something for it to do" 'python3 - "$FH/lead-events.log" <<'"'"'PY'"'"'
import re, sys
blocks = re.split(r"(?m)^(?=EVENTS for the lead)", open(sys.argv[1]).read())
bad = [b.splitlines()[0] for b in blocks if b.startswith("EVENTS") and re.findall(r"(?m)^#\d+ (\S+)", b)
       and all(k.rstrip(":") in ("MERGED", "AUTO-DISPATCHED", "ESCALATED") for k in re.findall(r"(?m)^#\d+ (\S+)", b))]
sys.exit(1 if bad else 0)
PY'
check "…the news came with a later wake-up, SAY line and all, and every event was read" 'grep -q "^#[0-9]* MERGED M5" "$FH/lead-events.log" && grep -q "SAY: M5 (e) is done" "$FH/lead-events.log" && python3 -c "import json,sys;s=json.load(open(\".orchestrate/state.json\"));sys.exit(any(not e[\"read\"] for e in s[\"lead_events\"]))"'
check "the lead got /compact once, after go, and orch story says so" '[ "$(grep -c "^lead /compact" "$FH/compacts.log")" = 1 ] && grep -q "the lead (lead) is idle after go: sent /compact" "$WORK/tkr.log" && grep -q "COMPACTED the lead (lead)" "$WORK/tkr.log" && "$ORCH" story | qgrep -q "the lead dispatched and stopped: orch sent it /compact"'
check "…no wake-up was sent while it compacted, and the next wake-up gave it the full hard rules again" 'python3 - "$WORK/tkr.log" "$FH/lead-events.log" <<'"'"'PY'"'"'
import re, sys
log = open(sys.argv[1]).read().splitlines()
s = next(i for i, l in enumerate(log) if "is idle after go: sent /compact" in l)
e = next(i for i, l in enumerate(log) if "COMPACTED the lead" in l)
if any("woke the lead" in l for l in log[s:e]):
    sys.exit(1)
blocks = re.split(r"(?m)^(?=EVENTS for the lead)", open(sys.argv[2]).read())[1:]
sys.exit(0 if len(blocks) >= 2 and "## Hard rules" in blocks[1] else 1)
PY'
newrepo tkr2; echo "$APP" > "$FH/lead.dir"; echo "INR only" > "$FH/lead-answer"; touch "$FH/slow-review"; printf "${TKP/feature\/tkr/feature/tkr2}" > .orchestrate/plan.md
ORCH_LEAD_COMPACT=0 ORCH_NEWS_WAKE=1 ORCH_LEAD_COMPACT_IDLE_S=1 timeout 180 "$ORCH" autopilot > "$WORK/tkr2.log" 2>&1; code=$?
check "with lead-compact and news-wake set back: no /compact for the lead, and news wakes it on its own again" '[ $code -eq 0 ] && ! grep -q "^lead /compact" "$FH/compacts.log" 2>/dev/null && python3 - "$FH/lead-events.log" <<'"'"'PY'"'"'
import re, sys
blocks = re.split(r"(?m)^(?=EVENTS for the lead)", open(sys.argv[1]).read())
sys.exit(0 if any(b.startswith("EVENTS") and re.findall(r"(?m)^#\d+ (\S+)", b) and all(k.rstrip(":") in ("MERGED", "AUTO-DISPATCHED", "ESCALATED") for k in re.findall(r"(?m)^#\d+ (\S+)", b)) for b in blocks) else 1)
PY'
check "skill descriptions are short and keep every trigger phrase" 'd=$(grep -h "^description:" "$ROOT"/skills/*/SKILL.md); [ ${#d} -lt 1100 ] && r=$(grep "^description:" "$ROOT/skills/orch-run/SKILL.md") && for w in orch-run "go," "start the run" "continue the plan" "orch events" "answers a question during a run"; do grep -qF "$w" <<<"$r" || exit 1; done && p=$(grep "^description:" "$ROOT/skills/orch-plan/SKILL.md") && for w in orch-plan "plan or orchestrate a feature" "quick: or full:" "says go"; do grep -qF "$w" <<<"$p" || exit 1; done && grep "^description:" "$ROOT/skills/orch-onboard/SKILL.md" | qgrep -q "orch-onboard"'
qs=$("$ORCH" lead plan 2>&1); qq=$("$ORCH" lead plan quick 2>&1)
check "a full plan no longer reads the quick run's own steps; orch lead plan quick prints them first" '! grep -q "Team: one coder, no reviewer" <<<"$qs" && grep -q "It prints the rest of these steps (team, fields, header, the plan format)" <<<"$qs" && grep -q "^## A quick run, step by step" <<<"$qq" && grep -q "Team: one coder, no reviewer" <<<"$qq" && grep -q "^Mode: quick$" <<<"$qq"'
cd "$WORK" || exit

echo "72. full runs always have a reviewer and review every milestone; the reviewer checks secrets, authorization and input validation"
newrepo rvm
RVP='# Plan: t\nBranch: feature/rvm\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nREVIEWER\n\n## [x] M5: e\nDepends on: none\nOpen questions:\n- none\n\n## [x] M6: g\nDepends on: none\nWhy separate: parallel\nReview: no\nOpen questions:\n- none\n'
printf "${RVP/REVIEWER/Reviewer: none}" > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1); code=$?
check "a full plan with a bare Reviewer: none is refused" '[ $code -eq 2 ] && grep -q "a full run always has a reviewer" <<<"$out" && grep -q "Reviewer: none (developer: <why>)" <<<"$out"'
printf "${RVP/REVIEWER/Reviewer: none (developer: spike, no review wanted)}" > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1); code=$?
check "Reviewer: none with the developer's reason is accepted, and nothing is reviewed" '[ $code -eq 0 ] && python3 -c "import json;t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"];assert not t[\"M5\"][\"review\"] and not t[\"M6\"][\"review\"]"'
printf "${RVP/REVIEWER/Reviewer: reviewer (agy)}" > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1); code=$?
check "with a reviewer, every milestone of a full run is reviewed, even with no Review line or Review: no" '[ $code -eq 0 ] && python3 -c "import json;t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"];assert t[\"M5\"][\"review\"] and t[\"M6\"][\"review\"]"'
check "Review: no in a full run is a warning that names the milestone" 'grep -q "M6 say \`Review: no\` — a full run reviews every milestone" <<<"$out"'
newrepo rvq
printf '# Plan: t\nMode: quick\nQuick because: one file\nBranch: feature/rvq\nCheck command: true\nSetup command: none\nIsolation: shared\nWorkers: claude-1 (claude)\nReviewer: none\n\n## [x] M1: x\nDepends on: none\nLikely files: x.txt\nOpen questions:\n- none\n' > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1); code=$?
check "a quick run still has no reviewer" '[ $code -eq 0 ] && python3 -c "import json;t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"];assert not t[\"M1\"][\"review\"]"'
sed -i 's/^Reviewer: none$/Reviewer: reviewer (agy)/' .orchestrate/plan.md; out=$("$ORCH" sync 2>&1); code=$?
check "a quick run with a reviewer reviews only with Review: yes (quick review:)" '[ $code -eq 0 ] && python3 -c "import json;t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"];assert not t[\"M1\"][\"review\"]"'
cd "$WORK" || exit

echo "73. agent profiles (.orchestrate/profiles.md): a milestone's Profile brings its role, house rules, skills and check; reviewer profile in every review; sync warnings; onboard suggests only what the repo has"
newrepo prof
PH="$WORK/prof-home"; mkdir -p "$PH/.claude/skills/react-patterns"
printf -- '---\nname: react-patterns\ndescription: Use when writing React components\n---\nx\n' > "$PH/.claude/skills/react-patterns/SKILL.md"
PO(){ HOME="$PH" "$ORCH" "$@"; }
mkdir -p apps/web apps/api supabase/migrations .github/workflows
printf "create table t (id int);\n" > supabase/migrations/20240101000000_init.sql; printf "on: push\njobs:\n  t:\n    runs-on: ubuntu-latest\n" > .github/workflows/ci.yml
printf '{"scripts":{"test":"vitest"},"dependencies":{"react":"18"}}\n' > apps/web/package.json
printf '{"scripts":{"test":"vitest"},"dependencies":{"hono":"4"}}\n' > apps/api/package.json
touch pnpm-lock.yaml
printf '# Agents\n- Use pnpm, not npm\n- In apps/web, every page uses the Layout component\n' > AGENTS.md
git add -A && git commit -qm parts
PRP='# Plan: t\nBranch: feature/prof\nCheck command: true\nIsolation: shared\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M1: Screen\nDepends on: none\nPROFILE1\nLikely files: apps/web/a.ts\nGoal: g\nAcceptance criteria:\n- it shows\nOpen questions:\n- none\n\n## [x] M2: Api\nDepends on: none\nWhy separate: x\nProfile: api\nRole: api person who writes tests\nSkills: react-patterns-none\nLikely files: apps/api/x.ts, apps/web/y.ts\nGoal: g\nAcceptance criteria:\n- ok\nOpen questions:\n- none\n\n## [x] M3: Other\nDepends on: M1 (x)\nWhy separate: x\nProfile: none\nLikely files: z.ts\nGoal: g\nAcceptance criteria:\n- ok\nOpen questions:\n- none\n'
printf "${PRP/PROFILE1/Profile: none}" | sed 's/^Profile: api$/Profile: none/' > .orchestrate/plan.md
prof_task(){ stpy "
for k in ('M1','M2','M3'):
    st['tasks'][k]['worker'] = 'claude-1'; st['tasks'][k]['dir'] = '$APP'" && PO write-task "$1" >/dev/null && cat .orch-task/"$1"/task.md; }
PO sync >/dev/null 2>&1; base1=$(prof_task M1); base3=$(prof_task M3)
stpy "st['tasks']['M1']['status'] = 'awaiting-review'"; PO review M1 >/dev/null 2>&1; baser=$(cat .orchestrate/review/M1/review-task-1.md)
baselp=$(ORCH_ONBOARD=0 PO lead plan 2>&1)
out=$(printf "${PRP/PROFILE1/Profile: web}" > .orchestrate/plan.md; PO sync 2>&1); code=$?
check "a Profile: with no profiles file is an error that says to write it or use Profile: none" '[ $code -ne 0 ] && grep -q "M1 has .Profile: web., but there is no .orchestrate/profiles.md" <<<"$out"'
cat > .orchestrate/profiles.md <<'PEOF'
# Agent profiles

## web
Role: senior frontend engineer with a designer's eye
Owns: apps/web/
Check: cd apps/web && true
Skills: ~/.claude/skills/react-patterns
Rules:
- New screens go in apps/web/src/features/<feature>/, like the others
- Reuse components from packages/ui
- Use pnpm, not npm
Review: keyboard access; no hard-coded colours

## api
Owns: apps/api/, apps/gone/
Skills: ghost-skill
Colour: blue
Rules:
- Reuse components from packages/ui

## empty
Role: nobody

## reviewer
Role: strict reviewer
Rules:
- Every new API route has a test that calls it
PEOF
printf "${PRP/PROFILE1/Profile: none}" | sed 's/^Profile: api$/Profile: none/' > .orchestrate/plan.md; PO sync >/dev/null 2>&1
check "no profile used (Profile: none or no line): the coder's task file is exactly as before" '[ "$(prof_task M1)" = "$base1" ] && [ "$(prof_task M3)" = "$base3" ]'
printf "${PRP/PROFILE1/Profile: ghost}" > .orchestrate/plan.md; out=$(PO sync 2>&1); code=$?
check "an unknown profile is an error that lists the profiles there are" '[ $code -ne 0 ] && grep -q "M1 has .Profile: ghost., but .orchestrate/profiles.md has no .## ghost. (profiles: web, api, empty, reviewer)" <<<"$out"'
printf "${PRP/PROFILE1/Profile: web}" > .orchestrate/plan.md; out=$(PO sync 2>&1); code=$?
check "sync: a good plan with profiles goes through" '[ $code -eq 0 ]'
check "sync warns: Likely files outside the profile's folders, a folder that is gone, an unknown line, a skill not in the repo" 'grep -q "M2.s Likely files \[.apps/web/y.ts.\] are outside profile api.s folders (apps/api/, apps/gone/)" <<<"$out" && grep -q "profile api owns apps/gone/, which is not in this repo" <<<"$out" && grep -q "profile api: unknown line(s) Colour" <<<"$out" && grep -q "profile api Skills: ghost-skill is not a skill in this repo" <<<"$out"'
check "sync warns: a profile rule AGENTS.md already has, and a rule two profiles share (AGENTS.md is never changed)" 'grep -q "profile web: \"Use pnpm, not npm\" is already in AGENTS.md — remove it from the profile" <<<"$out" && grep -q "profiles web, api all have the rule \"reuse components from packages/ui\": a rule for the whole repo belongs in AGENTS.md (your call; orch never edits it)" <<<"$out" && [ -z "$(git status --porcelain AGENTS.md)" ]'
check "sync: a profile nobody uses is not checked (no noise)" '! grep -q "profile empty" <<<"$out"'
check "state: the profile's role and check fill in what the milestone left empty; the milestone's own Role wins" 'python3 -c "
import json; t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"]
assert t[\"M1\"][\"profile\"]==\"web\" and t[\"M1\"][\"role\"].startswith(\"senior frontend\") and t[\"M1\"][\"pcheck\"]==\"cd apps/web && true\", t[\"M1\"]
assert t[\"M2\"][\"profile\"]==\"api\" and t[\"M2\"][\"role\"]==\"api person who writes tests\" and \"pcheck\" not in t[\"M2\"]
assert \"profile\" not in t[\"M3\"] and t[\"M3\"][\"role\"]==\"\"
"'
stpy "st['workers']['claude-1']['task'] = 'M1'"; out=$(PO board --once --no-color --tab agents); D=$(PO board --once --no-color --agent claude-1)
check "board: a busy coder shows its milestone's profile and the folders it owns, in the Agents tab and its details (6.52.2)" 'grep -q "^    profile: web (owns apps/web/)$" <<<"$out" && grep -qE "^  profile: +web \(owns apps/web/\)$" <<<"$D"'
stpy "st['workers']['claude-1']['task'] = 'M3'"; out=$(PO board --once --no-color --tab agents); stpy "st['workers']['claude-1']['task'] = None"
check "…a milestone without a profile says profile: none" 'grep -q "^    profile: none$" <<<"$out"'
T=$(prof_task M1)
check "coder brief: the role, the profile's folders and house rules, its personal skill (Claude reads it itself), its check" 'grep -q "^For this task you are: \*\*senior frontend engineer with a designer.s eye\*\*\.$" <<<"$T" && grep -q "^House rules for this part of the repo (profile .web.; the review checks them). Your folders: apps/web/ (ask before you change anything outside them)." <<<"$T" && grep -q "^- New screens go in apps/web/src/features/<feature>/, like the others$" <<<"$T" && grep -q "^- react-patterns (your tool lists it; .*/react-patterns/SKILL.md): Use when writing React components$" <<<"$T" && grep -q "^.cd apps/web && true.$" <<<"$T" && ! grep -q "^Profile:" <<<"$T" && ! grep -q "profile .api." <<<"$T" && ! grep -q "For the reviewer" <<<"$T"'
stpy "st['workers']['claude-1']['kind'] = 'codex'"; T=$(prof_task M1); stpy "st['workers']['claude-1']['kind'] = 'claude'"
check "a coder whose tool doesn't read that folder (Codex) is given the file to open" 'grep -q "^- react-patterns: open $PH/.claude/skills/react-patterns/SKILL.md and follow it: Use when writing React components$" <<<"$T"'
T=$(prof_task M2)
check "the milestone's own Role and Skills win over the profile's; its house rules still come" 'grep -q "^For this task you are: \*\*api person who writes tests\*\*\.$" <<<"$T" && grep -q "^- react-patterns-none: SKILL-MISSING (not in this repo): tell the lead" <<<"$T" && ! grep -q "ghost-skill" <<<"$T" && grep -q "^- Reuse components from packages/ui$" <<<"$T"'
check "Profile: none skips the profile: the brief is the one from before" '[ "$(prof_task M3)" = "$base3" ]'
rm -rf .orchestrate/review; stpy "st['tasks']['M1']['status'] = 'awaiting-review'; st['tasks']['M1']['review_round'] = 0; st['reviewer_busy'] = None"; PO review M1 >/dev/null 2>&1; R=$(cat .orchestrate/review/M1/review-task-1.md)
check "every review gets the reviewer profile and the milestone profile's Review points, through the one reviewer" 'grep -q "^This project.s reviewer profile: review as strict reviewer. Check these in every review:$" <<<"$R" && grep -q "^- Every new API route has a test that calls it$" <<<"$R" && grep -q "^Also check for this part (profile .web.):$" <<<"$R" && grep -q "^- keyboard access$" <<<"$R" && grep -q "the house rules of profile .web. in task.md, the reviewer profile above, the skills listed above" <<<"$R"'
for _ in $(seq 20); do [ "$(cat "$FH/reviewer.status" 2>/dev/null)" = working ] || break; sleep 0.5; done   # the M1 review has ended (no compact: it is not what this checks)
rm -rf .orchestrate/review; stpy "st['tasks']['M3']['status'] = 'awaiting-review'; st['tasks']['M3']['review_round'] = 0; st['reviewer_busy'] = None; st.setdefault('reviewer_info', {}).update(ctx=None, compacting=None)"; PO review M3 >/dev/null 2>&1; R=$(cat .orchestrate/review/M3/review-task-1.md)
check "…also for a milestone with Profile: none (the reviewer profile is for every review)" 'grep -q "^- Every new API route has a test that calls it$" <<<"$R" && ! grep -q "Also check for this part" <<<"$R"'
stpy "st['orch_mode'] = 'subagent'; st['tasks']['M1']['review'] = True"; T=$(prof_task M1); stpy "st['orch_mode'] = 'panes'"
check "Pi subagent mode: the reviewer reads only the task file, so the reviewer profile goes there" 'grep -q "^## For the reviewer (coder: you may skip this)$" <<<"$T" && grep -q "^- Every new API route has a test that calls it$" <<<"$T"'
out=$(ORCH_ONBOARD=0 PO lead plan 2>&1)
check "orch lead plan lists the profiles and how to use them (only in the first part)" 'grep -q "^AGENT PROFILES (.orchestrate/profiles.md): web (apps/web/), api (apps/api/, apps/gone/), empty; .reviewer. goes into every review by itself.$" <<<"$out" && grep -q "No line or .Profile: none. = no profile." <<<"$out" && ! ORCH_ONBOARD=0 PO lead plan full 2>&1 | qgrep -q "AGENT PROFILES"'
mv .orchestrate/profiles.md "$WORK/profiles.keep"
check "no profiles file: orch lead plan and the review are exactly as before" '[ "$(ORCH_ONBOARD=0 PO lead plan 2>&1)" = "$baselp" ] && rm -f .orch-task/M1/task.json && printf "${PRP/PROFILE1/Profile: none}" | sed "s/^Profile: api$/Profile: none/" > .orchestrate/plan.md && PO sync >/dev/null 2>&1 && rm -rf .orchestrate/review && stpy "st[\"tasks\"][\"M1\"][\"status\"] = \"awaiting-review\"; st[\"tasks\"][\"M1\"][\"review_round\"] = 0; st[\"reviewer_busy\"] = None" && { PO review M1 >/dev/null 2>&1; true; } && [ "$(cat .orchestrate/review/M1/review-task-1.md)" = "$baser" ]'
out=$(PO onboard 2>&1)
check "onboard suggests only the parts this repo has, with folder and check, plus reviewer; nothing written" 'grep -q "^Profiles you could add (.orchestrate/profiles.md, only on this machine; none yet):" <<<"$out" && grep -q "^  - api: apps/api/; Hono; check .cd apps/api && pnpm test.$" <<<"$out" && grep -q "^  - web: apps/web/; React; check .cd apps/web && pnpm test.$" <<<"$out" && grep -q "^  - database: supabase/migrations/; migrations in supabase/migrations$" <<<"$out" && grep -q "^  - infra: .github/workflows/; CI and deployment files$" <<<"$out" && grep -q "^  - reviewer: goes into every review$" <<<"$out" && ! grep -q "^  - tests:" <<<"$out" && [ ! -e .orchestrate/profiles.md ]'
check "onboard points at an AGENTS.md line about one part only, and leaves AGENTS.md alone" 'grep -q "^  - web (AGENTS.md): - In apps/web, every page uses the Layout component$" <<<"$out" && ! grep -q "Use pnpm, not npm" <<<"$out" && [ -z "$(git status --porcelain AGENTS.md)" ]'
newrepo prof1
printf '{"scripts":{"test":"vitest"},"dependencies":{"react":"18"}}\n' > package.json; mkdir -p src .github/workflows; git add -A; git commit -qm one
out=$(PO onboard --json)
check "a repo with one app: no part profiles, only reviewer and the every-coder no-cost profile (its Playwright line there)" 'python3 -c "import json,sys; r=json.loads(sys.argv[1]); assert [p[\"name\"] for p in r[\"profiles\"]]==[\"reviewer\", \"all\"], r[\"profiles\"]; assert any(\"Playwright\" in x for x in r[\"profiles\"][1][\"rules\"])" "$out"'
check "the onboard playbook: one item per suggested profile, never a line AGENTS.md has, only on this machine" 'grep -q "one item per profile under .Profiles you could add., plus one for an area you found in step 1" "$ROOT/playbooks/onboard.md" && grep -q "Never a line AGENTS.md, CLAUDE.md or coding-standards.md has" "$ROOT/playbooks/onboard.md" && grep -q "It stays on this machine whatever the answer to question 2" "$ROOT/playbooks/onboard.md"'
cd "$WORK" || exit

echo "74. agent profiles, after review: orch fix keeps the profile, outside skills get the clash check and the installed plugin copy, profiles.md never reaches git, Owns checked against the real diff"
newrepo prof2
PH2="$WORK/prof2-home"; mkdir -p "$PH2/.claude/skills/using-git-worktrees" "$PH2/.claude/skills/rp"
printf -- '---\nname: using-git-worktrees\ndescription: creates isolated git worktrees\n---\nx\n' > "$PH2/.claude/skills/using-git-worktrees/SKILL.md"
printf -- '---\nname: rp\ndescription: React patterns\n---\nx\n' > "$PH2/.claude/skills/rp/SKILL.md"
PB="$PH2/.claude/plugins"
for v in 1.9.0 1.10.0; do mkdir -p "$PB/cache/mkt/design/$v/skills/ui"; printf -- "---\nname: ui\ndescription: cache $v\n---\n" > "$PB/cache/mkt/design/$v/skills/ui/SKILL.md"; done
mkdir -p "$PB/marketplaces/mkt/plugins/design/skills/ui"; printf -- '---\nname: ui\ndescription: marketplace copy\n---\n' > "$PB/marketplaces/mkt/plugins/design/skills/ui/SKILL.md"
P2(){ HOME="$PH2" "$ORCH" "$@"; }
mkdir -p apps/web apps/api; echo w > apps/web/a.ts; echo a > apps/api/x.ts; git add -A; git commit -qm parts
cat > .orchestrate/profiles.md <<'PEOF'
## web
Role: senior frontend engineer
Owns: apps/*/web-only-glob/, apps/web/
Check: echo PROFILECHECK
Skills: ~/.claude/skills/rp, ~/.claude/skills/rp/SKILL.md, ~/.claude/skills/using-git-worktrees, plugin:design:ui
Rules:
- New screens go in apps/web/src/features
Note: shared hooks live in apps/web/src/hooks
- Reuse the Button component
Review: keyboard access works

## reviewer
Rules:
- Every new API route has a test that calls it
PEOF
P2PLAN='# Plan: t\nBranch: feature/prof2\nCheck command: echo PLANCHECK\nIsolation: shared\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M1: Screen\nDepends on: none\nProfile: web\nLikely files: apps/web/a.ts\nGoal: g\nAcceptance criteria:\n- it shows\nOpen questions:\n- none\n'
printf "$P2PLAN" > .orchestrate/plan.md; out=$(P2 sync 2>&1); code=$?
check "a personal skill that does orch's job gets the same clash warning as a repo skill; a Rules line like \"Note: ...\" stays a rule" '[ $code -eq 0 ] && grep -q "profile web Skills: ~/.claude/skills/using-git-worktrees does orch.s job in a run" <<<"$out" && ! grep -q "unknown line" <<<"$out" && ! grep -q "Likely files .* are outside" <<<"$out"'
p2_task(){ stpy "st['tasks']['$1']['worker'] = 'claude-1'; st['tasks']['$1']['dir'] = '$APP'; st['workers']['claude-1']['kind'] = '${2:-claude}'" && P2 write-task "$1" >/dev/null && cat .orch-task/"$1"/task.md; }
T=$(p2_task M1 codex)
check "coder brief: the clashing personal skill is under don't use, never use; the same skill named twice shows once; Note line kept" 'grep -q "^- using-git-worktrees: it makes its own git worktree" <<<"$T" && ! grep -q "^- using-git-worktrees (your tool" <<<"$T" && ! grep -q "using-git-worktrees/SKILL.md and follow" <<<"$T" && [ "$(grep -c "^- rp: open" <<<"$T")" = 1 ] && grep -q "^- Note: shared hooks live in apps/web/src/hooks$" <<<"$T" && grep -q "^- Reuse the Button component$" <<<"$T"'
check "plugin skill: with no installed list, the newest installed version in the cache, never the marketplace copy" 'grep -q "^- plugin:design:ui: open $PB/cache/mkt/design/1.10.0/skills/ui/SKILL.md and follow it: cache 1.10.0$" <<<"$T"'
printf '{"version":2,"plugins":{"design@mkt":[{"scope":"user","installPath":"%s","version":"1.9.0"}]}}' "$PB/cache/mkt/design/1.9.0" > "$PB/installed_plugins.json"
T=$(p2_task M1 claude)
check "plugin skill: installed_plugins.json decides the copy; Claude is only told it has it when the plugin is turned on" 'grep -q "^- plugin:design:ui: open $PB/cache/mkt/design/1.9.0/skills/ui/SKILL.md and follow it" <<<"$T"'
echo '{"enabledPlugins":{"design@mkt":true}}' > "$PH2/.claude/settings.json"; T=$(p2_task M1 claude)
check "…turned on: named the way Claude lists it (design:ui)" 'grep -q "^- design:ui (your tool lists it; .*/ui/SKILL.md): cache 1.9.0$" <<<"$T"'
stpy "st['tasks']['M1']['status'] = 'merged'"
out=$(P2 fix M1 "make the button blue" 2>&1)
check "orch fix: the follow-up milestone keeps the Profile line" 'grep -q "^FIX M2" <<<"$out" && sed -n "/^## \[x\] M2/,\$p" .orchestrate/plan.md | qgrep -q "^Profile: web$" && python3 -c "
import json; t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M2\"]
assert t[\"profile\"]==\"web\" and t[\"pcheck\"]==\"echo PROFILECHECK\" and t[\"role\"]==\"senior frontend engineer\", t"'
P2 sync >/dev/null 2>&1; T=$(p2_task M2 claude)
check "…its coder gets the profile's role, folders, house rules and check" 'grep -q "^For this task you are: \*\*senior frontend engineer\*\*\.$" <<<"$T" && grep -q "Your folders: apps/\*/web-only-glob/, apps/web/" <<<"$T" && grep -q "^- New screens go in apps/web/src/features$" <<<"$T" && grep -q "^.echo PROFILECHECK.$" <<<"$T" && ! grep -q "PLANCHECK" <<<"$T"'
echo changed >> apps/web/a.ts; echo changed >> apps/api/x.ts
rm -rf .orchestrate/review; stpy "st['tasks']['M2']['status'] = 'awaiting-review'; st['tasks']['M2']['review_round'] = 0; st['reviewer_busy'] = None"; P2 review M2 >/dev/null 2>&1; R=$(cat .orchestrate/review/M2/review-task-1.md)
check "…its review gets the profile's Review points and the reviewer profile, and names the changed file outside the profile's folders" 'grep -q "^- keyboard access works$" <<<"$R" && grep -q "^- Every new API route has a test that calls it$" <<<"$R" && grep -q "It also changed files outside profile .web..s folders (apps/\*/web-only-glob/, apps/web/): apps/api/x.ts\. Say whether each one was needed\." <<<"$R" && grep -q "check command (.echo PROFILECHECK.)" <<<"$R"'
git checkout -q -- apps
for bad in "/etc/" "/" "../outside/"; do
  sed -i "s|^Owns: .*|Owns: $bad|" .orchestrate/profiles.md; out=$(P2 sync 2>&1); code=$?
  check "Owns: $bad is a clear error, never a crash" '[ $code -ne 0 ] && grep -q "^ERROR: profile web Owns: $bad " <<<"$out" && ! grep -q "Traceback" <<<"$out"'
done
printf '## web\nRole: first\nOwns: `apps/my web/`\nRules:\n- r one is long enough\n## web\nRole: second\nOwns: `apps/my web/`, apps/web/\nRules:\n- r two is long enough\n## reviewer\nRules:\n- x is checked always\n' > .orchestrate/profiles.md
mkdir -p "apps/my web"; out=$(P2 sync 2>&1)
check "two sections with one name: a warning; a folder with a space in backticks is one folder" 'grep -q "profiles.md has two .## web. sections: only the last one counts" <<<"$out" && ! grep -q "owns apps/my" <<<"$out" && python3 -c "import json; assert json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M1\"][\"role\"]==\"second\""'
printf "$P2PLAN" | sed 's/^Profile: web$/Profile: reviewer/' > .orchestrate/plan.md; out=$(P2 sync 2>&1); code=$?
check "Profile: reviewer on a milestone is an error (that profile is only for reviews)" '[ $code -ne 0 ] && grep -q "M1 has .Profile: reviewer." <<<"$out"'
APP="$WORK/prof3/app"; mkdir -p "$APP"; cd "$APP" && git init -q -b main && git config user.email t@t && git config user.name t && echo b > b && git add . && git commit -qm init
git init -q --bare "$WORK/prof3/origin.git"; git remote add origin "$WORK/prof3/origin.git"; git push -q origin main 2>/dev/null
P2 onboard >/dev/null 2>&1
check "orch onboard (it suggests profiles) hides .orchestrate/ from git at once" 'grep -qx ".orchestrate/" "$(git rev-parse --git-common-dir)/info/exclude"'
mkdir -p .orchestrate; printf '## web\nRules:\n- a house rule here\n' > .orchestrate/profiles.md; git add -A
check "…so git add -A never picks up profiles.md" '[ -z "$(git diff --cached --name-only)" ] && [ -z "$(git status --porcelain)" ]'
for m in shared local; do out=$(P2 onboard "done" --mode $m .orchestrate/profiles.md 2>&1); code=$?
  check "orch onboard done --mode $m refuses a path under .orchestrate/: nothing committed or pushed" '[ $code -ne 0 ] && grep -q "stays on this machine — never committed, never pushed" <<<"$out" && ! git rev-parse -q --verify refs/heads/orch/onboard >/dev/null && ! git --git-dir="$WORK/prof3/origin.git" rev-parse -q --verify orch/onboard >/dev/null'
done
APP="$WORK/prof4/app"; mkdir -p "$APP/.orchestrate"; cd "$APP" && git init -q -b main && git config user.email t@t && git config user.name t && echo b > b && git add . && git commit -qm init
printf '## web\nRules:\n- a house rule here\n' > .orchestrate/profiles.md
ORCH_ONBOARD=0 P2 lead plan >/dev/null 2>&1
check "a profiles file written by hand is hidden the first time orch reads it (orch lead plan)" 'grep -qx ".orchestrate/" "$(git rev-parse --git-common-dir)/info/exclude" && [ -z "$(git status --porcelain)" ]'
cd "$WORK" || exit

echo "75. no-cost testing: the ## all profile reaches every coder and every review, orch's checks run without the keys it lists, onboard offers it with the repo's paid-service keys"
newrepo nocost
NH="$WORK/nocost-home"; mkdir -p "$NH"; N2(){ HOME="$NH" "$ORCH" "$@"; }
mkdir -p apps/web apps/api
printf '{"dependencies":{"next":"15","react":"18"},"scripts":{"test":"vitest"}}\n' > apps/web/package.json
printf '{"dependencies":{"hono":"4","openai":"5"},"scripts":{"test":"vitest"}}\n' > apps/api/package.json
printf 'RESEND_API_KEY=\nDATABASE_URL=\n' > .env.example; git add -A; git commit -qm parts
printf 'OPENAI_API_KEY=sk-not-real-never-read\nMY_PRIVATE_SECRET=x\n' > .env
out=$(N2 onboard --json)
check "onboard offers the all profile: the no-cost rules, the keys from the repo's packages and .env.example (never .env), Playwright only for the UI part" 'python3 -c "
import json,sys; r={p[\"name\"]: p for p in json.loads(sys.argv[1])[\"profiles\"]}
a=r[\"all\"]; assert any(\"never call a paid outside service\" in x for x in a[\"rules\"]) and any(\"backend too\" in x for x in a[\"rules\"]) and any(\"fail\" in x for x in a[\"rules\"]) and any(\"ask the developer\" in x for x in a[\"rules\"]), a
assert a[\"hide_keys\"]==[\"RESEND_API_KEY\", \"OPENAI_API_KEY\"], a[\"hide_keys\"]
assert any(\"Playwright\" in x for x in r[\"web\"].get(\"rules\", [])) and not r[\"api\"].get(\"rules\"), r
" "$out" && ! grep -q "MY_PRIVATE_SECRET\|sk-not-real" <<<"$out"'
rm .env
cat > .orchestrate/profiles.md <<'PEOF'
## web
Owns: apps/web/
Rules:
- Screens go in apps/web/src/features

## all
Rules:
- Automated tests never call a paid outside service: mock it
- A missing mock makes the test fail
Hide keys: OPENAI_API_KEY, GEMINI_API_KEY
PEOF
NPLAN='# Plan: t\nBranch: feature/nc\nCheck command: test -z "$OPENAI_API_KEY" && test -z "$GEMINI_API_KEY" && test "$KEEP_ME" = yes\nIsolation: shared\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M1: Screen\nDepends on: none\nProfile: web\nLikely files: apps/web/a.ts\nGoal: g\nAcceptance criteria:\n- ok\nOpen questions:\n- none\n\n## [x] M2: Other\nDepends on: none\nWhy separate: x\nProfile: none\nLikely files: z.ts\nGoal: g\nAcceptance criteria:\n- ok\nOpen questions:\n- none\n'
printf "$NPLAN" > .orchestrate/plan.md; out=$(N2 sync 2>&1); code=$?
check "sync: a good plan with an all profile goes through" '[ $code -eq 0 ] && ! grep -q "profile all" <<<"$out"'
nc_task(){ stpy "st['tasks']['$1']['worker'] = 'claude-1'; st['tasks']['$1']['dir'] = '$APP'" && N2 write-task "$1" >/dev/null && cat .orch-task/"$1"/task.md; }
T1=$(nc_task M1); T2=$(nc_task M2)
check "every coder gets the all rules: with a profile and with Profile: none" '[ "$(grep -c "^## Rules for every coder in this project (the review checks them)$\|^- Automated tests never call a paid outside service: mock it$" <<<"$T1$T2")" = 4 ] && grep -q "Screens go in" <<<"$T1" && ! grep -q "Screens go in" <<<"$T2"'
rm -rf .orchestrate/review; stpy "st['tasks']['M2']['status'] = 'awaiting-review'; st['reviewer_busy'] = None"; N2 review M2 >/dev/null 2>&1; R=$(cat .orchestrate/review/M2/review-task-1.md)
check "every review checks them (they are in the task.md it reads)" 'grep -q "the rules for every coder in task.md" <<<"$R" && grep -q "^- A missing mock makes the test fail$" .orchestrate/review/M2/task.md'
out=$(OPENAI_API_KEY=sk-fake GEMINI_API_KEY=fake KEEP_ME=yes N2 check M2 2>&1)
check "orch's check runs without the keys all lists (a test that forgot its mock can't reach the service); other variables stay" 'grep -q "^CHECK PASS M2" <<<"$out"'
RL=$(grep -A1 "^## Check command$" <<<"$T2" | tail -1 | tr -d '`')
check "the check line coders are told to run hides the keys too (their own test run can't reach the service)" '[[ "$RL" == "env -u GEMINI_API_KEY -u OPENAI_API_KEY sh -c "* ]] && (cd "$APP" && OPENAI_API_KEY=sk-fake GEMINI_API_KEY=fake KEEP_ME=yes eval "$RL")'
sed -i '/^Hide keys:/d' .orchestrate/profiles.md
out=$(OPENAI_API_KEY=sk-fake GEMINI_API_KEY=fake KEEP_ME=yes N2 check M2 2>&1)
check "…and without Hide keys the check sees the environment as before" 'grep -q "^CHECK FAIL M2" <<<"$out"'
check "…and coders are told the plain check command" '[ "$(nc_task M2 | grep -A1 "^## Check command$" | tail -1)" = "\`test -z \"\$OPENAI_API_KEY\" && test -z \"\$GEMINI_API_KEY\" && test \"\$KEEP_ME\" = yes\`" ]'
printf "$NPLAN" | sed 's/^Profile: web$/Profile: all/' > .orchestrate/plan.md; out=$(N2 sync 2>&1); code=$?
check "Profile: all on a milestone is an error (it goes to every coder by itself)" '[ $code -ne 0 ] && grep -q "M1 has .Profile: all." <<<"$out"'
printf '## web\nOwns: apps/web/\nRules:\n- A missing mock makes the test fail\n## all\nRules:\n- A missing mock makes the test fail\n' > .orchestrate/profiles.md
printf "$NPLAN" > .orchestrate/plan.md; out=$(N2 sync 2>&1)
check "a profile that repeats an all rule gets a warning (one copy is enough)" 'grep -q "profile web: \"A missing mock makes the test fail\" is already in .## all." <<<"$out"'
out=$(ORCH_ONBOARD=0 N2 lead plan 2>&1)
check "orch lead plan says all goes to every coder" 'grep -q "^AGENT PROFILES (.orchestrate/profiles.md): web (apps/web/); .all. goes into every coder task by itself.$" <<<"$out"'
stpy "st['orch_mode'] = 'subagent'; st['tasks']['M2']['review'] = True"; T=$(nc_task M2); stpy "st['orch_mode'] = 'panes'"
check "Pi subagent mode: the all rules are in the task file the coder and the reviewer subagent read" 'grep -q "^- A missing mock makes the test fail$" <<<"$T"'
stpy "st['tasks']['M2']['status'] = 'merged'"; out=$(N2 fix M2 "also handle empty input" 2>&1); N2 sync >/dev/null 2>&1; T=$(nc_task M3)
check "orch fix: the follow-up of a Profile: none milestone gets the all rules too" 'grep -q "^FIX M3" <<<"$out" && grep -q "^- A missing mock makes the test fail$" <<<"$T"'
rm -rf .orchestrate/review; stpy "st['tasks']['M3']['status'] = 'awaiting-review'; st['tasks']['M3']['review_round'] = 1; st['reviewer_busy'] = None"; N2 review M3 >/dev/null 2>&1
check "…and a later review round still checks them" 'grep -q "the rules for every coder in task.md" .orchestrate/review/M3/review-task-2.md && grep -q "^- A missing mock makes the test fail$" .orchestrate/review/M3/task.md'
cd "$WORK" || exit

echo "76. onboard finds the repo's real components (any folder name) and says what each does; helpers, docs and data folders are left out"
newrepo parts
mk(){ mkdir -p "$(dirname "$1")"; printf "$2" > "$1"; }
mk frontend/package.json '{"dependencies":{"next":"15","react":"18"},"scripts":{"test":"vitest"}}\n'; mk frontend/src/page.tsx 'export default 1\n'
for i in 1 2 3 4 5; do mk core/m$i.py 'import pydantic\n'; done
mk worker/tasks.py 'from celery import Celery\nfrom core.m1 import x\n'; mk worker/Dockerfile 'FROM python\n'
mk retriever/main.py 'from qdrant_client import QdrantClient\nimport core\n'; mk retriever/requirements.txt 'qdrant-client\n'
mk docpipe/run.py 'import pdfplumber\n'; mk docpipe/pyproject.toml '[project]\nname = "docpipe"\n'
mk ingest/app.py 'import os\n'; mk docker-compose.yml 'services:\n  ingest:\n    build: ./ingest\n  db:\n    image: postgres\n'
for i in 1 2 3 4 5 6; do mk scripts/s$i.py 'x = 1\n'; done; mk tools/t.py 'x = 1\n'; mk docs/index.md '# docs\n'
mk postgres/init.sql 'create table t();\n'; mk minio/config.json '{}\n'; mk output/r.json '{}\n'; mk misc/a.py 'x = 1\n'; mk misc/b.py 'x = 1\n'
mk services/billing/package.json '{"dependencies":{"express":"4"}}\n'; mk services/mailer/go.mod 'module mailer\n'
git add -A; git commit -qm parts
out=$(HOME="$WORK/parts-home" "$ORCH" onboard --json)
check "components found by what they hold, whatever their name: own manifest, Dockerfile, a compose build, or enough code" 'python3 -c "
import json,sys; r={p[\"name\"]: p for p in json.loads(sys.argv[1])[\"profiles\"]}
want={\"frontend\",\"core\",\"worker\",\"retriever\",\"docpipe\",\"ingest\",\"billing\",\"mailer\"}
parts=set(r)-{\"reviewer\",\"all\",\"database\",\"tests\",\"infra\"}
assert parts==want, parts
assert r[\"billing\"][\"owns\"]==[\"services/billing/\"] and r[\"core\"][\"owns\"]==[\"core/\"], r
" "$out"'
check "helper, docs and data folders, and a folder with two small files, are not offered" 'python3 -c "
import json,sys; names={p[\"name\"] for p in json.loads(sys.argv[1])[\"profiles\"]}
assert not names & {\"scripts\",\"tools\",\"docs\",\"postgres\",\"minio\",\"output\",\"misc\",\"services\"}, names
" "$out"'
check "each says what it does, from its imports, its name and which components import it" 'python3 -c "
import json,sys; r={p[\"name\"]: p[\"why\"] for p in json.loads(sys.argv[1])[\"profiles\"]}
assert \"background jobs\" in r[\"worker\"] and \"search and retrieval\" in r[\"retriever\"] and \"document processing\" in r[\"docpipe\"], r
assert r[\"core\"]==\"shared code, used by retriever, worker\" and \"uses core\" in r[\"worker\"] and \"uses core\" in r[\"retriever\"], r
assert \"Next.js\" in r[\"frontend\"] and \"shared code\" not in r[\"frontend\"] and \"used by\" not in r[\"docpipe\"], r
" "$out"'
for i in 1 2 3 4 5 6; do mk "big$i/package.json" '{}\n'; for j in $(seq 1 $((i * 3))); do mk "big$i/f$j.js" 'x\n'; done; done
out=$(HOME="$WORK/parts-home" "$ORCH" onboard --json)
check "never more than 8 part profiles: the deployed ones, then the biggest" 'python3 -c "
import json,sys; names=[p[\"name\"] for p in json.loads(sys.argv[1])[\"profiles\"] if p[\"name\"] not in (\"reviewer\",\"all\",\"database\",\"tests\",\"infra\")]
assert len(names)==8 and {\"worker\",\"ingest\",\"big6\",\"big2\",\"core\"} <= set(names) and \"big1\" not in names, names
" "$out"'
newrepo parts2
mk web/package.json '{"dependencies":{"react":"18"}}\n'; mk apps/web/package.json '{"dependencies":{"vue":"3"}}\n'; mk apps/api/package.json '{"dependencies":{"hono":"4"}}\n'
out=$(HOME="$WORK/parts-home" "$ORCH" onboard --json)
check "two components with one folder name get names from their paths" 'python3 -c "
import json,sys; names={p[\"name\"] for p in json.loads(sys.argv[1])[\"profiles\"]}
assert {\"apps-web\",\"web\",\"api\"} <= names, names
" "$out"'
many(){ for i in $(seq 1 $2); do mk "$1/f$i.${3:-ts}" "${4:-export const x$i = 1\n}"; done; }
parts_of(){ HOME="$WORK/parts-home" "$ORCH" onboard --json | python3 -c '
import json,sys
for p in json.load(sys.stdin)["profiles"]:
    if p["name"] not in ("reviewer","all","database","tests","infra") and not p.get("layer"): print(p["name"]+"="+"|".join(p["owns"])+"="+p["why"])'; }
newrepo one-js
mk package.json '{"dependencies":{"react":"18","express":"4"},"scripts":{"start":"node src/index.js","lint":"eslint src lib server"}}\n'
many src 40; many src/components 12 tsx; many lib 8; many utils 6; many hooks 5; many server 7 js 'require("express")\n'
O1=$(parts_of)
newrepo one-next
mk package.json '{"dependencies":{"next":"15","react":"18"},"scripts":{"dev":"next dev"}}\n'; many app 10 tsx; many components 20 tsx; mk components/index.ts 'export * from "./f1"\n'; many lib 6; mk lib/index.ts 'x\n'
O2=$(parts_of)
newrepo one-django
mk requirements.txt 'django\n'; mk manage.py 'if __name__ == "__main__":\n    pass\n'; many users 6 py 'from django.db import models\n'; many orders 6 py 'from users.models import U\n'
O3=$(parts_of)
newrepo one-py
mk pyproject.toml '[project]\nname="pkg"\n[project.scripts]\npkg = "pkg.cli:main"\n'; many src/pkg 10 py 'x = 1\n'
O4=$(parts_of)
check "one app with a root manifest is one app: its big src/, lib/, server/ ... folders are not split into components" '[ -z "$O1$O2$O3$O4" ]'
newrepo app-plus
mk package.json '{"dependencies":{"express":"4","react":"18"},"scripts":{"start":"node server/index.js","dev:client":"vite client","lint":"eslint client server lib"}}\n'
many client 8 tsx; many server 8 js 'require("express")\n'; many lib 6 js; mk worker/__main__.py 'from celery import Celery\n'; many worker 4 py 'x = 1\n'
O=$(parts_of)
check "…but a folder that app starts on its own (a start script, __main__.py) is a component; lint lines don't count" 'grep -q "^client=client/=" <<<"$O" && grep -q "^server=server/=" <<<"$O" && grep -q "^worker=worker/=" <<<"$O" && ! grep -q "^lib=" <<<"$O"'
newrepo py-shared
mk requirements.txt 'celery\n'; many core 6 py 'import pydantic\n'; mk worker/__main__.py 'from core.f1 import x\n'; many worker 4 py 'from ..core import y\n'
mk retriever/main.py 'from core import z\nif __name__ == "__main__":\n    pass\n'; many retriever 4 py 'from .main import z\n'; many misc 6 py 'x = 1\n'
O=$(parts_of)
check "…and a folder of that app that two components import is shared code; one no component runs or imports is left out" 'grep -q "^core=core/=shared code, used by retriever, worker$" <<<"$O" && ! grep -q "^misc=" <<<"$O"'
newrepo mono
mk package.json '{"private":true,"workspaces":["apps/*","packages/*"],"devDependencies":{"turbo":"2"}}\n'
mk apps/web/package.json '{"dependencies":{"next":"15"}}\n'; mk apps/web/page.tsx 'import {B} from "@acme/ui/button"\n'
mk apps/api/package.json '{"dependencies":{"hono":"4"}}\n'; mk apps/api/index.ts 'import {db} from "@acme/db"\n'
mk packages/ui/package.json '{"name":"@acme/ui"}\n'; mk packages/ui/index.tsx 'x\n'; mk packages/db/package.json '{"name":"@acme/db"}\n'; mk packages/db/index.ts 'x\n'
mk platform/services/auth/package.json '{"dependencies":{"express":"4"}}\n'; mk platform/services/auth/i.js 'x\n'; mk platform/services/mail/go.mod 'module mail\n'
O=$(parts_of)
check "monorepo: workspace packages, shared libraries by their package name, and services nested two folders down" 'grep -q "^ui=packages/ui/=used by web$" <<<"$O" && grep -q "^db=packages/db/=used by api$" <<<"$O" && grep -q "^web=apps/web/=Next.js, uses ui$" <<<"$O" && grep -q "^auth=platform/services/auth/=" <<<"$O" && grep -q "^mail=platform/services/mail/=" <<<"$O"'
newrepo imps
mk a/package.json '{"dependencies":{"react":"18"}}\n'; mk a/tsconfig.json '{\n  // aliases\n  "compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"],"@shared/*":["../shared/*"]},},\n}\n'
mk a/src/x.ts 'import y from "@/core/y"\nimport s from "@shared/z"\n'; mk a/src/core/y.ts 'x\n'
mk core/package.json '{"name":"core-lib"}\n'; mk core/i.ts 'x\n'; mk shared/package.json '{"name":"shared-lib"}\n'; mk shared/z.ts 'x\n'
mk b/package.json '{}\n'; mk b/i.ts 'const m = await import("../core/i")\nimport w from "./shared"\nimport v from "../shared/z"\n'; mk b/shared.ts 'x\n'
mk c/pyproject.toml '[project]\nname="c"\n'; mk c/m.py 'import importlib\nmod = importlib.import_module("worker.tasks")\nfrom .core import q\nimport core\n'; mk c/core.py 'q = 1\n'
mk worker/requirements.txt 'x\n'; mk worker/tasks.py 'x = 1\n'
O=$(parts_of)
check "imports: an alias or relative path into the component's own folder is not a link; into another component it is" 'grep -q "^a=a/=React, uses shared$" <<<"$O" && grep -q "^shared=shared/=shared code, used by a, b$" <<<"$O"'
check "a dynamic import or a match by name only is said as a guess (maybe), never as a fact" 'grep -q "^b=b/=uses shared, maybe uses core$" <<<"$O" && grep -q "^c=c/=Python, maybe uses worker$" <<<"$O" && grep -q "^core=core/=maybe used by b$" <<<"$O"'
cd "$WORK" || exit

echo "77. skills through the whole task: orch reads each SKILL.md, adds the matching ones, the same set in fixes, orch fix and reviews; the reviewer checks them; a missing skill stops the milestone; the board's Skills tab"
newrepo skl
mkdir -p src/app src/components/ui .agents/skills/frontend-development .agents/skills/design-system .agents/skills/accessibility "$WORK/outside/ext-skill"
touch src/app/.keep src/components/ui/.keep
printf -- '---\nname: frontend-development\ndescription: Use when building pages and screens\n---\n# Frontend\n## Pages\nPages go in src/app/** (Next.js app router). Use server components.\n## Data\nFetch with TanStack Query.\n' > .agents/skills/frontend-development/SKILL.md
printf -- '---\nname: design-system\ndescription: Use our UI kit\n---\n# Design system\n## Components\nReuse the components in src/components/ui. Colours come from Tailwind tokens.\n' > .agents/skills/design-system/SKILL.md
printf -- '---\nname: accessibility\ndescription: Make every screen usable with a keyboard and a screen reader\n---\n# Accessibility\n## Keyboard\nEvery control is reachable by Tab.\n## Contrast\nText contrast at least 4.5:1.\n## Labels\nEvery input has a label.\n' > .agents/skills/accessibility/SKILL.md
printf -- '---\nname: ext-skill\ndescription: from another repo\n---\nsrc/app/ pages\n' > "$WORK/outside/ext-skill/SKILL.md"
ln -s "$WORK/outside/ext-skill" .agents/skills/ext-skill
mkdir -p .agents/skills/ui-designer && printf -- '---\nname: ui-designer\ndescription: Use for every UI screen\n---\n# UI\nsrc/app\n' > .agents/skills/ui-designer/SKILL.md
git add -A && git commit -qm skills
out=$("$ORCH" onboard skills 2>&1)
check "orch onboard skills: every skill with what its SKILL.md covers; one that names nothing concrete is [general]" 'grep -q "^accessibility (.agents/skills/accessibility) \[general\]: Make every screen usable .* (covers: Keyboard, Contrast, Labels)" <<<"$out" && grep -q "^frontend-development (.agents/skills/frontend-development): Use when building pages and screens (covers: Pages, Data)" <<<"$out" && grep -q "^\[general\]: names no path" <<<"$out"'
SKP='# Plan: t\nBranch: feature/skl\nCheck command: test ! -f broken.txt\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\n\n## [x] M2: Dashboard page\nDepends on: none\nLikely files: src/app/dashboard/page.tsx, src/components/ui/Chart.tsx, shared.txt, b.txt\nGoal: a dashboard with a chart\nAcceptance criteria:\n- it shows totals\nOpen questions:\n- none\n\n## [x] M3: Settings form\nDepends on: none\nSkills: accessibility\nLikely files: src/app/settings/page.tsx, c.txt\nGoal: a settings form\nAcceptance criteria:\n- it saves\nOpen questions:\n- none\n\n## [x] M5: Export\nDepends on: none\nSkills: none\nLikely files: src/app/export/page.tsx, e.txt\nGoal: an export button\nAcceptance criteria:\n- it exports\nOpen questions:\n- none\n'
printf "$SKP" > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
SKS(){ python3 -c "import json,sys; t=json.load(open('.orchestrate/state.json'))['tasks'].get(sys.argv[1],{}); print(' '.join(c['name']+':'+c['from'] for c in t.get('skills') or []) or '-')" "$1"; }
check "no Skills: line: orch adds the skills whose SKILL.md covers the Likely files, though neither name says dashboard" '[ "$(SKS M2)" = "design-system:auto frontend-development:auto" ] && grep -q "^SKILLS M2: orch added design-system (covers src/components/ui; about Components), frontend-development (covers src/app)" <<<"$out"'
check "an explicit Skills: line is kept as written; a strong match it left out is shown to the lead, never silent" '[ "$(SKS M3)" = "accessibility:plan" ] && grep -q "^SKILLS M3: also found frontend-development (covers src/app.*): open its SKILL.md and add it to Skills:, or write .(not <name>: <why>). there" <<<"$out"'
check "a skill with almost nothing in its SKILL.md is never matched, whatever its name says; onboard skills marks it [empty]" '! grep -q "ui-designer" <<<"$(grep ^SKILLS <<<"$out")" && "$ORCH" onboard skills | qgrep -q "^ui-designer (.agents/skills/ui-designer) \[empty\]: Use for every UI screen"'
check "Skills: none: nothing added, nothing suggested" '[ "$(SKS M5)" = "-" ] && ! grep -q "^SKILLS M5" <<<"$out"'
check "a skill linked from outside the repo is never matched" '! grep -q "ext-skill" <<<"$(grep ^SKILLS <<<"$out")"'
sed -i 's/^Skills: accessibility$/Skills: accessibility (not frontend-development: a form only)/' .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "(not <name>: <why>) records the lead's choice: no more hint, and the comment is not a skill name" '! grep -q "^SKILLS M3" <<<"$out" && [ "$(SKS M3)" = "accessibility:plan" ] && ! grep -q "M3 Skills: .* is not a skill" <<<"$out"'
timeout 180 "$ORCH" autopilot > "$WORK/skl.log" 2>&1; code=$?
WT="$APP/../app-wt/claude-1"
check "the run lands" '[ $code -eq 0 ] && [ "$(status_of M2)$(status_of M3)$(status_of M5)" = mergedmergedmerged ]'
T="$WT/.orch-task/M2/task.md"
check "coder task: each skill with its SKILL.md, read before starting; orch says why it matched one" 'grep -q "^Before you start, open each SKILL.md below and follow it" "$T" && grep -q "^- frontend-development (.agents/skills/frontend-development/SKILL.md): Use when building pages and screens (orch matched it: covers src/app)$" "$T" && grep -q "^- design-system (.agents/skills/design-system/SKILL.md): Use our UI kit (orch matched it: covers src/components/ui; about Components)$" "$T"'
check "task.json: the skills, and the result asks how each one was followed" 'python3 -c "import json,sys; j=json.load(open(sys.argv[1])); assert j[\"skills\"]==[\"design-system\",\"frontend-development\"] and j[\"result_format\"][\"skills\"][0][\"name\"]==\"<skill>\", j" "$WT/.orch-task/M2/task.json"'
check "Skills: none: no skills block in the task" '! grep -q "^## Skills for this step" "$WT/.orch-task/M5/task.md" && python3 -c "import json,sys; j=json.load(open(sys.argv[1])); assert \"skills\" not in j and \"skills\" not in j[\"result_format\"]" "$WT/.orch-task/M5/task.json"'
check "fix rounds keep the same skills: the reviewer's blocker fix (M2) and the failed-check fix (M3)" 'grep -q "^claude-1 <- Read .orch-task/M2/review-fix-1.md .* Keep following this milestone.s skills (task.md): design-system, frontend-development\.$" "$FH/prompts.log" && grep -q "^claude-1 <- Read .orch-task/M3/fix-1.md .* Keep following this milestone.s skills (task.md): accessibility\.$" "$FH/prompts.log" && ! grep -q "M5.*Keep following" "$FH/prompts.log"'
R=.orchestrate/review/M2/review-task-1.md
check "every review round gets the same skills with their SKILL.md, and checks the change follows them" '( for f in .orchestrate/review/M2/review-task-1.md .orchestrate/review/M2/review-task-2.md; do grep -q "^Skills the coder had to follow" "$f" && grep -q "^- frontend-development: .agents/skills/frontend-development/SKILL.md$" "$f" && grep -q "^- design-system: .agents/skills/design-system/SKILL.md$" "$f" && grep -q "the skills listed above (name a broken one in .rule. as .skill <name>: <its instruction>.)" "$f" || exit 1; done ) && grep -q "^Skills the coder had to follow: open each SKILL.md" .orchestrate/review/M2/review-task-1.md'
check "review round 2 names round 1's blockers file and asks for each one; round 1 has no such line" 'f=.orchestrate/review/M2/review-task-2.md; grep -q "^Round 1 blockers are in .orchestrate/review/M2/review-1\.\(json\|md\); the coder has worked on them\. Check each one: still there is a blocker again\. A new blocker must be a real problem, not taste\.$" "$f" && ! grep -q "blockers are in" .orchestrate/review/M2/review-task-1.md'
check "a milestone without skills: no skills lines in its review" '! grep -q "Skills the coder" .orchestrate/review/M5/review-task-1.md && ! grep -q "skills listed above" .orchestrate/review/M5/review-task-1.md'
out=$("$ORCH" fix M2 "make the chart blue" 2>&1)
NEWM=$(grep -oE "^FIX M[0-9]+" <<<"$out" | cut -d" " -f2)
check "orch fix: the follow-up gets the skills its milestone was built with (in plan.md and saved)" '[ -n "$NEWM" ] && sed -n "/^## \[x\] $NEWM:/,\$p" .orchestrate/plan.md | qgrep -q "^Skills: design-system, frontend-development$" && [ "$(SKS "$NEWM")" = "design-system:plan frontend-development:plan" ]'
"$ORCH" stop >/dev/null 2>&1
out=$("$ORCH" board --once --tab skills 2>&1)
check "board Skills tab: relevant (who uses it, why), available, general, what loads it by itself; nothing from outside the repo" 'grep -q "\[4 Skills\]" <<<"$out" && grep -q "● frontend-development  relevant" <<<"$out" && grep -q "used by: M2 (auto: covers src/app" <<<"$out" && grep -q "● accessibility *relevant  \[general\]$" <<<"$out" && grep -q "○ ui-designer *available \[empty\]$" <<<"$out" && grep -q "loads by itself: none; agy, claude get its path in the task" <<<"$out" && ! grep -q "ext-skill" <<<"$out" && grep -q "1 skill(s) linked from outside this repo are not listed" <<<"$out"'
# a missing skill: the milestone waits, the lead is told, dispatch refuses; fixed, it goes on
newrepo skl2
mkdir -p .agents/skills/web && printf -- '---\nname: web\ndescription: pages\n---\nx\n' > .agents/skills/web/SKILL.md
printf '## web\nRole: web engineer\nOwns: src/\nSkills: web\nRules:\n- pages in src/pages\n' > .orchestrate/profiles.md
printf '# Plan: t\nBranch: feature/skl2\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: reviewer (agy)\nLead: lead (claude)\n\n## [x] M1: Screen\nDepends on: none\nSkills: web, nope-skill\nLikely files: x.txt\nGoal: a screen\nAcceptance criteria:\n- it shows\nOpen questions:\n- none\n\n## [x] M2: Page\nDepends on: none\nProfile: web\nSkill gap: how this repo names its routes\nLikely files: src/p.txt\nGoal: a page\nAcceptance criteria:\n- it shows\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "a skill orch can't hand over stops its milestone (needs-answer, SKILL-MISSING), never silently skipped" 'grep -q "^WARN: M1 waits (SKILL-MISSING nope-skill: not in this repo)" <<<"$out" && [ "$(status_of M1)" = needs-answer ] && python3 -c "import json; t=json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M1\"]; assert t[\"reason\"].startswith(\"SKILL-MISSING nope-skill (not in this repo)\"), t[\"reason\"]"'
check "a milestone that names a near-empty skill: sync warns the lead, the coder would get nothing from it" 'grep -q "^WARN: M1 Skills: web has almost nothing in its SKILL.md (1 words): the coder gets nothing from it" <<<"$out"'
check "orch dispatch refuses it and says why" '! "$ORCH" dispatch M1 > "$WORK/skd.out" 2>&1 && grep -q "SKILL-MISSING nope-skill" "$WORK/skd.out"'
check "a profile's skills come with the milestone; the plan's Skill gap is shown, and not sent to the coder" '[ "$(SKS M2)" = "web:profile" ] && grep -q "^SKILL GAP M2: how this repo names its routes (after the run, .orch lead onboard. can propose a skill for it; written only with the developer.s OK)" <<<"$out"'
sed -i 's/^Skills: web, nope-skill$/Skills: web/' .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
check "…once the Skills: line is fixed, it is ready again" '[ "$(status_of M1)" = pending ]'
out=$("$ORCH" board --once --tab skills 2>&1)
check "board: the plan's skill gap is listed as missing" 'grep -q "^MISSING" <<<"$out" && grep -q "? M2: how this repo names its routes" <<<"$out"'
check "orch lead onboard shows the plan's skill gaps and the empty skills (a gap, never \"covered\"), so a skill is proposed only for a real gap" 'out=$(HOME="$WORK/skl2-home" "$ORCH" lead onboard 2>&1); grep -q "^  Skill gaps (the plan.s): M2: how this repo names its routes" <<<"$out" && grep -q "^    - 1 skill(s) have almost nothing in their SKILL.md (a gap, not covered): web$" <<<"$out" && grep -q "A topic is covered only when you opened that skill.s SKILL.md" <<<"$out"'
# the reviewer profile's own skills reach every review; the Pi reviewer is told to check skills
printf '## reviewer\nRole: careful reviewer\nSkills: web\nRules:\n- no inline styles\n' >> .orchestrate/profiles.md
out=$(python3 - "$ORCH" <<'PY'
import importlib.machinery, importlib.util, sys, types
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
from pathlib import Path; m.ROOT = Path.cwd(); m.ORCH = m.ROOT / ".orchestrate"; m.STATE = m.ORCH / "state.json"
import json; st = json.load(open(".orchestrate/state.json"))
print("\n".join(m.reviewer_profile_lines(st, None))); print(m.PI_REVIEWER_BODY)
PY
)
check "the reviewer profile's Skills: go into every review with their SKILL.md; the Pi reviewer opens the task's skills" 'grep -q "^Skills for every review (open each SKILL.md and use it):" <<<"$out" && grep -q "^- web: .agents/skills/web/SKILL.md$" <<<"$out" && grep -q "open each SKILL.md and check the change" <<<"$out"'
# no skills in the repo: nothing changes (old plans keep working)
newrepo skl3
printf "$P1"'## [x] M1: Thing\nDepends on: none\nLikely files: a.txt\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
check "a repo without skills: no SKILLS lines, no skills saved" '! grep -q "^SKILL" <<<"$out" && [ "$(SKS M1)" = "-" ] && ! grep -q "\"skills\"" .orchestrate/state.json'
cd "$WORK" || exit

echo "78. onboard follows the code of any repo: every part, area, profile and skill that is missing is a gap, also after setup was done (6.52.1)"
OH="$WORK/ob78-home"; mkdir -p "$OH"
O8(){ HOME="$OH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" ORCH_AGENT=codex "$ORCH" "$@"; }
mk8(){ mkdir -p "$(dirname "$1")"; printf -- "$2" > "$1"; }
J8(){ O8 onboard --json | python3 -c "import json,sys; r=json.load(sys.stdin); $1"; }
# shape 1: a frontend + two Python parts + migrations, profiles.md with only all/frontend/reviewer, set up before
newrepo ob78a
mk8 frontend/package.json '{"dependencies":{"next":"15","react":"18"},"scripts":{"test":"vitest"}}\n'; mk8 frontend/src/page.tsx 'export default 1\n'
for i in 1 2 3 4 5; do mk8 core/m$i.py 'import pydantic\n'; done
mk8 worker/tasks.py 'from celery import Celery\nfrom core.m1 import x\n'; mk8 worker/Dockerfile 'FROM python\n'
mk8 schema_changes/0001_init.sql 'create table a (id int);\n'
mk8 .agents/skills/dash/SKILL.md '---\nname: dash\ndescription: Use when building dashboard pages\n---\nDashboard pages live in frontend/src/app. Use the shared Card component and run vitest before you are done.\n'
mk8 .agents/skills/blank/SKILL.md '---\nname: blank\ndescription: Use for anything\n---\ntodo\n'
mk8 AGENTS.md '# Rules\ncd frontend && npm test\n'
git add -A; git commit -qm parts
mk8 .orchestrate/profiles.md '## all\nRules:\n- no paid calls\n\n## frontend\nOwns: frontend/\nCheck: cd frontend && npm test\n\n## reviewer\nRules:\n- check tests\n'
mk8 .orchestrate/onboard.json '{"status": "done", "when": "2026-12-01", "mode": "local", "files": []}\n'
check "set up before, but parts have no profile: a gap again (not quiet), naming each missing part and area by its folder" 'J8 "ids=[g[\"id\"] for g in r[\"gaps\"]]; assert r[\"decide\"]==\"gaps\" and \"profiles\" in ids, r[\"gaps\"]; g=[x for x in r[\"gaps\"] if x[\"id\"]==\"profiles\"][0][\"say\"]; assert \"core (core/)\" in g and \"worker (worker/)\" in g and \"database (schema_changes/)\" in g, g"'
check "the profiles you have are not offered again, and are listed as yours" 'J8 "names=[p[\"name\"] for p in r[\"profiles\"]]; assert \"frontend\" not in names and \"core\" in names and r[\"profiles_have\"]==[\"all\",\"frontend\",\"reviewer\"], (names, r[\"profiles_have\"])"'
check "a profile without the skill whose SKILL.md names its folder is a gap; an empty skill never fits" 'J8 "g=[x for x in r[\"gaps\"] if x[\"id\"]==\"profile-skills\"]; assert g and \"frontend + dash\" in g[0][\"say\"] and \"blank\" not in g[0][\"say\"], r[\"gaps\"]"'
check "parts no skill covers, and parts with no test command, are gaps" 'J8 "s={x[\"id\"]: x[\"say\"] for x in r[\"gaps\"]}; assert \"core (core/)\" in s[\"uncovered\"] and \"worker (worker/)\" in s[\"no-check\"] and \"frontend\" not in s[\"no-check\"], s"'
out=$(cd "$APP" && HOME="$OH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" ORCH_AGENT=codex "$ORCH" lead plan 2>&1)
check "orch lead plan brings setup back with only what is new, in short" 'grep -q "^PROJECT SETUP: new since the last project setup: .*profile(s) the code needs are missing" <<<"$out" && grep -q "no skill covers .* part(s)" <<<"$out"'
O8 onboard "done" --mode local >/dev/null 2>&1
check "after onboard done, what was offered and not ticked is not asked again" 'J8 "assert r[\"decide\"]==\"quiet\", r[\"gaps\"]"'
mk8 api/package.json '{"dependencies":{"hono":"4"},"scripts":{"test":"vitest"}}\n'
check "…but a new part in the code brings it back" 'J8 "assert r[\"decide\"]==\"gaps\" and \"api (api/)\" in [x for x in r[\"gaps\"] if x[\"id\"]==\"profiles\"][0][\"say\"], r[\"gaps\"]"'
O8 onboard skip >/dev/null; mk8 billing/package.json '{"dependencies":{"express":"4"}}\n'
check "a skip works the same: something new comes back, the rest stays quiet" 'J8 "assert r[\"decide\"]==\"gaps\" and r[\"new_gaps\"], r"'
cat >> .orchestrate/profiles.md <<'P'

## gone
Owns: old-app/
Skills: dash, nope-skill, blank (not dash2: too broad)
P
check "profiles.md is checked: a folder that is gone, a skill not in the repo, an empty skill; (not x: why) is not a name" 'J8 "s=[x[\"say\"] for x in r[\"gaps\"] if x[\"id\"]==\"profile-file\"][0]; assert \"gone owns old-app/\" in s and \"skill nope-skill\" in s and \"skill blank, whose SKILL.md is empty\" in s and \"too\" not in s and \"dash2\" not in s, s"'
# shape 2: one Next.js app with migrations, e2e tests and a Dockerfile, a rule file naming only some commands
newrepo ob78b
mk8 package.json '{"dependencies":{"next":"15","react":"18"},"devDependencies":{"@playwright/test":"1"},"scripts":{"test":"vitest","lint":"eslint ."}}\n'
for i in 1 2 3 4 5 6; do mk8 src/f$i.ts "export const a$i = 1\n"; done
mk8 sqlchanges/20240101_init.sql 'create table x (id int);\n'; mk8 checks/login.spec.ts 'import { test } from "@playwright/test"\n'
mk8 Dockerfile 'FROM node\n'; mk8 AGENTS.md '# Rules\nRun npm run lint.\n'
git add -A; git commit -qm one
check "one app: database, end-to-end tests and infra profiles from the files, whatever the folders are called" 'J8 "p={x[\"name\"]: x[\"owns\"] for x in r[\"profiles\"]}; assert p.get(\"database\")==[\"sqlchanges/\"] and p.get(\"tests\")==[\"checks/\"] and p.get(\"infra\")==[\"Dockerfile\"], p"'
check "the rule files naming one command is not enough: the missing one is a gap" 'J8 "s=[x[\"say\"] for x in r[\"gaps\"] if x[\"id\"]==\"commands\"][0]; assert \"npm test\" in s and \"lint\" not in s, s"'
check "no profiles.md yet, and the code has areas for one: a gap" 'J8 "assert any(x[\"id\"]==\"profiles\" and \"database\" in x[\"say\"] for x in r[\"gaps\"]), r[\"gaps\"]"'
# shape 3: a Python repo: Django and Alembic migrations, a Kubernetes manifest, nothing named like the old lists
newrepo ob78c
mk8 requirements.txt 'django\nalembic\n'; mk8 manage.py 'import django\n'
mk8 shop/history/0002_add.py 'from django.db import migrations\nclass Migration(migrations.Migration):\n    pass\n'
mk8 dbrev/versions/ab12cd.py 'def upgrade():\n    pass\n'
mk8 deploycfg/app.yaml 'apiVersion: apps/v1\nkind: Deployment\n'
mk8 notes/readme.yaml 'title: x\n'
git add -A; git commit -qm py
check "Python: Django and Alembic migrations found by their code, Kubernetes by its manifest; other YAML is not infra" 'J8 "p={x[\"name\"]: x[\"owns\"] for x in r[\"profiles\"]}; assert sorted(p[\"database\"])==[\"dbrev/versions/\",\"shop/history/\"] and p[\"infra\"]==[\"deploycfg/\"], p"'
# shape 4: a Go and Python monorepo: parts without their own test command get the repo's runner on their folder
newrepo ob78d
mk8 go.mod 'module x\n'; mk8 pyproject.toml '[project]\nname="x"\ndependencies=["pytest"]\n'
mk8 svca/Dockerfile 'FROM golang\n'; mk8 svca/main.go 'package main\n'; mk8 svca/main_test.go 'package main\n'
for i in 1 2 3 4 5; do mk8 pylib/m$i.py 'import os\n'; done; mk8 pylib/test_m.py 'import pytest\n'; mk8 pylib/pyproject.toml '[project]\nname="pylib"\n'
mk8 svcb/Dockerfile 'FROM node\n'; mk8 svcb/index.js 'x\n'
git add -A; git commit -qm mono
check "a part with no test command of its own gets the repo's runner on its folder; one with none at all is a gap" 'J8 "p={x[\"name\"]: x[\"check\"] for x in r[\"profiles\"]}; assert p[\"svca\"]==\"go test ./svca/...\" and p[\"pylib\"]==\"pytest pylib\" and p[\"svcb\"]==\"\", p; assert \"svcb (svcb/)\" in [x for x in r[\"gaps\"] if x[\"id\"]==\"no-check\"][0][\"say\"]"'
for i in 1 2 3 4 5 6 7 8; do mk8 "extra$i/package.json" '{}\n'; done
check "more parts than orch offers: the ones left out are said, never dropped quietly" 'J8 "g=[x for x in r[\"gaps\"] if x[\"id\"]==\"parts-hidden\"]; assert g and len(r[\"hidden_parts\"])>=1 and r[\"hidden_parts\"][0] in g[0][\"say\"], r[\"gaps\"]"'
# an agent that sees only some of the skills
newrepo ob78e
mk8 .agents/skills/one/SKILL.md '---\nname: one\ndescription: Use when x\n---\nPages live in src/app and use the Card component from src/ui always.\n'
mk8 .claude/skills/two/SKILL.md '---\nname: two\ndescription: Use when y\n---\nRoutes live in src/api and every route has a test next to it, always.\n'
git add -A; git commit -qm sk
check "an agent that sees some skills but not all is a gap (before, only seeing none was)" 'J8 "s=[x[\"say\"] for x in r[\"gaps\"] if x[\"id\"]==\"see:codex\"][0]; assert \"1 of the 2 skills: two (in .claude/skills; it reads .agents/skills)\" in s, s"'
# one app: its layers from what the files do (API routes, UI components, an MCP server), whatever the folders are called
newrepo ob78f
mk8 package.json '{"dependencies":{"next":"15","react":"18","@supabase/supabase-js":"2"},"scripts":{"test":"vitest"}}\n'
mk8 web/endpoints/users/route.ts 'export async function GET(req) { return Response.json([]) }\n'
mk8 web/endpoints/orders/route.ts 'export async function POST(req) { return Response.json({}) }\n'
for f in web/page web/dash/page widgets/Button widgets/Card widgets/Header widgets/Footer; do mk8 "$f.tsx" 'export default function X() { return <div className="x">hi</div> }\n'; done
mk8 widgets/Button.test.tsx 'export default function T() { return <div/> }\n'
mk8 tooling/server.ts 'import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js"\nconst s = new McpServer({ name: "x" })\n'
mk8 helpers/fmt.ts 'export const fmt = (x) => String(x)\n'
mk8 .agents/skills/frontend-developer/SKILL.md '---\nname: frontend-developer\ndescription: Use when building React and Next.js screens\n---\nBuild React components with hooks, keep them small, use Next.js server components where you can, test with vitest.\n'
git add -A; git commit -qm app
check "one app: API routes, UI components and an MCP server become profiles, found from the code, each owning its real folders" 'J8 "p={x[\"name\"]: (x[\"owns\"], x[\"why\"]) for x in r[\"profiles\"]}; assert p[\"api\"]==([\"web/endpoints/\"], \"HTTP routes (2 files)\") and p[\"mcp\"][0]==[\"tooling/\"] and sorted(p[\"ui\"][0])==[\"web/\",\"widgets/\"] and \"helpers\" not in str(p), p"'
check "a general skill fits the UI layer but doesn't cover it: only a skill naming this repo's folders does, so the gap stays" 'J8 "ui=[x for x in r[\"profiles\"] if x[\"name\"]==\"ui\"][0]; assert ui[\"skills_fit\"]==[\"frontend-developer\"] and ui[\"skills_cover\"]==[], ui; s=[x[\"say\"] for x in r[\"gaps\"] if x[\"id\"]==\"uncovered\"][0]; assert \"ui (web/; only general: frontend-developer)\" in s and \"mcp (tooling/)\" in s, s"'
mk8 .agents/skills/our-widgets/SKILL.md '---\nname: our-widgets\ndescription: Use when adding a widget\n---\nEvery widget lives in widgets/ as one file, takes typed props, and gets a story next to it.\n'
check "…a skill that names the folder covers it" 'J8 "ui=[x for x in r[\"profiles\"] if x[\"name\"]==\"ui\"][0]; assert ui[\"skills_cover\"]==[\"our-widgets\"], ui; assert \"ui (\" not in [x[\"say\"] for x in r[\"gaps\"] if x[\"id\"]==\"uncovered\"][0]"'
check "the onboard playbook: one skill per uncovered part (no cap of 3), and the lead may add a profile for an area it found" '! grep -q "At most 3 new skills" "$ROOT/playbooks/onboard.md" && grep -q "One skill per uncovered part" "$ROOT/playbooks/onboard.md" && grep -q "plus one for an area you found in step 1" "$ROOT/playbooks/onboard.md"'
# nothing by folder name: what git ignores is skipped, helper folders are found from their code, CI and Docker from their content
newrepo ob78g
mk8 .gitignore 'deps_cache/\n'
mk8 deps_cache/lib/package.json '{"dependencies":{"react":"18"}}\n'
mk8 svc1/package.json '{"dependencies":{"express":"4"}}\n'; mk8 svc1/index.js 'require("express")\n'
mk8 svc2/requirements.txt 'fastapi\n'; mk8 svc2/main.py 'import fastapi\n'
for i in 1 2 3 4 5; do mk8 checks/test_a$i.py 'def test_x(): pass\n'; done
mk8 demo/package.json '{"name":"demo"}\n'; mk8 demo/run.js 'require("svc1-kit")\n'; mk8 svc1/../package.json '{"name":"svc1-kit","workspaces":["svc1","svc2"]}\n'
for i in 1 2 3 4 5 6; do mk8 loose/s$i.py 'x = 1\n'; done
mk8 ship/build.container 'FROM node:20\nCOPY . .\n'
mk8 pipeline-defs/main.yml 'on: push\njobs:\n  t:\n    runs-on: ubuntu-latest\n'
mk8 stack.yml 'services:\n  api:\n    build: ./svc1\n'
git add -A; git commit -qm names
check "folders git ignores are skipped, whatever their name" 'J8 "assert not any(\"deps_cache\" in str(x[\"owns\"]) for x in r[\"profiles\"]), r[\"profiles\"]"'
check "a folder of tests only, an example that imports the repo's own package, and loose files nothing imports are not components" 'J8 "n={x[\"name\"] for x in r[\"profiles\"]}; assert {\"svc1\",\"svc2\"} <= n and not n & {\"checks\",\"demo\",\"loose\"}, n"'
check "a Dockerfile, a CI file and a compose file are found by what they say, not their names" 'J8 "p={x[\"name\"]: x[\"owns\"] for x in r[\"profiles\"]}; assert set(p[\"infra\"])=={\"ship/build.container\",\"pipeline-defs/\",\"stack.yml\"}, p.get(\"infra\")"'
check "orch has no list of folder names for parts any more" '! grep -q "^NOT_PARTS\|^SKIP_WALK\|^DB_DIRS\|^CI_DIRS" "$ORCH" && ! grep -q "supabase/migrations\|frontend-developer\|Next.js + Supabase" "$ROOT/playbooks/onboard.md"'
# a workspace: each repo is checked, profiles of the workspace count for its repos
WS8="$WORK/ws78"; mkdir -p "$WS8/.orchestrate"; ln -s "$WORK/ob78b/app" "$WS8/web"; ln -s "$WORK/ob78e/app" "$WS8/api"
printf '# Plan: w\nRepos: web, api\n' > "$WS8/.orchestrate/plan.md"
out=$(cd "$WS8" && HOME="$OH" PATH="$FAKEBIN:/usr/local/bin:/usr/bin:/bin" ORCH_AGENT=codex "$ORCH" lead plan 2>&1)
check "a workspace plan checks each of its repos (before: nothing at all)" 'grep -q "^PROJECT SETUP (repos of this workspace):" <<<"$out" && grep -q "^  web: " <<<"$out" && grep -q "^  api: " <<<"$out" && grep -q "cd <repo> && orch lead onboard" <<<"$out"'
check "the onboard playbook: profiles you have are never offered again; a partial view links each missing skill" 'grep -q "Profiles you have. are never offered again" "$ROOT/playbooks/onboard.md" && grep -q "link each missing skill.s own folder" "$ROOT/playbooks/onboard.md"'
echo "79. the board's Skills tab moves with keys; orch finish moves the run to .orchestrate/drafts/ (6.52.2)"
newrepo sk79
for i in $(seq -w 1 30); do mkdir -p .agents/skills/s$i && printf -- "---\nname: s$i\ndescription: skill number $i for pages\n---\nStep one for s$i.\nStep two.\n" > .agents/skills/s$i/SKILL.md; done; git add .agents && git commit -qm skills
INPTY="python3 -I $ROOT/tests/sim/inpty.py"
NOESC(){ python3 -c 'import re,sys; print(re.sub(r"\x1b\[[0-9;?]*[A-Za-z]","",sys.argv[1]))' "$1"; }
out=$(NOESC "$(INPTY_SIZE=20x90 $INPTY '4|\x1b[6~|\x1b[6~' 1.5 4 "$ORCH" board)")
last=${out##*No run in this repo yet}
check "no run yet: [4] shows the repo's skills, one line each, in a window with how many lines are above and below" 'grep -q "^this repo.s skills (30)" <<<"$last" && grep -q "^  ↑ [0-9]* line(s) more" <<<"$last" && grep -q "^  ↓ [0-9]* line(s) more" <<<"$last" && grep -q "^ ○ s10 *available" <<<"$last" && ! grep -q "s30" <<<"$last"'
check "…PgDn moves the pick; only the picked skill opens under its line" 'grep -q "^›○ s09 " <<<"$last" && grep -q "^    for: skill number 09 for pages" <<<"$last" && [ "$(grep -c "^    for:" <<<"$last")" -eq 1 ]'
out=$(NOESC "$(INPTY_SIZE=20x90 $INPTY '4|\x1b[B|\x1b[B|\r' 1.5 4 "$ORCH" board)")
check "↓ picks the first skill, ↓ the next; [enter] opens the picked skill: what orch knows, then its SKILL.md" 'grep -q "orch board · skill" <<<"$out" && grep -q "^s02  available" <<<"$out" && grep -q "── SKILL.md" <<<"$out" && grep -q "^Step one for s02\." <<<"$out" && [[ "$out" == *RUNNING ]]'
out=$(NOESC "$(INPTY_SIZE=20x90 $INPTY '4|\x1b[B|\r|\x1b|q' 1.5 6 "$ORCH" board)")
check "…Esc goes back to the list, q closes the board" 'i=${out##*orch board · skill}; grep -q "^this repo.s skills (30)" <<<"$i" && [[ "$out" == *"EXIT 0" ]]'
out=$("$ORCH" board --once --no-color --tab skills)
check "orch board --once --tab skills prints every skill in full (for the lead and for pipes)" '[ "$(grep -c "^    for: skill number" <<<"$out")" -eq 30 ] && ! grep -q "line(s) more" <<<"$out"'
# a finished run without a lead moves to drafts at once; the setup files stay
printf '## web\nRole: web engineer\nOwns: src/\n' > .orchestrate/profiles.md; echo '{}' > .orchestrate/onboard.json
printf '# Plan: t\nBranch: feature/sk79\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/sk79.log" 2>&1
out=$("$ORCH" finish --no-push 2>&1); code=$?
D=$(ls -d .orchestrate/drafts/*-sk79 2>/dev/null | head -1)
check "orch finish moves the run (state, plan, summary ...) to .orchestrate/drafts/<day>-<branch>/, nothing deleted" '[ $code -eq 0 ] && grep -q "^MOVED this run to .orchestrate/drafts/" <<<"$out" && [[ "$D" == .orchestrate/drafts/20??-??-??-sk79 ]] && [ -f "$D/state.json" ] && [ -f "$D/plan.md" ] && [ -f "$D/summary.md" ] && [ -f "$D/run.json" ] && [ ! -e .orchestrate/state.json ] && [ ! -e .orchestrate/plan.md ]'
check "…the project setup stays in .orchestrate/" '[ -f .orchestrate/profiles.md ] && [ -f .orchestrate/onboard.json ]'
out=$("$ORCH" board --once --no-color)
check "the board starts clean and names where the last run went; profiles.md is not called an unused plan" 'grep -q "No run is going" <<<"$out" && grep -q "is in .orchestrate/drafts/.*-sk79/ (.orch drafts.)" <<<"$out" && ! grep -q "profiles.md" <<<"$out"'
check "orch drafts lists it; orch status and orch manual still read it" '"$ORCH" drafts | qgrep -q -- "-sk79  t " && "$ORCH" status | qgrep -q "M1" && "$ORCH" manual >/dev/null 2>&1'
out=$("$ORCH" fix M1 "one more thing" 2>&1)
check "orch fix brings the finished run back first" 'grep -q "^BROUGHT BACK the finished run from .orchestrate/drafts/.*-sk79" <<<"$out" && [ -f .orchestrate/state.json ] && [ ! -e "$D" ]'
mkdir -p .orchestrate/drafts/2026-01-01-old && echo '{}' > .orchestrate/drafts/2026-01-01-old/state.json
out=$("$ORCH" drafts restore 2026-01-01-old 2>&1); code=$?
check "a run in .orchestrate/ is never replaced by an old one from drafts" '[ $code -ne 0 ] && grep -q "there is a run in .orchestrate/ now" <<<"$out" && [ -f .orchestrate/drafts/2026-01-01-old/state.json ]'
cd "$WORK" || exit

echo "80. one board for a workspace of several repos: every repo of its Repos: line, from any of them (6.54.0)"
W="$WORK/ws80"; export FH="$WORK/ws80-fh"; mkdir -p "$W/.orchestrate" "$FH"
for r in api web docs other; do mkdir -p "$W/$r"; (cd "$W/$r" && git init -q -b main && git config user.email t@t && git config user.name t && echo base > shared.txt && git add . && git commit -qm init); done
printf '# Plan: Orders\nBranch: feature/orders\nRepos: api, web, docs\nCheck command: true\nIsolation: shared\nMax parallel: 1\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: Orders endpoint\nRepo: api\nDepends on: none\nOpen questions:\n- none\n\n## [x] M2: Orders screen\nRepo: web\nDepends on: M1 (the endpoint)\nOpen questions:\n- none\n' > "$W/.orchestrate/plan.md"
(cd "$W" && "$ORCH" sync >/dev/null 2>&1)
out=$(cd "$W/web" && "$ORCH" board --once --no-color 2>&1)
check "the board in one repo shows every repo's milestones, tagged with their repo, and one line per repo" 'grep -q "\[api\] M1 Orders endpoint" <<<"$out" && grep -q "\[web\] M2 Orders screen" <<<"$out" && grep -q "^  api   0 of 1 landed · feature/orders$" <<<"$out" && grep -q "^  web   0 of 1 landed · feature/orders  ◂ this repo$" <<<"$out" && grep -q "0 of 2 landed" <<<"$out" && grep -q "orch board · workspace ws80 · feature/orders" <<<"$out"'
check "…a milestone that waits for another repo's says so" 'grep -q "M2 Orders screen.*waits for M1" <<<"$out"'
check "…a repo of the workspace with no milestone says so; a repo not on the Repos: line never shows" 'grep -q "^  docs  no work in this plan$" <<<"$out" && ! grep -q "other" <<<"$out"'
out=$(cd "$W/docs" && "$ORCH" board --once --no-color 2>&1)
check "a repo with no work in the plan shows the whole workspace, not \"No run in this repo yet\"" 'grep -q "\[api\] M1" <<<"$out" && grep -q "^  docs  no work in this plan  ◂ this repo$" <<<"$out" && ! grep -q "No run in this repo" <<<"$out"'
out=$(cd "$W" && "$ORCH" board --once --no-color 2>&1); code=$?
check "the workspace folder (not a git repo) has the board too (before: refused)" '[ $code -eq 0 ] && grep -q "\[web\] M2" <<<"$out" && ! grep -q "◂ this repo" <<<"$out"'
out=$(cd "$W" && ORCH_BOARD_HOLD_S=0 PATH="$ROOT/bin:$PATH" sh "$ROOT/view/herdr-plugin/board.sh" 2>&1)
check "…and the board popup accepts that folder (here it stops only for want of a terminal)" '! grep -q "not a git repo" <<<"$out" && grep -q "no terminal to draw in" <<<"$out"'
OPEN="$ROOT/view/herdr-plugin/open.sh"
check "…the board key picks the workspace folder of a lead pane that sits there" '[[ "$(: > "$FH/team.log"; HERDR_BIN_PATH="$HERDR" HERDR_PLUGIN_CONTEXT_JSON="{\"focused_pane_cwd\":\"$W\"}" sh "$OPEN" >/dev/null 2>&1; grep "^plugin pane open" "$FH/team.log")" == *"--cwd $W" ]]'
out=$(cd "$W/other" && "$ORCH" board --once --no-color 2>&1)
check "a repo outside the workspace's Repos: line keeps its own board" 'grep -q "No run in this repo yet" <<<"$out" && ! grep -q "\[api\]" <<<"$out"'
out=$(cd "$W/web" && "$ORCH" status --json 2>&1)
check "orch status --json and orch view carry the repos and each milestone's repo" 'python3 -c "import json,sys; v=json.loads(sys.argv[1]); assert [r[\"name\"] for r in v[\"repos\"]]==[\"api\",\"web\",\"docs\"] and [m[\"repo\"] for m in v[\"milestones\"]]==[\"api\",\"web\"] and v[\"milestones\"][1][\"deps\"]==[\"M1\"]" "$out"'
check "a milestone's changed files are read in its own repo" 'cd "$W/web" && python3 -c "
import importlib.machinery, importlib.util, pathlib
l = importlib.machinery.SourceFileLoader(\"orch\", \"$ROOT/bin/orch\"); m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch\", l)); l.exec_module(m)
m.ROOT = pathlib.Path(\"$W/web\"); m.ORCH = m.ROOT / \".orchestrate\"; m.STATE = m.ORCH / \"state.json\"
assert m.ws_task_root(\"M1\") == \"$W/api\", m.ws_task_root(\"M1\")
with m.in_repo(m.ws_task_root(\"M1\")):
    assert \"M1\" in m._board_state()[\"tasks\"]
assert m.ROOT == pathlib.Path(\"$W/web\")"'
mv "$W/api/.orchestrate/state.json" "$W/api/.orchestrate/state.lost"
out=$(cd "$W/web" && "$ORCH" board --once --no-color 2>&1)
check "a repo whose run is missing is named in red, with what to do" 'grep -q "^  api   no run, though the plan gives it milestones: .orch sync. in the workspace folder says why$" <<<"$out" && grep -q "\[web\] M2" <<<"$out"'
mv "$W/api/.orchestrate/state.lost" "$W/api/.orchestrate/state.json"
newrepo one80; printf '# Plan: t\nBranch: feature/one\nCheck command: true\nIsolation: shared\nWorkers: claude-1 (claude)\nReviewer: none (developer: test)\n\n## [x] M1: a\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md; "$ORCH" sync >/dev/null 2>&1
out=$("$ORCH" board --once --no-color 2>&1)
check "a run of one repo draws its board as before (no repo lines, no tags)" 'grep -q "^ ○ M1 a" <<<"$out" && ! grep -q "◂ this repo" <<<"$out" && ! grep -q "\[app\]" <<<"$out"'
cd "$WORK" || exit

echo "81. UI preview gate in plans; quick runs skip it (6.56.0); live QA is gone, an old QA: line is ignored (6.60.0)"
newrepo q81
mkdir -p src; echo a > src/a.ts; echo b > src/b.ts; git add -A; git commit -qm src
QP='# Plan: Orders screen\nBranch: feature/q81\nCheck command: true\nSetup command: none\nIsolation: worktree\nMax parallel: 2\nPROTO\nQALINE\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: reviewer (agy)\n\n## Global instructions\nnone\n\n## [x] M1: Screen\nDepends on: none\nWhy separate: the screen\nLikely files: src/a.ts\nContext: matches the approved UI preview (prototype)\nOpen questions:\n- none\n\n## [x] M2: Api\nDepends on: none\nWhy separate: the api\nLikely files: src/a.ts, src/b.ts\nOpen questions:\n- none\n\n## [ ] M30: spare\nDepends on: none\nOpen questions:\n- none\n'
qplan(){ local x="${QP/PROTO/$1}"; printf "${x/QALINE/$2}" > .orchestrate/plan.md; }
qplan 'Prototype: waiting src/preview.html' 'QA: maybe'
out=$("$ORCH" sync 2>&1); code=$?
check "a UI preview inside the app's source is an ERROR; an old QA: line says nothing" '[ $code -eq 2 ] && grep -q "keep the UI preview in .orchestrate/ (never committed) or docs/" <<<"$out" && ! grep -qiw "qa" <<<"$out"'
qplan 'Prototype: waiting .orchestrate/prototype.html' 'QA: yes (a new screen with roles)'
out=$("$ORCH" sync 2>&1)
check "a preview that is not written yet is a WARN" 'grep -q "Prototype .orchestrate/prototype.html does not exist yet" <<<"$out"'
printf '<!doctype html><title>preview</title>\n' > .orchestrate/prototype.html
"$ORCH" sync >/dev/null 2>&1
out=$("$ORCH" start 2>&1); code=$?
check "orch start refuses while the UI preview waits for the developer's OK" '[ $code -ne 0 ] && grep -q "the UI preview (.orchestrate/prototype.html) still waits for the developer.s OK" <<<"$out"'
qplan 'Prototype: approved .orchestrate/prototype.html' 'QA: yes (a new screen with roles)'
"$ORCH" sync >/dev/null 2>&1
check "the plan keeps the preview in its state, and no QA" 'python3 -c "import json; s=json.load(open(\".orchestrate/state.json\")); assert s[\"prototype\"]=={\"status\":\"approved\",\"path\":\".orchestrate/prototype.html\"} and \"qa\" not in s and \"qa_run\" not in s, s"'
timeout 150 "$ORCH" autopilot > "$WORK/q81.log" 2>&1
T1=$(ls "$APP"/../app-wt/*/.orch-task/M1/task.md 2>/dev/null | head -1); T2=$(ls "$APP"/../app-wt/*/.orch-task/M2/task.md 2>/dev/null | head -1)
check "the milestone whose Context names the preview gets the file and one short part in its task; the other gets nothing" '[ "$(status_of M1)" = merged ] && [ "$(status_of M2)" = merged ] && grep -q "^## Approved UI preview" "$T1" && [ -f "$(dirname "$T1")/prototype.html" ] && ! grep -q "UI preview" "$T2" && [ ! -e "$(dirname "$T2")/prototype.html" ]'
out=$("$ORCH" finish --no-push 2>&1); code=$?
check "orch finish goes on: an old QA: yes line no longer holds the run" '[ $code -eq 0 ] && grep -q "^CLEAN feature/q81" <<<"$out"'
full=$("$ORCH" lead plan full); quick=$("$ORCH" lead plan quick); pr=$("$ORCH" lead plan prototype)
check "the preview steps are printed only on demand: lead plan full has one line, lead plan quick none; no live QA anywhere" 'grep -q "^## 8a. UI preview: decide it" <<<"$full" && ! grep -q "Live QA\|QA: yes" <<<"$full" && ! grep -q "prototype\|Live QA" <<<"$quick" && grep -q "^## UI preview: the developer sees every state" <<<"$pr" && ! "$ORCH" qa status >/dev/null 2>&1 && [ ! -e "$(dirname "$ORCH")/../playbooks/qa.md" ]'
cd "$WORK" || exit
newrepo q81q
printf '# Plan: t\nMode: quick\nQuick because: one label\nBranch: feature/q81q\nCheck command: true\nIsolation: worktree\nQA: yes (ui)\nWorkers: claude-1 (claude)\nReviewer: none\n\n## [x] M1: e\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1)
timeout 120 "$ORCH" autopilot > "$WORK/q81q.log" 2>&1
out2=$("$ORCH" finish --no-push 2>&1); code=$?
check "a quick run with an old QA: line syncs and finishes as before, with no word about QA" '! grep -qiw "qa" <<<"$out" && [ $code -eq 0 ] && ! grep -qi "live QA" <<<"$out2"'
cd "$WORK" || exit
newrepo q81o
mkdir -p apps/web apps/api
printf '{"dependencies":{"next":"15","react":"18"},"scripts":{"test":"vitest"}}\n' > apps/web/package.json
printf '{"dependencies":{"hono":"4"},"scripts":{"test":"vitest"}}\n' > apps/api/package.json; git add -A; git commit -qm parts
out=$(HOME="$WORK/q81o-home" "$ORCH" onboard --json)
check "onboard offers the developer's preview rule, word for word, to the UI part only" 'python3 -c "
import json,sys; r={p[\"name\"]: p for p in json.loads(sys.argv[1])[\"profiles\"]}
assert any(x.startswith(\"Before building any new screen, first make one HTML preview file showing every state\") for x in r[\"web\"][\"rules\"]), r[\"web\"]
assert not r[\"api\"].get(\"rules\") and not any(\"HTML preview\" in x for x in r[\"all\"][\"rules\"]), r
" "$out"'
cd "$WORK" || exit

echo "82. Orch Sentinel: orch checks its own records after a run (skills, profile, role, tiers, reviews, work by hand), and sends only fixed fields to GitHub (6.57.0)"
newrepo sn82
mkdir -p src .agents/skills/web-pages
printf -- '---\nname: web-pages\ndescription: How pages are built here\n---\n# Pages\nPages go in src/pages with one component per file. Use the shared layout and fetch data in loaders.\n' > .agents/skills/web-pages/SKILL.md
printf '## web\nRole: senior React developer\nOwns: src/\nRules:\n- one component per file\n' > .orchestrate/profiles.md
git add -A && git commit -qm skills
printf '# Plan: t\nBranch: feature/sn82\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude: sonnet), codex-1 (codex: gpt-6-luna@high)\nReviewer: reviewer (agy)\n\n## [x] M5: Page\nDepends on: none\nProfile: web\nSkills: web-pages\nTier: medium\nLikely files: e.txt\nOpen questions:\n- none\n\n## [x] M6: Other\nDepends on: none\nTier: small\nLikely files: g.txt\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
timeout 150 "$ORCH" autopilot > "$WORK/sn82.log" 2>&1; code=$?
check "the run lands as before" '[ $code -eq 0 ] && [ "$(status_of M5)$(status_of M6)" = mergedmerged ]'
SENT(){ python3 -c "import json,sys; t=json.load(open('.orchestrate/state.json'))['tasks'][sys.argv[1]]; t['sent'].pop('sections', None); print(json.dumps(t.get('sent'), sort_keys=True))" "$1"; }
check "orch sentinel tokens: each job saves how many chars orch handed it, and the task file its section sizes (6.59.0)" 'python3 -c "
import json; t = json.load(open(\".orchestrate/state.json\"))[\"tasks\"][\"M5\"]
assert all(a.get(\"brief\", 0) > 100 for a in t[\"attempts\"] if a.get(\"outcome\") == \"done\"), t[\"attempts\"]
assert t[\"sent\"][\"sections\"][\"Skills for this step\"] > 0 and \"Result shape\" in t[\"sent\"][\"sections\"]"'
check "orch records what each task file really holds: the skill, the profile and the role are in it" '[ "$(SENT M5)" = "{\"profile\": \"web\", \"profile_ok\": true, \"role_ok\": true, \"skills\": {\"web-pages\": \"ok\"}}" ]'
check "summary.md: one Sentinel line (nothing for the lead to do), nothing sent while reports are off" 'grep -q "^## Sentinel: orch checking itself$" .orchestrate/summary.md && grep -q "finding(s) about how orch and the agents worked; .orch sentinel. lists them. Nothing for the lead to do.$" .orchestrate/summary.md && [ ! -f .orchestrate/sentinel.log ]'
out=$("$ORCH" sentinel 2>&1)
check "orch sentinel: the coder did not say how it followed its skill, and changed files outside its profile's folders; neither is orch's fault, nothing goes to GitHub" 'grep -q "coder *M5: the result says nothing about web-pages$" <<<"$out" && grep -q "coder *M5: 1 file(s) outside profile web.s folders (e.txt)$" <<<"$out" && ! grep -q "to GitHub" <<<"$out" && ! grep -qE "orch +M" <<<"$out"'
check "the role fits (no code file changed): no role finding; no orch finding at all" '! grep -q "Role \"" <<<"$out" && [ "$("$ORCH" sentinel issue 2>&1)" = "" ]'
# what orch would call its own mistakes: a skill not in the task file, a missing profile, a review skipped, a weaker model
stpy 'm5 = st["tasks"]["M5"]; m6 = st["tasks"]["M6"]
m5["sent"]["skills"]["web-pages"] = "absent"; m5["sent"]["profile_ok"] = False
m6["review_round"] = 0; m6.pop("review_ok", None)
for a in m5["attempts"]:
    a["tier"], a["agent"], a["planned_tier"], a["team_top"] = "small", "codex-1", "high", 3
st["workers"]["codex-1"]["kind"] = "sk-abcdefghijklmnopqrstuvwx1234"
m6["attempts"] = [dict(a, tier="small", planned_tier="high", team_top=2) for a in m6.get("attempts") or [] if a.get("kind") == "coder"]
st["lead"] = {"name": "lead", "kind": "claude"}; st["lead_wake"] = {"told": True}'
out=$("$ORCH" sentinel 2>&1)
check "a skill or profile missing from the task file, a skipped review, a weaker model: orch's own mistakes, marked for GitHub" 'grep -q "orch *M5: skill web-pages was chosen but is not in its task file  \[to GitHub\]$" <<<"$out" && grep -q "orch *M5: profile web has rules, but its task file does not have them  \[to GitHub\]$" <<<"$out" && grep -q "orch *M6: landed with no review round  \[to GitHub\]$" <<<"$out" && grep -q "orch *M5: planned high, ran on .* (small)  \[to GitHub\]$" <<<"$out" && grep -q "lead *the lead did not read its events after orch.s last wake-up$" <<<"$out"'
check "a weaker model is judged by the team when the job started: nobody of the planned tier then, no finding" '! grep -q "M6: planned" <<<"$out"'
iss=$("$ORCH" sentinel issue 2>&1)
check "the GitHub text: check, category, cause, orch version, tool kinds, counts; never skill, profile, repo or branch names, paths or secrets" 'grep -q "^- Check: .skill-not-delivered.$" <<<"$iss" && grep -q "^- Likely cause: orch$" <<<"$iss" && grep -q "^- orch version: " <<<"$iss" && grep -q "^- Agent tools: claude$" <<<"$iss" && grep -q "^<!-- sentinel:weaker-model-than-planned -->$" <<<"$iss" && ! grep -qiE "web-pages|profile web|sn82|e\.txt|$WORK|sk-abcdef" <<<"$iss" && grep -q "Agent tools: \[removed\]" <<<"$iss" && ! grep -q "lead-wake-gave-up" <<<"$iss"'
stpy 'st["lead_wake"]["ack"] = True'
check "the lead read its events later: no lead finding" '! "$ORCH" sentinel 2>&1 | qgrep -q "did not read its events"'
stpy 'st["tasks"]["M5"]["lead_picked"] = ["codex-1"]
st["tasks"]["M6"]["review_ok"] = True'
out=$("$ORCH" sentinel 2>&1)
check "a coder the lead chose, or a review a person approved by hand, is respected: never a finding" '! grep -q "planned high" <<<"$out" && ! grep -q "no review round" <<<"$out" && grep -q "ok  respected   M5: the lead chose the coder (codex-1)$" <<<"$out"'
# sending: a fake gh that logs what it is asked
GB="$WORK/ghbin"; mkdir -p "$GB"
cat > "$GB/gh" <<'GH'
#!/bin/sh
echo "$*" >> "$GHLOG"
case "$*" in
  "api user"*) [ -f "$GHSTATE/signedout" ] && exit 1; echo me;;
  *search/issues*) [ -f "$GHSTATE/found" ] && printf '%s\t%s\t%s\n' "$(cat "$GHSTATE/found")" "$(cat "$GHSTATE/count" 2>/dev/null || echo 1)" "[sentinel] Skill delivery failure: skill-not-delivered";;
  *issues/*/comments*) echo "https://github.com/o/r/issues/$(cat "$GHSTATE/found")#issuecomment-1";;
  *repos/*/issues*) n=$(( $(cat "$GHSTATE/n" 2>/dev/null || echo 0) + 1 )); echo $n > "$GHSTATE/n"; echo "https://github.com/o/r/issues/$n";;
esac
GH
chmod +x "$GB/gh"; export GHLOG="$WORK/gh.log" GHSTATE="$WORK/ghs"; mkdir -p "$GHSTATE"
out=$(PATH="$GB:$PATH" "$ORCH" sentinel send 2>&1)
check "reports: off (the default in tests) sends nothing" 'grep -q "^not sent: .orch config sentinel-reports. is off$" <<<"$out" && [ ! -f "$GHLOG" ]'
out=$(PATH="$GB:$PATH" ORCH_SENTINEL_REPORTS=ask "$ORCH" sentinel send --auto 2>&1)
check "reports: ask never sends by itself" 'grep -q "is ask$" <<<"$out" && [ ! -f "$GHLOG" ]'
out=$(PATH="$GB:$PATH" ORCH_SENTINEL_REPORTS=auto "$ORCH" sentinel send --auto 2>&1)
check "auto: one issue per check, searched first, on the herdr-orchestra repo; told once how to turn it off" 'grep -q "^skill-not-delivered: opened https://github.com/o/r/issues/[0-9]$" <<<"$out" && grep -q "^profile-not-delivered: opened" <<<"$out" && ! grep -q "lead-wake" <<<"$out" && grep -q "repo:arunnarangali/herdr-orchestra is:issue is:open in:title sentinel \"skill-not-delivered\"" "$GHLOG" && grep -q "^api repos/arunnarangali/herdr-orchestra/issues -f title=\[sentinel\] Skill delivery failure: skill-not-delivered" "$GHLOG" && grep -q "orch config sentinel-reports ask. asks first" <<<"$out"'
out=$(PATH="$GB:$PATH" ORCH_SENTINEL_REPORTS=auto "$ORCH" sentinel send --auto 2>&1)
check "the same problem is never sent twice for the same orch version; the off-switch note is not repeated" 'grep -q "^skill-not-delivered: already reported for .* (https://github.com/o/r/issues/[0-9])$" <<<"$out" && [ "$(grep -c "^api repos/.*/issues -f title" "$GHLOG")" = 2 ] && ! grep -q "asks first" <<<"$out"'
rm -f "$WORK/share/sentinel-sent.json"; echo 7 > "$GHSTATE/found"
out=$(PATH="$GB:$PATH" ORCH_SENTINEL_REPORTS=auto "$ORCH" sentinel send skill-not-delivered 2>&1)
check "an open issue for the same check gets a comment instead of a new issue" 'grep -q "^skill-not-delivered: added to https://github.com/o/r/issues/7#issuecomment-1$" <<<"$out" && grep -q "^api repos/arunnarangali/herdr-orchestra/issues/7/comments -f body=Seen again on orch" "$GHLOG"'
rm -f "$WORK/share/sentinel-sent.json"; echo 25 > "$GHSTATE/count"; : > "$GHLOG"
out=$(PATH="$GB:$PATH" ORCH_SENTINEL_REPORTS=auto "$ORCH" sentinel send skill-not-delivered 2>&1)
check "an issue that already has 20+ reports gets no more comments" 'grep -q "^skill-not-delivered: issue #7 already has 25 reports; not adding another$" <<<"$out" && ! grep -q "comments -f body" "$GHLOG"'
rm -f "$GHSTATE/count"
rm -f "$WORK/share/sentinel-sent.json"; touch "$GHSTATE/signedout"
out=$(PATH="$GB:$PATH" ORCH_SENTINEL_REPORTS=auto "$ORCH" sentinel send skill-not-delivered 2>&1)
check "gh signed out: nothing is lost, a draft stays here with a pre-filled link" 'grep -q "^skill-not-delivered: not sent (gh missing or not signed in). Draft: .*sentinel-drafts/skill-not-delivered.md. Open it pre-filled: https://github.com/arunnarangali/herdr-orchestra/issues/new?title=" <<<"$out" && [ -f "$WORK/share/sentinel-drafts/skill-not-delivered.md" ]'
rm -f "$GHSTATE/signedout"
out=$("$ORCH" config sentinel-reports ask 2>&1); conf=$("$ORCH" config 2>&1)
check "orch config sentinel-reports ask|auto|off is saved; orch config shows it" 'grep -q "^sentinel-reports: ask — nothing is sent until you run .orch sentinel send.$" <<<"$out" && grep -q "^sentinel: on, reports: off (ORCH_SENTINEL_REPORTS overrides the saved setting)$" <<<"$conf" && ORCH_SENTINEL_REPORTS= "$ORCH" config 2>&1 | qgrep -q "^sentinel: on, reports: ask$"'
# by-hand work and an unclear role: noted for the lead's look at the end, never sent
git checkout -q feature/sn82 2>/dev/null; echo x > hand.txt; git add hand.txt; git commit -qm "by hand"
mkdir -p src; echo "def f(): pass" > src/api.py; git add src/api.py; git commit -qm "$(printf 'feat: api\n\nMilestone: M5')"
stpy 'import subprocess; st["tasks"]["M5"]["landed"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()'
out=$("$ORCH" sentinel 2>&1)
check "a commit on the branch that orch did not make is noted (the lead's), never sent" 'grep -q "lead *1 commit(s) on the branch orch did not make" <<<"$out" && ! grep -q "commit(s) on the branch.*GitHub" <<<"$out"'
check "a Role that names a stack the changed code is not in (React role, Python change) is noted for the lead, never sent" 'grep -q "lead *M5: Role \"senior React developer\", but the changed code is .py$" <<<"$out"'
"$ORCH" config sentinel off >/dev/null 2>&1
check "orch config sentinel off: shown in orch config" 'ORCH_SENTINEL_REPORTS= "$ORCH" config 2>&1 | qgrep -q "^sentinel: off, reports: ask$"'
"$ORCH" config sentinel on >/dev/null 2>&1
rm -f "$WORK/share/sentinel-sent.json" "$GHSTATE/found"; : > "$GHLOG"
PATH="$GB:$PATH" ORCH_SENTINEL_REPORTS=auto timeout 60 "$ORCH" autopilot > "$WORK/sn82b.log" 2>&1
for _ in $(seq 1 20); do grep -q "skill-not-delivered: opened" .orchestrate/sentinel.log 2>/dev/null && break; sleep 0.5; done
check "at ALL_DONE with reports on auto, orch sends in the background (sentinel.log) and summary.md says how to stop it" 'grep -q "sentinel: skill-not-delivered: opened https://github.com/o/r/issues/" .orchestrate/autopilot.log && grep -q "skill-not-delivered: opened" .orchestrate/sentinel.log && grep -q "go to GitHub by themselves, without code or names (.orch config sentinel-reports off. stops that)" .orchestrate/summary.md'
cd "$WORK" || exit

echo "83. orch sentinel tokens: the biggest token costs over finished runs, with the reason from saved data and a fix; never edits anything (6.59.0)"
newrepo tk83
out=$("$ORCH" sentinel tokens 2>&1)
check "no runs yet: says so, no error" 'grep -q "^No runs yet" <<<"$out"'
mkdir -p .agents/skills/big-skill .agents/skills/small-skill
python3 -c "print('---\nname: big-skill\ndescription: d\n---\n' + 'x' * 12000)" > .agents/skills/big-skill/SKILL.md
printf -- '---\nname: small-skill\ndescription: d\n---\nshort\n' > .agents/skills/small-skill/SKILL.md
git add -A && git commit -qm skills
cp .agents/skills/big-skill/SKILL.md "$WORK/big-before"
python3 - <<'PY'
import json, os
base = ".orchestrate/drafts"
def att(kind, agent, file, inp, cached, out, outcome="done", brief=None):
    a = {"kind": kind, "agent": agent, "file": file, "outcome": outcome, "tok_marker": "x",
         "tokens": {"in": inp, "cached": cached, "out": out}}
    if brief: a["brief"] = brief
    return a
def run(name, st, reviews=None, sentinel=None):
    d = os.path.join(base, name); os.makedirs(d)
    json.dump(st, open(d + "/state.json", "w")); json.dump({"branch": "b", "moved": len(os.listdir(base))}, open(d + "/run.json", "w"))
    for (tid, k), body in (reviews or {}).items():
        os.makedirs(f"{d}/review/{tid}", exist_ok=True); json.dump(body, open(f"{d}/review/{tid}/review-{k}.json", "w"))
    if sentinel: json.dump(sentinel, open(d + "/sentinel.json", "w"))
blk = lambda ax, rule=None: {"severity": "blocker", "axis": ax, "rule": rule, "file": "a", "line": 1, "problem": "p"}
st1 = {"schema": 1, "branch": "feature/one", "order": ["M1", "M2", "M3"], "workers": {"agy-1": {"kind": "agy"}, "codex-1": {"kind": "codex"}},
  "lead": {"name": "lead", "kind": "claude"}, "run": {"started": 1, "ended": 2, "lead_tokens": {"in": 300000, "cached": 250000, "out": 9000}},
  "lead_events": [{"kind": "question"}] * 2 + [{"kind": "finished-task"}] * 4,
  "tasks": {
   "M1": {"title": "Login API", "status": "merged", "review_round": 3,
          "sent": {"skills": {"big-skill": "ok"}, "sections": {"Your role": 900, "Result shape": 1500, "Rules for you": 2200}},
          "attempts": [att("coder", "codex-1", "task.md", 150000, 100000, 5000, brief=9000),
                       att("reviewer", "rev", None, 40000, 0, 2000), att("coder", "codex-1", "review-fix-1.md", 120000, 90000, 4000),
                       att("reviewer", "rev", None, 40000, 0, 2000), att("coder", "codex-1", "review-fix-2.md", 110000, 90000, 4000),
                       att("reviewer", "rev", None, 40000, 0, 2000)]},
   "M2": {"title": "Big page", "status": "merged", "review_round": 0,
          "sent": {"skills": {"small-skill": "ok"}, "sections": {"Plan text": 40000, "Rules for you": 2200, "Your role": 900}},
          "attempts": [att("coder", "agy-1", "task.md", 5900000, 5600000, 20000, brief=45000)]},
   "M3": {"title": "Flaky", "status": "merged", "review_round": 0, "sent": {"skills": {"big-skill": "ok"}},
          "attempts": [att("coder", "codex-1", "task.md", 50000, 0, 1000, outcome="parked as failed: lost"),
                       att("coder", "codex-1", "task.md", 60000, 30000, 1000), att("coder", "codex-1", "fix-1.md", 30000, 20000, 1000)]}}}
run("2026-12-01-one", st1, {("M1", 1): {"findings": [blk("rules", "no any"), blk("rules", "no any")]},
                             ("M1", 2): {"findings": [blk("rules", "no any"), blk("spec")]}},
    {"findings": [{"check": "skill-no-evidence", "text": "M3: the result says nothing about big-skill"}]})
run("2026-12-02-old", {"schema": 1, "branch": "feature/old", "order": ["M1"], "workers": {}, "tasks": {"M1": {"title": "Old", "status": "merged",
    "attempts": [{"kind": "coder", "agent": "c", "outcome": "done"}]}}})
PY
out=$("$ORCH" sentinel tokens 2>&1)
check "totals over every finished run in drafts (an old run with no token data adds nothing), and the lead's share" 'grep -q "^Token report: 2 run(s), 6.9M tokens (in 6.8M, cached 6.2M, fresh 660k, out 51k); 10 job(s); lead 4%$" <<<"$out"'
check "the biggest cost first: the AGY milestone whose in was mostly its own cached chat, with the numbers; the plan text is the big part of its task file" 'sed -n 3p <<<"$out" | grep -q "5.9M  M2 \"Big page\" (2026-12-01-one)   \[who: agent\]" && grep -q "95% of its 5.9M in was the agents. own chat read again (cached); new text was 300k; its task file was big: 45,000 chars (Plan text 40,000, Rules for you 2,200)" <<<"$out" && grep -q "the plan.s text for this milestone is long" <<<"$out"'
check "an agent on one milestone gets no second row; one with nothing to say gets none" '! grep -q "agent agy-1" <<<"$out" && ! grep -q "agent codex-1" <<<"$out"'
check "the milestone with review-fix rounds: cost share, more than the first build, the rule broken most and where to put it" 'grep -q "2 review-fix round(s) cost 238k (46%), more than the first build (155k); the reviews found 1 spec and 3 rules blocker(s)" <<<"$out" && grep -q "rule \"no any\" was broken 3x: put it in the profile.s house rules or a project skill" <<<"$out"'
check "a lost job and a failed check are named with what they cost" 'grep -q "the check failed 1 time(s) after the coder said done: 31k of fixes; 1 job(s) never finished (lost, parked or not delivered) and still cost 51k" <<<"$out"'
check "a skill: size x reads, and the coder said nothing about it in a milestone" 'grep -q "~15k  skill big-skill" <<<"$out" && grep -q "SKILL.md is 12,040 chars (~3k tokens), read about 5 time(s) in 2 milestone(s); the coder.s result said nothing about it in 1 of them" <<<"$out" && grep -q "give it to fewer of them" <<<"$out"'
check "the lead: wake-ups by kind, tokens per wake-up, cached share, and which kind to cut" 'grep -q "6 wake-up(s) (finished-task 4, question 2), about 52k each; 83% of its in was its own chat read again (cached)" <<<"$out" && grep -q "most wake-ups were .finished-task." <<<"$out"'
check "who to change is named on every cost; suggestions only" '[ "$(grep -c "\[who: " <<<"$out")" = 5 ] && grep -q "Suggestions only: orch never edits a skill, profile or playbook by itself" <<<"$out"'
check "orch never edits a skill or anything in the repo" 'cmp -s .agents/skills/big-skill/SKILL.md "$WORK/big-before" && [ -z "$(git status --porcelain -- .agents)" ]'
js=$("$ORCH" sentinel tokens --json --top 3 2>&1)
check "--json and --top: the same report as data" 'python3 -c "import json,sys; d=json.loads(sys.argv[1]); assert len(d[\"top\"]) == 3 and d[\"more\"] > 0 and d[\"top\"][0][\"what\"].startswith(\"M2\") and len(d[\"runs\"]) == 2" "$js"'
js=$("$ORCH" sentinel tokens --json --last 1 2>&1)
check "--last 1: only the newest run" 'python3 -c "import json,sys; d=json.loads(sys.argv[1]); assert d[\"runs\"] == [\"2026-12-02-old\"] and d[\"top\"] == []" "$js"'
cd "$WORK" || exit

echo "84. the review gate: only a clear approval lands; anything unclear pauses (6.61.0)"
check "unclear reviews do not approve; clear approvals, blockers and old review files still work" 'python3 - "$ORCH" <<PY
import importlib.machinery, importlib.util, sys, json, tempfile, pathlib
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
d = pathlib.Path(tempfile.mkdtemp()); rd = d / "review" / "M1"; rd.mkdir(parents=True)
m.ORCH = d; m.load = lambda: {"tasks": {"M1": {"deferred": {"AC2": {"reason": "no API"}}}}}
(rd / "task.json").write_text(json.dumps({"acceptance_criteria": [{"id": "AC1"}, {"id": "AC2"}]}))
met = [{"id": "AC1", "met": True}]
def gate(body):
    (rd / "review-1.json").write_text(json.dumps(body))
    b, _, known = m.review_findings("M1", 1)
    return "unclear" if not known else "blocked" if b else "approved"
def ok(**kw):
    return {"verdict": "approve", "criteria": met, "findings": [], **kw}
cases = [
    ("clear approval", ok(), "approved"),
    ("suggestions only", ok(findings=[{"severity": "suggestion"}]), "approved"),
    ("deferred one listed as not met", ok(criteria=met + [{"id": "AC2", "met": False}]), "approved"),
    ("deferred one with met null", ok(criteria=met + [{"id": "AC2", "met": None}]), "approved"),
    ("harmless severity words", ok(findings=[{"severity": s} for s in ("nit", "minor", "info", "low")]), "approved"),
    ("blocker", ok(verdict="changes", findings=[{"severity": "blocker"}]), "blocked"),
    ("criterion not met", ok(criteria=[{"id": "AC1", "met": False}]), "blocked"),
    ("empty object", {}, "unclear"),
    ("not an object", [], "unclear"),
    ("unknown severity", ok(findings=[{"severity": "critical"}]), "unclear"),
    ("finding is not an object", ok(findings=["SQL injection"]), "unclear"),
    ("rejecting verdict, nothing listed", ok(verdict="reject"), "unclear"),
    ("no verdict", {"criteria": met, "findings": []}, "unclear"),
    ("no findings list", {"verdict": "approve", "criteria": met}, "unclear"),
    ("met is text", ok(criteria=[{"id": "AC1", "met": "false"}]), "unclear"),
    ("a criterion left out", ok(criteria=[]), "unclear"),
]
wrong = [(n, got, want) for n, body, want in cases for got in [gate(body)] if got != want]
assert not wrong, wrong
(rd / "review-1.json").write_text(json.dumps(ok(findings=[{"severity": "blocker"}, {"severity": "critical", "problem": "inj"}])))
assert any("inj" in x for x in m.review_findings("M1", 1)[0]), "an unknown severity next to a blocker reaches the coder"
(rd / "review-1.json").unlink(); (rd / "review-1.md").write_text("NO FINDINGS")
assert m.review_findings("M1", 1) == ([], [], True), "a .md review still works"
PY'

echo "85. a fix round carries its result shape: the coder is not sent to task.json for it (6.61.0)"
check "the fix prompt holds the shape, skills and proof when the milestone has them, and never names task.json" 'python3 - "$ORCH" <<PY
import importlib.machinery, importlib.util, sys, json, tempfile, pathlib
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
d = pathlib.Path(tempfile.mkdtemp()); rd = d / ".orch-task" / "M1"; rd.mkdir(parents=True)
(rd / "task.md").write_text("task"); (rd / "fix-1.md").write_text("fix")
sent = []
m.deliver = lambda st, who, text: sent.append(text)
m.save = m.end_compact = m._delivered = m.move = lambda *a, **k: None
m.task_dir = lambda t, tid: d
def send(fname, contract):
    st = {"tasks": {"M1": {"worker": "c1", "attempt": 1}}, "workers": {"c1": {}}}
    m.load = lambda: st
    (rd / "task.json").write_text(json.dumps(contract))
    m.cmd_send(["M1", fname])
    return sent[-1]
p = send("fix-1.md", {})
for key in ("status", "commit", "files_changed", "check", "criteria", "evidence", "questions"):
    assert chr(34) + key + chr(34) in p, key
assert "task.json" not in p and ".orch-task/M1/task.md" in p, p
assert "proof" not in p and "followed" not in p, p
p = send("fix-1.md", {"skills": ["design"], "door": {"kind": "one-way"}})
assert chr(34) + "proof" + chr(34) in p and chr(34) + "followed" + chr(34) in p and "design" in p, p
p = send("task.md", {})
assert "Result shape from task.md" in p and "files_changed" not in p, "the first job is unchanged"
PY'

echo "86. check output sent to a coder has a size limit that keeps the end and the error lines (6.61.0)"
check "normal output is unchanged; huge lines and huge output are cut; error lines survive" 'python3 - "$ORCH" <<PY
import importlib.machinery, importlib.util, sys, tempfile
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
normal = chr(10).join(f"test {i} ok" for i in range(200))
assert m.output_tail(normal) == chr(10).join(normal.splitlines()[-60:]), "the last 60 lines, as before"
one = m.output_tail("start " + "x" * 50000 + " the-end")
assert len(one) < 500 and one.startswith("start ") and one.endswith("the-end") and "characters cut" in one, len(one)
lines = [f"line {i} " + "y" * 300 for i in range(60)]
lines[3] = "AssertionError: total is wrong"
out = m.output_tail(chr(10).join(lines))
assert len(out) <= 8200 and "AssertionError: total is wrong" in out and lines[-1] in out and "lines left out" in out, len(out)
ok, tail, _ = m.run_check({"check": "printf %05000d 0; echo; false"}, tempfile.mkdtemp())
assert not ok and len(tail) < 500, len(tail)
PY'
newrepo capout
printf "$P1" > .orchestrate/plan.md; printf '## [x] M1: a\nDepends on: none\nOpen questions:\n- none\n' >> .orchestrate/plan.md
sed -i 's#^Check command: true#Check command: test ! -f a.txt || { printf %05000d 0; echo; false; }#' .orchestrate/plan.md   # green until M1 adds a.txt
"$ORCH" sync >/dev/null 2>&1; timeout 90 "$ORCH" autopilot > "$WORK/capout.log" 2>&1
F="$APP/../app-wt/claude-1/.orch-task/M1/fix-1.md"
check "the fix job the event manager writes is capped too" '[ -f "$F" ] && grep -q "characters cut" "$F" && [ "$(wc -c < "$F")" -lt 1500 ]'

echo "87. the report does not repeat the check result, and later milestones get no marker lines as context (6.61.0)"
check "context from a dependency keeps what was built and drops COMMIT, QUESTION and PROOF lines; the prompt asks for no check result" 'python3 - "$ORCH" <<PY
import importlib.machinery, importlib.util, sys, tempfile, pathlib, inspect
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
d = pathlib.Path(tempfile.mkdtemp())
(d / "report-1.md").write_text("added /categories in api.py" + chr(10) * 2 + "QUESTION: INR only?" + chr(10) + "PROOF: ran it" + chr(10) + "COMMIT: feat: categories")
(d / "report-2.md").write_text("  commit: fix: typo" + chr(10) + "renamed Cat to Category")
assert m.report_context([d / "report-1.md", d / "report-2.md"]) == ["added /categories in api.py", "renamed Cat to Category"]
(d / "report-3.md").write_text(chr(10).join(f"line {i}" for i in range(40)))
assert len(m.report_context([d / "report-3.md"])) == 25
src = inspect.getsource(m.cmd_send)
assert "files changed, what you did; " in src and "check result" not in src and "COMMIT:" in src and "QUESTION:" in src
PY'

echo "88. review rounds 2, 3, 4 and on get only what changed since the last round the reviewer saw (6.61.0)"
check "later rounds send a short task and the new changes; anything that breaks the reviewer memory sends all again" 'python3 - "$ORCH" <<PY
import importlib.machinery, importlib.util, sys, tempfile, pathlib, subprocess, json, io, os, contextlib
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
root = pathlib.Path(tempfile.mkdtemp()); orch = root / ".orchestrate"; orch.mkdir()
g = lambda *a: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=root, check=True, capture_output=True)
g("init", "-q"); (root / ".gitignore").write_text(".orchestrate/" + chr(10)); (root / "base.txt").write_text("base"); g("add", "-A"); g("commit", "-qm", "init")
(orch / "plan.md").write_text("# Plan: t" + chr(10))
m.ROOT, m.ORCH, m.STATE = root, orch, orch / "state.json"
st = {"reviewer": "rev", "reviewer_info": {}, "isolation": "shared", "branch": "HEAD", "check": "true", "order": ["M1"], "workers": {},
      "tasks": {"M1": {"title": "t", "dir": str(root), "review_round": 0, "status": "awaiting-review"}}}
m.load = lambda: st
m.save = m.move = m.deliver = m.end_compact = m._delivered = lambda *a, **k: None
m.compact_due = lambda *a, **k: None; m.still_compacting = lambda *a, **k: False
rd = orch / "review" / "M1"
def review():
    with contextlib.redirect_stdout(io.StringIO()): m.cmd_review(["M1"])
    k = st["tasks"]["M1"]["review_round"]
    return k, (rd / f"review-task-{k}.md").read_text()
def answer(k):
    (rd / f"review-{k}.json").write_text(json.dumps({"verdict": "changes", "criteria": [], "findings": [{"severity": "blocker", "problem": "p"}]}))
(root / "first.txt").write_text("FIRSTWORK")
k, full = review(); answer(k)
assert "Answer two questions" in full and not (rd / "delta-1.patch").exists()
assert "`verdict` is required" in full and "means approve" not in full, "the first review says a verdict is needed"
for n in (2, 3, 4):
    (root / f"fix{n}.txt").write_text(f"FIXWORK{n}")
    k, text = review(); answer(k)
    d = (rd / f"delta-{n}.patch").read_text()
    assert f"FIXWORK{n}" in d and "FIRSTWORK" not in d and f"FIXWORK{n - 1}" not in d, (n, d)
    assert "earlier diff" not in text and "the full diff as it is now" in text, text
    assert f"delta-{n}.patch" in text and "Answer two questions" not in text and len(text) < len(full) * 0.7, (n, len(text), len(full))
    for need in ("verdict", "criteria", "blocker", "secrets", "authorization", "input validation", "review-task-1.md", "diff.patch", f"review-{n}.json", f"done-{n}", f"review-{n - 1}.json"):
        assert need in text, (n, need)
def full_again(why):
    k, text = review(); answer(k)
    assert "Answer two questions" in text and not (rd / f"delta-{k}.patch").exists(), why
md = root / ".orch-task" / "M1"; md.mkdir(parents=True)
(root / "e.txt").write_text("e"); st["tasks"]["M1"]["task_src"] = "plan-v2"; full_again("plan.md changed the milestone")
(root / "e2.txt").write_text("e2"); st["tasks"]["M1"]["deferred"] = {"AC1": {"reason": "no API"}}; full_again("a criterion was deferred")
(md / "task.json").write_text(json.dumps({"attempt": 7}))
(root / "f.txt").write_text("f"); k, text = review(); answer(k)
assert (rd / f"delta-{k}.patch").exists(), "a new attempt of the same task: still a delta"
(root / "a.txt").write_text("a"); st["reviewer_info"]["ctx"] = "M2"; full_again("it reviewed another milestone meanwhile")
(root / "b.txt").write_text("b"); st["reviewer"] = "rev-2"; full_again("another reviewer")
full_again("nothing changed")
(root / "c.txt").write_text("c"); g("add", "base.txt"); g("commit", "-qm", "other work landed", "--allow-empty"); full_again("the base moved")
(root / "d.txt").write_text("d"); (rd / ("review-%d.json" % st["tasks"]["M1"]["review_round"])).unlink(); full_again("the last round gave no review")
PY'

echo "89. lead plan full prints the frontend-and-backend section only where it applies (6.61.1)"
SD="$WORK/sides"; mkdir -p "$SD/one" "$SD/mono/web" "$SD/mono/api" "$SD/ws/web" "$SD/ws/api"
for r in one mono ws/web ws/api; do git -C "$SD/$r" init -q; done
echo '{}' > "$SD/one/package.json"; git -C "$SD/one" add -A
echo '{}' > "$SD/mono/web/package.json"; echo '[project]' > "$SD/mono/api/pyproject.toml"; git -C "$SD/mono" add -A
one=$(cd "$SD/one" && "$ORCH" lead plan full 2>&1); mono=$(cd "$SD/mono" && "$ORCH" lead plan full 2>&1)
ws=$(cd "$SD/ws" && "$ORCH" lead plan full 2>&1); sides=$(cd "$SD/one" && "$ORCH" lead plan sides 2>&1)
check "one app in one repo: no 9a, one line saying how to get it" '! grep -q "^## 9a\." <<<"$one" && ! grep -q "^Check frontend:" <<<"$one" && grep -q "orch lead plan sides" <<<"$one"'
check "two apps in one repo, or a folder of repos: 9a is printed" 'grep -q "^## 9a\." <<<"$mono" && grep -q "^Repos: frontend, backend" <<<"$mono" && grep -q "^## 9a\." <<<"$ws" && ! grep -q "orch lead plan sides" <<<"$mono"'
full_in(){ (cd "$1" && "$ORCH" lead plan full 2>&1); }
mk(){ mkdir -p "$SD/$1" && git -C "$SD/$1" init -q; }
mk rootapp; mkdir -p "$SD/rootapp/frontend"; echo x > "$SD/rootapp/pyproject.toml"; echo '{}' > "$SD/rootapp/frontend/package.json"; git -C "$SD/rootapp" add -A
mk broken; mkdir -p "$SD/broken/web" "$SD/broken/api"; echo '{}' > "$SD/broken/web/package.json"; echo x > "$SD/broken/api/go.mod"; git -C "$SD/broken" add -A; echo garbage > "$SD/broken/.git/index"
mk gitws; mk gitws/frontend; mk gitws/backend
mk subs; git -C "$SD/subs" update-index --add --cacheinfo "160000,$(git -C "$SD/one" hash-object -t blob /dev/null),web" --cacheinfo "160000,$(git -C "$SD/one" hash-object -t blob /dev/null),api"
mk fresh; mkdir -p "$SD/fresh/web" "$SD/fresh/api"; echo '{}' > "$SD/fresh/web/package.json"; echo x > "$SD/fresh/api/go.mod"
mk "uni"; mkdir -p "$SD/uni/frontënd" "$SD/uni/api"; echo '{}' > "$SD/uni/frontënd/package.json"; echo x > "$SD/uni/api/go.mod"; git -C "$SD/uni" add -A
check "9a also for: a root app with a frontend/ folder, a failing git, a workspace that is a git repo, submodules, apps not yet added, a non-ASCII folder" '( for r in rootapp broken gitws subs fresh uni; do grep -q "^## 9a\." <<<"$(full_in "$SD/$r")" || { echo "no 9a in $r"; exit 1; }; done )'
check "the note sends the lead to 9a when its research found two apps or repos" 'grep -q "research found two apps or repos" <<<"$one"'
check "orch lead plan sides prints 9a anywhere; the full part is shorter without it" 'grep -q "^## 9a\." <<<"$sides" && ! grep -q "<!--" <<<"$sides$one$mono" && [ ${#one} -lt $(( ${#mono} - 2000 )) ]'

echo "90. pick reads the active account's AI quota: a pool ahead of pace goes last, quota that resets soon first (6.62.0)"
newrepo quota
printf '# Plan: t\nBranch: feature/q\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M1: One\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1
QB="$WORK/quotabin"; mkdir -p "$QB"
# the fake prints $QB/answer and counts its calls; pools look like ai-usage --json (only the fields orch reads)
printf '#!/bin/sh\necho x >> "%s/calls"\ncat "%s/answer"\n' "$QB" "$QB" > "$QB/ai-usage"; chmod +x "$QB/ai-usage"
qpool(){ printf '{"agent":"%s","account":"%s","pool":"default","active":%s,"status":"usable","pace":"%s","rows":[{"limit":"5h","used":0.4,"resetSoon":%s}]}' "$@"; }
qset(){ local IFS=,; echo "[$*]" > "$QB/answer"; rm -f .orchestrate/quota.json "$QB/calls"; }
qpick(){ ORCH_QUOTA=1 ORCH_QUOTA_CMD="$QB/ai-usage --json" "$ORCH" pick M1 2>&1; }
check "quota off (the default in these tests): the first coder, and the command is never run" '[ "$("$ORCH" pick M1 2>&1)" = claude-1 ] && [ ! -e "$QB/calls" ]'
qset "$(qpool Claude a@x true ahead false)" "$(qpool Codex b@x true on-pace false)"
check "the active Claude account is ahead of pace: codex-1 takes it" '[ "$(qpick)" = codex-1 ] && grep -q "quota: M1 tries codex-1 before claude-1" .orchestrate/autopilot.log'
qset "$(qpool Claude a@x true hot false)" "$(qpool Codex b@x true empty false)"
check "every coder low: the normal order, the run never waits for quota" '[ "$(qpick)" = claude-1 ]'
qset "$(qpool Claude a@x true on-pace false)" "$(qpool Codex b@x true on-pace true)"
check "Codex resets within 30 minutes with quota left: it goes first (that quota is lost at the reset)" '[ "$(qpick)" = codex-1 ]'
qset "$(qpool Claude a@x false ahead false)" "$(qpool Claude c@x true on-pace false)" "$(qpool Codex b@x true on-pace false)"
check "only the active account counts: another Claude login ahead of pace changes nothing" '[ "$(qpick)" = claude-1 ]'
qset "$(qpool Claude a@x true ahead false)" "$(qpool Codex b@x true on-pace false)"
qpick >/dev/null; qpick >/dev/null
check "one read for both picks: the answer is kept for 5 minutes" '[ "$(wc -l < "$QB/calls")" -eq 1 ]'
echo 'not json' > "$QB/answer"; rm -f .orchestrate/quota.json
out=$(qpick)
check "a broken answer: the first coder, nothing on screen, a line in autopilot.log" '[ "$out" = claude-1 ] && grep -q "quota: .* gave no usable answer" .orchestrate/autopilot.log'
rm -f .orchestrate/quota.json
check "no quota command on this computer: the first coder, quietly" '[ "$(ORCH_QUOTA=1 ORCH_QUOTA_CMD="no-such-ai-usage --json" "$ORCH" pick M1 2>&1)" = claude-1 ] && [ ! -e .orchestrate/quota.json ]'
qset "$(qpool Claude a@x true on-pace false)" "$(qpool Codex b@x true on-pace true)"
stpy 'st["tasks"]["M1"]["last_worker"] = "claude-1"'
check "its last coder still comes first: its work is in that coder's folder" '[ "$(qpick)" = claude-1 ]'

echo "91. the live benchmark is sound: its hidden tests fail the seed, pass the reference, catch a classic bug; score.py records it (6.63.0)"
BN="$ROOT/benchmark"; BA="$WORK/bench/app"; mkdir -p "$BA"; cd "$BA" || exit
cp "$BN"/seed/* . && git init -q -b main && git config user.email t@t && git config user.name t && git add . && git commit -qm init
git switch -qc feature/bench
check "the seed's own check passes (a coder starts from green)" 'python3 -m unittest -q >/dev/null 2>&1'
out=$(python3 "$BN/score.py" --repo . --coder seed 2>&1); code=$?
check "the seed fails every milestone's hidden tests" '[ $code -eq 1 ] && grep -q "| 0/4 (wrong: M1, M2, M3, M4) |" <<<"$out"'
cp "$BN"/reference/*.py . && git commit -qam ref
out=$(python3 "$BN/score.py" --repo . --coder reference 2>&1); code=$?
check "the reference answers pass every hidden test, and the visible check too" '[ $code -eq 0 ] && grep -q "| 4/4 |" <<<"$out" && python3 -m unittest -q >/dev/null 2>&1'
sed -i 's/if p != root and root not in p.parents:/if not str(p).startswith(str(root)):/' paths.py && git commit -qam naive
out=$(python3 "$BN/score.py" --repo . --coder naive 2>&1)
check "a safe_join that compares path strings (data2 starts with data) is caught as wrong" 'grep -q "| 3/4 (wrong: M4) |" <<<"$out"'
git reset -q --hard HEAD~1
printf '%s' '{"tasks":[{"task":"M1","status":"merged","first_pass":true,"fix_rounds":0,"review_rounds":1},{"task":"M2","status":"merged","first_pass":false,"fix_rounds":1,"review_rounds":2}],"totals":{"tasks":4,"merged":4,"first_pass":3,"fix_rounds":1},"tokens":{"total":412345,"partial":true,"tasks":[{"task":"M1","total":100000},{"task":"M2","total":312345}]}}' > "$WORK/bench/report.json"
out=$(python3 "$BN/score.py" --repo . --report "$WORK/bench/report.json" --coder claude:haiku --reviewer codex --secs 754 --version 9.9.9 --note "before PR 4" --md "$WORK/bench/r.md" --jsonl "$WORK/bench/r.jsonl" 2>&1)
check "score.py writes one row: hidden tests, merged, first pass, rounds, tokens (≥ when a log was missing), time, note" 'grep -qF "| 9.9.9 | claude:haiku | codex | 4/4 | 4/4 | 3 | 1 | 3 | ≥412k | 12m34s | before PR 4 |" "$WORK/bench/r.md" && [ "$(grep -c "^| Date |" "$WORK/bench/r.md")" -eq 1 ]'
python3 "$BN/score.py" --repo . --coder x --md "$WORK/bench/r.md" >/dev/null 2>&1
check "a second run adds a row under the same header; numbers orch did not record show as ?" '[ "$(grep -c "^| Date |" "$WORK/bench/r.md")" -eq 1 ] && grep -qF "| x | none | 4/4 | ?/? | ? | ? | ? | ? | ? |" "$WORK/bench/r.md"'
check "the JSON line keeps each milestone: hidden result and tokens" 'python3 -c "import json;r=json.loads(open(\"$WORK/bench/r.jsonl\").readline());t={x[\"task\"]:x for x in r[\"tasks\"]};assert r[\"hidden_ok\"]==4 and t[\"M2\"][\"tokens\"]==312345 and t[\"M2\"][\"fix_rounds\"]==1 and t[\"M4\"][\"hidden\"][\"ok\"],r"'
out=$(python3 "$BN/score.py" --repo . --ref feature/none --coder x 2>&1); code=$?
check "no branch (the run made no commit): every milestone counts as wrong, no crash" '[ $code -eq 1 ] && grep -q "| 0/4 (wrong: M1, M2, M3, M4) |" <<<"$out"'
newrepo benchplan
sed -e "s|__WORKERS__|bench-coder (claude: sonnet)|" -e "s|__REVIEWER__|bench-reviewer (codex)|" -e "s|__REVIEW__|yes|" "$BN/plan.md" > .orchestrate/plan.md
out=$("$ORCH" sync 2>&1); code=$?
check "the benchmark's plan syncs with no error, and no warning but shared mode's one-at-a-time note" '[ $code -eq 0 ] && ! grep -q "^ERROR" <<<"$out" && ! grep "^WARN" <<<"$out" | grep -qv "shared mode runs one milestone at a time"'
sed -e "s|__WORKERS__|bench-coder (claude: haiku)|" -e "s|__REVIEWER__|none (developer: benchmark without a reviewer)|" -e "s|__REVIEW__|no|" "$BN/plan.md" > .orchestrate/plan.md
check "…and with no reviewer, the way orch benchmark writes it" '"$ORCH" sync >/dev/null 2>&1'
check "tests/live/benchmark.sh is valid and only hands over to orch benchmark" 'bash -n "$ROOT/tests/live/benchmark.sh" && grep -q "bin/orch\" benchmark \"\$@\"" "$ROOT/tests/live/benchmark.sh"'
check "the benchmark ships: in the npm files and in install.sh's list" 'python3 -c "import json;assert \"benchmark\" in json.load(open(\"$ROOT/package.json\"))[\"files\"]" && grep -q "^SHIP=(.* benchmark .*)" "$ROOT/install.sh"'
out=$("$ORCH" benchmark show 2>&1)
check "orch benchmark show works outside a repo and says when there are no runs yet" 'grep -q "no benchmark runs yet" <<<"$out"'
check "orch benchmark needs a coder, and refuses an unknown kind" '! "$ORCH" benchmark >/dev/null 2>&1 && grep -q "unknown agent kind" <<<"$("$ORCH" benchmark nosuchtool 2>&1)"'
export FH="$WORK/benchfh"; mkdir -p "$FH"; BAPP="$WORK/benchrun/app"; echo "$BAPP" > "$FH/bench-coder.dir"
out=$(ORCH_BENCH_APP="$BAPP" ORCH_BENCH_DOCTOR=0 ORCH_BENCH_WAIT_S=5 timeout 300 "$ORCH" benchmark claude:haiku --note "sim run" 2>&1); code=$?
check "orch benchmark end to end (fake herdr and coder): the repo, the plan, the launch line, autopilot, the score" 'grep -q "claude --permission-mode acceptEdits --model haiku .*bench-coder" <<<"$out" && grep -q "^Workers: bench-coder (claude: haiku)$" "$BAPP/.orchestrate/plan.md" && grep -q "^Reviewer: none (developer: benchmark without a reviewer)$" "$BAPP/.orchestrate/plan.md" && grep -q "autopilot ended with exit" <<<"$out" && [ ! -e "$BAPP/hidden" ] && ! ls "$BAPP" | grep -q hidden'
check "…the run's repo ignores the check's Python cache (shipped as gitignore: npm leaves a .gitignore out)" '[ -f "$BAPP/.gitignore" ] && [ ! -e "$BAPP/gitignore" ] && grep -q __pycache__ "$BAPP/.gitignore"'
check "…one row in ~/.local/share/herdr-orchestra/benchmark/results.md with the version and the note; orch benchmark show prints it" 'grep -q "^# orch benchmark results" "$ORCH_SHARE/benchmark/results.md" && grep -qE "^\| [0-9-]+ \| [0-9.]+ \| claude:haiku \| none \| [0-4]/4" "$ORCH_SHARE/benchmark/results.md" && grep -q "| sim run |" "$ORCH_SHARE/benchmark/results.md" && "$ORCH" benchmark show | qgrep -q "sim run" && [ -s "$ORCH_SHARE/benchmark/results.jsonl" ]'
cd "$WORK" || exit

echo "92. ready starts no new work while this computer is short of memory or CPU, and never stops a run for good (6.63.1)"
newrepo host
HPLAN='# Plan: t\nBranch: feature/h\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: claude-1 (claude), codex-1 (codex)\nReviewer: none (developer: test)\n\n## [x] M1: One\nDepends on: none\nOpen questions:\n- none\n\n## [x] M2: Two\nDepends on: none\nOpen questions:\n- none\n'
printf '%b' "$HPLAN" > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1; "$ORCH" start >/dev/null 2>&1
HS="$WORK/hoststat"; mkdir -p "$HS"
hset(){ printf 'MemTotal: 16000000 kB\nMemAvailable: %s kB\n' "$1" > "$HS/meminfo"; echo "$2 0.50 0.50 1/100 1" > "$HS/loadavg"; }
export ORCH_MEMINFO="$HS/meminfo" ORCH_LOADAVG="$HS/loadavg" ORCH_MAX_LOAD=4
hready(){ ORCH_HOST_CHECK=1 "$ORCH" ready 2>&1; }
hset 500000 9
out=$("$ORCH" ready 2>&1)
check "the check off (as in these tests): ready is as before" 'grep -q "^SLOTS 2" <<<"$out" && ! grep -q "host busy" <<<"$out"'
hset 8000000 1.0
out=$(hready)
check "plenty of memory, low load: both start, no extra line" 'grep -q "^SLOTS 2" <<<"$out" && ! grep -q "host busy" <<<"$out" && [ ! -e .orchestrate/autopilot.log ] || ! grep -q "host:" .orchestrate/autopilot.log'
hset 500000 1.0
out=$(hready)
check "low memory and nobody working: one still starts (a run never waits for good), and ready says why" 'grep -q "^SLOTS 1" <<<"$out" && grep -q "^WAIT host busy: 488 MB memory free (ORCH_MIN_FREE_MB=2048, ORCH_JOB_MB=1024 a job); room for 1 more now" <<<"$out" && grep -q "^READY M2" <<<"$out"'
check "…one line in autopilot.log" 'grep -q "host: 488 MB memory free .*holding new work" .orchestrate/autopilot.log'
hset 3584000 1.0
out=$(hready)
check "room for one job above the floor (3500 MB free, 2048 kept, 1024 a job): one starts, not two" 'grep -q "^SLOTS 1" <<<"$out" && grep -q "room for 1 more now" <<<"$out"'
hset 4194304 1.0
out=$(hready)
check "two jobs would land exactly on the floor (4096 MB free): still one" 'grep -q "^SLOTS 1" <<<"$out"'
hset 8000000 4.0
out=$(hready)
check "load equal to the cores counts as full: one starts only because nobody works" 'grep -q "^SLOTS 1" <<<"$out" && grep -q "^WAIT host busy: load 4.0 (ORCH_MAX_LOAD=4)" <<<"$out"'
stpy 'st["workers"]["claude-1"]["task"] = "M1"; st["tasks"]["M1"]["status"] = "coding"'
hset 8000000 9
out=$(hready); hready >/dev/null
check "high load while a coder works: nothing more starts until it eases" 'grep -q "^SLOTS 0" <<<"$out" && grep -q "^WAIT host busy: load 9.0 (ORCH_MAX_LOAD=4)" <<<"$out" && grep -q "^READY M2" <<<"$out"'
check "…autopilot.log says it once, not at every look" '[ "$(grep -c "holding new work" .orchestrate/autopilot.log)" -eq 1 ]'
hset 8000000 1.0
out=$(hready)
check "once it eases, the free coder starts again, and the log says so" 'grep -q "^SLOTS 1" <<<"$out" && ! grep -q "host busy" <<<"$out" && grep -q "host: room for new work again" .orchestrate/autopilot.log && [ ! -e .orchestrate/host-busy ]'
out=$(ORCH_HOST_CHECK=1 ORCH_MEMINFO=/no/such ORCH_LOADAVG=/no/such "$ORCH" ready 2>&1)
check "numbers it can't read (no /proc on a Mac) hold nothing back" 'grep -q "^SLOTS 1" <<<"$out" && ! grep -q "host busy" <<<"$out"'
newrepo hostrun
printf '%b' "$HPLAN" > .orchestrate/plan.md
hset 500000 1.0
ORCH_HOST_CHECK=1 timeout 120 "$ORCH" autopilot > "$WORK/hostrun.log" 2>&1; code=$?
check "a whole run with memory low all the time: one at a time, and both milestones land" '[ $code -eq 0 ] && [ "$(status_of M1)$(status_of M2)" = mergedmerged ] && grep -q "holding new work" .orchestrate/autopilot.log'
unset ORCH_MEMINFO ORCH_LOADAVG ORCH_MAX_LOAD
cd "$WORK" || exit

echo "93. coders and the reviewer never push (any push to a network address fails) and Claude coders keep no auto memory (6.63.2)"
cl=$("$ORCH" agents launch claude --role coder)
check "a Claude coder starts with no git push and no auto memory, in front of its usual command" 'grep -q "^env \"GIT_CONFIG_PARAMETERS=.url.orch-coders-never-push:///.pushinsteadof.=.https://. .*=.git@.\" CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 claude --permission-mode acceptEdits$" <<<"$cl"'
check "a Codex reviewer gets no git push and its memories off (-c, which older Codex ignores), and no variable named *KEY* (Codex drops those)" '"$ORCH" agents launch codex --role reviewer | qgrep -q "^env \"GIT_CONFIG_PARAMETERS=.*\" codex .* -c features.memories=false$" && ! "$ORCH" agents launch codex --role reviewer | qgrep -q "AUTO_MEMORY\|GIT_CONFIG_KEY" && ! "$ORCH" agents launch codex --role lead | qgrep -q memories && ! ORCH_WORKER_MEMORY=1 "$ORCH" agents launch codex --role coder | qgrep -q memories'
check "the lead (and the plain command) start as before: orch finish pushes from the lead's side" '[ "$("$ORCH" agents launch claude --role lead)" = "claude --permission-mode acceptEdits" ] && [ "$("$ORCH" agents launch claude)" = "claude --permission-mode acceptEdits" ]'
check "ORCH_WORKER_PUSH=1 and ORCH_WORKER_MEMORY=1 turn each part off" '! ORCH_WORKER_PUSH=1 "$ORCH" agents launch claude --role coder | qgrep -q GIT_CONFIG && ORCH_WORKER_PUSH=1 "$ORCH" agents launch claude --role coder | qgrep -q "^env CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 claude" && [ "$(ORCH_WORKER_PUSH=1 ORCH_WORKER_MEMORY=1 "$ORCH" agents launch claude --role coder)" = "claude --permission-mode acceptEdits" ]'
# run the coder's real prefix with git in place of the agent: what the agent's shell commands get
GP="$WORK/gpush"; mkdir -p "$GP"; git init -q --bare "$GP/remote.git"; git init -q -b main "$GP/w"
git -C "$GP/w" -c user.email=t@t -c user.name=t commit -q --allow-empty -m x
pre=${cl% claude --permission-mode acceptEdits}
gp(){ (cd "$GP/w" && sh -c "$pre git $*" 2>&1); }
check "a coder's git push to GitHub (https and ssh) fails at once, also with --no-verify, with a name that says why" 'out=$(gp push --no-verify https://github.com/x/y.git HEAD:z); grep -q "orch-coders-never-push" <<<"$out" && grep -q "orch-coders-never-push" <<<"$(gp push git@github.com:x/y.git HEAD:z)"'
check "…a push to a local folder still works (a test suite's own temp repos), and so does reading config" 'gp push -q ../remote.git HEAD:refs/heads/t >/dev/null && git -C "$GP/remote.git" rev-parse -q --verify refs/heads/t >/dev/null && [ "$(gp config --get-all url.orch-coders-never-push:///.pushinsteadof | wc -l)" -eq 5 ]'
check "…the agent sees its own memory switch" '[ "$(sh -c "$pre printenv CLAUDE_CODE_DISABLE_AUTO_MEMORY")" = 1 ]'
for sh_ in bash zsh fish; do command -v $sh_ >/dev/null || continue
  check "…the prefix works the same in $sh_ (the shell in the coder's pane)" '[ "$($sh_ -c "$pre printenv CLAUDE_CODE_DISABLE_AUTO_MEMORY")" = 1 ] && grep -q orch-coders-never-push <<<"$($sh_ -c "cd $GP/w && $pre git push https://github.com/x/y.git HEAD:z" 2>&1)"'
done
newrepo wenv
printf '# Plan: t\nBranch: feature/we\nCheck command: true\nIsolation: worktree\nWorkers: claude-1 (claude: sonnet)\nReviewer: reviewer (codex)\n\n## [x] M1: One\nDepends on: none\nOpen questions:\n- none\n' > .orchestrate/plan.md
"$ORCH" sync >/dev/null 2>&1; touch "$FH/claude-1.missing" "$FH/reviewer.missing"; "$ORCH" start >/dev/null 2>&1
out=$(ORCH_TEAM_WAIT_S=2 "$ORCH" team up 2>&1)
check "team up starts the coder and the reviewer with it (what herdr runs in their panes)" 'grep -q "^run .* && env \"GIT_CONFIG_PARAMETERS=.*\" CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 claude --permission-mode acceptEdits --model sonnet$" "$FH/team.log" && grep -q "^run .* && env \"GIT_CONFIG_PARAMETERS=.*\" codex .* -c features.memories=false$" "$FH/team.log" && grep -q "^OPENED  reviewer: .*running \`codex [^\`]*(no git push, no auto memory)\`" <<<"$out"'
check "…and shows it to the lead as a short note, not the long setting" 'grep -q "^OPENED  claude-1: .*running \`claude --permission-mode acceptEdits --model sonnet (no git push, no auto memory)\`" <<<"$out" && ! grep -q GIT_CONFIG <<<"$out"'
cd "$WORK" || exit

echo "94. reviewer words from other tools (BLOCKING, SHOULD-FIX, NIT, MERGE, FIX FIRST) and pass-fail-pass proof for a Guard (6.63.3)"
check "the gate reads other reviewers' words; unknown words still pause" 'python3 - "$ORCH" <<PY
import importlib.machinery, importlib.util, sys, json, tempfile, pathlib
loader = importlib.machinery.SourceFileLoader("orch", sys.argv[1]); spec = importlib.util.spec_from_loader("orch", loader)
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
d = pathlib.Path(tempfile.mkdtemp()); rd = d / "review" / "M1"; rd.mkdir(parents=True)
m.ORCH = d; m.load = lambda: {"tasks": {"M1": {}}}
(rd / "task.json").write_text(json.dumps({"acceptance_criteria": [{"id": "AC1"}]}))
met = [{"id": "AC1", "met": True}]
def gate(body):
    for f in rd.glob("review-1.*"): f.unlink()
    if isinstance(body, str): (rd / "review-1.md").write_text(body)
    else: (rd / "review-1.json").write_text(json.dumps(body))
    b, s, known = m.review_findings("M1", 1)
    return ("unclear" if not known else "blocked" if b else "approved"), b, s
def js(verdict, *sev):
    return {"verdict": verdict, "criteria": met, "findings": [{"severity": x, "file": "a", "line": 1, "problem": "p"} for x in sev]}
cases = [
    ("verdict merge", js("merge"), "approved"), ("verdict MERGE", js("MERGE"), "approved"), ("verdict lgtm", js("LGTM"), "approved"),
    ("merge with a nit", js("merge", "NIT"), "approved"),
    ("should-fix is a blocker", js("fix first", "SHOULD-FIX"), "blocked"), ("BLOCKING", js("changes", "BLOCKING"), "blocked"),
    ("must fix", js("changes", "must fix"), "blocked"),
    ("fix first with nothing listed", js("fix first"), "unclear"), ("critical still pauses", js("approve", "critical"), "unclear"),
    ("md: BLOCKING ... FIX FIRST", "- **BLOCKING** a.ts:3 — no check\n\nFIX FIRST\n", "blocked"),
    ("md: [SHOULD-FIX]", "[SHOULD-FIX] a.ts:1 y\nFIX FIRST", "blocked"), ("md: NIT and MERGE", "NIT: b.ts:2 z\nMERGE", "approved"),
    ("md: Verdict: LGTM", "Verdict: LGTM", "approved"), ("md: **MERGE**", "**MERGE**", "approved"),
    ("md: BLOCKER as before", "BLOCKER: x", "blocked"), ("md: NO FINDINGS as before", "NO FINDINGS", "approved"),
    ("md: a sentence that starts with Merge", "Merge conflict in a.ts", "unclear"),
    ("md: prose, not a tag", "Should fix the naming\nNit: small", "unclear"), ("md: FIX FIRST alone", "FIX FIRST", "unclear"),
]
wrong = [(n, got, want) for n, body, want in cases for got in [gate(body)[0]] if got != want]
assert not wrong, wrong
assert gate("- **BLOCKING** a.ts:3 — no check\nFIX FIRST")[1] == ["BLOCKER: a.ts:3 — no check"], "the coder gets the finding as a BLOCKER line"
assert gate("NIT: b.ts:2 z\nMERGE")[2] == ["SUGGESTION: b.ts:2 z"]
assert "proof" in json.loads(m.fix_result_shape([], "the guard")) and "proof" not in json.loads(m.fix_result_shape([], None))
PY'
GPLAN='# Plan: Orders\nBranch: feature/guard\nCheck command: true\nIsolation: worktree\nMax parallel: 1\nWorkers: claude-1 (claude)\nREVIEWER\n\n## [x] M94: Only admins delete orders\nDepends on: none\nReview: yes\nGuard: a non-admin can'"'"'t delete an order\nLikely files: g.txt\nGoal: only admins delete orders\nAcceptance criteria:\n- a non-admin gets 403\nOpen questions:\n- none\n'
newrepo guard
printf "$GPLAN" | sed 's/REVIEWER/Reviewer: none (developer: test)/' > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1)
check "a Guard nobody reviews is named" 'grep -q "^WARN: M94 has .Guard:., but no reviewer reads its coder.s proof" <<<"$out"'
printf "$GPLAN" | sed 's/REVIEWER/Reviewer: reviewer (claude)/' > .orchestrate/plan.md; out=$("$ORCH" sync 2>&1)
check "with a reviewer it syncs quietly, and the card shows the guard" '! grep -q "^ERROR\|^WARN.*Guard" <<<"$out" && "$ORCH" plan show | qgrep -q "^   Guard: a non-admin can.t delete an order\. Its coder shows the check fails when the guard is broken, then passes\."'
timeout 120 "$ORCH" autopilot > "$WORK/guard.log" 2>&1; code=$?
T=$(ls "$APP"/../app-wt/claude-1/.orch-task/M94/task.md 2>/dev/null); R=.orchestrate/review/M94
check "the coder gets the pass-fail-pass steps (not the raw Guard line), and task.json names the guard" '[ -n "$T" ] && grep -q "^## Guard: prove it catches the bad case" "$T" && grep -q "adds a guard: a non-admin can.t delete an order\. .*Break the guard on purpose" "$T" && ! grep -q "^Guard:" "$T" && python3 -c "import json,sys; assert json.load(open(sys.argv[1]))[\"guard\"].startswith(\"a non-admin\")" "$(dirname "$T")/task.json"'
check "round 1: the reviewer sees no proof, says BLOCKING ... FIX FIRST, and orch reads that as a blocker" 'grep -q "^GUARD: this milestone adds a guard (a non-admin can.t delete an order)\. .*broken: none given\. No such proof is a blocker\." $R/review-task-1.md && [ -f "$APP/../app-wt/claude-1/.orch-task/M94/review-fix-1.md" ] && grep -q "review-fix-1.md.*\"proof\":\"<what you ran and what it showed>\"" "$FH/prompts.log"'
check "round 2: the coder's PROOF line reaches the reviewer, NIT + MERGE lands it" '[ $code -eq 0 ] && [ "$(status_of M94)" = merged ] && grep -q "^GUARD: .*broken: test_delete passes; guard commented out: test_delete fails (403 expected, got 200); guard back: passes\." $R/review-task-2.md'
out=$("$ORCH" lead plan quick 2>&1)
check "a quick plan's text has no Guard line (full plans only)" '! grep -q "Guard" <<<"$out"'
cd "$WORK" || exit

echo "95. small work waits a little for a small coder instead of going to a dearer one (6.63.4)"
TPLAN='# Plan: t\nBranch: feature/tw\nCheck command: true\nIsolation: worktree\nMax parallel: 2\nWorkers: codex-1 (codex: gpt-6-luna@high), claude-1 (claude: opus)\nReviewer: none (developer: test)\n\n## [x] M95: One\nDepends on: none\nTier: small\nModel why: one line.\nOpen questions:\n- none\n\n## [x] M96: Two\nDepends on: none\nTier: small\nModel why: one line.\nOpen questions:\n- none\n'
newrepo tierwait
printf "$TPLAN" > .orchestrate/plan.md; "$ORCH" sync >/dev/null 2>&1
stpy 'st["workers"]["codex-1"]["task"] = "M95"'
out=$("$ORCH" pick M96 --hold-up 2>&1); code=$?
check "the small coder is busy: --hold-up says to wait for it, and names the dearer one that is free" '[ $code -eq 3 ] && [ "$out" = "WAIT codex-1 claude-1" ]'
check "a plain orch pick is unchanged: the dearer coder that is free" '[ "$("$ORCH" pick M96 2>&1)" = claude-1 ]'
stpy 'st["tasks"]["M96"]["last_worker"] = "claude-1"'
check "no wait when the dearer coder was its last coder (its work is in that folder)" '[ "$("$ORCH" pick M96 --hold-up 2>&1)" = claude-1 ]'
stpy 'st["tasks"]["M96"].pop("last_worker"); st["tasks"]["M96"]["tier"] = "high"'
check "no wait for high work: the small coder can't take it anyway" '[ "$("$ORCH" pick M96 --hold-up 2>&1)" = claude-1 ]'
stpy 'st["tasks"]["M96"]["tier"] = "small"; st["workers"]["codex-1"]["off"] = True'
check "no wait for a coder that is off" '[ "$("$ORCH" pick M96 --hold-up 2>&1)" = claude-1 ]'
stpy 'st["workers"]["codex-1"].pop("off")'
QB="$WORK/tierquota"; mkdir -p "$QB"; printf '#!/bin/sh\ncat "%s/answer"\n' "$QB" > "$QB/ai-usage"; chmod +x "$QB/ai-usage"
tq(){ printf '[{"agent":"Codex","account":"b","pool":"default","status":"usable","pace":"%s","rows":[{"limit":"5h","used":0.4,"resetSoon":false}]},{"agent":"Claude","account":"a","pool":"default","status":"usable","pace":"on-pace","rows":[{"limit":"5h","used":0.4,"resetSoon":%s}]}]' "$1" "$2" > "$QB/answer"; rm -f .orchestrate/quota.json; ORCH_QUOTA=1 ORCH_QUOTA_CMD="$QB/ai-usage --json" "$ORCH" pick M96 --hold-up 2>&1; }
check "quota: the small coder's account is ahead of pace, so no wait for it" '[ "$(tq ahead false)" = claude-1 ]'
check "quota: the dearer coder's quota resets soon (lost anyway), so no wait" '[ "$(tq on-pace true)" = claude-1 ]'
check "quota: both on pace, so it waits" '[ "$(tq on-pace false)" = "WAIT codex-1 claude-1" ]'
newrepo tierwait2
printf "$TPLAN" > .orchestrate/plan.md
timeout 120 "$ORCH" autopilot > "$WORK/tierwait.log" 2>&1; code=$?
who(){ python3 -c "import json,sys; t=json.load(open('.orchestrate/state.json'))['tasks'][sys.argv[1]]; print(','.join(a.get('agent','') for a in t.get('attempts',[]) if a.get('kind')=='coder'))" "$1"; }
check "a run: both small milestones are built by the small coder, the dearer one stays free" '[ $code -eq 0 ] && [ "$(status_of M95)" = merged ] && [ "$(status_of M96)" = merged ] && [ "$(who M95)" = codex-1 ] && [ "$(who M96)" = codex-1 ]'
check "autopilot.log says why M96 waited, and the summary counts the wait" 'grep -q "tier: M96 waits up to 5m for codex-1 (closer to its tier) before it goes to claude-1" .orchestrate/autopilot.log && grep -q "| M96 | a coder of its tier (a dearer one was free)" .orchestrate/summary.md'
newrepo tierwait3
printf "$TPLAN" > .orchestrate/plan.md
ORCH_TIER_WAIT_S=0 timeout 120 "$ORCH" autopilot > "$WORK/tierwait0.log" 2>&1; code=$?
check "ORCH_TIER_WAIT_S=0 keeps the old way: M96 goes to the free dearer coder at once" '[ $code -eq 0 ] && [ "$(who M96)" = claude-1 ] && ! grep -q "tier: M96 waits" .orchestrate/autopilot.log'
cd "$WORK" || exit

# --- herdr-core (hc) + Herdr Desktop (herdr-app) backend ---
HC_DIR="$WORK/fakehc"; mkdir -p "$HC_DIR"
cat > "$HC_DIR/hc" <<'HCEOF'
#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
log = os.environ.get("HC_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps(args) + "\n")
cmd = args[0] if args else ""
def term(address, name=None, state="live", status=None, cwd="/tmp/repo", app=None, labels=None, argv=None, exit_code=None):
    return {
        "address": address,
        "name": name,
        "state": state,
        "status": status,
        "cwd": cwd,
        "exit_code": exit_code,
        "labels": labels or {},
        "argv": argv or ["claude"],
        "foreground": None if state == "finished" else {"pid": 123, "name": app or "node", "argv": argv or ["claude"], "cwd": cwd},
        "created_ms": 1,
        "screen": "exact",
        "cols": 80,
        "rows": 24,
    }
if cmd == "get":
    name = args[-1]
    if name in ("gone", "codex-new", "lead", "other-lead"):
        sys.exit(1)
    if name == "dead":
        print(json.dumps(term("t9", "dead", state="finished", exit_code=0)))
        sys.exit(0)
    if name == "nostatus":
        print(json.dumps(term("t8", "nostatus", state="live", status=None)))
        sys.exit(0)
    print(json.dumps(term("t7", name, state="live", status={"state": "idle", "app": "claude"})))
elif cmd == "ls":
    if "--label" in args:
        idx = args.index("--label")
        lbl = args[idx + 1] if idx + 1 < len(args) else ""
        if lbl == "orch_lead=lead":
            print(json.dumps({"terminals": [term("t1", None, state="live", status={"state": "idle", "app": "claude"}, labels={"orch_lead": "lead"})], "hidden_finished": 0, "machines": []}))
        else:
            print(json.dumps({"terminals": [], "hidden_finished": 0, "machines": []}))
    else:
        print(json.dumps({"terminals": [term("t7", "claude-1", state="live", status={"state": "idle", "app": "claude"}, labels={"orch_kind": "claude"})], "hidden_finished": 0, "machines": []}))
elif cmd == "read":
    print("line 1\nagent ready")
elif cmd == "run":
    print(json.dumps(term("t12", "codex-new", state="live", status=None)))
elif cmd == "label":
    if os.environ.get("HC_LABEL_FAIL") == "1":
        print("permission denied", file=sys.stderr)
        sys.exit(1)
    print("{}")
elif cmd in ("send", "keys"):
    print("{}")
else:
    sys.exit(0)
HCEOF
cat > "$HC_DIR/herdr-app" <<'HAEOF'
#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
log = os.environ.get("HA_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps(args) + "\n")
if args and args[0] == "ls":
    print("[]")
    sys.exit(0)
print("{}")
HAEOF
chmod +x "$HC_DIR/hc" "$HC_DIR/herdr-app"
check "hc backend: real hc schema (address, status.state, labels, read, send, keys, name_lead)" '
HC_LOG="$WORK/hc.log" HA_LOG="$WORK/ha.log" HC="$HC_DIR/hc" HERDR_APP="$HC_DIR/herdr-app" \
HC_TERMINAL_ID="t1" HERDR_PANE_ID="" python3 -c "
import importlib.machinery, importlib.util, json, os
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)
assert m.backend() == \"hc\"
assert m.herdr_presence(\"claude-1\") == (\"agent\", \"idle\")
assert m.herdr_presence(\"nostatus\") == (\"agent\", \"\")
assert m.herdr_presence(\"dead\") == (\"shell\", None)
assert m.herdr_presence(\"gone\") == (\"gone\", None)
assert m.agent_pane(\"claude-1\") == \"t7\"
assert m.agent_pane(\"lead\") == \"t1\"
assert m.herdr_current_pane() == (\"t1\", True)
panes = m.herdr_panes()
assert \"t7\" in panes and panes[\"t7\"][\"cwds\"] == [\"/tmp/repo\"] and panes[\"t7\"][\"kind\"] == \"claude\"
assert \"agent ready\" in m._agent_read_text(\"claude-1\", 40)
m.herdr_prompt(\"lead\", \"wake up\")
assert m.interrupt({\"workers\": {\"claude-1\": {\"kind\": \"claude\"}}}, \"claude-1\") is not None
ok, msg = m.name_lead(\"lead\")
assert ok and \"t1\" in msg
ok2, msg2 = m.name_lead(\"other-lead\")
assert ok2 and \"t1\" in msg2
calls = [json.loads(line) for line in open(os.environ[\"HC_LOG\"])]
assert any(c[:2] == [\"send\", \"t1\"] for c in calls), calls
assert any(c[:2] == [\"keys\", \"t7\"] for c in calls), calls
assert any(c[:3] == [\"label\", \"t1\", \"orch_lead=other-lead\"] for c in calls), calls
"'
check "hc backend: name_lead returns False when hc label fails" '
HC_LABEL_FAIL=1 HC="$HC_DIR/hc" HC_TERMINAL_ID="t1" HERDR_PANE_ID="" python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)
ok, msg = m.name_lead(\"other-lead\")
assert not ok and \"failed\" in msg
"
'
check "hc backend: name_lead guards against collisions and worker terminals" '
HC="$HC_DIR/hc" HC_TERMINAL_ID="t2" HERDR_PANE_ID="" python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)
ok, msg = m.name_lead(\"lead\")
assert not ok and \"already has\" in msg
"
HC="$HC_DIR/hc" HC_TERMINAL_ID="t7" HERDR_PANE_ID="" python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)
ok, msg = m.name_lead(\"other-lead\", {\"workers\": {\"claude-1\": {}}, \"reviewer\": None})
assert not ok and \"claude-1\" in msg
"
'
check "hc backend: presence_word treats finished @pane terminal as SHELL ONLY" '
HC="$HC_DIR/hc" HC_TERMINAL_ID="t1" HERDR_PANE_ID="" python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)
assert m.presence_word({\"workers\": {\"dead\": {\"pane\": \"dead\"}}}, \"dead\") == \"SHELL ONLY\"
"
'
check "hc backend: orch lead check and whoami work on HC_TERMINAL_ID" '
HC="$HC_DIR/hc" HC_TERMINAL_ID="t1" HERDR_PANE_ID="" HERDR_ENV="" "$ORCH" lead check | grep -q "OK inside a Herdr Desktop terminal" &&
HC="$HC_DIR/hc" HC_TERMINAL_ID="t1" HERDR_PANE_ID="" HERDR_ENV="" "$ORCH" lead whoami | grep -q "TERMINAL t1"
'
check "hc backend: team_up launches with --outlive-parent --no-notify and places via herdr-app terminal.keep" '
rm -f "$WORK/hc2.log" "$WORK/ha2.log"
HC_LOG="$WORK/hc2.log" HA_LOG="$WORK/ha2.log" HC="$HC_DIR/hc" HERDR_APP="$HC_DIR/herdr-app" \
HC_TERMINAL_ID="t1" HERDR_PANE_ID="" python3 -c "
import importlib.machinery, importlib.util, json, os, tempfile
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)
d = tempfile.mkdtemp()
st = {\"workers\": {\"codex-new\": {\"kind\": \"claude\", \"dir\": d}}, \"reviewer\": None, \"tasks\": {}}
reg = {\"claude\": {\"binary\": \"claude\", \"base_args\": [], \"herdr_detect\": True}}
m._team_up_hc(st, [], [(\"codex-new\", st[\"workers\"][\"codex-new\"], d)], reg, False)
hc_calls = [json.loads(line) for line in open(os.environ[\"HC_LOG\"])]
ha_calls = [json.loads(line) for line in open(os.environ[\"HA_LOG\"])]
assert any(c[0] == \"run\" and \"--outlive-parent\" in c and \"--no-notify\" in c and \"--bg\" in c and \"orch_kind=claude\" in c and \"codex-new\" in c for c in hc_calls), hc_calls
assert any(c[:2] == [\"do\", \"terminal.keep\"] and \"t12\" in c[2] for c in ha_calls), ha_calls
"'
check "herdr backend remains default when HC_TERMINAL_ID is unset" '
env -u HC_TERMINAL_ID -u ORCH_BACKEND python3 -c "
import importlib.machinery, importlib.util
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)
assert m.backend() == \"herdr\"
"'

check "orch transfer: ANSI clipper, workspace rows, self-handoff guard, prompt, lines cycle, and plugin files" '
python3 -c "
import importlib.machinery, importlib.util, json, os, stat, subprocess, tempfile, tomllib
from unittest.mock import patch
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)

# 24-bit truecolor ANSI clipper keeps RGB sequence, handles OSC/tabs/CR, and clips visible width
rgb = \"\x1b[38;2;100;180;255m\x1b[48;2;10;20;30mhello world\x1b[0m\"
clipped = m._transfer_clip_ansi(rgb, 5)
assert \"\x1b[38;2;100;180;255m\" in clipped and \"\x1b[48;2;10;20;30m\" in clipped
assert m._transfer_strip_ansi(clipped) == \"hello\"
assert clipped.endswith(\"\x1b[0m\")
osc = \"\x1b]8;;https://example.com\x07link\x1b]8;;\x07\"
assert m._transfer_strip_ansi(m._transfer_clip_ansi(osc, 10)) == \"link\"
assert m._transfer_strip_ansi(m._transfer_clip_ansi(\"old\rnew\", 10)) == \"new\"
assert m._transfer_strip_ansi(m._transfer_clip_ansi(\"a\tb\", 10)) == \"a   b\"

# selected-row highlight preserves background across inner resets and padding
padded = m._transfer_pad_ansi(\"\x1b[1;33m>\x1b[0m hi\", 10, bg=\"48;5;236\")
assert padded.startswith(\"\x1b[48;5;236m\") and \"\x1b[0;48;5;236m\" in padded and padded.endswith(\"\x1b[0m\")
assert len(m._transfer_strip_ansi(padded)) == 10

# line preset cycling
assert m._transfer_cycle_lines(500) == 1000
assert m._transfer_cycle_lines(2000) == 5000
assert m._transfer_cycle_lines(10000) == 500

# workspace grouping and skipping [SOURCE] + headers
agents = [
    {\"agent\": \"agy\", \"pane_id\": \"w1:p1\", \"workspace_id\": \"w1\", \"cwd\": \"/tmp/alpha\", \"agent_status\": \"idle\"},
    {\"agent\": \"pi\", \"pane_id\": \"w1:p2\", \"workspace_id\": \"w1\", \"cwd\": \"/tmp/alpha\", \"agent_status\": \"working\"},
]
rows = m._transfer_build_rows(agents, src_pane=\"w1:p1\")
assert [r[0] for r in rows] == [\"ws\", \"agent\", \"agent\"]
assert rows[1][2] is True and rows[2][2] is False
assert m._transfer_first_selectable(rows) == 2
assert m._transfer_next_selectable(rows, 2, -1) == 2

# prompt formatting
p = m._transfer_build_prompt(\"/tmp/x.txt\", 42, \"w1:p1\", \"agy\", note=\"run tests\")
assert \"/tmp/x.txt (42 lines)\" in p and \"w1:p1, agy\" in p and \"run tests\" in p

# render truecolor frame in wide, narrow, and confirm (with working warning)
frame_w = m.render_transfer(agents, rows, 2, agents[0], None, \"target\", rgb, 2000, 120, 24)
frame_n = m.render_transfer(agents, rows, 2, agents[0], None, \"target\", rgb, 2000, 80, 24)
frame_c = m.render_transfer(agents, rows, 2, agents[0], agents[1], \"confirm\", \"\", 2000, 100, 24, note=\"please finish\")
assert len(frame_w) == 24 and len(frame_n) == 24 and len(frame_c) == 24
assert \"Lines: 2000\" in \"\n\".join(frame_w) and \"[SOURCE]\" in \"\n\".join(frame_w)
assert \"WARN:\" in \"\n\".join(frame_c) and \"working\" in \"\n\".join(frame_c)

# _transfer_write_file: 0600 permissions, collision-free, accurate line count
td = tempfile.mkdtemp()
try:
    p1, c1 = m._transfer_write_file(\"w1:p1\", \"line1\nline2\", tmp_dir=td)
    p2, c2 = m._transfer_write_file(\"w1:p1\", \"line1\nline2\", tmp_dir=td)
    assert p1 != p2 and c1 == 2 and c2 == 2
    assert stat.S_IMODE(os.stat(p1).st_mode) == 0o600
    # self-handoff guard (both id and pane_id)
    try:
        m._transfer_send(agents[0], agents[0], 2000, tmp_dir=td)
        raise AssertionError(\"should reject self-handoff\")
    except RuntimeError as e:
        assert \"same agent\" in str(e)
    # empty context guard
    with patch.object(m, \"_transfer_read_context\", return_value=\"\"):
        try:
            m._transfer_send(agents[0], agents[1], 2000, tmp_dir=td)
            raise AssertionError(\"should reject empty context\")
        except RuntimeError as e:
            assert \"no output\" in str(e)
    # happy path
    fake_ok = subprocess.CompletedProcess([\"herdr\"], 0, \"\", \"\")
    with patch.object(m, \"_transfer_read_context\", return_value=\"ctx line\"), \
         patch.object(m.subprocess, \"run\", return_value=fake_ok) as mrun:
        hp, hc, sid, did = m._transfer_send(agents[0], agents[1], 2000, note=\"hi\", tmp_dir=td)
        assert hc == 1 and sid == \"w1:p1\" and did == \"w1:p2\" and os.path.isfile(hp)
        assert \"hi\" in mrun.call_args[0][0][-1]
    # preview timeout error is caught cleanly
    with patch.object(m.subprocess, \"run\", side_effect=subprocess.TimeoutExpired(\"herdr\", 1)):
        assert \"Unable to read preview\" in m._transfer_read_preview(\"w1:p1\")
finally:
    import shutil as _sh; _sh.rmtree(td, ignore_errors=True)

# plugin manifest and desktop app mod
with open(\"$ROOT/view/herdr-plugin/herdr-plugin.toml\", \"rb\") as f:
    plug = tomllib.load(f)
assert any(a[\"id\"] == \"transfer\" for a in plug[\"actions\"])
assert any(p[\"id\"] == \"transfer\" and p[\"placement\"] == \"popup\" for p in plug[\"panes\"])
with open(\"$ROOT/view/herdr-app-mod/orch-transfer/mod.json\") as f:
    mod = json.load(f)
assert mod[\"palette\"][0][\"args\"][\"name\"] == \"orch-transfer\"
assert os.path.isfile(\"$ROOT/view/herdr-app-mod/orch-transfer/main.js\")
assert os.access(\"$ROOT/view/herdr-plugin/transfer.sh\", os.X_OK)
assert os.access(\"$ROOT/view/herdr-plugin/open-transfer.sh\", os.X_OK)
"'

check "orch transfer: --once works outside a git repo (herdr + hc), validates --lines, transfer key writes prefix+t" '
TD=$(mktemp -d)
cat > "$TD/herdr" <<'"'"'EOF'"'"'
#!/bin/sh
if [ "$1" = "agent" ] && [ "$2" = "list" ]; then
  echo '"'"'{"result":{"agents":[{"agent":"agy","pane_id":"w1:p1","workspace_id":"w1","cwd":"/tmp/demo","terminal_title_stripped":"agy","agent_status":"idle"}]}}'"'"'
  exit 0
fi
if [ "$1" = "server" ] && [ "$2" = "reload-config" ]; then
  exit 0
fi
exit 0
EOF
cat > "$TD/hc" <<'"'"'EOF'"'"'
#!/bin/sh
if [ "$1" = "ls" ]; then
  echo '"'"'{"terminals":[{"address":"t7","cwd":"/tmp/appdemo","status":{"state":"idle","app":"pi"},"labels":{"orch_kind":"pi"}}]}'"'"'
  exit 0
fi
exit 0
EOF
chmod +x "$TD/herdr" "$TD/hc"
out=$(cd "$TD" && PATH="$TD:$PATH" HERDR_ENV=1 "$ORCH" transfer --once --lines 5000)
echo "$out" | grep -q "default capture: 5000 lines" && echo "$out" | grep -q "demo (w1)" && echo "$out" | grep -q "w1:p1"
outhc=$(cd "$TD" && PATH="$TD:$PATH" HC="$TD/hc" HC_TERMINAL_ID="t1" HERDR_ENV="" HERDR_PANE_ID="" "$ORCH" transfer --once)
echo "$outhc" | grep -q "appdemo (hc)" && echo "$outhc" | grep -q "t7"
! (cd "$TD" && PATH="$TD:$PATH" HERDR_ENV=1 "$ORCH" transfer --lines 0 >/dev/null 2>&1)
! (cd "$TD" && PATH="$TD:$PATH" HERDR_ENV=1 "$ORCH" transfer --lines abc >/dev/null 2>&1)
outk=$(cd "$TD" && XDG_CONFIG_HOME="$TD/cfg" PATH="$TD:$PATH" "$ORCH" transfer key)
grep -q "herdr-orchestra.board.transfer" "$TD/cfg/herdr/config.toml" && grep -q "prefix+t" "$TD/cfg/herdr/config.toml"
rm -rf "$TD"
'

check "orch transfer: AI note generation via TO agent, note textbox + right-end AI button layout" '
python3 -c "
import importlib.machinery, importlib.util, subprocess
from unittest.mock import patch
l = importlib.machinery.SourceFileLoader(\"orch_main\", \"$ROOT/bin/orch_main.py\")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(\"orch_main\", l)); l.exec_module(m)

agents = [
    {\"agent\": \"agy\", \"pane_id\": \"w1:p1\", \"workspace_id\": \"w1\", \"cwd\": \"/tmp/alpha\", \"agent_status\": \"idle\"},
    {\"agent\": \"claude\", \"pane_id\": \"w1:p2\", \"workspace_id\": \"w1\", \"cwd\": \"/tmp/alpha\", \"agent_status\": \"idle\"},
    {\"agent\": \"codex\", \"pane_id\": \"w1:p3\", \"workspace_id\": \"w1\", \"cwd\": \"/tmp/alpha\", \"agent_status\": \"working\"},
]
rows = m._transfer_build_rows(agents, src_pane=\"w1:p1\")

# AI icon appears at the right end of the Optional note textbox, and layout coords match rendered button
frame_idle = m.render_transfer(agents, rows, 2, agents[0], agents[1], \"confirm\", \"\", 2000, 100, 24, note=\"hello\")
plain_idle = [m._transfer_strip_ansi(ln) for ln in frame_idle]
lay_idle = m._transfer_ai_box_layout(100, False)
mid_row = plain_idle[lay_idle[\"row_start\"]]  # 1-indexed row_start+1 == 0-indexed row_start
assert \"✦\" in mid_row[lay_idle[\"col_start\"] - 1:lay_idle[\"col_end\"]]
assert \"✦ AI\" not in mid_row
assert \"hello\" in mid_row

# Working warning shifts the box down by 2 rows; layout stays aligned
frame_warn = m.render_transfer(agents, rows, 3, agents[0], agents[2], \"confirm\", \"\", 2000, 100, 24, note=\"edit me\")
plain_warn = [m._transfer_strip_ansi(ln) for ln in frame_warn]
lay_warn = m._transfer_ai_box_layout(100, True)
assert lay_warn[\"row_start\"] == lay_idle[\"row_start\"] + 2
assert \"✦\" in plain_warn[lay_warn[\"row_start\"]][lay_warn[\"col_start\"] - 1:lay_warn[\"col_end\"]]

# Loading state renders animated spinner and agent kind
frame_load = m.render_transfer(agents, rows, 2, agents[0], agents[1], \"confirm\", \"\", 2000, 100, 24, ai_loading=True, ai_tick=1)
joined_load = m._transfer_strip_ansi(\"\n\".join(frame_load))
assert \"Generating note with claude\" in joined_load and m.TRANSFER_SPINNER[1] in joined_load

# Long note wraps onto multiple lines inside the textbox instead of horizontally scrolling
long_note = \"Working on branch fix-auth-lineage to fix a backend gap where final answers using custom query results are saved without linked verified lineage, causing the Exploratory badge to be missing.\"
frame_wrap = m.render_transfer(agents, rows, 2, agents[0], agents[1], \"confirm\", \"\", 2000, 80, 24, note=long_note)
joined_wrap = m._transfer_strip_ansi(\"\n\".join(frame_wrap))
assert \"Working on branch\" in joined_wrap and \"badge to be missing.\" in joined_wrap
wlines, _, _ = m._transfer_wrap_note(long_note, len(long_note), 68)
assert len(wlines) >= 3
assert m._transfer_move_cursor_vert(long_note, len(long_note), 68, -1) < len(long_note)

# _transfer_clean_ai_note strips ANSI, collapses lines, and removes surrounding quotes
assert m._transfer_clean_ai_note(\"\x1b[32m\\\"Fixed auth bug.\nRun tests next.\\\"\x1b[0m\") == \"Fixed auth bug. Run tests next.\"

# _transfer_ai_cmd maps TO agent kind to one-shot CLI
with patch.object(m.shutil, \"which\", return_value=\"/usr/bin/fake\"):
    argv, stdin_t = m._transfer_ai_cmd(\"claude\", \"prompt text\")
    assert argv[0] == \"claude\" and \"-p\" in argv and stdin_t == \"prompt text\"
    argv2, stdin_t2 = m._transfer_ai_cmd(\"codex\", \"prompt text\")
    assert argv2[:2] == [\"codex\", \"exec\"] and stdin_t2 == \"prompt text\"
    argv3, stdin_t3 = m._transfer_ai_cmd(\"agy\", \"prompt text\")
    assert argv3[0] == \"agy\" and \"-p=prompt text\" in argv3 and stdin_t3 is None
try:
    m._transfer_ai_cmd(\"unknown-bot\", \"p\")
    raise AssertionError(\"should reject unknown agent\")
except RuntimeError as e:
    assert \"does not support\" in str(e)

# _transfer_generate_note reads source context and runs the selected TO agent CLI
fake_ai = subprocess.CompletedProcess([\"claude\"], 0, \"Finished login API; next add unit tests.\n\", \"\")
with patch.object(m, \"_transfer_read_context\", return_value=\"\x1b[32mworking on login API\x1b[0m\"), \
     patch.object(m.shutil, \"which\", return_value=\"/usr/bin/claude\"), \
     patch.object(m.subprocess, \"run\", return_value=fake_ai) as mrun:
    note = m._transfer_generate_note(agents[0], agents[1], 2000)
    assert note == \"Finished login API; next add unit tests.\"
    assert mrun.call_args[0][0][0] == \"claude\"
    assert \"working on login API\" in mrun.call_args[1][\"input\"]

# _transfer_ai_error skips warning/session_id noise and surfaces stderr errors on empty RC=0 stdout
assert m._transfer_ai_error(\"billing error\", \"Warning: token expiring\", \"fallback\") == \"billing error\"
assert m._transfer_ai_error(\"provider down\", \"session_id: abc\", \"fallback\") == \"provider down\"
fake_amp_err = subprocess.CompletedProcess([\"amp\"], 0, \"\", \"Error: model unsupported\n\")
with patch.object(m, \"_transfer_read_context\", return_value=\"ctx\"), \
     patch.object(m.shutil, \"which\", return_value=\"/usr/bin/amp\"), \
     patch.object(m.subprocess, \"run\", return_value=fake_amp_err):
    try:
        m._transfer_generate_note(agents[0], {\"agent\": \"amp\", \"pane_id\": \"w1:p9\"}, 2000)
        raise AssertionError(\"should raise on empty stdout with stderr error\")
    except RuntimeError as e:
        assert \"model unsupported\" in str(e)
"
'

echo; echo "passed $pass, failed $fail"
[ $fail -eq 0 ]
