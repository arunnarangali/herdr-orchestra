#!/usr/bin/env bash
# Fake worker for tests: parses the one-line prompt orch sends and acts out a scripted scenario.
agent=$1; dir=$2; prompt=$3; FH=${FH:?}
cd "$dir" || exit 1
if [[ $prompt == orch:* ]]; then                        # the lead being woken by the event manager
  echo "$prompt" >> "$FH/lead-wakes.log"
  [ -f "$FH/lead-deaf" ] && { echo idle > "$FH/$agent.status"; exit 0; }
  # the wake-up that never became a turn: the first prompt is lost in the pane, later ones arrive
  [ -f "$FH/lead-deaf-once" ] && { rm "$FH/lead-deaf-once"; echo idle > "$FH/$agent.status"; exit 0; }
  sleep 1      # the lead answers after a second: the lead-wait checks need a wait of at least 1 s
  out=$(ORCH_NO_AUTOSTART=1 "$ORCH_BIN" events 2>&1); printf '%s\n' "$out" >> "$FH/lead-events.log"
  # a scripted lead: answer a coder's question with what the developer said, dispatch what is ready
  for tid in $(grep -oE '^#[0-9]+ PAUSED M[0-9]+' <<<"$out" | grep -oE 'M[0-9]+'); do
    # shellcheck disable=SC2046  # no --defer at all when there is no lead-defer file
    [ -f "$FH/lead-answer" ] && ORCH_NO_AUTOSTART=1 "$ORCH_BIN" answer "$tid" $([ -f "$FH/lead-defer" ] && echo --defer "$(cat "$FH/lead-defer")") "$(cat "$FH/lead-answer")" >> "$FH/lead-events.log" 2>&1
  done
  # a held milestone the lead may approve: it read the change and approves it with its reason (lead-approve file)
  for tid in $(grep -E '^#[0-9]+ HELD M[0-9]+ .*the lead may approve' <<<"$out" | grep -oE 'HELD M[0-9]+' | grep -oE 'M[0-9]+'); do
    [ -f "$FH/lead-approve" ] && ORCH_NO_AUTOSTART=1 "$ORCH_BIN" approve "$tid" --lead "$(cat "$FH/lead-approve")" >> "$FH/lead-events.log" 2>&1
  done
  ready=$(grep -oE 'orch dispatch M[0-9]+$' <<<"$out" | grep -oE 'M[0-9]+' | sort -u | tr '\n' ' ')
  # shellcheck disable=SC2086
  [ -n "$ready" ] && ORCH_NO_AUTOSTART=1 "$ORCH_BIN" dispatch $ready >> "$FH/lead-events.log" 2>&1
  grep -q "ALL_DONE" <<<"$out" && printf '\n## Manual verification checklist\n- [ ] check totals by hand\n- [ ] open /totals on a phone -> the table\n  fits the screen\n' >> .orchestrate/summary.md
  echo idle > "$FH/$agent.status"; exit 0
fi
if [[ $prompt == /compact* ]]; then                    # orch compacts its chat between milestones
  echo "$prompt" >> "$FH/$agent.compacts"; echo "$agent $prompt" >> "$FH/compacts.log"
  sleep "$(cat "$FH/compact-secs" 2>/dev/null || echo 0.5)"; echo idle > "$FH/$agent.status"; exit 0
fi
if [[ $prompt == STOP:* ]]; then                        # orch told it to stop: it answers and goes idle,
  echo "$prompt" >> "$FH/$agent.stops"                  # unless it is still busy with its step (agy queues the note)
  [ -f "$FH/$agent.ignores-esc" ] && { echo working > "$FH/$agent.status"; exit 0; }
  sleep 0.5; echo idle > "$FH/$agent.status"; exit 0
