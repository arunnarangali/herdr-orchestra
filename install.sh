#!/usr/bin/env bash
# herdr-orchestra installer
#
#   npx herdr-orchestra@latest                      (installs the version in the npm package)
#   npx herdr-orchestra@latest --version v4.2.0     (downloads that release from GitHub)
#   npx herdr-orchestra@latest --list
#   npx herdr-orchestra@latest --uninstall
#
# Without Node, use the script from the GitHub Release instead:
#   curl -fsSL https://github.com/arunnarangali/herdr-orchestra/releases/latest/download/install.sh | bash
#   (add `-s -- --version v4.2.0`, `-s -- --list` or `-s -- --uninstall` after `bash`)
#
# install.sh is attached to every GitHub Release with RELEASE_TAG set to that release, so the
# /releases/download/vX.Y.Z/ URL installs vX.Y.Z and /releases/latest/download/ installs the latest.
# Version choice (first match wins): --version flag > $ORCH_VERSION > ./.orch-version > the release this script came from > latest.
# From a git checkout, `bash install.sh` installs the checkout (vX.Y.Z at a release tag, vX.Y.Z-dev otherwise).
set -euo pipefail

REPO="${ORCH_REPO:-arunnarangali/herdr-orchestra}"
RELEASE_TAG=""   # stamped by .github/workflows/release.yml in the release asset
SHARE="$HOME/.local/share/herdr-orchestra"
BIN="$HOME/.local/bin"
SKILLS="$HOME/.agents/skills"
OC_CMDS=("$HOME/.config/opencode/commands" "$HOME/.config/opencode/command")
MANIFEST="$SHARE/manifest.txt"   # files installed outside $SHARE, removed by --uninstall
SETTINGS="$SHARE/settings.json"  # this machine's choices (auto-update); every installed version reads it
SHIP=(bin view skills opencode-commands claude-commands playbooks benchmark agents.default.toml models.default.toml VERSION CHANGELOG.md)

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarn:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
herdr-orchestra installer

Options:
  --version <vX.Y.Z>   install a specific version (also: ORCH_VERSION env, or a .orch-version file)
  --list               list available versions
  --current            show the installed version
  --uninstall          remove herdr-orchestra (keeps the herdr skill and your projects' .orchestrate/)
  --no-herdr-skill     don't install/refresh the official herdr skill via npx
  --auto-update        keep herdr-orchestra up to date automatically (no question asked)
  --no-auto-update     never update by itself (also: ORCH_AUTO_UPDATE=1 or 0)
  --mode <panes|subagent>  save the mode runs use (default panes); subagent also sets up Pi's coder and
                       reviewer subagents (same as: orch setup --mode subagent)
  -h, --help           this help
EOF
}

VERSION_ARG="" ACTION="install" HERDR_SKILL=1 AUTO_UPDATE="${ORCH_AUTO_UPDATE:-}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --version) VERSION_ARG="${2:?--version needs a value}"; shift 2;;
    --version=*) VERSION_ARG="${1#*=}"; shift;;
    --list) ACTION="list"; shift;;
    --current) ACTION="current"; shift;;
    --uninstall) ACTION="uninstall"; shift;;
    --no-herdr-skill) HERDR_SKILL=0; shift;;
    --auto-update) AUTO_UPDATE=1; shift;;
    --no-auto-update) AUTO_UPDATE=0; shift;;
    --mode) MODE_ARG="${2:?--mode needs panes or subagent}"; shift 2;;
    --mode=*) MODE_ARG="${1#*=}"; shift;;
    -h|--help) usage; exit 0;;
    *) die "unknown option: $1 (see --help)";;
  esac
done

norm() { local v="${1#v}"; echo "v$v"; }

list_versions() {
  if command -v git >/dev/null; then
    git ls-remote --tags --refs "https://github.com/$REPO.git" 2>/dev/null \
      | sed -E 's#.*refs/tags/##' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V
  else
    curl -fsSL "https://api.github.com/repos/$REPO/tags?per_page=100" \
      | grep -oE '"name": *"v[0-9]+\.[0-9]+\.[0-9]+"' | grep -oE 'v[0-9.]+' | sort -V
  fi
}

latest_version() {
  local v
  v=$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null \
      | grep -oE '"tag_name": *"[^"]+"' | head -1 | sed -E 's/.*"([^"]+)"$/\1/') || true
  [[ -n "$v" ]] || v=$(list_versions | tail -1)
  [[ -n "$v" ]] || die "could not find any released version of $REPO"
  echo "$v"
}

