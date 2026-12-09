#!/usr/bin/env bash
# Opt-in cost-and-quality benchmark with REAL agents (see tests/live/README.md). Not run in CI: it needs herdr and
# signed-in agents, and it spends their credits (4 small milestones per run).
#   bash tests/live/bench.sh <coder kind>[:model] [reviewer kind[:model]] [--note "what changed"]
# e.g.  bash tests/live/bench.sh claude:haiku codex --note "before PR 4"
set -uo pipefail
export ORCH_SENTINEL_REPORTS=${ORCH_SENTINEL_REPORTS:-off}   # a benchmark never files real issues on GitHub
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
ORCH="$ROOT/bin/orch"; BENCH="$ROOT/tests/live/bench"; HERDR_BIN=${HERDR:-herdr}
usage="usage: tests/live/bench.sh <coder kind>[:model] [reviewer kind[:model]] [--note \"what changed\"]"
note=""; pos=()
while [ $# -gt 0 ]; do
  case $1 in
    --note) note=${2:?$usage}; shift;;
    -h|--help) echo "$usage"; exit 0;;
    *) pos+=("$1");;
  esac; shift
done
coder=${pos[0]:?$usage}; reviewer=${pos[1]:-}
kind(){ echo "${1%%:*}"; }
model(){ [[ $1 == *:* ]] && echo "${1#*:}"; }
member(){ local m; m=$(model "$1"); echo "$2 ($(kind "$1")${m:+: $m})"; }
launch(){ local m; m=$(model "$1"); "$ORCH" agents launch "$(kind "$1")" ${m:+--model "$m"} "${@:2}"; }

command -v "$HERDR_BIN" >/dev/null || { echo "herdr is not on PATH (set HERDR=/path/to/herdr)"; exit 2; }
"$ORCH" doctor "$(kind "$coder")" ${reviewer:+"$(kind "$reviewer")"} || { echo "orch doctor found a problem: fix it first"; exit 2; }

APP=$(mktemp -d "${TMPDIR:-/tmp}/orch-bench-XXXXXX")/app; mkdir -p "$APP"; cd "$APP" || exit 2
cp "$BENCH"/seed/* .        # the hidden tests and the reference answers stay in the orch repo, out of the coder's reach
git init -q -b main && git config user.email bench@example.com && git config user.name bench
git add . && git commit -qm "init" && mkdir .orchestrate
rev_line="none (developer: benchmark without a reviewer)"; review=no
[ -n "$reviewer" ] && { rev_line=$(member "$reviewer" bench-reviewer); review=yes; }
sed -e "s|__WORKERS__|$(member "$coder" bench-coder)|" -e "s|__REVIEWER__|$rev_line|" -e "s|__REVIEW__|$review|" \
  "$BENCH/plan.md" > .orchestrate/plan.md

echo
echo "Start the agent(s) in Herdr panes whose folder is: $APP"
echo "  coder:    $(launch "$coder")      then name it:  herdr agent rename <its pane> bench-coder"
[ -n "$reviewer" ] && echo "  reviewer: $(launch "$reviewer" --role reviewer)      then name it:  herdr agent rename <its pane> bench-reviewer"
echo "Waiting up to 10 minutes for herdr to see them…"
for _ in $(seq 120); do
  "$HERDR_BIN" agent get bench-coder >/dev/null 2>&1 && { [ -z "$reviewer" ] || "$HERDR_BIN" agent get bench-reviewer >/dev/null 2>&1; } && break
  sleep 5
done
"$HERDR_BIN" agent get bench-coder >/dev/null 2>&1 || { echo "herdr never saw bench-coder — giving up"; exit 2; }

start=$(date +%s)
"$ORCH" autopilot; code=$?
secs=$(( $(date +%s) - start ))
echo "autopilot ended with exit $code after ${secs}s; waiting for the agents to write their token logs…"
sleep $(( ${ORCH_TOKEN_GRACE_S:-20} + 5 ))
"$ORCH" report --json > "$APP/../report.json" 2>/dev/null || echo "orch report --json failed: tokens and rounds show as ?"
python3 "$BENCH/score.py" --repo "$APP" --ref feature/bench --report "$APP/../report.json" \
  --coder "$coder" --reviewer "$reviewer" --secs "$secs" --version "$("$ORCH" version | awk '{print $2}')" \
  --note "$note" --md "$ROOT/tests/live/bench-results.md" --jsonl "$ROOT/tests/live/bench-results.jsonl"
res=$?
echo; echo "Recorded in tests/live/bench-results.md (details: bench-results.jsonl). The run's repo is $APP"
exit $res