fi
file=$(grep -oE '(\.orch-task|\.orchestrate/review)/M[0-9]+/[a-z0-9-]+\.md' <<<"$prompt" | head -1)
report=$(grep -oE '\.orch-task/M[0-9]+/report-[0-9]+\.md' <<<"$prompt" | head -1)
result=$(grep -oE '\.orch-task/M[0-9]+/result-[0-9]+\.json' <<<"$prompt" | head -1)
done_=$(grep -oE '\.orch-task/M[0-9]+/done-[0-9]+' <<<"$prompt" | head -1)
tid=$(grep -oE 'M[0-9]+' <<<"$file" | head -1); base=$(basename "$file")
sleep 0.5
# its own session log, the way Claude Code writes one: orch's prompt, then a reply with token counts (written twice,
# as Claude Code does) -- orch reads the tokens from here (ORCH_TOKEN_HOME keeps the developer's real logs out)
if [ -n "${ORCH_TOKEN_HOME:-}" ] && [ -n "$file" ]; then
  python3 - "$ORCH_TOKEN_HOME/claude/projects/sim" "$agent" "$prompt" <<'PY'
import datetime, json, os, sys, time
d, agent, prompt = sys.argv[1:4]
os.makedirs(d, exist_ok=True)
ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
m = {"id": f"msg_{time.time_ns()}", "role": "assistant",
     "usage": {"input_tokens": 100, "cache_read_input_tokens": 2000, "cache_creation_input_tokens": 0, "output_tokens": 300}}
with open(os.path.join(d, agent + ".jsonl"), "a") as f:
    f.write(json.dumps({"type": "user", "timestamp": ts, "message": {"role": "user", "content": prompt}}) + "\n")
    for _ in range(2):
        f.write(json.dumps({"type": "assistant", "requestId": "req1", "timestamp": ts, "message": m}) + "\n")
PY
fi
# finish "<report text>" [result json]: the report, the result file (derived from the report unless given), the done file
finish(){
  [ -n "$report" ] && printf '%s\n' "$1" > "$report"
  if [ -n "$result" ] && [ ! -f "$FH/noresult" ]; then
    if [ -n "${2:-}" ]; then printf '%s\n' "$2" > "$result"
    else python3 - "$1" "$result" <<'PY'
import json, sys
text, out = sys.argv[1], sys.argv[2]
q = [l.split(":", 1)[1].strip() for l in text.splitlines() if l.upper().startswith("QUESTION:")]
c = [l.split(":", 1)[1].strip() for l in text.splitlines() if l.upper().startswith("COMMIT:")]
json.dump({"status": "question" if q else "done", "commit": c[-1] if c else "", "files_changed": [],
           "check": {"ran": True, "passed": True}, "criteria": [], "questions": q}, open(out, "w"))
PY
    fi
  fi
  [ -n "$done_" ] && touch "$done_"; echo idle > "$FH/$agent.status"; }