case "$ACTION" in
  list)
    say "Available versions of $REPO:"; list_versions | sed 's/^/  /'
    [[ -f "$SHARE/current/VERSION" ]] && echo "  (installed: v$(cat "$SHARE/current/VERSION"))"
    exit 0;;
  current)
    if [[ -f "$SHARE/current/VERSION" ]]; then echo "v$(cat "$SHARE/current/VERSION")"; else echo "not installed"; fi
    exit 0;;
  uninstall)
    if [[ -f "$MANIFEST" ]]; then         # everything the installer put into agents' folders
      while IFS= read -r p; do
        case "$(basename "$p")" in orch-*) rm -rf "$p";; esac
      done < "$MANIFEST"
    fi
    rm -f "$BIN/orch"
    rm -rf "$SKILLS/orch-plan" "$SKILLS/orch-run" "$SKILLS/orch-explain" "$SKILLS/orch-onboard" "$SHARE"
    for d in "${OC_CMDS[@]}"; do rm -f "$d/orch-plan.md" "$d/orch-run.md" "$d/orch-explain.md" "$d/orch-onboard.md"; done
    say "herdr-orchestra removed. (The herdr skill and your projects' .orchestrate/ folders were left alone.)"
    exit 0;;
esac

# ---------------------------------------------------------------- prerequisites
command -v python3 >/dev/null || die "python3 is required"
command -v git >/dev/null || die "git is required"
command -v herdr >/dev/null || warn "herdr not found — install it from https://herdr.dev before running a plan"

# ---------------------------------------------------------------- pick the source
copy_release() {  # copy_release <src> <dest>: older releases lack some of SHIP
  local x
  for x in "${SHIP[@]}"; do [[ -e "$1/$x" ]] && cp -r "$1/$x" "$2/"; done
  return 0
}

SELF_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SELF_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
fi

WANT="${VERSION_ARG:-${ORCH_VERSION:-}}"
if [[ -z "$WANT" && -f .orch-version ]]; then
  WANT=$(tr -d '[:space:]' < .orch-version); say "using pinned version from ./.orch-version: $WANT"
fi
[[ -n "$WANT" ]] || WANT="$RELEASE_TAG"

if [[ -z "$WANT" && -n "$SELF_DIR" && -f "$SELF_DIR/bin/orch" && -f "$SELF_DIR/VERSION" ]]; then
  SRC="$SELF_DIR"; VER="v$(cat "$SRC/VERSION")"
  TAG=$(git -C "$SRC" describe --tags --exact-match 2>/dev/null || true)
  if [[ "$TAG" == "$VER" ]]; then
    say "installing $VER from $SRC"
  elif [[ "${ORCH_PACKAGE:-}" == 1 ]]; then   # run by `npx herdr-orchestra`: the package is a release
    say "installing $VER from the npm package"
  else
    VER="$VER-dev"
    say "installing $VER from $SRC (not at a release tag — see: git tag -l 'v*')"
  fi
  DEST="$SHARE/$VER"
  rm -rf "$DEST"; mkdir -p "$DEST"
  copy_release "$SRC" "$DEST"
else
  command -v curl >/dev/null || die "curl is required to download a release (or install from a git checkout)"
  if [[ -z "$WANT" ]]; then VER=$(latest_version); else VER=$(norm "$WANT"); fi
  DEST="$SHARE/$VER"
  if [[ -f "$DEST/bin/orch" ]]; then
    say "$VER already downloaded — switching to it"
  else
    say "downloading $REPO $VER"
    TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
    curl -fsSL "https://github.com/$REPO/archive/refs/tags/$VER.tar.gz" -o "$TMP/src.tgz" \
      || die "version $VER not found. Run with --list to see available versions."
    tar -xzf "$TMP/src.tgz" -C "$TMP"
    SRC=$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -1)
    [[ -f "$SRC/bin/orch" ]] || die "$VER does not look like a herdr-orchestra release"
    mkdir -p "$DEST"
    copy_release "$SRC" "$DEST"
  fi
fi

# ---------------------------------------------------------------- activate
chmod +x "$DEST/bin/orch"
ln -sfn "$DEST" "$SHARE/current"
mkdir -p "$BIN"
ln -sfn "$SHARE/current/bin/orch" "$BIN/orch"

CUR="$SHARE/current"
touch "$MANIFEST"
record() { grep -qxF "$1" "$MANIFEST" || echo "$1" >> "$MANIFEST"; }
install_skills() {  # install_skills <skills dir>
  local s
  for s in orch-plan orch-run orch-explain orch-onboard; do
    rm -rf "${1:?}/$s"; mkdir -p "$1/$s"
    cp "$CUR/skills/$s/SKILL.md" "$1/$s/SKILL.md"; record "$1/$s"
  done
}
install_commands() {  # install_commands <commands dir> <claude-commands|opencode-commands>
  local f
  [[ -d "$CUR/$2" ]] || return 0
  mkdir -p "$1"
  for f in "$CUR/$2/"orch-*.md; do cp "$f" "$1/"; record "$1/$(basename "$f")"; done
}

# skills + slash commands for the shared dirs and every installed agent — one implementation, in orch
echo
if ! "$CUR/bin/orch" agents sync; then
  # Python < 3.11 (no agent registry): fall back to the shared dirs only, as in 4.2
  warn "per-agent skills skipped (orch agents sync failed — Python >= 3.11 needed for the agent registry)"
  install_skills "$SKILLS"                               # ~/.agents/skills: Amp, OpenCode and Codex read it
  install_commands "${OC_CMDS[0]}" opencode-commands     # one folder only: OpenCode reads both, two = listed twice
  rm -f "${OC_CMDS[1]}/orch-plan.md" "${OC_CMDS[1]}/orch-run.md" "${OC_CMDS[1]}/orch-explain.md" "${OC_CMDS[1]}/orch-onboard.md"
