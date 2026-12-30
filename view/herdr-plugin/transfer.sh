#!/bin/sh
# The popup's program: `orch transfer`. Closes with q or when a transfer completes.
log="${ORCH_SHARE:-$HOME/.local/share/herdr-orchestra}/transfer-error.log"
hold() {
  printf '%s\n' "$@"
  mkdir -p "$(dirname "$log")" 2>/dev/null
  { date '+%Y-%m-%d %H:%M:%S'; echo "folder: $(pwd)"; printf '%s\n' "$@"; } > "$log" 2>/dev/null
  printf '\nSaved in %s. Press any key to close.' "$log"
  if [ -t 0 ]; then
    old=$(stty -g 2>/dev/null); stty -icanon -echo 2>/dev/null
    dd bs=1 count=1 >/dev/null 2>&1
    [ -n "$old" ] && stty "$old" 2>/dev/null
  else
    sleep "${ORCH_TRANSFER_HOLD_S:-30}"
  fi
  exit 1
}
orch=$(command -v orch || echo "$HOME/.local/bin/orch")
[ -x "$orch" ] || hold "orch not found on PATH — install herdr-orchestra (npx herdr-orchestra@latest)"
{ [ -t 0 ] && [ -t 1 ]; } || hold "The popup has no terminal to draw in (stdin or stdout is not a terminal)."
err=$(mktemp 2>/dev/null || echo "/tmp/orch-transfer.$$")
"$orch" transfer 2>"$err"; code=$?
msg=$(tail -n 25 "$err" 2>/dev/null); rm -f "$err"
[ "$code" -eq 0 ] && exit 0
hold "orch transfer stopped (exit $code):" "" "${msg:-no error text}"