if [[ $file == .orchestrate/review/* ]]; then           # reviewer
  [ -f "$FH/slow-review" ] && sleep 4
  k=$(grep -oE 'review-task-[0-9]+' <<<"$base" | grep -oE '[0-9]+')
  out=.orchestrate/review/$tid/review-$k
  if [ "$tid" = M23 ]; then     # two questions: one spec and one rules finding, both suggestions (nothing blocks)
    echo '{"verdict":"approve","criteria":[{"id":"AC1","met":true,"note":"dd.txt"}],"findings":[{"severity":"suggestion","axis":"spec","file":"dd.txt","line":1,"problem":"no test for a zero discount","why":"edge case"},{"severity":"suggestion","axis":"rules","rule":"ADR 0001: money is whole paise","file":"dd.txt","line":1,"problem":"discount kept as a decimal","why":"rounding"}]}' > $out.json
  elif [ "$tid" = M21 ]; then     # the deferred criterion is not met, as agreed: not a blocker
    echo '{"verdict":"approve","criteria":[{"id":"AC1","met":true,"note":"w.txt"},{"id":"AC2","met":false,"note":"deferred: no API"}],"findings":[]}' > $out.json
  elif [ "$tid" = M2 ] && [ "$k" = 1 ]; then
    if [ -f "$FH/review-md" ]; then echo "BLOCKER: b.txt must say validated" > $out.md; echo "SUGGESTION: add docs" >> $out.md
    else echo '{"verdict":"changes","criteria":[],"findings":[{"severity":"blocker","file":"b.txt","line":1,"problem":"b.txt must say validated","why":"AC1"},{"severity":"suggestion","file":"b.txt","line":1,"problem":"add docs","why":"readers"}]}' > $out.json; fi
  elif [ "$tid" = M94 ]; then    # a guard: another reviewer's words (BLOCKING ... FIX FIRST, NIT ... MERGE), in markdown
    if grep -q "^GUARD: .*broken: test_delete passes; guard commented out: test_delete fails" .orchestrate/review/M94/review-task-$k.md
    then printf 'NIT: g.txt:1 name the test after the rule\nMERGE\n' > $out.md
    else printf -- '- **BLOCKING** g.txt:1 — no proof the guard fails when it is broken\n\nFIX FIRST\n' > $out.md; fi
  elif [ -f "$FH/review-md" ]; then echo "NO FINDINGS" > $out.md
  else                          # approve, answering every acceptance criterion, as the review task asks
    python3 -c 'import json,sys
try: ids = [c["id"] for c in json.load(open(sys.argv[1]))["acceptance_criteria"]]
except (OSError, ValueError, KeyError): ids = []
print(json.dumps({"verdict": "approve", "criteria": [{"id": i, "met": True} for i in ids], "findings": []}))' \
      .orchestrate/review/$tid/task.json > $out.json; fi
  touch .orchestrate/review/$tid/done-$k; echo idle > "$FH/$agent.status"; exit 0
fi
# scenario hook: rate limit once for this agent+task
if [ -f "$FH/ratelimit-$agent-$tid" ]; then rm "$FH/ratelimit-$agent-$tid"; echo "partial" > partial-$tid.txt
  echo "Error: You've hit your usage limit. Try again in 3h." > "$FH/$agent.pane"; echo idle > "$FH/$agent.status"; exit 0; fi
case "$tid:$base" in
  M1:task.md) echo "M1 line" > shared.txt; echo a > a.txt; finish "built model
COMMIT: feat(model): add the category model";;
  M2:task.md) echo "M2 line" > shared.txt; echo b > b.txt; finish "built endpoint
COMMIT: feat(api): add the categories endpoint";;
  M2:review-fix-*) echo "b validated" > b.txt; finish "fixed blocker";;
  M2:fix-*) echo "b validated" > b.txt; finish "fixed the check and the blocker";;
  M2:conflict-*) git merge --no-commit "$(grep -oE 'git merge --no-commit [^`]+' "$file" | head -1 | cut -d' ' -f4)" >/dev/null 2>&1
                  printf 'M1 line\nM2 line\n' > shared.txt; git add shared.txt; finish "resolved";;
  M3:task.md) grep -q "M1 line" shared.txt && grep -q validated b.txt && echo deps-ok > c.txt; touch broken.txt; finish "built ui";;
  M3:fix-1.md) rm -f broken.txt; finish "fixed";;
  M4:task.md) if grep -q "INR only" .orch-task/M4/task.md; then echo d > d.txt; finish "built totals in INR"; else finish "QUESTION: which currency should totals use, INR or multi?"; fi;;
  M5:task.md) echo e > e.txt; finish "built e";;
  M6:task.md) echo g > g.txt; finish "built g";;
  M9:*) echo idle > "$FH/$agent.status";;
  M97:task.md) if [ ! -f "$FH/m97-once" ]; then touch "$FH/m97-once"
                 echo "Waiting for background task task-382 and scheduled a 90s timer." > "$FH/$agent.pane"
                 echo idle > "$FH/$agent.status"
                 (sleep 7; echo working > "$FH/$agent.status"; echo bg > bg.txt; finish "built after bg wait") & exit 0; fi;;
  M7:task.md) if [ ! -f "$FH/m7-once" ]; then touch "$FH/m7-once" "$FH/$agent.gone"; echo idle > "$FH/$agent.status"
                (sleep 3; rm -f "$FH/$agent.gone") & exit 0; fi
              echo h > h.txt; finish "built h";;
  M10:task.md) echo boom > boom.txt; finish "built boom";;
  # herdr restarts: every coder vanishes at once, then comes back
  M19:task.md) if [ ! -f "$FH/m19-once" ]; then touch "$FH/m19-once" "$FH/claude-1.gone" "$FH/codex-1.gone"
                 echo idle > "$FH/$agent.status"; (sleep 4; rm -f "$FH/claude-1.gone" "$FH/codex-1.gone") & exit 0; fi
               echo s > s.txt; finish "built s";;
  # runs until `orch stop`
  M20:task.md) sleep 60; finish "built late";;
  M8:task.md) echo blocked > "$FH/$agent.status"; sleep 6; echo f > f.txt; finish "done after approval";;
  # dependency files: M11 changes the lockfile, M12 (after M11) must get a fresh setup, M13 sets a coder up early
  M11:task.md) echo '{"lockfileVersion": 3}' > package-lock.json; finish "added a dependency
COMMIT: build: add a dependency";;
  M12:task.md) echo l > l.txt; finish "built l";;
  M13:task.md) echo m > m.txt; finish "built m";;
  # an invalid result file first, a valid one after the result-fix prompt
  M14:task.md) echo n > n.txt; finish "built n" '{"status": "finished", "commit": 7}';;
  M14:result-fix-*) finish "rewrote the result";;
  # leaves its Likely files (scope check), then undoes it on the scope fix
  M15:task.md) echo o > o.txt; echo stray > stray.txt; finish "built o";;
  M15:scope-fix-*) rm -f stray.txt; finish "removed the stray file";;
  # adds a migration file: held, and the lead may approve it
  M26:task.md) mkdir -p migrations; echo "ALTER TABLE users ADD COLUMN deleted_at timestamp NULL;" > migrations/0001_add_col.sql; finish "added the migration";;
  # deletes a tracked file: held for approval
  M16:task.md) git rm -q -f shared.txt; finish "removed shared.txt";;
  # says one acceptance criterion is not met, then meets it
  M17:task.md) echo p > p.txt; finish "built p" '{"status":"done","commit":"feat: p","criteria":[{"id":"AC1","met":false,"evidence":"no test yet"}]}';;
  # too hard for the small model: its checks keep failing until a stronger coder takes it over
  M18:task.md) echo r > r.txt; if [ "$agent" = codex-1 ]; then touch broken.txt; else rm -f broken.txt; fi; finish "built r";;
  M18:fix-*) finish "tried again";;
  M17:criteria-fix-*) echo t > p.test; finish "added the test" '{"status":"done","commit":"feat: p","criteria":[{"id":"AC1","met":true,"evidence":"p.test"}]}';;
  # an outside API is missing: asks first; once AC2 is deferred, builds the rest and reports AC2 honestly as not met
  M21:task.md) if grep -q "AC2: .*DEFERRED by the developer" .orch-task/M21/task.md; then echo w > w.txt
                 finish "built the watch screen" '{"status":"done","commit":"feat: watch","criteria":[{"id":"AC1","met":true,"evidence":"w.txt"},{"id":"AC2","met":false,"evidence":"the watch API does not exist"}]}'
               else finish "QUESTION: AC2 needs a watch API that does not exist. Build the rest and defer AC2?"; fi;;
  M21:criteria-fix-*) finish "still no API" '{"status":"done","commit":"feat: watch","criteria":[{"id":"AC1","met":true},{"id":"AC2","met":false}]}';;
  # without a deferral the same honest result goes back for fix rounds
  M22:task.md|M22:criteria-fix-*) echo v > v.txt; finish "no API" '{"status":"done","commit":"feat: v","criteria":[{"id":"AC1","met":false,"evidence":"no API"}]}';;
  # house rules and two-question review; a hard-to-undo milestone with its proof, and one that builds on it
  M23:task.md) echo dd > dd.txt; finish "built the discount
COMMIT: feat: discount";;
  M24:task.md) echo col > col.txt; finish "added the discount column
PROOF: migration ran on a copy: 2M rows in 14s, no lock
COMMIT: feat(db): add the discount column";;
  M25:task.md) echo badge > badge.txt; finish "built the badge";;
  # a guard: no proof at first; the reviewer sends it back, the fix round proves it (pass, fail, pass)
  M94:task.md) echo guard > g.txt; finish "only admins delete orders
COMMIT: feat: only admins delete orders";;
  M94:review-fix-*) echo "guard tested" > g.txt; finish "proved the guard
PROOF: test_delete passes; guard commented out: test_delete fails (403 expected, got 200); guard back: passes
COMMIT: feat: only admins delete orders";;
  # small work on small models: two small milestones, one small coder and one dearer one
  M95:task.md|M96:task.md) echo "$tid" > "$tid.txt"; finish "built $tid
COMMIT: feat: $tid";;
  *) finish "nothing to do for $tid:$base";;
esac