fi
# the board popup plugin: a link made by an older version points at that version's folder; move it to `current`
if ! REFRESH_OUT=$(ORCH_SHARE="$SHARE" "$CUR/bin/orch" view plugin refresh 2>&1); then
  REFRESH_ERR=$(printf '%s\n' "$REFRESH_OUT" | grep -m1 '^WARN ' || printf '%s\n' "$REFRESH_OUT" | head -n1)
  warn "could not refresh the herdr board plugin (${REFRESH_ERR:-unknown error}); it will auto-refresh next time orch runs inside herdr, or run: orch view plugin refresh"
fi

# clean up files from pre-repo kit versions
rm -f "$HOME/.opencode/commands/orchestrate.md" "$HOME/.config/opencode/orch/orch-wait.sh" "$BIN/orch-wait.sh" 2>/dev/null || true

if [[ $HERDR_SKILL -eq 1 ]]; then
  if command -v npx >/dev/null; then
    # stdin from /dev/null: under `curl | bash` stdin is the script itself, and npx would
    # otherwise swallow the rest of it (or feed it to an interactive prompt). The second -y
    # is for `skills add` (skip its confirmation prompts); the first is for npx.
    SKILL_LOG=$(mktemp "${TMPDIR:-/tmp}/herdr-skill.XXXXXX")
    if npx -y skills add herdrdev/herdr --skill herdr -g -y </dev/null >"$SKILL_LOG" 2>&1; then
      say "herdr skill installed/refreshed"
      rm -f "$SKILL_LOG"
    else
      rc=$?
      warn "could not install the herdr skill via npx (exit $rc). Last lines of its output:"
      tail -n 15 "$SKILL_LOG" | sed 's/\x1b\[[0-9;?]*[A-Za-z]//g; s/^/    /' >&2
      warn "full log: $SKILL_LOG — retry with: npx -y skills add herdrdev/herdr --skill herdr -g -y"
    fi
  else
    warn "npx not found — install Node, then: npx skills add herdrdev/herdr --skill herdr -g -y"
  fi
fi

# ---------------------------------------------------------------- auto-update: asked once, the answer is kept
setting() {  # setting get <key> | setting set <key> <true|false>
  python3 - "$SETTINGS" "$@" <<'PYEOF'
import json, os, sys
path, op, key = sys.argv[1:4]
try:
    data = json.load(open(path))
    if not isinstance(data, dict):
        data = {}
except (OSError, ValueError):
    data = {}
if op == "get":
    v = data.get(key)
    print("" if v is None else ("1" if v else "0"))
else:
    data[key] = sys.argv[4] == "true"
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)
PYEOF
}
case "$AUTO_UPDATE" in
  1|on|true|yes) setting set auto_update true;;
  0|off|false|no) setting set auto_update false;;
  *)
    if [[ -z "$(setting get auto_update)" ]]; then      # never answered on this machine (a new or an older install)
      TTY="${ORCH_TTY:-}"                              # under `curl | bash` stdin is this script: ask the terminal
      if [[ -z "$TTY" ]]; then
        if [[ -t 0 ]]; then TTY=/dev/stdin; elif { : < /dev/tty; } 2>/dev/null; then TTY=/dev/tty; fi
      fi
      ans=""
      if [[ -n "$TTY" ]]; then
        {
          printf '\033[1;32m==>\033[0m Keep herdr-orchestra up to date automatically? [Y/n]\n'
          printf '    (orch installs new versions by itself, never during a run. Change it later: orch config auto-update off)\n    > '
        } >&2
        IFS= read -r ans < "$TTY" 2>/dev/null || true
      fi
      case "$ans" in n|N|no|No|NO) setting set auto_update false;; *) setting set auto_update true;; esac
    fi;;
esac
if [[ "$(setting get auto_update)" == 1 ]]; then
  say "auto-update: on (turn it off with: orch config auto-update off)"
else
  say "auto-update: off (turn it on with: orch config auto-update on; update by hand with: orch update)"
fi

case ":$PATH:" in *":$BIN:"*) ;; *) warn "$BIN is not on your PATH — add: export PATH=\"\$HOME/.local/bin:\$PATH\"";; esac

if [[ -n "${MODE_ARG:-}" ]]; then
  "$BIN/orch" setup --mode "$MODE_ARG" || warn "orch setup --mode $MODE_ARG did not finish — run it again after fixing what it says"
fi

say "herdr-orchestra $VER is active"
cat <<'MSG'

  Any agent   Run `orch lead plan` and follow it. Feature: <feature>
  Run         orch autopilot        (or ask the lead: /orch-run, or "Run `orch lead run` and follow it")
  Agents      orch agents           New agent installed later?  orch agents sync
  Status      orch status           Version  orch version
  Update      orch update           Auto-update  orch config auto-update on|off

  Restart running agents (or start a new thread) so they pick up the new skills and commands.
MSG
