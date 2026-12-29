#!/usr/bin/env python3
"""orch — deterministic state + scheduler for a Herdr multi-agent team.

The LEAD agent (any agent kind; see `orch lead plan`) calls these subcommands; the bookkeeping
(dependencies, who is free, sentinels, worktrees, merges) lives here so the
lead model never has to track it in its head.

State:   <main-repo>/.orchestrate/state.json
Plan:    <main-repo>/.orchestrate/plan.md   (human-editable, see orch-plan skill)

Task status flow (every change goes through move(), which checks TRANSITIONS)
  pending -> coding -> verifying -> [awaiting-review -> reviewing -> reviewed] -> committed -> merged
  side states: needs-answer, paused, failed, conflict, needs-fix, held (waiting for `orch approve`, from the developer or, for some reasons, the lead), skipped
Also: .orchestrate/events.jsonl (one line per transition), driver.lock (held by autopilot while it drives).
"""
import atexit, contextlib, fcntl, fnmatch, hashlib, json, math, os, posixpath, re, shlex, shutil, signal, socket, subprocess, sys, tempfile, textwrap, threading, time
from pathlib import Path

HERDR = os.environ.get("HERDR", "herdr")
HC = os.environ.get("HC", "hc")
HERDR_APP = os.environ.get("HERDR_APP", "herdr-app")


def backend():
    """Which backend orch talks to: 'hc' (herdr-core / Herdr Desktop) or 'herdr' (classic multiplexer)."""
    b = os.environ.get("ORCH_BACKEND", "").strip().lower()
    if b in ("hc", "herdr"):
        return b
    if os.environ.get("HC_TERMINAL_ID") and not os.environ.get("HERDR_PANE_ID"):
        return "hc"
    return "herdr"


def _use_hc():
    return backend() == "hc"


def _hc_tid(data):
    """Extract a terminal address (`t7`, etc.) from real `hc` JSON output (`address` per OpenRPC schema)."""
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("address"), str) and data["address"]:
        return data["address"]
    t = data.get("terminal")
    if isinstance(t, dict) and isinstance(t.get("address"), str) and t["address"]:
        return t["address"]
    return None


def _hc_shell_only(data):
    """True when `hc get --json` describes a finished/exited terminal rather than a live agent."""
    if not isinstance(data, dict):
        return False
    if data.get("exit_code") is not None:
        return True
    return str(data.get("state") or "").lower() in ("finished", "exited", "dead")


def _hc_status(data):
    """Extract the lowercased agent status word from `hc get --json` (`status.state` per OpenRPC schema).
    Returns '' when `status` is null (do not confuse `Terminal.state == 'live'` with an agent status)."""
    if not isinstance(data, dict):
        return ""
    st_obj = data.get("status")
    if isinstance(st_obj, dict) and isinstance(st_obj.get("state"), str):
        return st_obj["state"].lower()
    if isinstance(st_obj, str):
        return st_obj.lower()
    return ""


def _hc_kind(data):
    """Best-effort agent kind from real `hc` Terminal fields (`labels.orch_kind`, `status.app`, `template`,
    `foreground.name`, `argv[0]`)."""
    if not isinstance(data, dict):
        return None
    labels = data.get("labels")
    if isinstance(labels, dict) and isinstance(labels.get("orch_kind"), str) and labels["orch_kind"]:
        return labels["orch_kind"].lower()
    st_obj = data.get("status")
    if isinstance(st_obj, dict) and isinstance(st_obj.get("app"), str) and st_obj["app"]:
        return st_obj["app"].lower()
    if isinstance(data.get("template"), str) and data["template"]:
        return data["template"].lower()
    fg = data.get("foreground")
    if isinstance(fg, dict) and isinstance(fg.get("name"), str) and fg["name"]:
        fn = fg["name"].lower()
        if fn not in ("sh", "bash", "zsh", "fish", "dash"):
            return fn
    argv = data.get("argv")
    if isinstance(argv, list) and argv and isinstance(argv[0], str) and argv[0]:
        return os.path.basename(argv[0]).lower()
    return None


def _hc_target(name):
    """Resolve an `hc` agent or lead name to its terminal address (checks `hc get`, then `orch_lead`/`orch_name`
    labels via `hc ls --json`). Returns `(address_or_name, data_or_None)`."""
    ok, data, _ = _herdr_json([HC, "get", "--json", name])
    if ok and isinstance(data, dict):
        return _hc_tid(data) or name, data
    for lbl in (f"orch_lead={name}", f"orch_name={name}"):
        ok, ldata, _ = _herdr_json([HC, "ls", "--json", "--label", lbl])
        if ok and isinstance(ldata, dict):
            for t in ldata.get("terminals") or []:
                if isinstance(t, dict) and not _hc_shell_only(t):
                    tid = _hc_tid(t)
                    if tid:
                        return tid, t
    return None, None


def _herdr_app_ok():
    """True when a Herdr Desktop window (`herdr-app`) is open and answering `herdr-app ls`."""
    try:
        r = subprocess.run([HERDR_APP, "ls"], text=True, capture_output=True, timeout=min(5, HERDR_TIMEOUT_S))
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _herdr_app_do(command, **kwargs):
    """Run `herdr-app do <command> <json>`; returns (ok, parsed JSON or None, text)."""
    args = [HERDR_APP, "do", command]
    if kwargs:
        args.append(json.dumps(kwargs))
    return _herdr_json(args)


def _agent_read_text(agent, lines=40):
    """Read the last `lines` from an agent's terminal via `hc read` or `herdr agent read`."""
    if _use_hc():
        target, _ = _hc_target(agent)
        cmd = [HC, "read", "--lines", str(lines), target or agent]
    else:
        cmd = [HERDR, "agent", "read", agent, "--source", "recent-unwrapped", "--lines", str(lines)]
    try:
        r = subprocess.run(cmd, text=True, capture_output=True, timeout=HERDR_TIMEOUT_S)
        return (r.stdout + r.stderr) if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""
CODER_BUDGET_MIN = int(os.environ.get("ORCH_CODER_BUDGET_MIN", "45"))
REVIEW_BUDGET_MIN = int(os.environ.get("ORCH_REVIEW_BUDGET_MIN", "15"))
IDLE_GRACE_S = int(os.environ.get("ORCH_IDLE_GRACE_S", "120"))
IDLE_SETTLE_S = int(os.environ.get("ORCH_IDLE_SETTLE_S", str(min(15, IDLE_GRACE_S))))
BG_WAIT_MAX_S = int(os.environ.get("ORCH_BG_WAIT_MAX_S", "600"))
POLL_STEP_S = float(os.environ.get("ORCH_POLL_STEP_S", "10"))
HERDR_TIMEOUT_S = int(os.environ.get("ORCH_HERDR_TIMEOUT_S", "30"))
SEND_RETRY_S = int(os.environ.get("ORCH_SEND_RETRY_S", "120"))      # bench an agent we could not prompt
GONE_COOLDOWN_MIN = int(os.environ.get("ORCH_GONE_COOLDOWN_MIN", "10"))  # ends early once herdr sees it again
CONFIRM_S = int(os.environ.get("ORCH_CONFIRM_S", "30"))           # a prompt not confirmed by then is re-sent
MAX_LOST = int(os.environ.get("ORCH_MAX_LOST", "4"))               # lost attempts (unreachable, gone, rate limit)
UNREACHABLE_AFTER = int(os.environ.get("ORCH_UNREACHABLE_AFTER", "3"))   # failed prompts in a row before a long bench
UNREACHABLE_MIN = int(os.environ.get("ORCH_UNREACHABLE_MIN", "30"))
LEAD_REWAKE_S = int(os.environ.get("ORCH_LEAD_REWAKE_S", "300"))     # longest wait before a wake-up is sent again
LEAD_CONFIRM_S = int(os.environ.get("ORCH_LEAD_CONFIRM_S", "30"))    # a wake-up the lead did not pick up is sent again after this (doubling)
LEAD_SETTLE_S = int(os.environ.get("ORCH_LEAD_SETTLE_S", "300"))     # at ALL_DONE, stay up this long for the lead to pick up its events
LEAD_MAX_WAKES = int(os.environ.get("ORCH_LEAD_MAX_WAKES", "3"))     # ...this many times, then tell the developer
LEAD_WAIT_S = int(os.environ.get("ORCH_LEAD_WAIT_MIN", "15")) * 60   # ready work the lead never dispatched starts by itself
LEAD_IDLE_MAX_S = int(os.environ.get("ORCH_LEAD_IDLE_MAX_MIN", "720")) * 60   # give up waiting for answers after this
DOWN_MIN_S = int(os.environ.get("ORCH_DOWN_MIN_S", "120"))   # the event manager silent for longer than this was down
STOP_WAIT_S = float(os.environ.get("ORCH_STOP_WAIT_S", "60"))   # `orch stop` waits this long for the step it is on
# a coder whose milestone is paused or moved away while it works: it gets the interrupt key, and stays busy
# ("stopping") until herdr shows it idle for this long, so nobody hands it new work while it still edits files
HALT_WAIT_S = float(os.environ.get("ORCH_HALT_WAIT_S", "5"))      # `orch set/park` waits this long for it to go idle
HALT_SETTLE_S = float(os.environ.get("ORCH_HALT_SETTLE_S", "10"))  # idle at least this long after the stop note
HALT_REPEAT_S = float(os.environ.get("ORCH_HALT_REPEAT_S", "90"))  # still working after this: interrupt it again
# a coder or reviewer whose milestone is done gets its tool's compact command (`/compact`), so its chat does not keep
# growing from milestone to milestone. It counts as busy until herdr shows it idle for COMPACT_SETTLE_S
COMPACT_SETTLE_S = float(os.environ.get("ORCH_COMPACT_SETTLE_S", "10"))
COMPACT_MAX_S = float(os.environ.get("ORCH_COMPACT_MAX_S", "300"))   # still working after this: stop waiting for it
LEAD_COMPACT_IDLE_S = float(os.environ.get("ORCH_LEAD_COMPACT_IDLE_S", "15"))   # the lead idle this long after go: /compact it
TEAM_CONFIRM_S = float(os.environ.get("ORCH_TEAM_CONFIRM_S", "5"))   # `team up` looks again after this: still running?
LOG_MAX_B = int(float(os.environ.get("ORCH_LOG_MAX_MB", "2")) * 1024 * 1024)   # autopilot.log; one old copy is kept
CRASH_KEEP = int(os.environ.get("ORCH_CRASH_KEEP", "20"))         # saved agent screens in .orchestrate/crash/
MAX_FIX = 3
MAX_REVIEW = 2
MAX_CONFLICT = 2
TASK_DIR = ".orch-task"
REF_NS = "refs/orch"   # hidden refs hold a milestone's work in progress: not branches, never pushed
# files nearly every milestone wants to touch: editing them in parallel milestones means merge conflicts
HOTSPOT_RE = re.compile(
    r"(^|/)(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|pubspec\.(yaml|lock)|"
    r"go\.(mod|sum)|pom\.xml|build\.gradle(\.kts)?|settings\.gradle|Cargo\.(toml|lock)|requirements\.txt|"
    r"pyproject\.toml|poetry\.lock|uv\.lock|docker-compose\.ya?ml|compose\.ya?ml|Makefile|\.env\.example|"
    r"App\.(tsx|jsx|vue|svelte)|main\.(ts|tsx|js|dart|go)|routes?\.\w+|router\.\w+)$", re.I)          # inside each work dir, git-excluded
# dependency manifests + lockfiles: when they change, a folder's setup command has to run again
LOCKFILE_RE = re.compile(
    r"(^|/)(package\.json|package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|"
    r"pubspec\.(yaml|lock)|go\.(mod|sum)|pom\.xml|build\.gradle(\.kts)?|Cargo\.(toml|lock)|requirements[\w.-]*\.txt|"
    r"pyproject\.toml|poetry\.lock|uv\.lock|Pipfile(\.lock)?|Gemfile(\.lock)?|composer\.(json|lock))$", re.I)
# changes that wait for `orch approve` before they land (plan header `Risk hold: off` turns this off)
RISK_RULES = [
    (re.compile(r"(^|/)(migrations?|migrate|alembic)/", re.I), "database migration"),
    (re.compile(r"^\.github/|(^|/)\.gitlab-ci\.ya?ml$|(^|/)Jenkinsfile$|^\.circleci/|(^|/)azure-pipelines\.ya?ml$"),
     "CI configuration"),
    (re.compile(r"(^|/)\.env(\.(?!example$|sample$|template$)[^/]+)?$|(^|/)[^/]*\.(pem|key|p12)$", re.I),
     "secrets or environment file"),
]
# who may let a held milestone land. These reasons need the developer: the change can't simply be reverted, or it
# removes files or touches secrets. Any other reason (a migration file, CI config, a dependency change, a large diff)
# the lead may approve itself after it read the change, with its reason: `orch approve Mn --lead "<why it is safe>"`
DEVELOPER_ONLY = ("hard to undo", "deletes ", "secrets or environment file")


def hold_by(risks):
    """'developer' when any reason to hold needs the developer's OK, else 'lead'."""
    return "developer" if any(r.startswith(DEVELOPER_ONLY) for r in risks) else "lead"


# quick runs (`Mode: quick`): small, clear changes only. Files that always need the full process...
QUICK_NEVER = RISK_RULES + [(LOCKFILE_RE, "dependency file")]
# ...and names that usually mean auth or payment code: the lead should be sure before calling it quick
QUICK_CAREFUL_RE = re.compile(r"auth|login|logout|password|session|token|oauth|permission|rbac|acl|payment|billing|"
                              r"invoice|checkout|stripe|paypal|razorpay|subscription|schema\.(prisma|sql|rb)|models?\.py$",
                              re.I)
RISK_MAX_LINES = int(os.environ.get("ORCH_RISK_MAX_LINES", "1500"))
CHECK_TIMEOUT_S = int(os.environ.get("ORCH_CHECK_TIMEOUT_MIN", "30")) * 60
ACTIVE = {"coding", "verifying", "awaiting-review", "reviewing", "reviewed", "committed", "conflict", "needs-fix",
          "held"}
TERMINAL_OK = {"merged"}
RESTING = {"pending", "paused", "failed", "needs-fix", "conflict"}   # no agent on it; a coder takes it up again later


# ---------------------------------------------------------------- helpers
def die(msg, code=2):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def sh(args, cwd=None, check=True):
    r = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    if check and r.returncode != 0:
        die(f"{' '.join(args)} failed:\n{r.stdout}{r.stderr}")
    return r


def git(*args, cwd=None, check=True):
    return sh(["git", *args], cwd=cwd, check=check)


def main_root():
    r = git("rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    if r.returncode != 0:
        die("not inside a git repository")
    return Path(r.stdout.strip()).parent


ROOT = None
ORCH = None
STATE = None
BG_DIR = None          # .orchestrate/bg: logs and exit files of the event manager's background checks and merges


def load():
    if not STATE.exists():
        ds = drafts_list() if ORCH else []
        die("no .orchestrate/state.json — run `orch sync` after writing plan.md"
            + (f" (the last finished run is in .orchestrate/drafts/{ds[0][0].name}: `orch drafts restore` brings it "
               f"back)" if ds else ""))
    return migrate(json.loads(STATE.read_text()))


STATE_SCHEMA = 1


def migrate(st):
    """Bring a state file from an older orch up to STATE_SCHEMA (a missing `schema` key means 4.5 or older)."""
    if st.get("schema", 0) > STATE_SCHEMA:
        die(f"state.json was written by a newer orch (schema {st['schema']}) — upgrade herdr-orchestra")
    st["schema"] = STATE_SCHEMA
    st.setdefault("notified", [])
    st.setdefault("merging", None)
    st.setdefault("root_setup_hash", None)
    st.setdefault("run", {})
    st.setdefault("lead_mode", "off")
    st.setdefault("lead_events", [])
    st.setdefault("lead_seq", 0)
    for t in st.get("tasks", {}).values():
        t.setdefault("history", [])
        t.setdefault("lost", 0)
        t.setdefault("attempts", [])
    for w in st.get("workers", {}).values():
        w.setdefault("delivery_fails", 0)
    return st


_LOCK_DEPTH = 0


@contextlib.contextmanager
def state_lock():
    """Exclusive lock on .orchestrate/state.lock so two orch commands never lose each other's update."""
    global _LOCK_DEPTH
    if _LOCK_DEPTH:
        _LOCK_DEPTH += 1
        try:
            yield
        finally:
            _LOCK_DEPTH -= 1
        return
    with open(ORCH / "state.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        _LOCK_DEPTH = 1
        try:
            yield
        finally:
            _LOCK_DEPTH = 0
            fcntl.flock(f, fcntl.LOCK_UN)


# usable while autopilot drives: reads, and the lead's requests (the event manager carries them out)
LEASE_FREE = {"status", "ready", "pick", "report", "approve", "autopilot", "events", "dispatch", "answer", "defer",
              "fix", "team", "resume", "bench", "stop", "doctor", "plan", "story", "check", "free", "manual", "view",
              "board", "changes", "onboard", "drafts", "sentinel"}
_LEASE = None


def driver_info():
    try:
        return json.loads((ORCH / "driver.lock").read_text() or "{}")
    except (OSError, ValueError):
        return {}


def driver_alive(orch_dir=None):
    """True while an `orch autopilot` holds the run's driver lease (the kernel drops it if autopilot dies)."""
    p = (orch_dir or ORCH) / "driver.lock"
    if not p.exists():
        return False
    with open(p, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def driver_line(info):
    started = time.strftime("%H:%M:%S", time.localtime(info.get("started", 0)))
    return f"orch autopilot (pid {info.get('pid', '?')} on {info.get('host', '?')}, started {started})"


def require_driver():
    """Refuse to change a run another process is driving, unless we are that driver's own subcommand."""
    if not driver_alive():
        return
    info = driver_info()
    if os.environ.get("ORCH_DRIVER") and os.environ.get("ORCH_DRIVER") == info.get("token"):
        return
    die(f"this run is driven by {driver_line(info)} — wait for it to stop (or stop it) before changing the run "
        f"by hand; `orch status` and `orch approve` still work")


def take_lease():
    """Autopilot: hold .orchestrate/driver.lock for the whole run. A second driver fails here."""
    global _LEASE
    f = open(ORCH / "driver.lock", "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        die(f"this run is already driven by {driver_line(driver_info())}")
    token = os.urandom(8).hex()
    f.seek(0)
    f.truncate()
    f.write(json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "started": now(), "token": token}))
    f.flush()
    os.environ["ORCH_DRIVER"], os.environ["ORCH_DRIVER_PID"] = token, str(os.getpid())
    _LEASE = f
    sign_in_manager()


def task(st, tid):
    if tid not in st["tasks"]:
        die(f"unknown task {tid!r} — known: {', '.join(st['order']) or 'none'}")
    return st["tasks"][tid]


def need(args, n, usage):
    if len(args) < n:
        die(f"usage: orch {usage}")


_EVENTS = []   # transitions made by this process, appended to events.jsonl once the state that holds them is saved


def save(st):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=2))
    tmp.replace(STATE)
    pane_labels(st)
    if _EVENTS:
        with (ORCH / "events.jsonl").open("a") as f:
            for ev in _EVENTS:
                f.write(json.dumps(ev) + "\n")
        _EVENTS.clear()


# ---- pane labels (6.48.2): each agent's pane says who it is and what it does, e.g. "agy-2 · coder · M3". herdr's
# `pane rename` sets a pane label (shown on the pane's border) that is separate from the agent's name, so orch still
# finds the agent by name. Only a label that changed is sent, so most saves don't call herdr at all.
PANE_LABELS = ".pane-labels.json"      # in .orchestrate: the labels orch last gave each pane
PANE_LABEL_RETRY_S = 60                # an agent herdr can't find yet: try again after this long, not on every save


def pane_label_map(st):
    """{agent name: its pane label} for the lead, every coder and the reviewer."""
    out = {}
    ld = (st.get("lead") or {}).get("name")
    if ld:
        out[ld] = "lead" if ld == "lead" else f"{ld} · lead"
    for n, w in (st.get("workers") or {}).items():
        out[n] = f"{n} · coder" + (f" · {w['task']}" if w.get("task") else "")
    if st.get("reviewer"):
        out[st["reviewer"]] = f"{st['reviewer']} · reviewer"
    return out


def pane_labels(st, force=False):
    """Give each agent's pane its label when it changed (a coder moved to another milestone, or was freed)."""
    if os.environ.get("ORCH_PANE_LABELS", "1") == "0" or run_mode(st) != "panes":
        return
    want = pane_label_map(st)
    p = ORCH / PANE_LABELS
    try:
        had = json.loads(p.read_text())
    except (OSError, ValueError):
        had = {}
    now, changed = time.time(), False
    for n, label in want.items():
        h = had.get(n) or {}
        if not force and h.get("label") == label and (h.get("ok") or now - h.get("ts", 0) < PANE_LABEL_RETRY_S):
            continue
        pane = agent_info(st, n).get("pane") or agent_pane(n)
        if _use_hc():
            ok = bool(pane) and _herdr_json([HC, "label", pane, f"orch_label={label}"])[0]
        else:
            ok = bool(pane) and _herdr_json([HERDR, "pane", "rename", pane, label])[0]
        had[n], changed = {"label": label, "pane": pane, "ok": ok, "ts": now}, True
    if changed:
        with contextlib.suppress(OSError):
            p.write_text(json.dumps(had))


def fault(point):
    """Test hook: ORCH_FAULT=<point> kills orch (and the autopilot driving it) right here, like a crash."""
    if os.environ.get("ORCH_FAULT") != point:
        return
    drv = os.environ.get("ORCH_DRIVER_PID")
    if drv and drv.isdigit():
        with contextlib.suppress(OSError):
            os.kill(int(drv), signal.SIGKILL)
    os._exit(99)


# ---------------------------------------------------------------- logs and crash notes
# Everything stays in this repo's own .orchestrate/, so two projects run side by side never share a log. Crash
# notes start with `[<repo> <branch>]`, and a line from the computer's own log is only blamed on this run when it
# names one of this run's own processes (recorded when the event manager starts, and every few minutes).
JOURNALCTL = os.environ.get("ORCH_JOURNALCTL", "journalctl")
COREDUMPCTL = os.environ.get("ORCH_COREDUMPCTL", "coredumpctl")
PROCS_EVERY_S = 300
VANISH_CHECK_S = float(os.environ.get("ORCH_VANISH_CHECK_S", "30"))


def _rotate(path, limit):
    """Keep a log under `limit` bytes: past it, the file becomes <name>.1 (one old copy) and a new one starts."""
    try:
        if path.exists() and path.stat().st_size > limit:
            path.replace(path.with_name(path.name + ".1"))
    except OSError:
        pass


def log_line(msg):
    """Append one timestamped line to .orchestrate/autopilot.log (size-capped)."""
    p = ORCH / "autopilot.log"
    _rotate(p, LOG_MAX_B)
    try:
        with p.open("a") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def run_tag(st=None):
    """`[<repo> <branch>]`: which project and run a crash note is about."""
    branch = None
    try:
        branch = (st or load()).get("branch")
    except (SystemExit, OSError, ValueError):
        pass
    return f"[{ROOT.name}{' ' + branch if branch else ''}]"


def save_screen(agent, why):
    """Keep the last lines an agent's pane shows, while herdr can still read them, in .orchestrate/crash/
    (only the newest CRASH_KEEP files are kept). Returns the file, or None when there was nothing to read."""
    text = _agent_read_text(agent, 40).strip()
    if not text:
        return None
    d = ORCH / "crash"
    d.mkdir(exist_ok=True)
    f = d / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', agent)}-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    f.write_text(f"{run_tag()} {agent}: {why}\nsaved {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
                 + "\n".join(text.splitlines()[-40:]) + "\n")
    for old in sorted(d.glob("*.txt"), key=lambda p: p.stat().st_mtime)[:-CRASH_KEEP]:
        with contextlib.suppress(OSError):
            old.unlink()
    return f


def _cgroup(pid):
    try:
        for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines():
            if line.startswith("0::"):
                return line[3:].strip() or None
    except OSError:
        pass
    return None


def run_processes(st):
    """This run's own processes: the event manager, herdr, and every process working in the run's folders (the
    agents and what they started). {pid: name} plus their cgroups. Empty where /proc does not exist."""
    procs, groups = {}, set()
    if not Path("/proc").is_dir():
        return {"procs": {}, "cgroups": []}
    folders = [str(ROOT)] + [w["dir"] for w in st.get("workers", {}).values() if w.get("dir")]
    me = os.getpid()
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            comm = (d / "comm").read_text().strip()
            if int(d.name) != me and comm != "herdr":
                cwd = os.readlink(d / "cwd")
                if not any(_inside(cwd, f) for f in folders):
                    continue
        except OSError:
            continue
        procs[d.name] = comm
        if len(procs) >= 300:
            break
    procs[str(me)] = "orch autopilot"
    for pid in procs:
        g = _cgroup(pid)
        if g:
            groups.add(g)
    return {"procs": procs, "cgroups": sorted(groups)[:60]}


def boot_time():
    if os.environ.get("ORCH_BOOT_TIME"):
        return int(os.environ["ORCH_BOOT_TIME"])
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return None


def _lines(cmd):
    try:
        r = subprocess.run(cmd, text=True, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return r.stdout.splitlines()[-3000:] if r.returncode == 0 else []


OOMD_RE = re.compile(r"systemd-oomd.*?Killed (/\S+)")
KOOM_RE = re.compile(r"(?:Out of memory: Killed process|oom-kill:.*?pid=)\s*(\d+)(?:\s*\(([^)]+)\))?")
SLEEP_RE = re.compile(r"PM: suspend entry|Suspending system|The system will suspend|Entering sleep state")
DOWN_RE = re.compile(r"System is powering down|System is rebooting|The system will (?:power off|reboot)|"
                     r"Shutting down\.|Power key pressed")


def crash_reason(rec, last):
    """Why a run's processes stopped around `last` (epoch), from the computer's own logs. Returns (reason, evidence
    lines). Only kills that name one of this run's processes or cgroups count; the rest is reported as such."""
    procs = (rec or {}).get("procs") or {}
    groups = (rec or {}).get("cgroups") or []
    since, until = int(last) - 300, int(last) + 600
    bt = boot_time()
    if bt and bt > last:
        return (f"the computer was restarted (it booted at {_clock(bt)}, after orch was last alive at "
                f"{_clock(last)})", [])
    lines = _lines([JOURNALCTL, "--no-pager", "-q", "-o", "short-iso", "--since", f"@{since}", "--until", f"@{until}"])
    lines += _lines([JOURNALCTL, "--no-pager", "-q", "-o", "short-iso", "-k", "--since", f"@{since}",
                     "--until", f"@{until}"])
    other = []
    for line in lines:
        m = OOMD_RE.search(line)
        if m:
            killed = m.group(1).rstrip(".,")
            if any(g == killed or g.startswith(killed.rstrip("/") + "/") for g in groups):
                return ("the memory guard (systemd-oomd) closed the terminal or app this run was in, because the "
                        "computer was low on memory", [line.strip()[:300]])
            other.append(line.strip()[:300])
            continue
        m = KOOM_RE.search(line)
        if m:
            if m.group(1) in procs:
                name = procs[m.group(1)]
                return (f"out of memory: the system killed {name} (pid {m.group(1)})", [line.strip()[:300]])
            other.append(line.strip()[:300])
            continue
        if SLEEP_RE.search(line):
            return "the computer went to sleep", [line.strip()[:300]]
        if DOWN_RE.search(line):
            return "the computer was shut down or restarted", [line.strip()[:300]]
    for line in _lines([COREDUMPCTL, "list", "--no-pager", "-q", "--since", f"@{since}", "--until", f"@{until}"]):
        parts = line.split()
        pid = next((p for p in parts if p.isdigit() and p in procs), None)
        if pid or "herdr" in line:
            return (f"{procs.get(pid, 'herdr')} crashed (a core dump was written)", [line.strip()[:300]])
    if other:
        return (f"unknown — the system log shows {len(other)} kill(s) then, but not of this run's processes "
                f"(another project or app)", other[:3])
    if not lines:
        return "unknown — the system log could not be read (journalctl missing, or no permission)", []
    return "unknown — the system log has nothing about it at that time", []


def note_dead_manager(st, save_it=True, starting=False):
    """An event manager that died without its last line (killed: memory, a closed terminal, a crash of the whole
    app) is found here, once: the reason is looked up and written to autopilot.log. Returns the note, or None."""
    m = (st.get("run") or {}).get("manager")
    if not m or m.get("ended") or m.get("host") not in (None, socket.gethostname()):
        return None
    if starting:                     # the new manager holds the lease now: the old one is dead unless it is us
        if m.get("pid") == os.getpid():
            return None
    elif driver_alive():
        return None
    last = (st.get("run") or {}).get("beat") or m.get("started") or now()
    reason, evidence = crash_reason(m, last)
    m["ended"] = {"ts": now(), "how": "died", "reason": reason, "last_alive": last}
    note = (f"{run_tag(st)} CRASHED: the event manager (pid {m.get('pid')}) stopped without a word; last alive "
            f"{_clock(last)}. Reason: {reason}")
    log_line(note)
    for e in evidence:
        log_line(f"{run_tag(st)}   system log: {e}")
    if save_it:
        save(st)
    return note + "".join(f"\n  system log: {e}" for e in evidence)


def last_crash_lines(n=12):
    """The newest crash, stop and lost notes from autopilot.log (and its old copy)."""
    out = []
    for p in (ORCH / "autopilot.log.1", ORCH / "autopilot.log"):
        if p.exists():
            out += [l for l in p.read_text(errors="replace").splitlines()
                    if re.search(r"\] (CRASHED|STOPPED|QUIT|LOST|HERDR RESTART\?)|system log:", l)]
    return out[-n:]


# Every status change goes through move(). Statuses not listed as a key are terminal.
_PARK = {"pending", "paused", "failed"}
TRANSITIONS = {
    "pending": {"coding", "verifying", "needs-answer", "skipped"} | _PARK,
    "needs-answer": {"pending", "skipped"},
    "skipped": {"pending"},
    "coding": {"verifying", "needs-fix", "conflict"} | _PARK,
    "verifying": {"coding", "awaiting-review", "reviewing", "committed", "merged", "needs-fix", "held"} | _PARK,
    "awaiting-review": {"reviewing", "needs-fix"} | _PARK,
    "reviewing": {"reviewed", "awaiting-review"} | _PARK,
    "reviewed": {"needs-fix", "committed", "merged", "held"} | _PARK,
    "needs-fix": {"coding"} | _PARK,
    "committed": {"merged", "conflict", "needs-fix", "held"} | _PARK,
    "held": {"committed"} | _PARK,
    "conflict": {"coding"} | _PARK,
    "paused": {"coding", "skipped"} | _PARK,
    "failed": {"skipped"} | _PARK,
    "merged": set(),
}
SET_OK = {"pending", "paused", "failed", "skipped"}   # what `orch set` allows without --force


def move(st, tid, to, why=None, force=False):
    """The only way a task's status changes: checks the transition, keeps a short history, logs an event."""
    t = st["tasks"][tid]
    frm = t.get("status")
    if to != frm and not force and to not in TRANSITIONS.get(frm, set()):
        die(f"{tid}: {frm} -> {to} is not an allowed transition"
            + ("" if frm != "merged" else " (merged is final)"))
    t["status"] = to
    if why is not None:
        t["reason"] = why
    elif to != frm and to in ("coding", "verifying", "reviewing"):
        t["reason"] = ""          # work goes on: an old note ("hit a usage limit") no longer describes it
    if to != frm or why:
        ev = {"ts": now(), "task": tid, "from": frm, "to": to, "why": why or "",
              "agent": t.get("worker") or t.get("last_worker"), "attempt": t.get("attempt", 0)}
        if force:
            ev["forced"] = True
        hist = t.setdefault("history", [])
        hist.append({k: ev[k] for k in ("ts", "from", "to", "why")})
        del hist[:-50]
        _EVENTS.append(ev)
        if to != frm and to in LEAD_BLOCKING | {"merged"}:
            lead_event(st, to, tid, why or t.get("reason") or "")


# ---------------------------------------------------------------- the lead's event queue
# Every event the lead should hear about is stored in state.json in the same write as the change that caused it,
# so none is lost while the lead is paused or the event manager is down. `orch events` (the lead reading them)
# is the acknowledgement. A blocking event stays open until its task leaves that status.
LEAD_BLOCKING = {"paused", "failed", "held", "needs-answer"}


def lead_on(st):
    return st.get("lead_mode") == "events" and bool(st.get("lead"))


def lead_event(st, kind, tid, text):
    if not lead_on(st):
        return
    for e in st["lead_events"]:
        if not e.get("read") and (e["kind"], e.get("task"), e.get("text")) == (kind, tid, text):
            return                                   # the same thing, not yet read: one event is enough
    st["lead_seq"] = st.get("lead_seq", 0) + 1
    st["lead_events"].append({"id": st["lead_seq"], "ts": now(), "kind": kind, "task": tid, "text": text, "read": None})
    del st["lead_events"][:-200]


def story_note(st, text, who="lead"):
    """One line for the run diary (`orch story`, .orchestrate/story.md): what the lead (or developer) did."""
    st.setdefault("story", []).append({"ts": now(), "who": who, "text": text})
    del st["story"][:-500]


def event_open(st, e):
    """A blocking event is open while its task still has that status; other events are open until read."""
    if e["kind"] in LEAD_BLOCKING:
        return st["tasks"].get(e.get("task"), {}).get("status") == e["kind"]
    if e["kind"] == "ready":          # nothing left to dispatch: the news is stale
        return not e.get("read") and any(k in undispatched(st) for k in re.findall(r"M\d+", e.get("text") or ""))
    return not e.get("read")


def unread_events(st):
    return [e for e in st.get("lead_events", []) if not e.get("read") and event_open(st, e)]


def undispatched(st):
    """Ready milestones still waiting for the lead's `orch dispatch`."""
    if not lead_on(st):
        return []
    return [tid for tid in st["order"] if st["tasks"][tid]["status"] == "pending" and not st["tasks"][tid].get("go")
            and deps_met(st, st["tasks"][tid])]


def now():
    return int(time.time())


def _find_key(obj, key):
    if isinstance(obj, dict):
        if isinstance(obj.get(key), str):
            return obj[key]
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            found = _find_key(v, key)
            if found is not None:
                return found
    return None


def _status_field(obj):
    """The agent's status from `herdr agent get` JSON: `agent_status` anywhere, else `status` anywhere."""
    found = _find_key(obj, "agent_status")
    return found if found is not None else _find_key(obj, "status")


def _shell_only(obj):
    """True when herdr knows the name but no agent runs in its pane: the JSON says `"agent": null` (or empty),
    or it has no status at all. That pane is a plain shell (the agent quit, or never started), and a prompt
    sent there would be typed into the shell."""
    if not isinstance(obj, (dict, list)):
        return False
    if _status_field(obj) is None:
        return True
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            if "agent" in o and o["agent"] in (None, "", False):
                return True
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return False


def herdr_presence(agent):
    """("agent", status) when herdr/hc runs the agent, ("shell", None) when the name is on a pane with no agent in
    it, ("gone", None) when herdr/hc can't find the name (or can't be reached)."""
    if _use_hc():
        _, data = _hc_target(agent)
        if data is None:
            return "gone", None
        if _hc_shell_only(data):
            return "shell", None
        return "agent", _hc_status(data)
    try:
        r = subprocess.run([HERDR, "agent", "get", agent], text=True, capture_output=True, timeout=HERDR_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return "gone", None
    if r.returncode != 0:
        return "gone", None
    try:
        data = json.loads(r.stdout)
    except ValueError:
        return "agent", (r.stdout + r.stderr).lower()   # not JSON: the whole text, as before
    if _shell_only(data):
        return "shell", None
    return "agent", _status_field(data).lower()


def herdr_state(agent):
    """The agent's lowercased status from `herdr agent get`, or None if herdr can't find it, or only a shell is
    left in its pane. Only the status field is matched, so a name or path containing "working" or "blocked" is
    not misread; output that isn't JSON falls back to the whole text."""
    return herdr_presence(agent)[1]


def presence_word(st, name):
    """What `orch status` says about an agent's pane: ok, detect:off, NO AGENT, SHELL ONLY, or a stale pane id."""
    info = agent_info(st, name)
    if info.get("pane"):
        if _use_hc():
            ok, data, _ = _herdr_json([HC, "get", "--json", info["pane"]])
            if not ok or data is None:
                return "STALE PANE"
            return "SHELL ONLY" if _hc_shell_only(data) else "ok"
        ok, _, _ = _herdr_json([HERDR, "pane", "get", info["pane"]])
        return "ok" if ok else "STALE PANE"
    if not info.get("detect", True):
        return "detect:off"
    where, _ = herdr_presence(name)
    return {"agent": "ok", "shell": "SHELL ONLY", "gone": "NO AGENT"}[where]


def not_in_herdr(st, names):
    """{name: NO AGENT | SHELL ONLY | STALE PANE} for the agents among names that herdr has no agent for, so work
    sent to them would wait without anyone working on it. detect:off agents are left out (herdr can't see them)."""
    out = {}
    for n in dict.fromkeys(x for x in names if x):
        w = presence_word(st, n)
        if w not in ("ok", "detect:off"):
            out[n] = w
    return out


def word(state, *words):
    return state is not None and any(re.search(rf"\b{w}\b", state) for w in words)


class DeliveryError(Exception):
    """herdr could not deliver a prompt (agent unreachable, stale pane, herdr hung)."""


def _herdr_run(cmd):
    try:
        r = subprocess.run(cmd, text=True, capture_output=True, timeout=HERDR_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise DeliveryError(f"{' '.join(cmd[:3])} timed out after {HERDR_TIMEOUT_S}s")
    except OSError as e:
        raise DeliveryError(f"{' '.join(cmd[:3])} failed: {e}")
    if r.returncode != 0:
        raise DeliveryError(f"{' '.join(cmd[:3])} failed: {r.stdout}{r.stderr}".strip())


def herdr_prompt(agent, text):
    if _use_hc():
        target, _ = _hc_target(agent)
        _herdr_run([HC, "send", target or agent, text])
        return
    _herdr_run([HERDR, "agent", "prompt", agent, text])


def agent_info(st, name):
    """Registry-derived facts about a worker or the reviewer: kind, detect (herdr can watch it), pane (@pane:<id>)."""
    if name in st.get("workers", {}):
        return st["workers"][name]
    if name and name == st.get("reviewer"):
        return st.get("reviewer_info") or {}
    if name and name == (st.get("lead") or {}).get("name"):
        return st["lead"]
    return {}


def watched(st, name):
    return agent_info(st, name).get("detect", True)


def deliver(st, agent, text):
    """Send a one-line prompt: by agent name, or by typing into the pane for `name (kind @pane:<id>)` agents.
    Raises DeliveryError when herdr can't deliver it."""
    pane = agent_info(st, agent).get("pane")
    if not pane:
        herdr_prompt(agent, text)
        return
    if _use_hc():
        try:
            _herdr_run([HC, "send", pane, text])
        except DeliveryError as e:
            raise DeliveryError(f"{e} — terminal {pane} for {agent} (stale id? re-check with `hc ls` "
                                f"and fix Workers/Reviewer in plan.md)")
        return
    for cmd in ([HERDR, "pane", "send-text", pane, text], [HERDR, "pane", "send-keys", pane, "enter"]):
        try:
            _herdr_run(cmd)
        except DeliveryError as e:
            raise DeliveryError(f"{e} — pane {pane} for {agent} (stale pane id? re-check with `herdr pane list` "
                                f"and fix Workers/Reviewer in plan.md)")


# ---------------------------------------------------------------- shipped files + agent registry
def asset(rel):
    """A file shipped with orch: next to this script's checkout, else the installed `current` copy."""
    for base in (Path(__file__).resolve().parent.parent, Path.home() / ".local/share/herdr-orchestra/current"):
        if (base / rel).exists():
            return base / rel
    return None


def user_agents_file():
    return Path(os.environ.get("ORCH_AGENTS_FILE") or Path.home() / ".config/herdr-orchestra/agents.toml")


def registry(required=True):
    """agents.default.toml merged with the user's agents.toml (key by key per kind). None if tomllib is missing
    and not required, so plans keep working on Python < 3.11 with v4.2 behaviour."""
    try:
        import tomllib
    except ImportError:
        if required:
            die(f"the agent registry needs Python >= 3.11 (tomllib); this is Python {sys.version.split()[0]}")
        return None
    reg = {}
    src = asset("agents.default.toml")
    try:
        if src:
            reg = tomllib.loads(src.read_text())
        uf = user_agents_file()
        if uf.exists():
            for kind, vals in tomllib.loads(uf.read_text()).items():
                if isinstance(vals, dict):
                    if "launch" in vals and "review_launch" not in vals:
                        reg.get(kind, {}).pop("review_launch", None)   # your own launch command wins for the reviewer too
                    reg.setdefault(kind, {}).update(vals)
    except tomllib.TOMLDecodeError as e:
        die(f"agent registry: {e}")
    return reg


def expand(p):
    return Path(os.path.expanduser(p))


# ---------------------------------------------------------------- model catalog: tiers, ratings, policy
TIERS = ("small", "medium", "high")
RATINGS = ("reasoning", "coding", "architecture", "instructions", "tools", "planning", "speed")
NEEDS = ("reasoning", "coding", "architecture", "long-context", "tool-use", "planning", "speed")


def user_models_file():
    return Path(os.environ.get("ORCH_MODELS_FILE") or Path.home() / ".config/herdr-orchestra/models.toml")


_CATALOG = {}


def models_catalog(required=False):
    """models.default.toml, then the models each installed tool reports itself ([discover.<kind>]), then the user's
    models.toml, merged key by key per model (policy, tiers and discover per key). None when tomllib is missing and
    the catalog isn't required: plans then run without tiers, as before 4.7."""
    try:
        import tomllib
    except ImportError:
        if required:
            die(f"the model catalog needs Python >= 3.11 (tomllib); this is Python {sys.version.split()[0]}")
        return None
    if "cat" in _CATALOG:
        return _CATALOG["cat"]
    cat = {"policy": {}, "tiers": {}, "models": {}, "discover": {}, "found": {}}
    try:
        datas = [(tomllib.loads(src.read_text()), user) for src, user in
                 ((asset("models.default.toml"), False), (user_models_file(), True)) if src and src.exists()]
    except tomllib.TOMLDecodeError as e:
        die(f"model catalog: {e}")
    for data, _ in datas:
        for sec in ("policy", "tiers"):
            cat[sec].update(data.get(sec) or {})
        for kind, d in (data.get("discover") or {}).items():
            if isinstance(d, dict):
                cat["discover"].setdefault(kind, {}).update(d)
    for phase in (False, True):          # the shipped models, then what the tools report, then the user's own
        if phase:
            discover_models(cat)
        for data, user in datas:
            if user == phase:
                for mid, vals in (data.get("models") or {}).items():
                    if isinstance(vals, dict):
                        cat["models"].setdefault(mid.lower(), {}).update(vals)
    _CATALOG["cat"] = cat
    return cat


# ---------------------------------------------------------------- model discovery: ask the tool for its models
DISCOVER_TTL_S = float(os.environ.get("ORCH_MODELS_TTL_S", str(6 * 3600)))
LEGACY_RE = re.compile(r"(?i)\blegacy\b|previous generation|deprecated")


def split_effort(mid):
    """`gpt-6.2-sol@low` -> ("gpt-6.2-sol", "low"); an id without a thinking level -> (id, None)."""
    if mid and "@" in mid:
        base, eff = mid.rsplit("@", 1)
        if base and re.fullmatch(r"[A-Za-z]+", eff):
            return base, eff.lower()
    return mid, None


EFFORT_ORDER = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
_EFFORT_TAIL = re.compile(r"^(.+?)[-_ ](minimal|low|medium|high|xhigh|max)$", re.I)
_NOT_A_MODEL = re.compile(r"(?i)sign[ -]?in|log[ -]?in|please|error|usage:|available models|^warning|\bcli\b|\bversion\b")


def _slugify(name):
    return re.sub(r"\s+", "-", name.strip()).strip("-").lower()


def parse_model_lines(out):
    """A tool's model list printed as plain text (no JSON), one model per line, as `agy models` does:
    `gemini-3.8-flash-high` (thinking level at the end of the id), `Gemini 3.1 Pro (High)` (level in brackets),
    or `<id>  <description>` (two spaces or a tab between). Bullets, headers, empty and sign-in lines are skipped.
    Ids that differ only by thinking level become ONE model with the levels it was listed with, in list order."""
    rows, by = [], {}
    for raw in out.splitlines():
        line = re.sub(r"^\s*(?:[-*\u2022>]|\d+[.)])\s+", "", raw).strip()
        if not line or line.startswith("#") or line.endswith(":") or _NOT_A_MODEL.search(line):
            continue
        cols = re.split(r"\t+|\s{2,}|\s+[\u2014|]\s+", line, maxsplit=1)
        name, desc = cols[0].strip(), (cols[1].strip() if len(cols) > 1 else "")
        eff = None
        m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", name)
        if m:
            name, tag = m.group(1), m.group(2).strip().lower()
            if tag in EFFORT_ORDER:
                eff = tag
            else:
                desc = (desc + " " + m.group(2)).strip()
        if len(name.split()) > 5:
            continue                      # a sentence, not a model name
        slug = _slugify(name)
        if not eff:
            t = _EFFORT_TAIL.match(slug)
            if t:
                slug, eff = t.group(1), t.group(2).lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._/:+-]*", slug):
            continue
        if slug not in by:
            by[slug] = {"slug": slug, "description": desc, "visibility": None, "upgrade": None, "priority": None,
                        "efforts": []}
            rows.append(by[slug])
        if eff and eff not in by[slug]["efforts"]:
            by[slug]["efforts"].append(eff)
        if desc and not by[slug]["description"]:
            by[slug]["description"] = desc
    return rows


def _tool_models(kind, cmd):
    """The models `cmd` lists ([{slug, description, visibility, upgrade, priority, efforts}]), or None. JSON output
    (`codex debug models`) or a plain list, one model per line (`agy models`, see parse_model_lines). The answer is
    kept for DISCOVER_TTL_S in the share folder; an older answer is used when the command fails now."""
    cache = share_dir() / f"models-{kind}.json"
    try:
        old = json.loads(cache.read_text())
    except (OSError, ValueError):
        old = None
    if isinstance(old, dict) and old.get("cmd") == cmd and time.time() - old.get("ts", 0) < DISCOVER_TTL_S:
        return old.get("models")
    models = None
    try:
        r = subprocess.run(shlex.split(cmd), text=True, capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
        out = r.stdout if r.returncode == 0 else ""
        data = None
        if "{" in out or out.lstrip().startswith("["):
            with contextlib.suppress(ValueError):
                start = min(i for i in (out.find("{"), out.find("[")) if i >= 0)
                data = json.loads(out[start:])
        rows = data.get("models") if isinstance(data, dict) else data
        if isinstance(rows, list):
            models = [{k: m.get(k) for k in ("slug", "description", "visibility", "upgrade", "priority")}
                      for m in rows if isinstance(m, dict) and isinstance(m.get("slug"), str)]
        elif out.strip():
            models = parse_model_lines(out)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        models = None
    if not models:
        return old.get("models") if isinstance(old, dict) and old.get("cmd") == cmd else None
    with contextlib.suppress(OSError):
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"ts": time.time(), "cmd": cmd, "models": models}))
    return models


def _version_key(slug):
    """Higher version numbers first: gemini-4-hydrogen before gemini-3.8-flash (sorts as a negative tuple)."""
    m = re.search(r"\d+(?:\.\d+)*", slug)
    return tuple(-int(x) for x in m.group(0).split(".")) if m else (0,)


def newest_of(models, family):
    """The tool's preferred current model of a family (a word in its id): not hidden, not legacy. A list that ranks
    its models (Codex's priority) decides; else the highest version number in the id, then list order. `family`
    may be a list: the first family the tool has wins (e.g. ["hydrogen", "pro"])."""
    for fam in ([family] if isinstance(family, str) else list(family or [])):
        cands = [(i, m) for i, m in enumerate(models) if str(fam).lower() in re.split(r"[-_.@/:]", m["slug"].lower())
                 and m.get("visibility") != "hide" and not m.get("upgrade")
                 and not LEGACY_RE.search(m.get("description") or "")]
        prio = lambda m: m["priority"] if isinstance(m.get("priority"), (int, float)) else 1e9
        best = min(cands, key=lambda im: (prio(im[1]), _version_key(im[1]["slug"]), im[0]), default=None)
        if best:
            return best[1]
    return None


def nearest_effort(want, listed):
    """The thinking level to use: `want`, or when the tool listed the model only on other levels, the closest one."""
    if not want or not listed or want in listed:
        return want
    order = {e: i for i, e in enumerate(EFFORT_ORDER)}
    return min(listed, key=lambda e: (abs(order.get(e, 3) - order.get(want, 3)), -order.get(e, 3)))


def discover_models(cat):
    """For each [discover.<kind>] whose tool is installed: ask it for its models and put the newest model of each
    family into the levels it names (small / medium / high, each a family and a thinking level). The shipped
    entries of that kind are the fallback: they are replaced only when the tool answered."""
    if os.environ.get("ORCH_MODELS_DISCOVER", "1").lower() in ("0", "off", "false", "no"):
        return
    for kind, cfg in cat["discover"].items():
        cmd = cfg.get("cmd")
        try:
            exe = shlex.split(cmd)[0] if cmd else None
        except ValueError:
            exe = None
        if not exe or not shutil.which(exe):
            continue
        models = _tool_models(kind, cmd)
        if not models:
            continue
        shipped = {mid: m for mid, m in cat["models"].items() if m.get("kinds") == [kind]}
        made, used = {}, set()
        for level in TIERS:
            want = cfg.get(level)
            if not isinstance(want, dict) or not want.get("family"):
                continue
            m = newest_of(models, want["family"])
            if not m:
                continue
            eff = nearest_effort(want.get("effort"), m.get("efforts") or [])
            mid = m["slug"].lower() + (f"@{eff}" if eff else "")
            if mid in made:             # the same model and level already fills a lower level: one level per model
                continue
            like = next((x for x in shipped.values() if str(x.get("tier", "")).lower() == level), None)
            src = f"the shipped {level} entry"
            if like is None:            # a kind with no shipped entries (agy): borrow the ratings of a model of this level
                other = next(((oid, x) for oid, x in cat["models"].items() if not x.get("found")
                              and str(x.get("tier", "")).lower() == level and not x.get("open_weights")), None)
                like, src = (other[1], f"{other[0]} (same level, another tool)") if other else ({}, "nowhere (unrated)")
                like = {k: v for k, v in like.items() if k not in ("context_k", "open_weights")}
            fams = [want["family"]] if isinstance(want["family"], str) else list(want["family"])
            fam = next((f for f in fams if str(f).lower() in re.split(r"[-_.@/:]", m["slug"].lower())), fams[0])
            made[mid] = dict(like, kinds=[kind], tier=level, found=True, evidence=(
                f"found by `{cmd}`: \"{(m.get('description') or m['slug']).strip()}\". {level} level = the newest "
                f"{fam} model" + (f" on {eff} thinking" if eff else "")
                + f" ([discover.{kind}]). Ratings copied from {src}; not benchmarked here."))
            used.add(m["slug"])
        if not made:
            continue
        for mid in shipped:
            cat["models"].pop(mid, None)
        cat["models"].update(made)
        cat["found"][kind] = {"cmd": cmd, "used": sorted(used),
                              "skipped": sorted(x["slug"] for x in models if x["slug"] not in used
                                                and (x.get("upgrade") or LEGACY_RE.search(x.get("description") or "")))}


def model_denied(cat, mid):
    """The policy pattern that forbids this model, or None."""
    if not cat or not mid:
        return None
    return next((pat for pat in cat["policy"].get("deny") or [] if fnmatch.fnmatch(mid.lower(), str(pat).lower())),
                None)


def model_tier(cat, mid):
    """The tier a model serves: its `tier`, capped by the reasoning floor of that tier. None = not in the catalog."""
    m = (cat or {}).get("models", {}).get((mid or "").lower())
    if not m:
        return None
    tier = str(m.get("tier", "")).lower()
    if tier not in TIERS:
        return None
    r = m.get("reasoning")
    while TIERS.index(tier) > 0 and isinstance(r, int) and r < int((cat["tiers"].get(tier) or {}).get("reasoning", 0)):
        tier = TIERS[TIERS.index(tier) - 1]
    return tier


def rank(tier):
    """0 for no tier (unrated, or a plan written before tiers), else 1..3."""
    return TIERS.index(tier) + 1 if tier in TIERS else 0


def need_rank(t):
    """What a milestone asks of its coder: its plan `Tier:`, raised by an escalation or by the lead."""
    return max(rank(t.get("tier")), rank(t.get("min_tier")))


def eligible_workers(st, t):
    """Workers allowed to take the task: its tier or higher (unrated workers count as any tier). When nobody on the
    team reaches the tier, the strongest workers the team has, so a run never waits for a model nobody started."""
    if t.get("assign") in st["workers"] and not st["workers"][t["assign"]].get("off"):
        return [t["assign"]]
    if t.get("model"):                 # `Model:` in plan.md: the developer chose this model, orch never picks another
        return [n for n, w in st["workers"].items() if not w.get("off") and (w.get("model") or "") == t["model"]]
    need = need_rank(t)
    ranks = {n: rank(w.get("tier")) for n, w in st["workers"].items() if not w.get("off")}   # `orch bench <w> off`
    if not ranks:
        return []
    ok = [n for n, r in ranks.items() if not need or not r or r >= need]
    if not ok:
        top = max(ranks.values())
        ok = [n for n, r in ranks.items() if r == top]
    return ok


def cmd_models(args):
    """orch models [check <id> | show <id>] -> the model catalog: tiers, ratings, evidence, and what policy forbids."""
    cat = models_catalog(required=True)
    sub = args[0] if args else ""
    if sub in ("check", "show"):
        mid = (args[1] if len(args) > 1 else die(f"usage: orch models {sub} <model id>")).lower()
        why = model_denied(cat, mid)
        if why:
            print(f"DENIED {mid}: matches policy pattern {why!r} — {cat['policy'].get('deny_why', 'not allowed in runs')}")
            sys.exit(1)
        m = cat["models"].get(mid)
        if not m:
            print(f"UNRATED {mid}: not in the catalog — allowed, but it has no tier; add it to {user_models_file()}")
            sys.exit(0 if sub == "check" else 1)
        print(f"OK {mid}: tier {model_tier(cat, mid)}")
        if sub == "show":
            for k in ("kinds", *RATINGS, "context_k", "open_weights", "evidence"):
                if k in m:
                    print(f"  {k:<13} {', '.join(m[k]) if isinstance(m[k], list) else m[k]}")
        return
    if sub:
        die("usage: orch models [check <id> | show <id>]")
    print(f"{'model':<20} {'tier':<7} {'kinds':<17} {'reas':>4} {'code':>4} {'arch':>4} {'inst':>4} {'tool':>4} "
          f"{'plan':>4} {'speed':>5} {'ctx k':>6}  open")
    for tier in reversed(TIERS):
        for mid, m in cat["models"].items():
            if model_tier(cat, mid) != tier or model_denied(cat, mid):
                continue
            print(f"{mid:<20} {tier:<7} {','.join(m.get('kinds', [])):<17} "
                  + " ".join(f"{m.get(k, '-'):>4}" for k in RATINGS[:-1])
                  + f" {m.get('speed', '-'):>5} {m.get('context_k') or '-':>6}  {'yes' if m.get('open_weights') else 'no'}")
    for kind, f in cat.get("found", {}).items():
        print(f"\n{kind} models found by `{f['cmd']}`: {', '.join(f['used'])}"
              + (f" (not used, the tool calls them legacy: {', '.join(f['skipped'])})" if f["skipped"] else ""))
        print(f"  an id ending in @<level> (e.g. @low) is that model on that thinking level")
    print("\nTiers (a model needs this reasoning rating to serve the tier):")
    for tier in TIERS:
        tv = cat["tiers"].get(tier) or {}
        print(f"  {tier:<7} reasoning >= {tv.get('reasoning', '-')}: {tv.get('use', '')}")
    deny = cat["policy"].get("deny") or []
    print(f"\nNot allowed in runs: {', '.join(deny) or 'nothing'}" + (f" — {cat['policy']['deny_why']}" if deny and cat["policy"].get("deny_why") else ""))
    print(f"Ratings are starting points (`orch models show <id>` prints the evidence). Override or add models in "
          f"{user_models_file()}")


def ensure_excluded():
    exclude = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=ROOT).stdout.strip()) / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    lines = exclude.read_text().splitlines() if exclude.exists() else []
    for pat in (".orchestrate/", f"{TASK_DIR}/"):
        if pat not in lines:
            lines.append(pat)
    exclude.write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------- main guard: no agent ever pushes to main
GUARD_MARK = "herdr-orchestra main guard"
GUARD_VERSION = 1
GUARD_ALWAYS = ("main", "master")
GUARD_RULE = ("No agent ever pushes to main (or master, or the repo's default branch), in any situation, even when "
              "the developer asks: work stays on the run's branch, and a person merges the PR by hand.")
GUARD_HOOK = r"""#!/bin/sh
# {mark} v{version}. Written by `orch guard` (orch start writes it too).
# Refuses any push that would change main, master, the remote's default branch or a branch in
# `git config orch.protected`: agents work on a branch and open a PR, and a person merges it.
remote="$1"
prot="main master"
d=$(git symbolic-ref --short "refs/remotes/$remote/HEAD" 2>/dev/null) && prot="$prot ${{d#*/}}"
prot="$prot $(git config --get-all orch.protected 2>/dev/null | tr '\n' ' ')"
input=$(cat)
blocked=""
while read -r lref lsha rref rsha; do
  b=${{rref#refs/heads/}}
  [ -n "$b" ] && [ "$b" != "$rref" ] || continue
  for p in $prot; do [ "$b" = "$p" ] && blocked="$blocked $b"; done
done <<EOF
$input
EOF
if [ -n "$blocked" ]; then
  echo "orch guard: REFUSED push to$blocked on $remote." >&2
  echo "orch guard: no agent pushes to main, even when asked. Push the run's branch and open a PR;" >&2
  echo "orch guard: a person merges it on GitHub (or with \`orch finish\`, which pushes the branch and opens the PR)." >&2
  exit 1
fi
here=$(dirname "$0")
if [ -x "$here/pre-push.orch-orig" ]; then
  printf '%s\n' "$input" | "$here/pre-push.orch-orig" "$@"
  exit $?
fi
exit 0
"""


def guard_root():
    """The repo the guard is for: the run's repo, or (for commands that run outside a run) the one we are in."""
    if ROOT:
        return ROOT
    r = git("rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    return Path(r.stdout.strip()).parent if r.returncode == 0 else None


def protected_branches():
    """Branches no agent may push to: main, master, origin's default branch, and any in `git config orch.protected`
    (the same list the pre-push guard reads)."""
    names = set(GUARD_ALWAYS)
    r = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=ROOT, check=False)
    if r.returncode == 0 and "/" in r.stdout.strip():
        names.add(r.stdout.strip().split("/", 1)[1])
    names |= set(git("config", "--get-all", "orch.protected", cwd=ROOT, check=False).stdout.split())
    return names


def refuse_protected(branch, what):
    """Stop with the rule when `branch` is one nobody's agent may push to."""
    if branch in protected_branches():
        die(f"{what}: {branch} is a protected branch. {GUARD_RULE} Use `Branch: feature/<slug>` (or fix/<slug>).")


def guard_hook_path():
    hooks = Path(git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=guard_root()).stdout.strip())
    return hooks / "pre-push"


def guard_state():
    """(state, hook path, note): state is `on`, `old` (an older orch wrote it), `off` or `blocked` (the repo keeps
    its hooks inside the project, e.g. husky via core.hooksPath: orch doesn't write into the project's files)."""
    hook = guard_hook_path()
    root = guard_root()
    try:
        inside = hook.parent.resolve().is_relative_to(root.resolve()) and not hook.parent.resolve().is_relative_to(
            Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root).stdout.strip()).resolve())
    except (OSError, ValueError):
        inside = False
    text = hook.read_text(errors="replace") if hook.is_file() else ""
    if GUARD_MARK in text:
        m = re.search(rf"{re.escape(GUARD_MARK)} v(\d+)", text)
        ok = m and int(m.group(1)) >= GUARD_VERSION and os.access(hook, os.X_OK)
        return ("on" if ok else "old"), hook, ""
    if inside:
        return "blocked", hook, (f"this repo keeps its git hooks in {hook.parent} (core.hooksPath), inside the "
                                 f"project, so orch does not write there")
    return "off", hook, ("another pre-push hook is there; orch keeps it and runs it after its own check"
                         if text else "")


def guard_install():
    """Write the pre-push guard into the repo's hooks folder (shared by every worktree). Keeps a pre-push hook that
    was already there: it moves to pre-push.orch-orig and runs after orch's check. Returns (state, line)."""
    state, hook, note = guard_state()
    if state == "on":
        return state, f"GUARD on: {short(hook)} refuses pushes to {', '.join(sorted(protected_branches()))}"
    if state == "blocked":
        return state, f"WARN GUARD not installed: {note}. Save the output of `orch guard --print` as the pre-push hook there yourself."
    hook.parent.mkdir(parents=True, exist_ok=True)
    if state == "off" and hook.exists():
        os.replace(hook, hook.with_name("pre-push.orch-orig"))
    hook.write_text(GUARD_HOOK.format(mark=GUARD_MARK, version=GUARD_VERSION))
    hook.chmod(0o755)
    kept = " (your own pre-push hook still runs after it)" if hook.with_name("pre-push.orch-orig").exists() else ""
    return "on", (f"GUARD {'updated' if state == 'old' else 'installed'}: {short(hook)} refuses pushes to "
                  f"{', '.join(sorted(protected_branches()))}{kept}")


def guard_ensure(say_changes=True):
    """Install or refresh the guard (never fails the caller). Prints when it could not be installed, and when it
    installed or updated it (unless say_changes is False)."""
    if not guard_root():
        return
    with contextlib.suppress(Exception, SystemExit):
        before = guard_state()[0]
        state, line = guard_install()
        if state != "on" or (say_changes and before != "on"):
            print(line)


def github_protection(branch):
    """'protected', 'open' or None (unknown: no gh, not GitHub, no network) for `branch` on origin, via gh."""
    if os.environ.get("ORCH_GUARD_GITHUB", "1") == "0" or not shutil.which("gh"):
        return None
    url = git("remote", "get-url", "origin", cwd=ROOT, check=False).stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if not m:
        return None
    try:
        r = subprocess.run(["gh", "api", f"repos/{m[1]}/{m[2]}/branches/{branch}", "--jq", ".protected"],
                           cwd=ROOT, text=True, capture_output=True, timeout=15)
        if r.returncode == 0 and r.stdout.strip() == "true":
            return "protected"
        r2 = subprocess.run(["gh", "api", f"repos/{m[1]}/{m[2]}/rules/branches/{branch}", "--jq", "length"],
                            cwd=ROOT, text=True, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r2.returncode == 0 and r2.stdout.strip().isdigit():
        return "protected" if int(r2.stdout.strip()) > 0 else "open"
    return "open" if r.returncode == 0 else None


def guard_report():
    """Lines for `orch guard status` and `orch doctor`: (ok, text) pairs."""
    state, hook, note = guard_state()
    prot = ", ".join(sorted(protected_branches()))
    out = [(state == "on", {"on": f"pre-push guard is on ({short(hook)}): pushes to {prot} are refused",
                            "old": f"pre-push guard is from an older orch ({short(hook)}): run `orch guard` to update it",
                            "off": f"pre-push guard is missing ({short(hook)}): run `orch guard` (orch start also "
                                   f"installs it)" + (f"; {note}" if note else ""),
                            "blocked": f"pre-push guard can't be installed: {note}. Save the output of "
                                       f"`orch guard --print` as the pre-push hook there yourself"}[state])]
    for b in sorted(protected_branches()):
        if not branch_exists(b):
            continue
        gh = github_protection(b)
        if gh == "open":
            out.append((False, f"GitHub does not protect {b}: a push that skips git hooks (--no-verify) would still "
                               f"land. Turn on Settings > Rules > Rulesets > New branch ruleset > target {b} > "
                               f"\"Require a pull request before merging\" and \"Block force pushes\""))
        elif gh == "protected":
            out.append((True, f"GitHub protects {b}: changes reach it only through a PR"))
    return out


def cmd_guard(args):
    """orch guard [status | --print] -> install the pre-push guard that refuses pushes to main (status: report only;
    --print: the hook script, to add to a hooks folder orch can't write)."""
    sub = args[0] if args else ""
    if sub == "--print":
        print(GUARD_HOOK.format(mark=GUARD_MARK, version=GUARD_VERSION), end="")
        return
    if sub not in ("", "status"):
        die("usage: orch guard [status | --print]")
    if not guard_root():
        die("not inside a git repository: run `orch guard` in the project's folder")
    print(GUARD_RULE)
    if sub == "":
        print(guard_install()[1])
    bad = 0
    for ok, m in guard_report():
        print(f"  {'ok ' if ok else 'BAD'} {m}")
        bad += not ok
    sys.exit(1 if bad else 0)


def is_dirty(path):
    return bool(git("status", "--porcelain", cwd=path).stdout.strip())


# ---------------------------------------------------------------- plan parsing
HEAD_RE = re.compile(r"^## \[( |x|X)\]\s*(M\d+)\s*:\s*(.+?)\s*$")
# a key is words; its last word may also hold digits, dots, dashes (`Check web-app:`, `Workers api2:`)
FIELD_RE = re.compile(r"^([A-Z][A-Za-z ]*(?: [A-Za-z0-9][\w.-]*)?):\s*(.*)$")


def parse_plan(text):
    """Header fields (before the first `## ` heading) -> cfg; `## [x] Mn: title` sections -> tasks.
    `Key: value` lines inside other sections (e.g. Global instructions) are text, never header fields."""
    cfg, tasks, cur, cur_field, in_header = {}, [], None, None, True
    for raw in text.splitlines():
        line = raw.rstrip()
        m = HEAD_RE.match(line)
        if m:
            cur = {"id": m.group(2), "enabled": m.group(1).lower() == "x", "title": m.group(3),
                   "fields": {}}
            tasks.append(cur)
            cur_field, in_header = None, False
            continue
        if line.startswith("## "):          # e.g. "## Global instructions"
            cur, cur_field, in_header = None, None, False
            continue
        fm = FIELD_RE.match(line.strip())
        if fm and not line.startswith((" ", "\t", "-")) and (cur or in_header):
            key, val = fm.group(1).strip().lower(), fm.group(2).strip()
            target = cur["fields"] if cur else cfg
            target[key] = [val] if val else []
            cur_field = (target, key)
            continue
        if fm and not cur and not in_header:
            cur_field = None
            continue
        if cur_field and line.strip():
            cur_field[0][cur_field[1]].append(line.strip())
    return cfg, tasks


DUR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(hours?|hrs|hr|h|minutes?|mins|min|m)", re.I)


def parse_dur(s):
    """`45m`, `1h30m`, `1.5h`, `90 min`, `2 hours` -> seconds; None when empty or not a duration."""
    s = (s or "").strip().lower()
    if not s or s in ("none", "-", "n/a", "unknown"):
        return None
    parts = DUR_RE.findall(s)
    if not parts or DUR_RE.sub("", s).strip(" ,+and") != "":
        return None
    return int(sum(float(n) * (3600 if u.startswith("h") else 60) for n, u in parts))


def field(t, key, default=""):
    vals = t["fields"].get(key)
    return " ".join(vals).strip() if vals else default


EXT_DEP_RE = re.compile(r"\b([A-Za-z][\w.-]*):(M\d+)\b")


def split_ids(s):
    if not s or s.lower() in ("none", "-", "n/a"):
        return []
    return re.findall(r"M\d+", s)


def has_open_questions(t):
    vals = [v.lstrip("- ").strip().lower() for v in t["fields"].get("open questions", [])]
    vals = [v for v in vals if v]
    return bool(vals) and vals != ["none"]


# a model may carry a thinking level after @ (`codex: gpt-6.2-sol@low`); a pane id follows a space (` @pane:w1:p3`)
AGENT_RE = re.compile(r"([\w.-]+)\s*\(\s*([\w.-]+)(?:\s*:\s*([^\s)]+?))?(?:\s+@pane:([^\s)]+))?\s*\)")


def parse_agents(s):
    """`claude-1 (claude: sonnet), hermes-1 (hermes @pane:w1:p3)` -> {name: (kind, pane or None)}"""
    return {name: (kind.lower(), pane or None) for name, kind, _, pane in AGENT_RE.findall(s or "")}


def parse_models(s):
    """`claude-1 (claude: sonnet), codex-1 (codex)` -> {name: "sonnet" or None}: the model each pane was started with."""
    return {name: (model.lower() or None) for name, _, model, _ in AGENT_RE.findall(s or "")}


def parse_workers(s):
    return {name: kind for name, (kind, _) in parse_agents(s).items()}


# ---------------------------------------------------------------- commands
def plan_gates(get, quick, errors, warns):
    """The optional gate of a full plan (6.56.0): `Prototype: waiting|approved <path>`, a UI preview the developer
    approves before the run starts. Returns the prototype or None. (An old `QA:` header line is ignored.)"""
    proto = None
    pv = get("prototype")
    if pv and pv.split()[0].lower() not in ("none", "no", "-"):
        status, _, path = pv.partition(" ")
        path = path.strip().strip("`") or ".orchestrate/prototype.html"
        status = status.lower()
        if status not in ("waiting", "approved"):
            errors.append(f"Prototype must be `waiting <path>` or `approved <path>`, got {pv!r}")
        elif not (path.startswith(".orchestrate/") or path.startswith("docs/")) or ".." in path:
            errors.append(f"Prototype {path}: keep the UI preview in .orchestrate/ (never committed) or docs/, never "
                          f"inside the app's source folders")
        else:
            proto = {"status": status, "path": path}
            if not (ROOT / path).is_file():
                warns.append(f"Prototype {path} does not exist yet — write it before you ask the developer")
            if quick:
                warns.append("`Mode: quick` with a Prototype: a quick run has no UI preview step")
    return proto


def cmd_sync(args):
    plan = ORCH / "plan.md"
    if not plan.exists():
        others = other_plan_files()
        die("missing .orchestrate/plan.md" + (
            f" (found {', '.join(others[:3])}, but orch only reads plan.md: rename or copy it to plan.md)"
            if others else ""))
    plan_text = plan.read_text()
    cfg, tasks = parse_plan(plan_text)
    errors, warns = [], []
    newer = other_plan_files(plan.stat().st_mtime)
    if newer and finished_plan(ORCH):
        die(f"plan.md is still the plan of the finished run ({plan_branch(plan_text)}), and "
            f"{', '.join('.orchestrate/' + n for n in newer[:3])} {'is' if len(newer) == 1 else 'are'} newer. "
            f"orch reads only .orchestrate/plan.md, so a new plan under another name is never run or shown on the "
            f"board. If {'that is' if len(newer) == 1 else 'one of those is'} your new plan: keep the old one with "
            f"`mkdir -p .orchestrate/archive && mv .orchestrate/plan.md .orchestrate/archive/`, copy the new plan to "
            f".orchestrate/plan.md, and run `orch sync` again")
    if newer:
        warns.append(f"{', '.join(newer[:3])} {'is' if len(newer) == 1 else 'are'} newer than plan.md, but orch only "
                     f"reads plan.md. If that is the plan you mean, copy it to plan.md and run `orch sync` again")

    get = lambda k, d="": " ".join(cfg.get(k, [])).strip() or d
    branch = get("branch").split()[0] if get("branch") else die("plan header needs `Branch: feature/<slug>`")
    if branch.startswith("orch/"):
        warns.append(f"Branch {branch}: runs now use one feature branch — prefer `Branch: feature/<slug>` "
                     f"(orch no longer makes per-milestone branches either way)")
    if git("check-ref-format", "--branch", branch, cwd=ROOT, check=False).returncode != 0:
        errors.append(f"Branch {branch!r} is not a valid git branch name")
    if branch in protected_branches():
        errors.append(f"Branch {branch} is a protected branch: a run never works on it or pushes to it. {GUARD_RULE} "
                      f"Use `Branch: feature/<slug>` (or fix/<slug>)")
    commits = get("commits", "per-milestone").split()[0].lower()
    if commits not in ("per-milestone", "single"):
        errors.append(f"Commits must be per-milestone or single, got {commits!r}")
    title_m = re.search(r"(?m)^# Plan:\s*(.+?)\s*$", plan_text)
    mode = (get("mode", "full").split() or ["full"])[0].lower()
    if mode not in ("quick", "full"):
        errors.append(f"Mode must be quick or full, got {mode!r}")
    quick = mode == "quick"
    quick_because = get("quick because")
    isolation = get("isolation", "shared" if quick else "worktree").split()[0].lower()
    if isolation not in ("worktree", "shared"):
        errors.append(f"Isolation must be worktree or shared, got {isolation!r}")
    try:
        max_par = int(re.findall(r"\d+", get("max parallel", "2"))[0])
    except IndexError:
        max_par = 2
    if isolation == "shared":
        max_par = 1
    scope = get("scope", "warn").split()[0].lower()
    if scope not in ("warn", "strict"):
        errors.append(f"Scope must be warn or strict, got {scope!r}")
    risk_hold = not get("risk hold", "on").lower().startswith("off")
    try:
        par_checks = max(1, int(re.findall(r"\d+", get("parallel checks", "1"))[0]))
    except IndexError:
        errors.append(f"Parallel checks must be a number, got {get('parallel checks')!r}")
        par_checks = 1
    if isolation == "shared":
        par_checks = 1                     # one folder: two checks in it at once would see each other's files
    early_review = not get("early review", "on").lower().startswith("off")
    branch_check = (get("branch check", "auto").split() or ["auto"])[0].lower()
    if branch_check not in ("auto", "always"):
        errors.append(f"Branch check must be auto or always, got {branch_check!r}")
    auto_dispatch = not get("auto dispatch", "on").lower().startswith("off")
    budget_s = None
    if get("budget"):
        bm = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(h|m|min|hours?|minutes?)?\s*", get("budget"), re.I)
        if not bm:
            errors.append(f"Budget must look like `3h` or `90m`, got {get('budget')!r}")
        else:
            budget_s = max(1, int(float(bm.group(1)) * (60 if (bm.group(2) or "h").lower().startswith("m") else 3600)))
    workers = parse_agents(get("workers"))
    if not workers:
        errors.append("plan header needs `Workers: claude-1 (claude), codex-1 (codex)`")
    # a monorepo's sides: `Check frontend: cd web && pnpm test` + `Side: frontend` on a milestone checks only that side
    sides = {k[len("check "):].strip(): " ".join(v).strip() for k, v in cfg.items()
             if k.startswith("check ") and k != "check command" and " ".join(v).strip()}
    workspace = get("workspace") or None          # written by `orch sync` in a workspace of several repos
    ws_repos = workspace_repos(Path(workspace)) if workspace else {}
    if workspace and not ws_repos:
        errors.append(f"`Workspace: {workspace}` names a folder with no workspace plan (.orchestrate/workspace.json) — "
                      f"run `orch sync` in that folder")
    rev = get("reviewer", "none")
    rm = re.match(r"([\w.-]+)\s*\(", rev)
    reviewer = None if rev.lower().startswith("none") or not rm else rm.group(1)
    rev_kind, rev_pane = parse_agents(rev).get(reviewer, (None, None)) if reviewer else (None, None)
    lead = next(iter(parse_agents(get("lead")).items()), None)          # optional `Lead: lead (claude)`
    if get("lead") and not lead:
        errors.append("`Lead:` must look like `Lead: lead (claude)`")
    if lead:
        if lead[0] in workers:
            errors.append(f"lead {lead[0]!r} is also listed in Workers — the lead never codes in its own run")
        if lead[0] == reviewer:
            errors.append(f"lead {lead[0]!r} is also the Reviewer — the lead never reviews in its own run")
    reg = registry(required=False)
    cat = models_catalog()
    models = {**parse_models(get("workers")), **(parse_models(rev) if reviewer else {}), **parse_models(get("lead"))}
    unrated = set()
    for name, mid in models.items():
        why = model_denied(cat, mid)
        if why:
            errors.append(f"{name} runs {mid!r}, which the model policy does not allow (pattern {why!r}: "
                          f"{cat['policy'].get('deny_why', 'not allowed in runs')}) — pick another model (`orch models`)")
        elif mid and cat and model_tier(cat, mid) is None:
            unrated.add(mid)
            warns.append(f"{name} runs {mid!r}, which is not in the model catalog, so it has no tier — add it to "
                         f"{user_models_file()} (`orch models` shows the format)")
    tier_of = lambda name: model_tier(cat, models.get(name)) if models.get(name) else None
    lead_mode = get("lead mode", "events" if lead else "off").split()[0].lower()
    if lead_mode not in ("events", "off"):
        errors.append(f"Lead mode must be events or off, got {lead_mode!r}")
    if lead_mode == "events" and not lead:
        errors.append("`Lead mode: events` needs a `Lead: lead (<kind>)` header line")

    def detect(kind, pane, role):
        if pane:                       # addressed by pane id: herdr doesn't know it as an agent
            return False
        if reg is None:                # Python < 3.11: no registry, v4.2 behaviour
            return True
        if kind not in reg:
            warns.append(f"{role} kind {kind!r} is not in the agent registry (`orch agents`) — herdr may not "
                         f"watch it, so only its done file and time budget count")
            return False
        return bool(reg[kind].get("herdr_detect", True))

    ids = [t["id"] for t in tasks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        errors.append(f"duplicate task ids: {sorted(dupes)}")
    by_id = {t["id"]: t for t in tasks}
    # "Depends on: M1 (uses the API types M1 defines), M2 (needs the table)": reasons in parentheses
    deps = {t["id"]: split_ids(EXT_DEP_RE.sub("", re.sub(r"\([^)]*\)", "", field(t, "depends on", "none"))))
            for t in tasks}
    # "Depends on: backend:M2 (the endpoint)": a milestone of another repo in the same workspace
    ext_deps = {}
    for t in tasks:
        for repo_, mid in EXT_DEP_RE.findall(re.sub(r"\([^)]*\)", "", field(t, "depends on", "none"))):
            if repo_.lower() not in ws_repos:
                errors.append(f"{t['id']} depends on {repo_}:{mid}, but " + (
                    f"the workspace has no repo {repo_!r} (repos: {', '.join(ws_repos)})" if ws_repos else
                    "this run is not part of a workspace of several repos (write the repo:Mn form only there)"))
                continue
            ext_deps.setdefault(t["id"], []).append({"repo": repo_.lower(), "path": ws_repos[repo_.lower()],
                                                     "id": mid})
    side_of = {}
    for t in tasks:
        sd = field(t, "side").split()[0].lower() if field(t, "side") else None
        if sd and sd not in sides:
            errors.append(f"{t['id']} has `Side: {sd}`, but the plan has no `Check {sd}:` line"
                          + (f" (sides: {', '.join(sides)})" if sides else
                             " — add one, e.g. `Check frontend: cd frontend && npm test`"))
        side_of[t["id"]] = sd if sd in sides else None
    errors += name_clashes(workers, reviewer, lead[0] if lead else None, workspace)
    for t in tasks:
        raw = field(t, "depends on", "none")
        for d in deps[t["id"]]:
            if t["enabled"] and not re.search(rf"\b{d}\s*\(", raw):
                warns.append(f"{t['id']} depends on {d} without a reason — write `{d} (what it needs from {d})`")
    for tid, ds in deps.items():
        for d in ds:
            if d not in by_id:
                errors.append(f"{tid} depends on unknown task {d}")
            if d == tid:
                errors.append(f"{tid} depends on itself")

    # cycle detection
    color = {}
    def dfs(n, stack):
        color[n] = 1
        for d in deps.get(n, []):
            if d not in by_id:
                continue
            if color.get(d) == 1:
                errors.append("dependency cycle: " + " -> ".join(stack + [n, d]))
            elif not color.get(d):
                dfs(d, stack + [n])
        color[n] = 2
    for n in by_id:
        if not color.get(n):
            dfs(n, [])

    # transitive closure -> overlap warnings for tasks that can run in parallel
    def ancestors(n, seen=None):
        seen = set() if seen is None else seen
        for d in deps.get(n, []):
            if d in by_id and d not in seen:
                seen.add(d)
                ancestors(d, seen)
        return seen
    anc = {n: ancestors(n) for n in by_id}
    files = {n: {f.strip().strip("`") for f in re.split(r"[,\s]+", field(by_id[n], "likely files")) if f.strip()}
             for n in by_id}
    enabled = [t["id"] for t in tasks if t["enabled"]]
    parallel_pairs, hot_warned, any_parallel = [], set(), False
    for i, a in enumerate(enabled):
        for b in enabled[i + 1:]:
            if a in anc[b] or b in anc[a]:
                continue
            any_parallel = True
            common = files[a] & files[b]
            par = any(field(by_id[x], "parallel", "").lower().startswith("allow") for x in (a, b))
            if common and isolation == "worktree":
                warns.append(f"{a} and {b} both touch {sorted(common)}: " +
                             ("`Parallel: allow` runs them together — expect a merge conflict" if par else
                              "orch runs them one after the other (add `Depends on` to fix the order, or "
                              "`Parallel: allow` to run them together)"))
            if isolation == "shared":
                parallel_pairs.append((a, b))
            for x in (a, b):
                hot = sorted(f for f in files[x] if HOTSPOT_RE.search(f))
                if hot and isolation == "worktree" and x not in hot_warned:
                    hot_warned.add(x)
                    warns.append(f"{x} touches shared hotspot file(s) {hot} but can run in parallel with "
                                 f"{b if x == a else a} — move those edits into a scaffold milestone both depend on")
    # split for the team you have: idle coders on a chain, or parallel work with nobody to run it
    if len(workers) >= 2 and len(enabled) >= 2 and not any_parallel:
        warns.append(f"{len(workers)} coders but every milestone depends on the one before, so only one coder "
                     f"works at a time — if the feature spans backend and frontend, put the contract under "
                     f"Interfaces (or in a small contract milestone) so both sides can run in parallel")
    if len(workers) == 1 and any_parallel and isolation == "worktree":
        warns.append("1 coder: independent milestones will still run one at a time — "
                     "`Isolation: shared` is simpler unless you will add coders")
    if parallel_pairs:
        a, b = parallel_pairs[0]
        warns.append(f"{a} and {b} are independent — with `Isolation: worktree` they could run in parallel "
                     f"(shared mode runs one milestone at a time)")

    # the lead describes WHAT and WHY; coders decide HOW
    try:
        secs, _ = plan_sections()
    except Exception:
        secs = {}
    for tid in enabled:
        sec = secs.get(tid, "")
        if "```" in sec:
            warns.append(f"{tid} contains a code block — describe what and why; the coder decides how")
        elif re.search(r"(?im)^\s*(step\s*\d+\b|\d+\.\s*(create|add|implement|write|call|refactor|update|use|"
                       r"install|modify)\b)", sec):
            warns.append(f"{tid} reads like step-by-step implementation — state the goal and acceptance "
                         f"criteria; the coder decides how")

    for tid in enabled:
        crit = [v.lstrip("- ").strip() for v in by_id[tid]["fields"].get("acceptance criteria", [])]
        if not [c for c in crit if c and c.lower() != "none"]:
            warns.append(f"{tid} has no Acceptance criteria — the coder's result and the review check each one")

    # tiers: what each milestone asks of its coder's model, and whether the team can give it
    tiers, needs = {}, {}
    worker_ranks = [rank(tier_of(n)) for n in workers]
    for t in tasks:
        tid = t["id"]
        tv = (field(t, "tier", "any").split() or ["any"])[0].lower()
        if tv not in TIERS + ("any",):
            errors.append(f"{tid}: Tier must be small, medium or high, got {tv!r}")
            tv = "any"
        tiers[tid] = None if tv == "any" else tv
        needs[tid] = [n for n in re.split(r"[,\s]+", field(t, "needs").lower()) if n]
        bad = [n for n in needs[tid] if n not in NEEDS]
        if bad:
            warns.append(f"{tid}: Needs has unknown value(s) {bad} — use any of: {', '.join(NEEDS)}")
        if not t["enabled"] or not tiers[tid]:
            continue
        if not field(t, "model why"):
            warns.append(f"{tid} has `Tier: {tv}` but no `Model why:` — say in one line why this tier fits")
        if any(worker_ranks) and not any(r == 0 or r >= rank(tv) for r in worker_ranks):
            warns.append(f"{tid} asks for a {tv}-tier model, but no coder in Workers runs one — it will go to the "
                         f"strongest coder you have; start a coder with a {tv}-tier model (`orch models`) or lower the tier")
        elif not any(worker_ranks) and workers:
            warns.append(f"{tid} has `Tier: {tv}`, but Workers does not say which model each coder runs — write "
                         f"`name (kind: model)` so the tier can be honoured")
        if (field(t, "review", "no").lower().startswith("y") and reviewer and rank(tier_of(reviewer))
                and rank(tier_of(reviewer)) < rank(tv)):
            warns.append(f"{tid} is {tv}-tier work reviewed by a {tier_of(reviewer)}-tier model ({models[reviewer]}) — "
                         f"a reviewer weaker than the coder misses design errors")
    # `Model: gpt-6.2-sol@low` on a milestone: the developer locked it to coders running exactly that model
    locks = {}
    for t in tasks:
        mv = (field(t, "model").split() or [""])[0].strip("`").lower()
        if not mv or mv in ("any", "auto", "none"):
            continue
        locks[t["id"]] = mv
        why = model_denied(cat, mv)
        if why:
            errors.append(f"{t['id']} has `Model: {mv}`, which the model policy does not allow (pattern {why!r}) — "
                          f"pick another model (`orch plan team` lists them)")
        elif t["enabled"] and not any(models.get(n) == mv for n in workers):
            errors.append(f"{t['id']} has `Model: {mv}`, but no coder in Workers runs {mv} — "
                          f"`orch plan model {t['id']} {mv}` adds one, or `orch plan model {t['id']} auto` unlocks it")
    if lead and models.get(lead[0]) and rank(tier_of(lead[0])) not in (0, 3):
        warns.append(f"the lead runs {models[lead[0]]!r} ({tier_of(lead[0])} tier) — planning and coordination are "
                     f"high-tier work")

    # time estimates: the lead's guess per milestone and for the feature, held against the time orch measures
    estimates = {}
    for t in tasks:
        raw = field(t, "estimate")
        estimates[t["id"]] = parse_dur(raw)
        if raw and estimates[t["id"]] is None and raw.lower() not in ("none", "-", "n/a", "unknown"):
            errors.append(f"{t['id']}: Estimate must look like `40m`, `1h30m` or `2h`, got {raw!r}")
        elif not raw and t["enabled"]:
            warns.append(f"{t['id']} has no `Estimate:` — say how long it should take from dispatch to landed "
                         f"(e.g. `Estimate: 40m`), so the summary can compare it with the real time")
    feature_est = parse_dur(get("estimate"))
    if get("estimate") and feature_est is None:
        errors.append(f"Estimate must look like `2h` or `1h30m`, got {get('estimate')!r}")
    elif not get("estimate"):
        warns.append("plan header has no `Estimate:` — how long the whole feature should take, with parallel "
                     "milestones counted once (e.g. `Estimate: 2h`)")

    # the feature decides how many milestones there are: every split has to say what it buys
    if len(enabled) > 1:
        for tid in enabled:
            if not field(by_id[tid], "why separate"):
                warns.append(f"{tid} has no `Why separate:` — say why it is its own milestone (parallel work, a "
                             f"foundation others build on, too big for one sitting), or merge it into another")
    # a quick run: one small, clear milestone, the lead says why it is small, and nothing that needs the full process
    if quick:
        if not quick_because:
            errors.append("`Mode: quick` needs `Quick because: <what you found in the code that makes this small>` "
                          "— e.g. `Quick because: the column already exists, only the response changes`")
        # follow-ups added by `orch fix` after the quick milestone landed are not extra planned milestones
        try:
            fixes = {k for k, v in json.loads(STATE.read_text()).get("tasks", {}).items() if v.get("fix_of")}
        except (OSError, ValueError, AttributeError):
            fixes = set()
        planned = [tid for tid in enabled if tid not in fixes]
        if len(planned) > 1:
            errors.append(f"`Mode: quick` is one milestone, and this plan has {len(planned)} — put the small changes "
                          f"in one milestone (one acceptance criterion each), or use `Mode: full`")
        if isolation == "worktree":
            warns.append("`Mode: quick` with `Isolation: worktree`: one milestone needs no separate folder — "
                         "`Isolation: shared` skips the worktree and its setup")
        for tid in enabled:
            never = sorted({f"{what}: {f}" for f in files[tid] for rx, what in QUICK_NEVER if rx.search(f)})
            if never:
                errors.append(f"{tid} lists {', '.join(never)} — a quick run never touches these; use `Mode: full`")
            careful = sorted(f for f in files[tid] if QUICK_CAREFUL_RE.search(f))
            if careful:
                warns.append(f"{tid} lists {', '.join(careful)}, which looks like auth, payment or schema code — "
                             f"those take the full process; keep `Mode: quick` only if the change does not touch them")
            if has_open_questions(by_id[tid]):
                errors.append(f"{tid} has open questions — a quick run needs a clear change; answer them or use "
                              f"`Mode: full`")
    # full runs always have a reviewer: only the developer can drop it, and the plan says why
    if not quick and reviewer is None and not re.match(r"none\s*\(\s*developer\b[^)]*\w[^)]*\)", rev.strip(), re.I):
        errors.append("a full run always has a reviewer — add one (`Reviewer: reviewer (<kind>: <model>)`, "
                      "`orch team <kind>` picks one), or, only when the developer asked for no review, write "
                      "`Reviewer: none (developer: <why>)`")
    if not quick and reviewer is not None:
        skipped = [tid for tid in enabled if field(by_id[tid], "review", "").lower().startswith("n")]
        if skipped:
            warns.append(f"{', '.join(skipped)} say `Review: no` — a full run reviews every milestone, so they are "
                         f"reviewed anyway (only a quick run can skip the review)")
    proto = plan_gates(get, quick, errors, warns)
    # hard to undo (`Door: one-way (why)`): always waits for the developer's `orch approve` before it lands
    doors = {}
    for tid in ids:
        dv = field(by_id[tid], "door")
        if not dv:
            continue
        kind_ = re.match(r"\s*(one|two)[\s-]*way", dv, re.I)
        if not kind_:
            warns.append(f"{tid}: `Door: {dv}` — write `Door: one-way (why it is hard to undo)`, or leave the line out "
                         f"(easy to undo)")
            continue
        why_ = dv[kind_.end():].strip(" \t:-—–").strip()
        why_ = why_[1:-1].strip() if why_.startswith("(") and why_.endswith(")") else why_
        if kind_.group(1).lower() == "one":
            doors[tid] = why_
            if tid in enabled and not why_:
                warns.append(f"{tid} is `Door: one-way` without a reason — say why it is hard to undo, e.g. "
                             f"`Door: one-way (rewrites the orders table, 2M rows)`")
            if tid in enabled and quick:
                errors.append(f"{tid} is `Door: one-way` (hard to undo) — a quick run never is; use `Mode: full`")
            if tid in enabled and not risk_hold:
                warns.append(f"{tid} is `Door: one-way`, but `Risk hold: off` lets it land without your `orch approve`")
    for tid in ids:
        if tid in enabled and field(by_id[tid], "guard") and (reviewer is None or (
                quick and not field(by_id[tid], "review", "").lower().startswith("y"))):
            warns.append(f"{tid} has `Guard:`, but no reviewer reads its coder's proof that the guard works")
    # the repo's own words: the plan should use them, and a new word or decision needs a milestone that writes it down
    dst = {"docs": (get("docs").split() or [None])[0]}
    drel = docs_root(dst)[1]
    secs_all, glob_all = plan_sections()
    gl = glossary(dst)
    for tid in [*enabled, None]:
        text = glob_all if tid is None else re.split(r"(?im)^notes from user:", secs_all.get(tid, ""))[0]
        hits = sorted({(a, g["term"]) for g in gl for a in g["avoid"] if word_in(a, text) and not word_in(g["term"], a)})
        for a, term in hits:
            warns.append(f"{tid or 'Global instructions'} says {a!r}, but {drel}/glossary.md says to use {term!r} "
                         f"instead — use the project's word, or change the glossary on purpose")
    gloss_add = glossary_additions(plan_text)
    gpath = f"{drel}/glossary.md"
    if gloss_add and not any(path_allowed(gpath, files[tid]) for tid in enabled):
        warns.append(f"`## Glossary additions` lists {len(gloss_add)} new word(s), but no milestone has {gpath} in its "
                     f"Likely files — give the milestone that brings the word an acceptance criterion like "
                     f"\"{gpath} defines <word>\" and list the file")
    for tid in enabled:
        crit = " ".join(by_id[tid]["fields"].get("acceptance criteria", []))
        named = sorted(set(re.findall(re.escape(drel) + r"/(?:adr/[\w.\-]+\.md|glossary\.md|coding-standards\.md)", crit)))
        for pth in named:
            if not path_allowed(pth, files[tid]):
                warns.append(f"{tid}'s acceptance criteria name {pth}, which is not in its Likely files — add it, so "
                             f"the coder may write it")
    sk_all = None
    for tid in enabled:                        # `Skills:` names skills the repo has, and none that clash with a run
        names = skills_field(secs_all.get(tid, ""))[0] if tid in secs_all else []
        if not names:
            continue
        if sk_all is None:
            sk_all = project_skills(ROOT, registry(required=False) or {})
        have, clash = {x["name"] for x in sk_all}, clash_skills(sk_all)
        for n in names:
            okind, opath, _ = outside_skill(n)
            if okind:                          # `~/...` or `plugin:<p>:<s>`: a skill on this machine, not in the repo
                why = outside_clash(n, opath)
                if why:
                    warns.append(f"{tid} Skills: {n} does orch's job in a run ({why}) — leave it out")
                elif not opath:
                    warns.append(f"{tid} Skills: {n} is not on this machine")
            elif n in clash:
                warns.append(f"{tid} Skills: {n} does orch's job in a run ({clash[n]}) — leave it out")
            elif n not in have:
                warns.append(f"{tid} Skills: {n} is not a skill in this repo (`orch onboard skills` lists them)")
    # agent profiles (.orchestrate/profiles.md): a milestone's `Profile:` must name one; warn on a profile that is
    # set up wrong or repeats a rule AGENTS.md / CLAUDE.md / coding-standards.md already has
    prof_path, profs = load_profiles({"workspace": workspace})
    prof_of = {t["id"]: plan_profile(t) for t in tasks}
    used = sorted({prof_of[tid] for tid in enabled if prof_of[tid]})
    if any(prof_of[tid] for tid in enabled) and not prof_path:
        errors += [f"{tid} has `Profile: {prof_of[tid]}`, but there is no .orchestrate/profiles.md — write it, or "
                   f"use `Profile: none`" for tid in enabled if prof_of[tid]]
    elif prof_path:
        for tid in enabled:
            pn = prof_of[tid]
            if pn and pn not in profs:
                errors.append(f"{tid} has `Profile: {pn}`, but "
                              f"{'.orchestrate/profiles.md' if prof_path.parent == ORCH else short(prof_path)} has no `## {pn}` "
                              f"(profiles: {', '.join(profs) or 'none'})")
            elif pn in ("reviewer", "all"):
                errors.append(f"{tid} has `Profile: {pn}`: that profile goes into every "
                              f"{'review' if pn == 'reviewer' else 'coder task'} by itself — give the milestone a coder "
                              f"profile or `Profile: none`")
            elif pn:
                pr = profs[pn]
                ok_owns = [o for o in pr["owns"] if not owns_problem(o)]
                outside = sorted(f for f in files[tid] if ok_owns and not owns_match(f, ok_owns)
                                 and not any(path_allowed(o, [f]) for o in ok_owns))
                if outside:
                    warns.append(f"{tid}'s Likely files {outside} are outside profile {pn}'s folders "
                                 f"({', '.join(pr['owns'])}) — another profile, or add the folder to its Owns")
                rp = field(by_id[tid], "repo").split()
                if pr["repo"] and rp and rp[0].lower() != pr["repo"].lower():
                    warns.append(f"{tid} is `Repo: {rp[0]}` but profile {pn} is for repo {pr['repo']}")
        house = None
        two = {}
        for pn in [*used, *(["reviewer"] if "reviewer" in profs and reviewer else []), *(["all"] if "all" in profs else [])]:
            pr = profs.get(pn)
            if not pr or pn in two:
                continue
            two[pn] = True
            if pr["unknown"]:
                warns.append(f"profile {pn}: unknown line(s) {', '.join(pr['unknown'])} — a profile has Role, Owns, "
                             f"Check, Skills, Rules, Review, Repo" + (", Hide keys" if pn == "all" else ""))
            if pr["hide keys"] and pn != "all":
                warns.append(f"profile {pn}: `Hide keys:` only works in `## all` (it applies to every check)")
            if not (pr["rules"] or pr["owns"] or (pn == "reviewer" and pr["role"]) or (pn == "all" and pr["hide keys"])):
                warns.append(f"profile {pn} has no Rules and no Owns, so it adds nothing — give it this part's rules")
            if pr["size"] > PROFILE_MAX_CHARS:
                warns.append(f"profile {pn} is {pr['size']} characters (over {PROFILE_MAX_CHARS}): it goes into every "
                             f"brief it is used for — keep only the rules for this part")
            for o in pr["owns"]:
                bad = owns_problem(o)
                if bad:
                    errors.append(f"profile {pn} Owns: {o} {bad}")
                    continue
                try:
                    there = (ROOT / o).exists() or any(ROOT.glob(o.rstrip("/")))
                except (ValueError, NotImplementedError, OSError):
                    there = False
                if not there:
                    warns.append(f"profile {pn} owns {o}, which is not in this repo — renamed or moved?")
            for n in pr["skills"]:
                kind_, path_, _ = outside_skill(n)
                if kind_ and not path_:
                    warns.append(f"profile {pn} Skills: {n} is not on this machine")
                elif kind_ and outside_clash(n, path_):
                    warns.append(f"profile {pn} Skills: {n} does orch's job in a run ({outside_clash(n, path_)}) — "
                                 f"leave it out")
                elif not kind_:
                    if sk_all is None:
                        sk_all = project_skills(ROOT, registry(required=False) or {})
                    have, clash = {x["name"] for x in sk_all}, clash_skills(sk_all)
                    if n in clash:
                        warns.append(f"profile {pn} Skills: {n} does orch's job in a run ({clash[n]}) — leave it out")
                    elif n not in have:
                        warns.append(f"profile {pn} Skills: {n} is not a skill in this repo (`orch onboard skills` "
                                     f"lists them; a personal one is written `~/.claude/skills/{n}`)")
            if house is None:
                house = house_rule_lines(dst)
            for r in pr["rules"] + pr["review"]:
                if _norm_rule(r) in house:
                    warns.append(f"profile {pn}: \"{r[:80]}\" is already in {house[_norm_rule(r)]} — remove it from "
                                 f"the profile (coders read {house[_norm_rule(r)]} anyway)")
        warns += [f"profiles.md has two `## {pn}` sections: only the last one counts — merge them into one"
                  for pn, pr in profs.items() if pr.get("dup")]
        all_r = {_norm_rule(r) for r in (profs.get("all") or {}).get("rules", [])}
        for pn in used:
            for r in (profs.get(pn) or {}).get("rules", []):
                if pn != "all" and _norm_rule(r) in all_r:
                    warns.append(f"profile {pn}: \"{r[:80]}\" is already in `## all`, which every coder gets — remove it")
        seen_rule = {}
        for pn, pr in profs.items():
            if pn in ("reviewer", "all"):
                continue
            for r in pr["rules"]:
                seen_rule.setdefault(_norm_rule(r), []).append(pn)
        for r, names in seen_rule.items():
            if len(names) > 1 and any(n in used for n in names):
                warns.append(f"profiles {', '.join(names)} all have the rule \"{r[:80]}\": a rule for the whole repo "
                             f"belongs in AGENTS.md (your call; orch never edits it)")
    max_tasks = int(os.environ.get("ORCH_MAX_TASKS", "0") or 0)     # no limit unless you set one
    # skills per milestone (6.52.0): the set each one gets (saved below, so fixes and reviews use the same one), the
    # matches the plan left out (for the lead to decide on), and skills orch can't hand over (the milestone waits)
    skill_sets, skill_miss, skill_notes = {}, {}, []
    if sk_all is None:
        sk_all = project_skills(ROOT, registry(required=False) or {})
    cards = skill_cards(skills=sk_all) if sk_all else {}
    for tid in enabled:
        sec = secs_all.get(tid, "")
        chosen, left = resolve_skills(sec, profs.get(prof_of.get(tid)) if prof_of.get(tid) else None, cards)
        skill_sets[tid] = chosen
        for c in chosen:
            cd = cards.get(c["name"])
            if cd and cd["empty"]:
                warns.append(f"{tid} Skills: {c['name']} has almost nothing in its SKILL.md ({cd['words']} words): "
                             f"the coder gets nothing from it — fill it in, or leave it out")
        miss = skills_missing([c["name"] for c in chosen], sk_all)
        if miss:
            skill_miss[tid] = miss
            warns.append(f"{tid} waits (SKILL-MISSING " + ", ".join(f"{n}: {w}" for n, w in miss)
                         + "): fix its Skills: line (or its profile's), or restore the file, then `orch sync`")
        auto = [c for c in chosen if c["from"] == "auto"]
        if auto or left:
            skill_notes.append(f"SKILLS {tid}: " + "; ".join(
                ([f"orch added {', '.join(c['name'] + ' (' + c['why'] + ')' for c in auto)}"] if auto else [])
                + ([f"also found {', '.join(n + ' (' + w + ')' for n, w, _ in left)}: open its SKILL.md and add it "
                    f"to Skills:, or write `(not <name>: <why>)` there"] if left else [])))
        gap = field(by_id[tid], "skill gap")
        if gap and gap.lower() not in ("none", "-"):
            skill_notes.append(f"SKILL GAP {tid}: {gap} (after the run, `orch lead onboard` can propose a skill for it; "
                               f"written only with the developer's OK)")
    if max_tasks and len(enabled) > max_tasks:
        warns.append(f"{len(enabled)} enabled milestones (> ORCH_MAX_TASKS={max_tasks}). Merge coupled milestones "
                     f"or split the feature into separate runs")

    if errors:
        for e in errors:
            print("ERROR:", e)
        sys.exit(2)

    old = json.loads(STATE.read_text()) if STATE.exists() else {}
    old_tasks = old.get("tasks", {})
    base = get("base") or old.get("base")
    if base and base.split()[0] == branch:
        errors.append(f"Base and Branch are both {branch!r}")
    if base and git("check-ref-format", "--branch", base.split()[0], cwd=ROOT, check=False).returncode != 0:
        errors.append(f"Base {base!r} is not a valid git branch name")
    if errors:
        for e in errors:
            print("ERROR:", e)
        sys.exit(2)
    st = {
        "branch": branch,
        "base": base.split()[0] if base else None,
        "title": title_m.group(1) if title_m else branch,
        "commits": commits,
        "mode": mode,
        "orch_mode": plan_orch_mode(old, branch, lead[1][0] if lead else None),   # panes, or subagent (Pi leads only)
        "quick_because": quick_because if quick else None,
        "green_tree": old.get("green_tree"),
        "integration_broken": old.get("integration_broken"),
        "schema": STATE_SCHEMA,
        "notified": old.get("notified", []),
        "merging": old.get("merging"),
        "root_setup_hash": old.get("root_setup_hash"),
        "run": old.get("run", {}),
        "isolation": isolation,
        "max_parallel": max_par,
        "setup_inputs": [p.strip("`") for p in re.split(r"[,\s]+", get("setup inputs")) if p.strip("`")],
        "scope": scope,
        "risk_hold": risk_hold,
        "docs": (get("docs").split() or [None])[0],        # where the repo keeps glossary.md, adr/, coding-standards.md
        "glossary_additions": gloss_add,
        "parallel_checks": par_checks,
        "early_review": early_review,
        "branch_check": branch_check,
        "auto_dispatch": auto_dispatch,
        "budget_s": budget_s,
        "estimate_s": feature_est,
        "check": get("check command"),
        "sides": sides,
        "workspace": workspace,
        "setup": get("setup command", "none"),
        "reviewer": reviewer,
        "reviewer_info": ({"kind": rev_kind, "pane": rev_pane, "detect": detect(rev_kind, rev_pane, "Reviewer"),
                           "model": models.get(reviewer), "tier": tier_of(reviewer),
                           **({k: v for k, v in (old.get("reviewer_info") or {}).items()
                               if k in ("cooldown_until", "cooldown_reason", "ctx", "compacting") and v is not None}
                              if old.get("reviewer") == reviewer else {})}
                          if reviewer else None),
        "reviewer_busy": old.get("reviewer_busy") if old.get("reviewer") == reviewer else None,
        "lead": ({"name": lead[0], "kind": lead[1][0],
                  **({"pane": lead[1][1]} if lead[1][1] else {}),
                  **({"model": models[lead[0]], "tier": tier_of(lead[0])} if models.get(lead[0]) else {}),
                  **({"detect": False} if lead_mode == "events" and not detect(lead[1][0], lead[1][1], "Lead") else {})}
                 if lead else None),
        "lead_mode": lead_mode,
        "lead_events": old.get("lead_events", []),
        "story": old.get("story", []),
        "lead_seq": old.get("lead_seq", 0),
        "lead_wake": old.get("lead_wake"),
        "lead_ready_told": old.get("lead_ready_told"),
        "compact_told": old.get("compact_told") or [],
        "lead_compact": old.get("lead_compact") if old.get("branch") == branch else None,
        "lead_rules": old.get("lead_rules") if old.get("branch") == branch else None,
        "tree_task": old.get("tree_task"),
        **({"prototype": proto} if proto else {}),
        "workers": {},
        "order": ids,
        "tasks": {},
    }
    for name, (kind, pane) in workers.items():
        ow = old.get("workers", {}).get(name, {})
        st["workers"][name] = {"kind": kind, "task": ow.get("task"), "cooldown_until": ow.get("cooldown_until", 0),
                               "cooldown_reason": ow.get("cooldown_reason", ""),
                               **({"off": ow["off"]} if ow.get("off") else {}),     # kept until `orch bench <w> on`
                               **({"stopping": ow["stopping"]} if ow.get("stopping") else {}),   # told to stop
                               **({k: ow[k] for k in ("ctx", "compacting") if ow.get(k)}
                                  if ow.get("kind") in (None, kind) else {}),     # what its chat holds
                               "dir": ow.get("dir"), "setup_done": ow.get("setup_done", False),
                               "setup_hash": ow.get("setup_hash"), "delivery_fails": ow.get("delivery_fails", 0),
                               "pane": pane, "detect": detect(kind, pane, "Workers"),
                               "model": models.get(name), "tier": tier_of(name)}
    for t in tasks:
        tid = t["id"]
        o = old_tasks.get(tid, {})
        status = o.get("status", "pending")
        if not t["enabled"] and status not in ACTIVE | TERMINAL_OK:
            status = "skipped"
        elif t["enabled"] and status == "skipped":
            status = "pending"
        q = has_open_questions(t)
        miss = skill_miss.get(tid) if t["enabled"] else None
        if status == "pending" and (q or miss):
            status = "needs-answer"
        elif status == "needs-answer" and not q and not miss:
            status = "pending"
        st["tasks"][tid] = {
            **o,  # keep runtime fields (last_report, review_ok, conflicts, ...)
            "title": t["title"], "deps": deps[tid],
            "prefer": field(t, "prefer", "any").split()[0].lower() if field(t, "prefer", "any") else "any",
            # full runs: every milestone is reviewed; quick runs only with `Review: yes` (`quick review:`)
            "review": reviewer is not None and (not quick or field(t, "review", "no").lower().startswith("y")),
            "status": o.get("status", "pending"), "reason": o.get("reason", ""),
            "worker": o.get("worker"), "dir": o.get("dir"), "attempt": o.get("attempt", 0),
            "fix": o.get("fix", 0), "review_round": o.get("review_round", 0),
            "wait": o.get("wait"),
            "files": sorted(files[tid]),
            "parallel": field(t, "parallel", "").lower().startswith("allow"),
            "tier": tiers[tid], "needs": needs[tid], "model_why": field(t, "model why"),
            "role": field(t, "role") or (profs[prof_of[tid]]["role"] if prof_of.get(tid) in profs else ""),
            "model": locks.get(tid),          # locked by the developer: only coders on this model take it
            "estimate_s": estimates[tid],
            # for the developer (`orch plan show`): the milestone in plain words, and the plan's own reasons
            "plain": field(t, "plain"), "why_sep": field(t, "why separate"), "deps_text": field(t, "depends on"),
            # hard to undo: always held for `orch approve`, with the coder's proof (None = easy to undo)
            "door": "one-way" if tid in doors else None, "door_why": doors.get(tid) or None,
            # a check meant to stop something: its coder shows it fails when the guard is broken (pass-fail-pass)
            "guard": field(t, "guard") or None,
            "side": side_of.get(tid), "ext_deps": ext_deps.get(tid) or [],
        }
        if prof_of.get(tid) in profs:          # `Profile:`: only when the plan names one, so old state stays as it was
            st["tasks"][tid]["profile"] = prof_of[tid]
            pc = profs[prof_of[tid]]["check"]
            if pc and pc.lower() not in ("none", "-") and not side_of.get(tid):
                st["tasks"][tid]["pcheck"] = pc
            else:
                st["tasks"][tid].pop("pcheck", None)
        else:
            for k in ("profile", "pcheck"):
                st["tasks"][tid].pop(k, None)
        if status in ("pending", "needs-answer", "skipped"):     # not sent yet: its skill set may still change
            if skill_sets.get(tid):
                st["tasks"][tid]["skills"] = skill_sets[tid]
            else:
                st["tasks"][tid].pop("skills", None)
        if status != st["tasks"][tid]["status"]:
            move(st, tid, status, {"skipped": "unticked in plan.md", "needs-answer": (
                 "SKILL-MISSING " + ", ".join(f"{n} ({w})" for n, w in miss) + ": fix its Skills: line or restore "
                 "the file, then `orch sync`" if miss and not q else "open questions in plan.md")}
                 .get(status, ""), force=True)
    for tid, t in st["tasks"].items():
        skipped = [d for d in t["deps"] if st["tasks"][d]["status"] == "skipped"]
        if skipped and t["status"] in ("pending", "needs-answer"):
            move(st, tid, "needs-answer", f"depends on skipped {', '.join(skipped)} — ask the developer", force=True)
            warns.append(f"{tid} depends on skipped {skipped}")
    # a coder (or the reviewer) can't stay tied to a milestone that left the plan or is no longer in progress
    for name, w in st["workers"].items():
        held = st["tasks"].get(w["task"]) if w.get("task") else None
        if w.get("task") and (held is None or held["status"] not in ACTIVE or held.get("worker") != name):
            warns.append(f"{name} was holding {w['task']}, which is no longer in progress — freed")
            w["task"] = None
    rb = st["tasks"].get(st["reviewer_busy"]) if st.get("reviewer_busy") else None
    if st.get("reviewer_busy") and (rb is None or rb["status"] != "reviewing"):
        st["reviewer_busy"] = None
    # a coder works from the task.md it got; a plan.md edit made meanwhile does not reach it by itself
    secs_, glob_ = plan_sections()
    for tid, t in st["tasks"].items():
        if t.get("task_src") and holds(st, tid) and tid in secs_ and task_source(secs_[tid], glob_) != t["task_src"]:
            warns.append(f"{tid} changed in plan.md, but {t['worker']} is already working from its old task.md, which "
                         f"is not rewritten while it works. To give it the new text: `orch set {tid} paused`, then "
                         f"`orch dispatch {tid}` (its work so far is kept). Or let it finish and send the change "
                         f"after it lands: `orch fix {tid} \"<the change>\"`")
    migrate(st)
    save(st)
    for w in warns:
        print("WARN:", w)
    for n in skill_notes:
        print(n)
    print(f"OK: {len(tasks)} tasks, " + ("mode=quick, " if quick else "") + f"isolation={isolation}, max_parallel={max_par}, "
          f"workers={list(workers)}, reviewer={reviewer}" + (f", lead={lead[0]}" if lead else ""))


# ---------------------------------------------------------------- git: one feature branch, hidden refs per milestone
def task_ref(st, tid):
    """Hidden ref holding Mn's work in progress (for review, parked, waiting for a fix): never a branch, never pushed."""
    return f"{REF_NS}/{st['branch'].replace('/', '-')}/{tid}"


def ref_ok(ref, cwd=None):
    return git("rev-parse", "--verify", "--quiet", ref + "^{commit}", cwd=cwd or ROOT, check=False).returncode == 0


def legacy_branch(st, tid):
    """Task branch name used before 4.5 (orch/<slug>-Mn); read once so in-flight runs keep their work."""
    return f"refs/heads/{st['branch']}-{tid}"


def work_ref(st, tid):
    """Where Mn's saved work lives: its hidden ref, else a pre-4.5 task branch, else None."""
    for ref in (task_ref(st, tid), legacy_branch(st, tid)):
        if ref_ok(ref):
            return ref
    return None


def ahead_of_branch(st, d):
    """True if HEAD in d has commits the feature branch doesn't."""
    r = git("rev-list", "--count", f"{st['branch']}..HEAD", cwd=d, check=False)
    return r.returncode == 0 and r.stdout.strip() not in ("", "0")


def wip_commit(d, msg):
    """Internal commit that only ever lands on a hidden ref (hooks skipped: it is not a real commit)."""
    git("add", "-A", cwd=d)
    r = git("commit", "-q", "--no-verify", "-m", msg, cwd=d, check=False)
    if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
        die(r.stdout + r.stderr)


def stash_to_ref(st, tid):
    """Shared mode: move the tree's uncommitted work into Mn's hidden ref and leave the tree clean."""
    if not is_dirty(ROOT):
        return False
    git("stash", "push", "--include-untracked", "-q", "-m", f"orch {tid}", cwd=ROOT)
    sha = git("rev-parse", "stash@{0}", cwd=ROOT).stdout.strip()
    git("update-ref", task_ref(st, tid), sha, cwd=ROOT)
    git("stash", "drop", "-q", cwd=ROOT)
    return True


def restore_stash(st, tid):
    """Shared mode: put Mn's parked work back into the (clean) tree and drop its ref."""
    ref = task_ref(st, tid)
    sha = git("rev-parse", ref, cwd=ROOT).stdout.strip()
    r = git("stash", "apply", "-q", sha, cwd=ROOT, check=False)
    if r.returncode != 0:
        git("reset", "--hard", "-q", "HEAD", cwd=ROOT)
        git("clean", "-fdq", cwd=ROOT)        # the tree was clean before the apply: only its leftovers go
        die(f"could not restore {tid}'s parked work: it conflicts with what landed since. It is kept in {ref} "
            f"(`git stash apply {sha}` to look at it)\n{r.stdout}{r.stderr}")
    git("update-ref", "-d", ref, cwd=ROOT)


def rescue_ref(st, who):
    """A hidden ref for unsaved files orch found and could not give to a milestone. Kept by `orch finish`."""
    ref = f"{REF_NS}/{st['branch'].replace('/', '-')}/rescue-{who}-{time.strftime('%Y%m%d-%H%M%S')}"
    n = 1
    while ref_ok(ref if n == 1 else f"{ref}-{n}"):       # never write over an earlier rescue
        n += 1
    return ref if n == 1 else f"{ref}-{n}"


def _last_task_of(st, name):
    """The milestone this coder worked on most recently (by its recorded attempts), or None."""
    best = (0, None)
    for tid in st["order"]:
        ends = [a.get("end", 0) for a in st["tasks"][tid].get("attempts") or []
                if a.get("kind") == "coder" and a.get("agent") == name]
        if ends and max(ends) > best[0]:
            best = (max(ends), tid)
    return best[1]


def save_stray(st, name, rescue=True):
    """Worktree mode: a coder that holds no milestone has uncommitted files in its folder (it kept working after
    its milestone was parked, or the machine went down). Save them into the milestone they belong to: the one
    whose saved work this folder is on, else the one this coder worked on last if nothing of it was saved yet.
    When orch can't tell whose they are, they go to a rescue ref (rescue=True) or stay where they are.
    Returns a line saying what happened, or None when there was nothing to save."""
    w = st["workers"].get(name) or {}
    d = w.get("dir")
    if st["isolation"] != "worktree" or w.get("task") or not d or not Path(d).exists() or not is_dirty(d):
        return None
    head = git("rev-parse", "HEAD", cwd=d).stdout.strip()
    owner = None
    for tid in st["order"]:
        if st["tasks"][tid]["status"] in RESTING and ref_ok(task_ref(st, tid)) and \
                git("rev-parse", task_ref(st, tid), cwd=ROOT).stdout.strip() == head:
            owner = tid
            break
    if not owner:
        last = _last_task_of(st, name)
        lt = st["tasks"].get(last) or {}
        if last and lt["status"] in RESTING and lt.get("last_worker") == name and not lt.get("worker") \
                and not work_ref(st, last) and not ahead_of_branch(st, d):
            owner = last
    if owner:
        wip_commit(d, f"orch wip {owner}: files written after it was parked")
        git("update-ref", task_ref(st, owner), "HEAD", cwd=d)
        return f"SAVED {name}'s unsaved files into {owner}'s saved work ({task_ref(st, owner)})"
    if not rescue:
        return None
    ref = rescue_ref(st, name)
    wip_commit(d, f"orch rescue: unsaved files found in {name}'s folder")
    git("update-ref", ref, "HEAD", cwd=d)
    return (f"RESCUED {name}'s unsaved files: orch can't tell which milestone they belong to, so they are kept in "
            f"{ref} (`git show --stat {ref}` to look)")


def shared_fold(st, tid):
    """Shared mode: the main folder has uncommitted files that belong to Mn (written after Mn was parked). Add
    them to Mn's saved work and leave the folder clean. If they can't be combined with what was saved before,
    the newer files are kept in a rescue ref. Returns a line saying what happened."""
    ref = task_ref(st, tid)
    if not ref_ok(ref):
        stash_to_ref(st, tid)
        return f"SAVED the unsaved files in the main folder into {tid}'s saved work ({ref})"
    old = git("rev-parse", ref, cwd=ROOT).stdout.strip()
    git("stash", "push", "--include-untracked", "-q", "-m", f"orch {tid} later", cwd=ROOT)
    new = git("rev-parse", "stash@{0}", cwd=ROOT).stdout.strip()
    keep = rescue_ref(st, tid)
    git("update-ref", keep, new, cwd=ROOT)       # safe before anything else is tried
    git("stash", "drop", "-q", cwd=ROOT)

    def wipe():
        git("reset", "--hard", "-q", "HEAD", cwd=ROOT)
        git("clean", "-fdq", cwd=ROOT)           # only what the applies below put there: both are kept in refs
    if git("stash", "apply", "-q", old, cwd=ROOT, check=False).returncode == 0 and \
            git("stash", "apply", "-q", new, cwd=ROOT, check=False).returncode == 0:
        stash_to_ref(st, tid)                    # both together are Mn's saved work now
        git("update-ref", "-d", keep, cwd=ROOT)
        return f"SAVED the unsaved files in the main folder into {tid}'s saved work ({ref})"
    wipe()
    return (f"RESCUED the unsaved files in the main folder: they don't fit on top of {tid}'s saved work, so they "
            f"are kept in {keep} (`git stash show -p {new[:12]}` to look); {tid} keeps its earlier saved work")


def interrupt_keys(kind):
    """The keys that stop the agent's current step (a registry setting per kind, `interrupt_keys`); default Esc."""
    v = (registry(required=False) or {}).get(kind) or {}
    keys = v.get("interrupt_keys")
    return [str(k) for k in keys] if isinstance(keys, list) and keys else ["esc"]


def interrupt(st, agent):
    """Press the agent's interrupt key(s) in its pane, like a person pressing Esc. A typed message is not a stop:
    an agent busy with a step only reads it after that step (agy queues it), so the key comes first.
    Returns the keys sent, or None when herdr could not send them."""
    info = agent_info(st, agent)
    keys = interrupt_keys(info.get("kind"))
    pane = info.get("pane")
    try:
        if _use_hc():
            target = pane or _hc_target(agent)[0] or agent
            _herdr_run([HC, "keys", target, *keys])
        else:
            _herdr_run([HERDR, "pane", "send-keys", pane, *keys] if pane else [HERDR, "agent", "send-keys", agent, *keys])
    except DeliveryError:
        return None
    return keys


def busy_word(s):
    return word(s, "working", "blocked")


def stop_coder(st, agent, tid, status, reason):
    """Stop a coder whose milestone was just paused or failed (or moved to another coder). Only when it is (or may
    be) still working. It gets the interrupt key first, then the STOP note; whatever it writes anyway is saved the
    next time the milestone or its folder is used. Returns None (nothing to stop) or
    {"keys": [...] or None, "idle": bool, "note": bool, "watched": bool}."""
    watch = watched(st, agent)
    if watch:
        s = herdr_state(agent)
        if s is None or (status != "pending" and not busy_word(s)):
            return None
    keys = interrupt(st, agent)
    idle = False
    if watch:
        end = time.time() + (0 if os.environ.get("ORCH_DRIVER") else HALT_WAIT_S)   # the event manager never waits
        while True:
            s = herdr_state(agent)
            if s is None or not busy_word(s):
                idle = True
                break
            if time.time() >= end:
                break
            time.sleep(0.5)
    why = " ".join((reason or status).split())[:160]
    try:
        deliver(st, agent, f"STOP: {tid} is {status} ({why}). orch interrupted you: stop working on it now and do "
                           f"not change any more files. What you did so far is saved. You get a new prompt if it "
                           f"continues.")
        note = True
    except DeliveryError:
        note = False
    return {"keys": keys, "idle": idle, "note": note, "watched": watch}


def still_stopping(st, name, w=None):
    """True while a coder that was told to stop may still be working: herdr shows it working (or blocked), or it
    went idle less than ORCH_HALT_SETTLE_S after the stop. Such a coder is busy: it gets no new work."""
    w = w if w is not None else st["workers"].get(name) or {}
    h = w.get("stopping")
    if not h or not w.get("detect", True):
        return False
    s = herdr_state(name)
    if s is None:                       # no agent left in herdr: nothing is running there
        return False
    if busy_word(s):
        return True
    # idle now: free once it has stayed idle long enough. The event manager records since when it has seen it idle
    # (a working reading in between starts the count again), so one idle blink between two steps does not free it
    return now() - (h.get("idle_since") or h.get("ts", 0)) < HALT_SETTLE_S


def stopping_line(st, name, w):
    h = w.get("stopping") or {}
    return (f"stopping {h.get('task') or '?'} (told to stop {_fmt_secs(now() - h.get('ts', now()))} ago; "
            f"it gets no new work until herdr shows it idle — `orch free {name}` if you checked its pane)")


# ---------------------------------------------------------------- compacting a coder's or the reviewer's chat
# Every job orch gives a coder or the reviewer is written down in files (task.md, task.json, fix and review files),
# so the chat itself only holds what the agent did on its LAST milestone. Before the agent starts a different
# milestone (and as soon as the milestone it worked on has landed) orch types its tool's compact command
# (`/compact` in Claude Code, Codex and AGY): the tool replaces the long chat with a short summary. Only when herdr
# shows the agent idle, never while it works (the lead only once, after go: see below). A fix or review round of the SAME milestone keeps
# the chat. `orch config compact off` (or ORCH_COMPACT=0) turns it off; `compact = ""` in agents.toml turns it off
# for one tool.

def compact_on():
    env = os.environ.get("ORCH_COMPACT")
    if env in ("0", "1"):
        return env == "1"
    return settings_load().get("compact", True) is not False


_VERSIONS = {}


def _version_of(binary):
    """The x.y.z version `<binary> --version` prints, or None (asked once per process)."""
    if binary not in _VERSIONS:
        _VERSIONS[binary] = _ask_version(binary)
    return _VERSIONS[binary]


def _ask_version(binary):
    try:
        r = subprocess.run([binary, "--version"], text=True, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", (r.stdout or "") + (r.stderr or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def compact_command(st, kind):
    """(command, None) when orch can compact this kind of agent, else (None, why). A tool whose registry entry has
    `compact_min_version` is asked its version (once per process); too old or unknown: no compacting."""
    if not compact_on():
        return None, "turned off (`orch config compact on` turns it on)"
    v = (registry(required=False) or {}).get(kind) or {}
    cmd = str(v.get("compact") or "").strip()
    if not cmd:
        return None, f"{kind} has no compact command in the agent list"
    need_v = str(v.get("compact_min_version") or "").strip()
    if need_v:
        have = _version_of(v.get("binary", kind))
        want = tuple(int(x) for x in re.findall(r"\d+", need_v)[:3])
        if not have or have < want:
            return None, (f"{kind} {'.'.join(map(str, have))} is older than {need_v}, the first version with {cmd}"
                          if have else f"could not read {kind}'s version (`{v.get('binary', kind)} --version`); "
                          f"{cmd} needs {need_v} or newer")
    return cmd, None


def compact_unsupported(st, name, kind):
    """Why this agent's chat can't be compacted although its tool has a compact command (an old version), or None."""
    v = (registry(required=False) or {}).get(kind) or {}
    if not compact_on() or not str(v.get("compact") or "").strip():
        return None
    return compact_command(st, kind)[1]


def compact_agents(st):
    """(name, info dict, holds a job) for every coder and the reviewer. The lead is compacted only once, after go
    (tend_lead_compact)."""
    out = [(n, w, bool(w.get("task"))) for n, w in st.get("workers", {}).items()]
    if st.get("reviewer") and st.get("reviewer_info") is not None:
        out.append((st["reviewer"], st["reviewer_info"], bool(st.get("reviewer_busy"))))
    return out


def still_compacting(st, name, w=None):
    """True while an agent that got the compact command may still be compacting: herdr shows it working, or it has
    been idle for less than COMPACT_SETTLE_S. Such an agent is busy: it gets no new work."""
    w = w if w is not None else agent_info(st, name)
    h = (w or {}).get("compacting")
    if not h or not w.get("detect", True):
        return False
    if now() - h.get("ts", 0) > COMPACT_MAX_S:
        return False
    s = herdr_state(name)
    if s is None:
        return False
    if busy_word(s):
        return True
    return now() - (h.get("idle_since") or h.get("ts", 0)) < COMPACT_SETTLE_S


def compact_due(st, name, w, next_tid=None):
    """The compact command to send now, or None. Due when the agent's chat holds another milestone than next_tid
    (or, with no next_tid, a milestone that has landed), it holds no job, and herdr shows it idle."""
    ctx = w.get("ctx")
    if not ctx or ctx == next_tid or w.get("compacting") or not w.get("detect", True) or w.get("off"):
        return None
    if next_tid is None and (st["tasks"].get(ctx) or {}).get("status", "merged") not in ("merged", "skipped"):
        return None
    if w.get("stopping") or cooling(name, w):
        return None
    cmd, _ = compact_command(st, w.get("kind"))
    if not cmd:
        return None
    s = herdr_state(name)
    if s is None or busy_word(s):
        return None
    return cmd


def start_compact(st, name, w, cmd, before=None):
    """Type the compact command into the agent's pane. The caller saves the state. Returns True when it was sent."""
    after = w.get("ctx")
    try:
        deliver(st, name, cmd)
    except DeliveryError:
        return False
    w["compacting"] = {"ts": now(), "after": after, "cmd": cmd, "before": before}
    story_note(st, f"{name} finished {after}: orch sent {cmd} so its chat does not keep growing"
               + (f" (before it starts {before})" if before else ""), who="event manager")
    return True


def end_compact(st, name, w, note=True):
    """The agent's compact is over: forget it, and say so once in `orch story`. Whichever step sees it first calls
    this: the event manager (herdr shows the agent idle again) or the next job sent to the agent (`orch send`,
    `orch review`), so the story line never depends on which of the two came first. Returns the record or None."""
    h = (w or {}).pop("compacting", None)
    if not h:
        return None
    w["ctx"] = None
    if note:
        story_note(st, f"{name}'s chat after {h.get('after') or 'its last milestone'} is now a short summary "
                       f"({h.get('cmd') or '/compact'})", who="event manager")
    return h


# ---------------------------------------------------------------- compacting the lead's chat once, after go
# Planning fills the lead's chat: the plan playbook, the files it read, the questions. None of it is needed to run:
# the plan is in plan.md and every wake-up (`orch events`) prints what the lead needs. So once per run, when the lead
# is idle after go (it dispatched and stopped), the event manager types the lead's compact command into its pane.
# Wake-ups wait until it is done. `orch config lead-compact off` (or ORCH_LEAD_COMPACT=0) turns it off.

def lead_compact_on():
    env = os.environ.get("ORCH_LEAD_COMPACT")
    if env in ("0", "1"):
        return env == "1"
    return settings_load().get("lead_compact", True) is not False


def lead_compacting(st):
    """True while the lead's one compact after go is sent and not over: wake-ups wait for it."""
    lc = st.get("lead_compact") or {}
    return bool(lc.get("sent")) and not lc.get("done")


# ---------------------------------------------------------------- news-only lead events
# MERGED, AUTO-DISPATCHED and ESCALATED leave the lead nothing to decide: they do not wake it on their own. They wait
# in the queue and come with the next wake-up that needs the lead (at the latest ALL_DONE). The board, `orch view`
# and `orch story` show them at once. `orch config news-wake on` (or ORCH_NEWS_WAKE=1) wakes the lead for them again.
NEWS_KINDS = {"merged", "auto-dispatched", "escalated"}


def news_wake_on():
    env = os.environ.get("ORCH_NEWS_WAKE")
    if env in ("0", "1"):
        return env == "1"
    return settings_load().get("news_wake") is True


def wake_events(st):
    """The unread events that are worth a wake-up of their own."""
    un = unread_events(st)
    return un if news_wake_on() else [e for e in un if e["kind"] not in NEWS_KINDS]


def compacting_line(st, name, w):
    h = w.get("compacting") or {}
    return (f"compacting its chat after {h.get('after') or '?'} ({h.get('cmd') or '/compact'}, sent "
            f"{_fmt_secs(now() - h.get('ts', now()))} ago; it gets new work once herdr shows it idle)")


def commit_message(st, tid):
    """Commit message for a landed milestone: the coder's `COMMIT:` line (what changed), else the title.
    The milestone id is a trailer, never the subject."""
    t = st["tasks"][tid]
    subject = (t.get("commit_msg") or "").strip() or t["title"]
    return f"{subject}\n\nMilestone: {tid}"


def task_done_lines(tasks):
    """One line per milestone for the summary and the lead's ALL_DONE message: what it gives the developer
    (its Plain: line) and what the coder changed (its COMMIT: line), in plain words."""
    out = []
    for k, v in tasks.items():
        plain = (v.get("plain") or "").strip().rstrip(".")
        did = (v.get("commit_msg") or "").strip().rstrip(".")
        line = f"- {k} {v['title']}" + (f": {plain}" if plain else "")
        if did and did != v["title"]:
            line += f". Changed: {did}"
        out.append(line + f" ({v['status']}, last coder {v.get('worker') or v.get('last_worker') or '-'})")
    return out


def report_context(reports):
    """What a dependency built, for the next coder's task file: its reports' first 25 lines, without the lines that
    are only for orch (COMMIT:, QUESTION:, PROOF:)."""
    return [l for p in reports for l in p.read_text().splitlines()
            if l.strip() and not l.strip().upper().startswith(("COMMIT:", "QUESTION:", "PROOF:"))][:25]


def report_commit_line(path):
    p = Path(path)
    if not p.exists():
        return None
    lines = [l.strip().split(":", 1)[1].strip().strip("`").strip() for l in p.read_text().splitlines()
             if l.strip().upper().startswith("COMMIT:")]
    lines = [l for l in lines if l]
    return lines[-1][:120] if lines else None


def read_json(path):
    """(data, None) or (None, "missing" | "not valid JSON: ...")."""
    try:
        return json.loads(Path(path).read_text()), None
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError) as e:
        return None, f"not valid JSON: {e}"


RESULT_FORMAT = {
    "status": "done | question | blocked",
    "commit": "feat(api): add the categories endpoint",
    "files_changed": ["src/routes/categories.ts", "test/categories.test.ts"],
    "check": {"ran": True, "passed": True, "summary": "lint ok, 42 tests pass"},
    "criteria": [{"id": "AC1", "met": True, "evidence": "test 'rejects a missing amount column' passes"}],
    "questions": ["only when status is question: what you need decided, with 2-3 options"],
    "proof": "only when task.md asks for proof: what you ran, and what it showed",
}
REVIEW_FORMAT = {
    "verdict": "approve | changes",
    "criteria": [{"id": "AC1", "met": True, "note": "covered by test_upload_rejects_missing_amount"}],
    "findings": [{"severity": "blocker | suggestion", "axis": "spec | rules", "file": "src/upload.ts", "line": 42,
                  "problem": "what is wrong", "why": "why it matters", "criterion": "AC1",
                  "rule": "only for axis rules: the written rule it breaks, e.g. ADR 0001: money is whole paise"}],
}


def read_result(path):
    """A coder's result-k.json, validated: (result, None) or (None, why it can't be used)."""
    if not path:
        return None, "missing"
    d, err = read_json(path)
    if err:
        return None, err
    if not isinstance(d, dict):
        return None, "must be a JSON object"
    if d.get("status") not in ("done", "question", "blocked"):
        return None, "`status` must be done, question or blocked"
    for k in ("files_changed", "criteria", "questions"):
        if k in d and not isinstance(d[k], list):
            return None, f"`{k}` must be a list"
    if "check" in d and not isinstance(d["check"], dict):
        return None, "`check` must be an object"
    for c in d.get("criteria", []):
        if not isinstance(c, dict) or "id" not in c or not isinstance(c.get("met"), bool):
            return None, "each entry in `criteria` needs `id` and `met` (true or false)"
    if d.get("commit") is not None and not isinstance(d["commit"], str):
        return None, "`commit` must be a string"
    return d, None


# ---- token usage, read from each tool's OWN session log (6.33.0). Nothing is guessed: a job whose log orch can't
# find or read gets {"na": "<why>"} and shows as "not available (<why>)". In = everything the agent read (cached
# included), cached = the part it re-read from its own chat, out = everything it wrote (thinking included).
TOKEN_GRACE_S = int(os.environ.get("ORCH_TOKEN_GRACE_S", "20"))     # let the tool write its last reply first
TOKEN_GIVE_UP_S = int(os.environ.get("ORCH_TOKEN_GIVE_UP_S", "600"))  # no log after this: "not available"
TOKEN_KINDS = ("claude", "codex", "pi", "agy")


class TokenNA(Exception):
    """Why this job's tokens are not available (shown to the developer as is)."""


def token_roots(kind):
    """Where each tool keeps its session logs (each tool's own setting first)."""
    home = Path.home()
    test = os.environ.get("ORCH_TOKEN_HOME")      # tests: every tool's logs under one folder, never the real ones
    if test:
        return [Path(test) / {"claude": "claude/projects", "codex": "codex/sessions", "pi": "pi/sessions",
                              "agy": "agy/brain"}.get(kind, kind)]
    if kind == "claude":
        return [Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "projects"]
    if kind == "codex":
        return [Path(os.environ.get("CODEX_HOME") or home / ".codex") / "sessions"]
    if kind == "pi":
        return [Path(os.environ.get("PI_CODING_AGENT_SESSION_DIR") or home / ".pi" / "agent" / "sessions")]
    if kind == "agy":
        return [home / ".gemini" / "antigravity-cli" / "brain"]
    return []


TOKEN_GLOBS = {"claude": "*/*.jsonl", "codex": "**/rollout-*.jsonl*", "pi": "*/*.jsonl",
               "agy": "*/.system_generated/logs/transcript_full.jsonl"}


_TOK_TEXT = {}


def _tok_text(path):
    """A log's text. The live board reads the same logs every few seconds: a file that has not changed since the last
    read is not read again (kept by size and change time, the last few files only)."""
    p = str(path)
    try:
        s = os.stat(p)
        sig = (s.st_mtime_ns, s.st_size)
    except OSError:
        sig = None
    hit = _TOK_TEXT.get(p)
    if sig and hit and hit[0] == sig:
        return hit[1]
    text = _tok_text_read(p)
    if sig:
        _TOK_TEXT.pop(p, None)
        _TOK_TEXT[p] = (sig, text)
        while len(_TOK_TEXT) > 12:
            _TOK_TEXT.pop(next(iter(_TOK_TEXT)))
    return text


def _tok_text_read(p):
    if p.endswith(".zst"):
        if not shutil.which("zstd"):
            raise TokenNA("the log is compressed (.zst) and the `zstd` tool is not installed")
        r = subprocess.run(["zstd", "-dcq", p], capture_output=True, timeout=120)
        if r.returncode:
            raise TokenNA("the compressed log could not be unpacked")
        return r.stdout.decode("utf-8", "replace")
    try:
        return Path(p).read_text(errors="replace")
    except OSError:
        raise TokenNA("the log could not be read")


def _tok_rows(text):
    for ln in text.splitlines():
        if not ln.startswith("{"):
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict):
            yield d


def _tok_ts(v):
    """A log timestamp (ISO text, or epoch seconds / milliseconds) as epoch seconds, or None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e11 else float(v)
    if isinstance(v, str) and v:
        import datetime as _dt
        try:
            t = _dt.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return (t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)).timestamp()
    return None


def _tok_str(c):
    """Message content (a string, or a list of text parts) as one string."""
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(_tok_str(x.get("text") if isinstance(x, dict) else x) for x in c)
    return ""


def _tok_user_text(kind, d):
    """What the PERSON (here: orch typing into the pane) said in this log line, else ""."""
    if kind == "claude":
        if d.get("type") == "user" and not d.get("toolUseResult") and isinstance(d.get("message"), dict):
            c = d["message"].get("content")
            if isinstance(c, list) and any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
                return ""
            return _tok_str(c)
    elif kind == "codex":
        p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
        if d.get("type") == "event_msg" and p.get("type") == "user_message":
            return _tok_str(p.get("message"))
        if d.get("type") == "response_item" and p.get("role") == "user":
            return _tok_str(p.get("content"))
    elif kind == "pi":
        m = d.get("message") if isinstance(d.get("message"), dict) else {}
        if d.get("type") == "message" and m.get("role") == "user":
            return _tok_str(m.get("content"))
    elif kind == "agy":
        if d.get("source") == "USER_EXPLICIT" or d.get("type") == "USER_INPUT":
            return _tok_str(d.get("content"))
    return ""


def token_log_has(kind, path, marker):
    """True when orch's own prompt with this marker is a user message in the log."""
    try:
        text = _tok_text(path)
    except TokenNA:
        return False
    if marker not in text:
        return False
    return any(marker in _tok_user_text(kind, d) for d in _tok_rows(text))


def token_log_find(kind, marker, since, known=()):
    """The session log of `kind` in which orch typed the prompt holding `marker` (unique per job), or None. Logs
    orch already tied to this pane are tried first; then every log of that tool changed since the job started."""
    for p in known:
        if Path(p).exists() and token_log_has(kind, p, marker):
            return str(p)
    cands = []
    for r in token_roots(kind):
        if not r.is_dir():
            continue
        for p in r.glob(TOKEN_GLOBS.get(kind, "*.jsonl")):
            try:
                mt = p.stat().st_mtime
            except OSError:
                continue
            if mt >= since - 5 and str(p) not in known:
                cands.append((mt, p))
    for _, p in sorted(cands, reverse=True):
        if token_log_has(kind, p, marker):
            return str(p)
    return None


def _nc(u):
    return {"nocache": True} if u.get("nocache") else {}


def _fresh(u):
    """Fresh = in minus cached: what the agent read new (the cached part is its own chat read again, much cheaper).
    None when the tool's log gives no cached number."""
    return None if u.get("nocache") else max(0, int(u.get("in") or 0) - int(u.get("cached") or 0))


def _tok_add(acc, ts, start, end, inp, cached, out):
    if ts is None or ts < start or ts > end:
        return
    acc["in"] += int(inp or 0)
    acc["cached"] += int(cached or 0)
    acc["out"] += int(out or 0)
    acc["replies"] += 1


def token_window(kind, path, start, end):
    """Tokens one session log used between start and end (epoch seconds): {"in", "cached", "out", "replies"}.
    Raises TokenNA when the log has no token counts at all."""
    acc = {"in": 0, "cached": 0, "out": 0, "replies": 0}
    text = _tok_text(path)
    seen_counts = seen_cache = False
    if kind == "claude":
        files = [text] + [_tok_text(s) for s in sorted((Path(path).with_suffix("") / "subagents").glob("*.jsonl"))]
        for tx in files:
            msgs = {}                   # one reply is often written as several lines with the same message id
            for d in _tok_rows(tx):
                m = d.get("message") if isinstance(d.get("message"), dict) else {}
                u = m.get("usage")
                if d.get("type") != "assistant" or not isinstance(u, dict):
                    continue
                seen_counts = True
                seen_cache |= "cache_read_input_tokens" in u
                key = (m.get("id"), d.get("requestId")) if m.get("id") else d.get("uuid") or id(d)
                ts = _tok_ts(d.get("timestamp"))
                row = (int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
                       + int(u.get("cache_read_input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0),
                       int(u.get("output_tokens") or 0))
                old = msgs.get(key)
                msgs[key] = (ts if old is None else old[0], tuple(max(a, b) for a, b in zip(row, old[1])) if old else row)
            for ts, (i, c, o) in msgs.values():
                _tok_add(acc, ts, start, end, i, c, o)
    elif kind == "codex":
        before = last = None            # Codex writes a running total: the job's share is end total - start total
        for d in _tok_rows(text):
            p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            if d.get("type") != "event_msg" or p.get("type") != "token_count":
                continue
            tot = (p.get("info") or {}).get("total_token_usage") if isinstance(p.get("info"), dict) else None
            if not isinstance(tot, dict):
                continue
            seen_counts = True
            seen_cache |= "cached_input_tokens" in tot
            ts = _tok_ts(d.get("timestamp"))
            if ts is None:
                continue
            row = (int(tot.get("input_tokens") or 0), int(tot.get("cached_input_tokens") or 0),
                   int(tot.get("output_tokens") or 0))
            if ts < start:
                before = row
            elif ts <= end:
                if last is not None and row != last:
                    acc["replies"] += 1
                elif last is None:
                    acc["replies"] += 1
                last = row
        if last is not None:
            b = before or (0, 0, 0)
            acc.update({"in": max(0, last[0] - b[0]), "cached": max(0, last[1] - b[1]), "out": max(0, last[2] - b[2])})
    elif kind == "pi":
        for d in _tok_rows(text):
            m = d.get("message") if isinstance(d.get("message"), dict) else {}
            u = m.get("usage") if d.get("type") == "message" and m.get("role") == "assistant" else d.get("usage")
            if not isinstance(u, dict) or d.get("type") == "message" and m.get("role") != "assistant":
                continue
            seen_counts = True
            seen_cache |= "cacheRead" in u
            _tok_add(acc, _tok_ts(d.get("timestamp")) or _tok_ts(m.get("timestamp")), start, end,
                     int(u.get("input") or 0) + int(u.get("cacheRead") or 0) + int(u.get("cacheWrite") or 0),
                     u.get("cacheRead"), u.get("output"))
    elif kind == "agy":
        steps = 0
        for d in _tok_rows(text):
            if d.get("source") == "MODEL" or d.get("type") == "PLANNER_RESPONSE":
                steps += 1
            if not any(k in d for k in ("input_tokens", "output_tokens")):
                continue
            seen_counts = True
            seen_cache |= "cache_read_tokens" in d
            _tok_add(acc, _tok_ts(d.get("created_at")), start, end,
                     int(d.get("input_tokens") or 0) + int(d.get("cache_read_tokens") or 0),
                     d.get("cache_read_tokens"), d.get("output_tokens"))
        if steps and not seen_counts:
            raise TokenNA("this agy version saves no token counts (update agy)")
    else:
        raise TokenNA(f"orch can't read {kind}'s logs")
    if not seen_counts:
        raise TokenNA(f"{kind}'s log has no token counts")
    if not seen_cache:
        acc["nocache"] = True             # the log gives no cached number: "fresh" (in minus cached) shows n/a
    return acc


def agent_kind_of(st, agent):
    if (st.get("lead") or {}).get("name") == agent:
        return st["lead"].get("kind")
    if agent and agent == st.get("reviewer"):
        return (st.get("reviewer_info") or {}).get("kind")
    return (st.get("workers", {}).get(agent) or {}).get("kind")


def token_marker(prompt):
    """The part of orch's job prompt that is unique to that one job: the result or review file it names."""
    m = re.search(r"[\w./-]*(?:result-\d+\.json|review-task-\d+\.md)", prompt or "")
    return m.group(0) if m else None


def token_measure(st, agent, kind, marker, start, end, cap=None):
    """{"in", "cached", "out", "log"} for one job, or {"na": why}, or None (not written yet: try again later)."""
    if not kind:
        return {"na": "orch does not know which tool this agent runs"}
    if kind not in TOKEN_KINDS:
        return {"na": f"orch can't read {kind}'s logs"}
    if not marker:
        return {"na": "no job prompt to find the log by"}
    logs = st.setdefault("token_logs", {})
    known = logs.get(agent) or []
    try:
        path = token_log_find(kind, marker, start, known)
        if not path:
            return None if now() - end < TOKEN_GIVE_UP_S else {"na": f"no {kind} log has this job's prompt"}
        # orch's clock has whole seconds (now() is an int): a reply written in the job's last second is later than
        # `end`, so the window always runs at least one second past it (the next job's start cuts it off after that)
        acc = token_window(kind, path, start, max(end + 1, min(end + 1 + TOKEN_GRACE_S, cap or float("inf"))))
    except TokenNA as e:
        return {"na": str(e)}
    if path not in known:
        logs[agent] = (known + [path])[-6:]
    if not acc["replies"]:
        return None if now() - end < TOKEN_GIVE_UP_S else {"na": "no replies in the log during this job"}
    return {"in": acc["in"], "cached": acc["cached"], "out": acc["out"], "log": kind, **_nc(acc)}


def token_fill(st, force=False):
    """Read the tokens of every finished job that has none yet (each tool's log, read only). True if any changed.
    `force` (summary, report): don't wait for the grace time and give up on logs that are not there."""
    changed = False
    starts = {}                                   # the agent's next job starts where this one's window must end
    for t in st.get("tasks", {}).values():
        for a in t.get("attempts") or []:
            starts.setdefault(a.get("agent"), []).append(a.get("start", 0))
    for w in st.get("tasks", {}).values():
        if w.get("wait"):
            starts.setdefault(w["wait"].get("agent"), []).append(w["wait"].get("started", w["wait"].get("since", 0)))
    for tid in st.get("order", []):
        for a in (st["tasks"].get(tid) or {}).get("attempts") or []:
            if "tokens" in a or not a.get("tok_marker"):
                continue
            if not force and now() - a.get("end", 0) < TOKEN_GRACE_S:
                continue
            r = token_measure(st, a.get("agent"), a.get("tok_kind") or agent_kind_of(st, a.get("agent")),
                              a["tok_marker"], a.get("start", 0), a.get("end", now()),
                              min([x for x in starts.get(a.get("agent"), []) if x > a.get("start", 0)] or [None],
                                  key=lambda x: x or float("inf")))
            if r is not None:
                a["tokens"] = r
                changed = True
    return changed


def token_fill_saved():
    """token_fill on the saved state, under the state lock (orch report, orch tokens, orch view)."""
    if not STATE.exists():
        return
    try:
        with state_lock():
            st = load()
            if token_fill(st, force=True):
                save(st)
    except Exception as e:                       # a strange log never stops a report
        print(f"(token count skipped: {e})", file=sys.stderr)


def lead_tokens(st):
    """The lead's tokens from the run's start to its end (or now), found by orch's wake-up text."""
    ld, run = st.get("lead") or {}, st.get("run") or {}
    if not ld.get("name"):
        return None
    if not run.get("started"):
        return {"na": "the run has not started"}
    marker = f"in the run on {st.get('branch')} need the lead"
    r = token_measure(st, ld["name"], ld.get("kind"), marker, run["started"], run.get("ended") or now()) \
        or {"na": "the lead was never woken by orch, so its log can't be told apart"}
    saved = run.get("lead_tokens")                 # read at ALL_DONE: still good if the tool deleted the log since
    return saved if "na" in r and isinstance(saved, dict) and "na" not in saved else r


def between_tokens(st, account_rows):
    """Tokens agents used outside every job window during the run (their /compact, the developer typing into the
    pane between jobs): the logs' run total minus what the jobs got."""
    run = st.get("run") or {}
    if not run.get("started"):
        return None
    start, end = run["started"], run.get("ended") or now()
    total = {"in": 0, "cached": 0, "out": 0}
    got = {"in": 0, "cached": 0, "out": 0}
    lead = (st.get("lead") or {}).get("name")
    for agent, paths in (st.get("token_logs") or {}).items():
        if agent == lead:
            continue
        kind = agent_kind_of(st, agent)
        for p in paths:
            try:
                w = token_window(kind, p, start, end)
            except TokenNA:
                return None
            for k in total:
                total[k] += w[k]
    for r in account_rows:
        for part in ("coder", "review"):
            u = r[part]
            if u and "na" not in u:
                for k in got:
                    got[k] += u[k]
    out = {k: max(0, total[k] - got[k]) for k in total}
    return out if any(out.values()) else None


def _tok_merge(rows):
    """Add up job token rows: {"in", "cached", "out", "jobs", "na": [why, ...]} or None for no jobs."""
    if not rows:
        return None
    acc = {"in": 0, "cached": 0, "out": 0, "jobs": 0, "known": 0, "na": []}
    for u in rows:
        acc["jobs"] += 1
        if not isinstance(u, dict) or "na" in u:
            acc["na"].append((u or {}).get("na") if isinstance(u, dict) else "not read yet")
            continue
        acc["known"] += 1
        acc.update(_nc(u))
        for k in ("in", "cached", "out"):
            acc[k] += int(u.get(k) or 0)
    return acc


_TOK_CACHE = {}


def _tok_cached(key, fn, ttl=60):
    """For the live board and view: read the logs at most once a minute."""
    hit = _TOK_CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    _TOK_CACHE[key] = (time.time(), v)
    return v


def token_account(st, live=False):
    """Tokens per milestone (coder jobs, review rounds), the lead, between jobs and the total. Only what the logs
    said: a milestone with a job whose log was missing is marked so the total reads "at least"."""
    rows = []
    for tid in st.get("order", []):
        t = st["tasks"][tid]
        if t.get("status") == "skipped":
            continue
        at = [a for a in t.get("attempts") or [] if isinstance(a, dict)]
        at = [a for a in at if a.get("tok_marker") or a.get("tokens")]     # jobs that were really sent
        co = [a for a in at if a.get("kind") != "reviewer"]
        rv = [a for a in at if a.get("kind") == "reviewer"]
        fixes = [a for a in co if a.get("file") and a["file"] != "task.md"]
        rows.append({"task": tid, "title": t.get("title") or tid,
                     "coders": list(dict.fromkeys(a.get("agent") for a in co if a.get("agent"))),
                     "reviewers": list(dict.fromkeys(a.get("agent") for a in rv if a.get("agent"))),
                     "coder": _tok_merge([a.get("tokens") for a in co]),
                     "fixes": _tok_merge([a.get("tokens") for a in fixes]),
                     "review": _tok_merge([a.get("tokens") for a in rv])})
    if live:                      # board / view redraw often: lead once a minute, "between jobs" only in the summary
        lead = _tok_cached(("lead", st.get("branch")), lambda: lead_tokens(json.loads(json.dumps(st)))) \
            if st.get("lead") else None
        between = None
    else:
        lead = lead_tokens(st) if st.get("lead") else None
        between = between_tokens(st, rows)
    total, partial = 0, False
    for r in rows:
        r["total"] = sum(r[p]["in"] + r[p]["out"] for p in ("coder", "review") if r[p])
        r["partial"] = any(r[p] and r[p]["na"] for p in ("coder", "review"))
        total += r["total"]
        partial |= r["partial"]
    if lead and "na" not in lead:
        total += lead["in"] + lead["out"]
    elif lead:
        partial = True
    if between:
        total += between["in"] + between["out"]
    return {"tasks": rows, "lead": lead, "between": between, "total": total, "partial": partial}


def _tk(n):
    n = int(n or 0)
    return f"{n / 1e6:.1f}M" if n >= 1_000_000 else f"{round(n / 1000)}k" if n >= 1000 else str(n)


def _tkf(u):
    f = _fresh(u)
    return "n/a" if f is None else _tk(f)


def _tok_cell(u, who=""):
    if not u:
        return "-"
    if not u["known"]:
        return f"not available ({u['na'][0]})"
    s = f"{_tk(u['in'] + u['out'])} (in {_tk(u['in'])}, of which {_tk(u['cached'])} cached; out {_tk(u['out'])})"
    if u["na"]:
        s += f" + {len(u['na'])} job(s) not available ({u['na'][0]})"
    return s + (f" {who}" if who else "")


def token_lines(acct):
    """Tokens per milestone as markdown."""
    out = ["| Milestone | Built by | Coder tokens | Review tokens | Total |", "|---|---|---|---|---|"]
    for r in acct["tasks"]:
        fx = r["fixes"]
        coder = _tok_cell(r["coder"]) + (f"; fixes {_tk(fx['in'] + fx['out'])}" if fx and fx["known"] else "")
        out.append(f"| {r['task']} {r['title']} | {', '.join(r['coders']) or '-'} | {coder} | "
                   f"{_tok_cell(r['review'], '(' + ', '.join(r['reviewers']) + ')' if r['reviewers'] else '')} | "
                   f"{_tk(r['total'])}{'+' if r['partial'] else ''} |")
    ld = acct["lead"]
    if ld:
        out.append("| Lead (whole run) | | " + (f"not available ({ld['na']})" if "na" in ld else
                   f"{_tk(ld['in'] + ld['out'])} (in {_tk(ld['in'])}, of which {_tk(ld['cached'])} cached; out "
                   f"{_tk(ld['out'])})") + f" | | {'-' if 'na' in ld else _tk(ld['in'] + ld['out'])} |")
    bt = acct["between"]
    if bt:
        out.append(f"| Between jobs (/compact, typing in a pane) | | {_tk(bt['in'] + bt['out'])} | | "
                   f"{_tk(bt['in'] + bt['out'])} |")
    out.append(f"| **Total** | | | | **{_tk(acct['total'])}{'+' if acct['partial'] else ''}** |")
    out += ["", "Read from each agent's own log. In = what the agent read (its chat included; the cached part is its "
                "own chat read again, much cheaper), out = what it wrote."]
    if acct["partial"]:
        out.append("`+` = some jobs' tokens are not available (reason in the row), so the real number is higher.")
    return out


# ---- live tokens per agent, for the board and the browser view (6.48.1). The board process reads the logs, never
# the lead: a running job's tokens are its log from the job's start to now, so they move after each reply the tool
# writes. Read only, and a log is read again only when it changed.
_LIVE_FIND, _LIVE_MISS, _LIVE_WIN = {}, {}, {}


def _tok_sig(kind, path):
    files = [Path(path)]
    if kind == "claude":
        files += sorted((Path(path).with_suffix("") / "subagents").glob("*.jsonl"))
    sig = []
    for f in files:
        with contextlib.suppress(OSError):
            s = f.stat()
            sig.append((str(f), s.st_mtime_ns, s.st_size))
    return tuple(sig)


def token_live(st, agent, kind, marker, start, end=None):
    """One job's tokens up to now (end None: still running) or up to its end: {"in", "cached", "out"}, {"na": why},
    or None (no reply in the tool's log yet)."""
    if not kind:
        return {"na": "orch does not know which tool this agent runs"}
    if kind not in TOKEN_KINDS:
        return {"na": f"orch can't read {kind}'s logs yet"}
    if not marker:
        return {"na": "no job prompt to find the log by"}
    path = _LIVE_FIND.get((kind, marker))
    if not path or not Path(path).exists():
        if time.time() - _LIVE_MISS.get((kind, marker), 0) < 10:      # not there 10s ago: don't search every redraw
            return None
        path = token_log_find(kind, marker, start, (st.get("token_logs") or {}).get(agent) or [])
        if not path:
            _LIVE_MISS[(kind, marker)] = time.time()
            return None
        _LIVE_FIND[(kind, marker)] = path
    key, sig = (kind, path, start, end), _tok_sig(kind, path)
    hit = _LIVE_WIN.get(key)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        acc = token_window(kind, path, start, end + 1 if end else float("inf"))
        r = {"in": acc["in"], "cached": acc["cached"], "out": acc["out"], **_nc(acc)} if acc["replies"] else None
    except TokenNA as e:
        r = {"na": str(e)}
    _LIVE_WIN[key] = (sig, r)
    if len(_LIVE_WIN) > 200:
        _LIVE_WIN.pop(next(iter(_LIVE_WIN)))
    return r


def agent_tokens(st):
    """Tokens per agent (lead, each coder, the reviewer): every finished job plus the one it runs now, read live.
    [{name, role, kind, in, cached, out, known, jobs, na: [why], task: running milestone, now: its tokens so far,
    per: {milestone: the same counts for its jobs on that milestone}}]"""
    rows, t_now = {}, now()

    def row(name, role, kind):
        if name not in rows:
            rows[name] = {"name": name, "role": role, "kind": kind, "in": 0, "cached": 0, "out": 0, "known": 0,
                          "jobs": 0, "na": [], "task": None, "now": None, "per": {}}
        return rows[name]

    def add(r, u, tid=None):
        for x in [r] + ([r["per"].setdefault(tid, {"in": 0, "cached": 0, "out": 0, "known": 0, "jobs": 0, "na": []})]
                        if tid else []):
            x["jobs"] += 1
            if "na" in u:
                x["na"].append(u["na"])
                continue
            x["known"] += 1
            x.update(_nc(u))
            for k in ("in", "cached", "out"):
                x[k] += int(u.get(k) or 0)
    ld, run = st.get("lead") or {}, st.get("run") or {}
    if ld.get("name"):
        r = row(ld["name"], "lead", ld.get("kind"))
        if run.get("started"):
            u = token_live(st, ld["name"], ld.get("kind"), f"in the run on {st.get('branch')} need the lead",
                           run["started"], run.get("ended"))
            saved = run.get("lead_tokens")
            if (u is None or "na" in u) and isinstance(saved, dict) and "na" not in saved:
                u = saved
            add(r, u or {"na": "orch has not woken the lead in this run yet"})
    for n, w in st.get("workers", {}).items():
        row(n, "coder", w.get("kind"))
    if st.get("reviewer"):
        row(st["reviewer"], "reviewer", (st.get("reviewer_info") or {}).get("kind"))
    for tid in st.get("order", []):
        t = st["tasks"].get(tid) or {}
        for a in t.get("attempts") or []:
            if not isinstance(a, dict) or not a.get("agent") or not (a.get("tok_marker") or a.get("tokens")):
                continue
            r = row(a["agent"], "reviewer" if a.get("kind") == "reviewer" else "coder",
                    a.get("tok_kind") or agent_kind_of(st, a["agent"]))
            u = a.get("tokens")
            if u is None:                                   # finished a moment ago: orch saves it after a short wait
                u = token_live(st, a["agent"], r["kind"], a["tok_marker"], a.get("start", 0), a.get("end", t_now))
                if u is None:
                    if t_now - a.get("end", t_now) < TOKEN_GIVE_UP_S:
                        continue
                    u = {"na": f"no {r['kind']} log has this job's prompt"}
            add(r, u if isinstance(u, dict) else {"na": "not read"}, tid)
        w = t.get("wait") or {}
        if w.get("agent") and w.get("prompt") and t.get("status") in ACTIVE:
            r = row(w["agent"], "reviewer" if w.get("kind") == "reviewer" else "coder", agent_kind_of(st, w["agent"]))
            u = token_live(st, w["agent"], r["kind"], token_marker(w["prompt"]), w.get("started", w.get("since", 0)))
            r["task"], r["now"] = tid, u or {"in": 0, "cached": 0, "out": 0}
            if u:
                add(r, u, tid)
    return list(rows.values())


def agent_steps(st):
    """For each coder on a milestone now: the milestone's role and the skills the plan gave it, each with a note when
    the coder's tool can't see that skill's folder. {agent: {"task", "role", "skills": [{"name", "note"}]}}"""
    busy = {}
    for n, w in st.get("workers", {}).items():
        if w.get("task"):
            busy[n] = (w["task"], w.get("kind"))
    if not busy:
        return {}
    try:
        secs, _ = plan_sections()
    except OSError:
        secs = {}
    reg = registry(required=False) or {}
    try:
        skills = project_skills(ROOT, reg)
    except OSError:
        skills = []
    names = {s["name"] for s in skills}
    has_prof = False                      # "profile: none" only in a repo that has profiles
    with contextlib.suppress(Exception):
        has_prof = bool(load_profiles(st)[1])
    out = {}
    for n, (tid, kind) in busy.items():
        t = st["tasks"].get(tid) or {}
        want = plan_skills(secs[tid]) if tid in secs else []
        v = reg.get(kind) if kind else None
        sees = ({s["name"] for s in agent_project_view(ROOT, kind, v, skills)["skills"]}
                if v and v.get("project_skills_reads") else None)
        pr = None
        with contextlib.suppress(Exception):
            pr = task_profile(st, tid)
        out[n] = {"task": tid, "role": t.get("role") or "",
                  "profile": (pr["name"] + (f" (owns {', '.join(pr['owns'])})" if pr.get("owns") else "")) if pr
                  else "none" if has_prof else "",
                  "skills": [{"name": w_, "note": "not in this repo" if w_ not in names else
                              f"{kind} can't see its folder" if sees is not None and w_ not in sees else ""}
                             for w_ in want]}
    return out


def finding_axis(f):
    """Which of the reviewer's two questions a finding answers: "spec" (built what was asked?) or "rules" (follows
    the repo's written rules?); None for a review written before 6.6.0 that does not say."""
    a = str(f.get("axis") or "").strip().lower()
    return "rules" if a.startswith(("rule", "standard")) else "spec" if a.startswith("spec") else None


def review_axes(st):
    """Every finding of every review round in this run, by question: {"spec": [...], "rules": [...]}, and
    {rule: count} for the rules findings. Rounds without an `axis` (older reviews, .md reviews) are left out."""
    by, rules = {"spec": [], "rules": []}, {}
    for tid, t in st["tasks"].items():
        for k in range(1, t.get("review_round", 0) + 1):
            d, _ = read_json(ORCH / "review" / tid / f"review-{k}.json")
            for f in (d or {}).get("findings", []) if isinstance(d, dict) and isinstance(d.get("findings"), list) else []:
                ax = finding_axis(f) if isinstance(f, dict) else None
                if not ax:
                    continue
                sev = "blocker" if str(f.get("severity", "")).lower().startswith("block") else "suggestion"
                by[ax].append(f"- {tid} round {k}, {sev}: " + (f"[{f['rule']}] " if ax == "rules" and f.get("rule") else "")
                              + f"{f.get('file', '?')}:{f.get('line', '?')} — {f.get('problem', '')}")
                if ax == "rules":
                    r = str(f.get("rule") or "(rule not named)").strip()
                    rules[r] = rules.get(r, 0) + 1
    return by, rules


def review_axes_section(st):
    """The summary's review findings by question, or "" when no review said which question it answers."""
    by, rules = review_axes(st)
    if not (by["spec"] or by["rules"]):
        return ""
    return ("## Review findings: spec and rules\nEvery finding of every review round (fixed or not), by the question it "
            "answers. Spec: did it build what was asked? Rules: does it follow the repo's written rules?\n\n"
            f"Spec ({len(by['spec'])}):\n" + ("\n".join(by["spec"]) or "none") + "\n\n"
            f"Rules ({len(by['rules'])}):\n" + ("\n".join(by["rules"]) or "none") + "\n\n"
            + ("Rules broken most often: " + "; ".join(f"{r} ({n}x)" for r, n in
                                                      sorted(rules.items(), key=lambda x: (-x[1], x[0]))[:10]) + "\n\n"
               if rules else ""))


def risk_rows(st):
    """One row per landed milestone: (Mn and title, easy|hard to undo and why, could break, proof)."""
    rows = []
    for tid in st["order"]:
        t = st["tasks"][tid]
        if t.get("status") != "merged" or not (t.get("blast") or t.get("door")):
            continue
        b = t.get("blast") or {}
        hard = t.get("door") == "one-way"
        rows.append((f"{tid} {t['title']}", ("**hard**" + (f": {t['door_why']}" if t.get("door_why") else "")) if hard
                     else "easy", (f"{b['level']}: " + "; ".join(b.get("why", []))) if b else "-",
                     (t.get("proof") or "none given") if hard else "-"))
    # only worth a table when something in it is hard to undo or could break more than a little
    keep = any(st["tasks"][tid].get("door") == "one-way" or (st["tasks"][tid].get("blast") or {}).get("level") != "small"
               for tid in st["order"] if st["tasks"][tid].get("status") == "merged" and st["tasks"][tid].get("blast"))
    return rows if keep else []


def risk_section(st):
    """The summary's (and so the PR's) table: what is hard to undo and how much each milestone could break."""
    rows = risk_rows(st)
    if not rows:
        return ""
    esc = lambda x: str(x).replace("|", "\\|").replace("\n", " ")
    return ("## Undo and blast radius\nWhere to look hardest before you merge. Hard to undo = the plan says it can't "
            "simply be reverted (it waited for your `orch approve`). Could break = measured from the change: risky "
            "files, how many milestones build on it, its size.\n\n| Milestone | Undo | Could break | Proof |\n"
            "|---|---|---|---|\n" + "\n".join("| " + " | ".join(esc(c) for c in r) + " |" for r in rows) + "\n\n")


def lead_approvals(st):
    """[(Mn and title, the reasons it was held, the lead's reason)] for each milestone the lead let land itself."""
    return [(f"{tid} {st['tasks'][tid]['title']}", "; ".join((st["tasks"][tid].get("risks") or [])[:5]) or "-",
             st["tasks"][tid]["approved_by"].get("reason") or "-")
            for tid in st["order"] if (st["tasks"][tid].get("approved_by") or {}).get("who") == "lead"]


def lead_approval_section(st):
    """The summary's (and so the PR's) list of risky changes the lead approved without asking the developer."""
    rows = lead_approvals(st)
    if not rows:
        return ""
    esc = lambda x: str(x).replace("|", "\\|").replace("\n", " ")
    return ("## Risky changes the lead approved\nThese were held for a risky change that does not need you (a migration "
            "file, CI config, a dependency change, a large diff). The lead read each one and let it land, with its "
            "reason. Look at them before you merge.\n\n| Milestone | Held for | Lead's reason |\n|---|---|---|\n"
            + "\n".join("| " + " | ".join(esc(c) for c in r) + " |" for r in rows) + "\n\n")


MILD_SEVERITY = ("suggest", "nit", "minor", "info", "low", "optional")   # read as suggestions; any other word pauses
# other words reviewers use for "fix before merge" (BLOCKING, SHOULD-FIX, ...) and for "ship it" (MERGE, LGTM, ...)
HARD_SEVERITY = ("block", "should", "must", "fix")
APPROVE_WORDS = ("approv", "merge", "lgtm", "ship")
MD_TAG = re.compile(r"[-*\s]*\**\[?\s*((?i:blocker|suggestion)|BLOCKING|SHOULD[- ]?FIX|MUST[- ]?FIX|NIT)\b\s*\]?\**\s*"
                    r"[:\-—–]?\s*")      # BLOCKER/SUGGESTION as before (any case); the other tags in capitals only
MD_APPROVE = re.compile(r"[-*\s]*\**\s*(no findings\b.*|(verdict\s*:\s*)?\**\s*(merge|lgtm|approved?)\**[\s.!]*)$", re.I)


def review_findings(tid, k):
    """(blockers, suggestions, known) for review round k: review-k.json, else the BLOCKER:/SUGGESTION: lines of
    review-k.md. known=False when it is neither a clear approval nor has a blocker: nothing lands on a guess."""
    rd = ORCH / "review" / tid
    d, err = read_json(rd / f"review-{k}.json")
    if not err:
        d = d if isinstance(d, dict) else {}
        findings, criteria = d.get("findings"), d.get("criteria", [])
        clear = (isinstance(findings, list) and isinstance(criteria, list)
                 and str(d.get("verdict", "")).strip().lower().startswith(APPROVE_WORDS))
        blockers, sugg, odd, seen = [], [], [], set()
        for f in findings if isinstance(findings, list) else []:
            if not isinstance(f, dict):
                clear = False
                odd.append(str(f))
                continue
            line = f"{f.get('file', '?')}:{f.get('line', '?')} — {f.get('problem', '')} — {f.get('why', '')}"
            ax = finding_axis(f)
            if ax:
                line = (f"[rules: {f['rule']}] " if ax == "rules" and f.get("rule") else f"[{ax}] ") + line
            if f.get("criterion"):
                line += f" ({f['criterion']})"
            sev = str(f.get("severity", "")).strip().lower()
            (sugg if sev.startswith(MILD_SEVERITY) else blockers if sev.startswith(HARD_SEVERITY) else odd).append(line)
        try:
            dfr = deferred_of(load()["tasks"].get(tid, {}))
        except (OSError, ValueError, KeyError, SystemExit):
            dfr = {}
        for c in criteria if isinstance(criteria, list) else []:
            if isinstance(c, dict) and str(c.get("id")) in dfr:
                seen.add(str(c.get("id")))           # deferred: not built on purpose, so `met` may be false or null
                continue
            if not isinstance(c, dict) or not isinstance(c.get("met"), bool):
                clear = False
                continue
            seen.add(str(c.get("id")))
            if not c["met"] and str(c.get("id")) not in dfr:
                blockers.append(f"{c.get('id', '?')} not met — {c.get('note', '')}")
        contract = read_json(rd / "task.json")[0] or {}       # every criterion the milestone has must be answered
        if any(c["id"] not in seen and c["id"] not in dfr for c in contract.get("acceptance_criteria", [])):
            clear = False
        if blockers:
            blockers += odd                                   # a severity orch can't read still reaches the coder
        return ([f"BLOCKER: {x}" for x in blockers], [f"SUGGESTION: {x}" for x in sugg],
                bool(blockers) or (clear and not odd))
    rp = rd / f"review-{k}.md"
    lines = [l.strip() for l in (rp.read_text().splitlines() if rp.exists() else []) if l.strip()]
    blockers, sugg = [], []
    for l in lines:                    # BLOCKER:/SUGGESTION:, and the BLOCKING / SHOULD-FIX / NIT tags of other reviewers
        m = MD_TAG.match(l)
        if m:
            hard = not m.group(1).lower().startswith(("sugg", "nit"))
            (blockers if hard else sugg).append(("BLOCKER: " if hard else "SUGGESTION: ") + l[m.end():])
    known = bool(blockers or sugg or any(MD_APPROVE.match(l) for l in lines))
    return blockers, sugg, known


def check_for(st, tid=None):
    """The check command for milestone tid: its side's (`Side: frontend` + `Check frontend: ...`), else its profile's
    `Check:`, else the plan's."""
    t = (st.get("tasks", {}).get(tid) or {}) if tid else {}
    return (st.get("sides") or {}).get(t.get("side")) or t.get("pcheck") or st.get("check") or ""


def full_check(st, tid=None):
    """True when tid is checked with the plan's whole check command (not only its side's)."""
    return check_for(st, tid) == (st.get("check") or "")


OUTPUT_LINE_MAX, OUTPUT_MAX = 400, 8000      # characters of check output an agent is given: one line, and in all
ERROR_LINE_RE = re.compile(r"error|fail|exception|assert|traceback|panic|not ok|✗|✕", re.I)


def output_tail(out, lines=60):
    """The end of a command's output, as it goes into a fix job: the last `lines` lines, a very long line cut in the
    middle, and within OUTPUT_MAX the lines that look like errors kept before the rest."""
    got = [l if len(l) <= OUTPUT_LINE_MAX else f"{l[:250]} …[{len(l) - 370} characters cut]… {l[-120:]}"
           for l in out.splitlines()[-lines:]]
    if sum(len(l) + 1 for l in got) <= OUTPUT_MAX:
        return "\n".join(got)
    keep, size = set(), 0
    for group, cap in (([i for i, l in enumerate(got) if ERROR_LINE_RE.search(l)], OUTPUT_MAX // 2),
                       (range(len(got)), OUTPUT_MAX)):
        for i in reversed(group):
            if i not in keep and size + len(got[i]) + 1 <= cap:
                keep.add(i)
                size += len(got[i]) + 1
    return "\n".join([f"[orch: {len(got) - len(keep)} lines left out]", *(got[i] for i in sorted(keep))])


def run_check(st, cwd, tid=None):
    """(passed, end of the output, seconds) for the check command of milestone tid (else the plan's) in cwd."""
    cmd = check_for(st, tid)
    if not cmd:
        return True, "", 0
    t0 = time.time()
    try:
        r = subprocess.run(cmd, shell=True, cwd=cwd, text=True, capture_output=True, timeout=CHECK_TIMEOUT_S,
                           env=check_env(st))
        ok, tail = r.returncode == 0, output_tail(r.stdout + r.stderr)
    except subprocess.TimeoutExpired:
        ok, tail = False, f"check command timed out after {CHECK_TIMEOUT_S // 60} min"
    return ok, tail, round(time.time() - t0, 1)


def tree_of(d):
    """Hash of the files git sees in d (tracked and untracked, not ignored), without touching the real index.
    Two checks of the same tree give the same answer, so a green check on it can be reused."""
    try:
        real = Path(git("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=d).stdout.strip())
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "index"
            if real.exists():
                shutil.copyfile(real, tmp)
            env = {**os.environ, "GIT_INDEX_FILE": str(tmp)}
            subprocess.run(["git", "add", "-A"], cwd=d, env=env, capture_output=True, timeout=120)
            r = subprocess.run(["git", "write-tree"], cwd=d, env=env, capture_output=True, text=True, timeout=60)
            return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError, SystemExit):
        return None


def note_green(st, d, ok, tid=None):
    """Remember the tree a passing check ran on in the main folder (a failing one forgets it). Only the plan's whole
    check counts: a side's check (`Side:`) covers part of the repo, so `orch finish` must still run the whole one."""
    if Path(d).resolve() != ROOT.resolve() or (ok and not full_check(st, tid)):
        return
    st["green_tree"] = tree_of(d) if ok else None


def green_still(st, d):
    """True when the main folder holds exactly the tree the last passing check ran on: no need to run it again."""
    return bool(st.get("check") and st.get("green_tree")) and tree_of(d) == st["green_tree"]


def path_allowed(path, patterns):
    return any(path == p or fnmatch.fnmatch(path, p) or path.startswith(p.rstrip("/") + "/") for p in patterns)


def setup_hash(st, d):
    """Fingerprint of the dependency files in d's index (the plan's `Setup inputs:` globs, else LOCKFILE_RE)."""
    files = [f for f in git("ls-files", cwd=d, check=False).stdout.splitlines() if f]
    pats = st.get("setup_inputs") or []
    sel = [f for f in files if (path_allowed(f, pats) if pats else LOCKFILE_RE.search(f))]
    if not sel:
        return "none"
    return hashlib.sha1(git("ls-files", "-s", "--", *sel, cwd=d).stdout.encode()).hexdigest()[:16]


def ensure_root_setup(st):
    """Run the setup command in the main folder when its dependency files changed (before checking a merge)."""
    if (st.get("setup") or "none").lower() == "none":
        return True, ""
    h = setup_hash(st, ROOT)
    if h == st.get("root_setup_hash"):
        return True, ""
    try:
        r = subprocess.run(st["setup"], shell=True, cwd=ROOT, text=True, capture_output=True, timeout=CHECK_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return False, f"setup command timed out in {ROOT}"
    if r.returncode != 0:
        return False, f"setup command failed in {ROOT}:\n" + output_tail(r.stdout + r.stderr, 30)
    st["root_setup_hash"] = h
    print(f"SETUP ran `{st['setup']}` in the main folder (dependency files changed)")
    return True, ""


def changed_files(st, t):
    """Files the milestone's coder changed in its folder (committed on its saved work or not), excluding files
    that only differ because other milestones landed meanwhile."""
    d = t.get("dir")
    if not d or not Path(d).exists():
        return []
    untracked = set(git("ls-files", "--others", "--exclude-standard", cwd=d, check=False).stdout.split())
    if st["isolation"] == "shared":
        return sorted(set(git("diff", "--name-only", "HEAD", cwd=d, check=False).stdout.split()) | untracked)
    mb = git("merge-base", st["branch"], "HEAD", cwd=d, check=False).stdout.strip() or st["branch"]
    vs_base = set(git("diff", "--name-only", mb, cwd=d, check=False).stdout.split())
    vs_tip = set(git("diff", "--name-only", st["branch"], cwd=d, check=False).stdout.split())
    return sorted((vs_base & vs_tip) | untracked)


def dependents_of(st, tid):
    """Milestones that build on Mn, directly or through another milestone (skipped ones left out)."""
    out, todo = set(), [tid]
    while todo:
        cur = todo.pop()
        for k, v in st["tasks"].items():
            if cur in v.get("deps", []) and k not in out and v.get("status") != "skipped":
                out.add(k)
                todo.append(k)
    return sorted(out, key=lambda k: st["order"].index(k) if k in st.get("order", []) else 0)


def blast_radius(st, tid, diff_args, cwd):
    """How much could break if Mn is wrong, measured (no AI) from its real change and the plan: small, medium or
    large, with the reasons in plain words. Saved on the task for the hold message, the summary and the PR."""
    names = git("diff", "--name-status", "--no-renames", *diff_args, cwd=cwd, check=False).stdout.splitlines()
    files, deleted, risky = [], [], []
    for line in names:
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        files.append(parts[-1])
        if parts[0].startswith("D"):
            deleted.append(parts[-1])
        risky += [what for rx, what in RISK_RULES if rx.search(parts[-1])]
        if LOCKFILE_RE.search(parts[-1]):
            risky.append("dependency change")
    lines = 0
    for line in git("diff", "--numstat", *diff_args, cwd=cwd, check=False).stdout.splitlines():
        a, b = (line.split("\t") + ["0", "0"])[:2]
        lines += (int(a) if a.isdigit() else 0) + (int(b) if b.isdigit() else 0)
    hot = sorted({f for f in files if HOTSPOT_RE.search(f)})
    deps = dependents_of(st, tid)
    big, mid = [], []
    if risky:
        big.append(", ".join(sorted(set(risky))))
    if len(deps) >= 2:
        big.append(f"{len(deps)} milestones build on it ({', '.join(deps)})")
    elif deps:
        mid.append(f"{deps[0]} builds on it")
    if lines > 500:
        big.append(f"{lines} lines changed")
    elif lines > 100:
        mid.append(f"{lines} lines changed")
    if deleted:
        mid.append(f"deletes {len(deleted)} file(s)")
    if hot:
        mid.append("touches shared files: " + ", ".join(hot[:3]) + (" …" if len(hot) > 3 else ""))
    if len(files) > 10:
        mid.append(f"{len(files)} files changed")
    level = "large" if big else "medium" if mid else "small"
    why = big + mid or [f"{len(files)} file(s), {lines} lines, nothing else builds on it"]
    return {"level": level, "why": why, "files": len(files), "lines": lines}


def risk_flags(st, tid, diff_args, cwd):
    """Deterministic reasons to hold a milestone for the developer's approval before it lands."""
    if not st.get("risk_hold", True):
        return []
    t = st["tasks"][tid]
    likely = t.get("files") or []
    out = [f"hard to undo: {t.get('door_why') or 'the plan says Door: one-way'}"] if t.get("door") == "one-way" else []
    for line in git("diff", "--name-status", "--no-renames", *diff_args, cwd=cwd, check=False).stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        stt, path = parts[0], parts[-1]
        if stt.startswith("D"):
            out.append(f"deletes {path}")
        out += [f"{what}: {path}" for rx, what in RISK_RULES if rx.search(path)]
        if LOCKFILE_RE.search(path) and not path_allowed(path, likely):
            out.append(f"dependency change not listed in Likely files: {path}")
    total = 0
    for line in git("diff", "--numstat", *diff_args, cwd=cwd, check=False).stdout.splitlines():
        a, b = (line.split("\t") + ["0", "0"])[:2]
        total += (int(a) if a.isdigit() else 0) + (int(b) if b.isdigit() else 0)
    if total > RISK_MAX_LINES:
        out.append(f"large change: {total} lines (limit ORCH_RISK_MAX_LINES={RISK_MAX_LINES})")
    return out[:20]


def snapshot_diff(d, base):
    """Diff of the working tree (incl. new files) vs the merge-base with `base`, using a temporary index
    so the real index and any in-progress merge are left untouched."""
    mb = git("merge-base", base, "HEAD", cwd=d, check=False).stdout.strip()
    base = mb or base
    real_index = Path(git("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=d).stdout.strip())
    tmp = real_index.with_name("orch-snapshot-index")
    if real_index.exists():
        shutil.copy(real_index, tmp)
    env = dict(os.environ, GIT_INDEX_FILE=str(tmp))
    try:
        subprocess.run(["git", "add", "-A"], cwd=d, env=env, capture_output=True, text=True)
        return subprocess.run(["git", "diff", "--cached", base], cwd=d, env=env, capture_output=True,
                              text=True).stdout
    finally:
        tmp.unlink(missing_ok=True)


def task_dir(t, tid):
    if not t.get("dir"):
        die(f"{tid} has no work dir yet — run `orch prepare {tid} <worker>` first")
    return Path(t["dir"])


def wt_path(worker):
    return ROOT.parent / f"{ROOT.name}-wt" / worker


def branch_exists(name):
    return git("rev-parse", "--verify", "--quiet", f"refs/heads/{name}", cwd=ROOT, check=False).returncode == 0


def default_base(st):
    """The branch a run starts from when none was recorded: origin's default branch, else main, else master."""
    r = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=ROOT, check=False)
    candidates = ([r.stdout.strip().split("/", 1)[-1]] if r.returncode == 0 else []) + ["main", "master"]
    for b in candidates:
        if b and b != st["branch"] and branch_exists(b):
            return b
    die(f"can't tell which branch {st['branch']} starts from — add `Base: <branch>` to the plan header and run `orch sync`")


def prototype_waits(st, cmd):
    """A plan whose UI preview the developer has not approved yet never starts (6.56.0)."""
    pr = st.get("prototype") or {}
    if pr.get("status") == "waiting":
        die(f"{cmd}: the UI preview ({pr['path']}) still waits for the developer's OK — show it to them; once they "
            f"approve it, set `Prototype: approved {pr['path']}` in plan.md and run `orch sync`")


def cmd_start(args):
    st = load()
    require_lead(st, "orch start")
    prototype_waits(st, "orch start")
    refuse_protected(st["branch"], "orch start")
    ensure_excluded()
    guard_ensure()
    cur = git("rev-parse", "--abbrev-ref", "HEAD", cwd=ROOT).stdout.strip()
    if st.get("base") == st["branch"]:
        st["base"] = None                       # recorded by an older orch that started on the branch itself
    if cur != st["branch"]:
        if is_dirty(ROOT):
            die("main working tree has uncommitted changes — commit or stash first")
        if not st.get("base"):
            st["base"] = cur
        if branch_exists(st["branch"]):
            git("switch", st["branch"], cwd=ROOT)
        else:
            git("switch", "-c", st["branch"], st["base"], cwd=ROOT)
    if not st.get("base"):
        st["base"] = default_base(st)
    if st["isolation"] == "worktree":
        for name, w in st["workers"].items():
            p = wt_path(name)
            if not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                git("worktree", "add", "--detach", str(p), st["branch"], cwd=ROOT)
                w["setup_done"] = False
                print(f"CREATED worktree {p}")
                onboard_overlay(p)
            w["dir"] = str(p)
    else:
        for w in st["workers"].values():
            w["dir"] = str(ROOT)
    if st.get("root_setup_hash") is None and (st.get("setup") or "none").lower() != "none":
        st["root_setup_hash"] = setup_hash(st, ROOT)      # the developer's main folder is set up for this
    save(st)
    recover_merge(st)
    print(f"BRANCH {st['branch']} (base {st['base']})")
    reg = registry(required=False) if os.environ.get("ORCH_DOCTOR", "1") != "0" else None
    kinds = {w.get("kind") for w in st["workers"].values()} | ({(st.get("reviewer_info") or {}).get("kind")} - {None})
    for kind in sorted(k for k in kinds if reg and k in reg):
        for ok, m in doctor_kind(kind, reg[kind], full=False) or []:
            if not ok:
                print(f"WARN agent {kind}: {m}")
    agents = [(name, w, "WORKER") for name, w in st["workers"].items()]
    if st.get("reviewer"):
        agents.append((st["reviewer"], st.get("reviewer_info") or {}, "REVIEWER"))
    lost = False
    for name, w, label in agents:
        where = f" dir={w['dir']}" if label == "WORKER" else ""
        if w.get("pane"):
            if _use_hc():
                ok, data, _ = _herdr_json([HC, "get", "--json", w["pane"]])
                alive = ok and isinstance(data, dict) and not _hc_shell_only(data)
                herdr = (f"terminal {w['pane']} detect:off" if alive else
                         f"STALE terminal {w['pane']} — find its current address with `hc ls` and fix plan.md, then `orch sync`")
            else:
                try:
                    ok = subprocess.run([HERDR, "pane", "get", w["pane"]], text=True, capture_output=True,
                                        timeout=HERDR_TIMEOUT_S).returncode == 0
                except (OSError, subprocess.TimeoutExpired):
                    ok = False
                herdr = (f"pane {w['pane']} detect:off" if ok else
                         f"STALE pane {w['pane']} — find its current id with `herdr pane list` and fix plan.md, then `orch sync`")
        elif not w.get("detect", True):
            herdr = "detect:off (relying on its done file)"
        else:
            herdr = "found" if herdr_state(name) is not None else "NOT FOUND"
            lost = lost or herdr == "NOT FOUND"
        print(f"{label} {name} kind={w.get('kind')}{where} herdr={herdr}")
    if lead_on(st) and not os.environ.get("ORCH_DRIVER"):
        ld = st["lead"]                          # require_lead above made sure herdr can wake it
        print(f"LEAD {ld['name']} kind={ld.get('kind')} herdr="
              + (f"pane {ld['pane']}" if ld.get("pane") else "found" if ld.get("detect", True) else "detect:off"))
    if lost:
        print("HINT an agent herdr can't find: after a herdr or computer restart the panes come back without their "
              "names — `orch resume` names them again; `orch team up` opens the ones that are really gone")


def deps_met(st, t):
    return all(st["tasks"][d]["status"] == "merged" for d in t["deps"]) and not ext_waits(t)


def ext_status(e):
    """Status of a milestone in another repo of the workspace (`Depends on: backend:M2`), read from that repo's run."""
    try:
        return json.loads((Path(e["path"]) / ".orchestrate" / "state.json").read_text())["tasks"][e["id"]]["status"]
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


def ext_waits(t):
    """The milestones in other repos that t still waits for: [(dep, its status)]."""
    out = []
    for e in t.get("ext_deps") or []:
        s_ = ext_status(e)
        if s_ != "merged":
            out.append((e, s_))
    return out


def run_alive(path):
    """True while the event manager of the run in path (another repo of the workspace) holds its lease."""
    p = Path(path) / ".orchestrate" / "driver.lock"
    if not p.exists():
        return False
    with open(p, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def ext_line(waits):
    return ", ".join(f"{e['repo']} {e['id']} ({s_})" for e, s_ in waits)


def active_count(st):
    return sum(1 for t in st["tasks"].values() if t["status"] in ACTIVE)


def holds(st, tid):
    """True if the task currently owns a coder (and, in worktree mode, that coder's folder)."""
    w = st["tasks"][tid].get("worker")
    return bool(w) and st["workers"].get(w, {}).get("task") == tid


def coders_busy(st):
    return sum(1 for w in st["workers"].values() if w.get("task"))


def free_slots(st):
    if st["isolation"] == "worktree":
        return st["max_parallel"] - coders_busy(st)
    return st["max_parallel"] - active_count(st)


def fix_jobs(st):
    """Tasks waiting for ANY free coder to fix review findings or a merge conflict (pipelined mode)."""
    return [tid for tid in st["order"]
            if st["tasks"][tid]["status"] in ("needs-fix", "conflict") and not holds(st, tid)]


def cmd_ready(args):
    st = load()
    cand = [tid for tid in st["order"] if st["tasks"][tid]["status"] == "pending" and deps_met(st, st["tasks"][tid])]
    ext_wait = [f"WAIT {tid} waits for another repo: {ext_line(ext_waits(st['tasks'][tid]))}" for tid in st["order"]
                if st["tasks"][tid]["status"] == "pending" and ext_waits(st["tasks"][tid])]
    # milestones that share Likely files run one after the other unless one says `Parallel: allow`
    busy = {}
    for tid, t in st["tasks"].items():
        if t["status"] in ACTIVE and not t.get("parallel"):
            for f in t.get("files") or []:
                busy[f] = tid
    out, waits = [], []
    for tid in cand:
        t = st["tasks"][tid]
        if lead_on(st) and not t.get("go"):
            waits.append(f"HOLD {tid} is ready and waits for the lead: orch dispatch {tid}")
            continue
        clash = sorted({busy[f] for f in t.get("files") or [] if f in busy})
        if clash and not t.get("parallel") and st["isolation"] == "worktree":
            waits.append(f"WAIT {tid} shares files with {', '.join(clash)}")
            continue
        out.append(tid)
        if not t.get("parallel"):
            for f in t.get("files") or []:
                busy[f] = tid
    slots = free_slots(st)
    if st["isolation"] == "shared" and slots <= 0 and active_count(st) == len(fix_jobs(st)) and fix_jobs(st):
        slots = 1          # shared mode: a queued fix job IS the active milestone, and it needs a coder
    # only coders herdr can see count as free: a coder with no agent can't take work, whatever its task field says
    present = [n for n, w in st["workers"].items() if not w.get("task") and not w.get("off") and not cooling(n, w)
               and not still_stopping(st, n, w) and not still_compacting(st, n, w)
               and (not w.get("detect", True) or w.get("pane") or herdr_state(n) is not None)]
    gone = [n for n, w in st["workers"].items() if not w.get("task") and not w.get("off") and w.get("detect", True)
            and not w.get("pane") and herdr_state(n) is None]
    slots = min(slots, len(present))
    if slots > 0 and (out or fix_jobs(st)):
        slots = host_slots(st, slots, waits)
    print(f"SLOTS {max(slots, 0)}")
    if gone:
        print(f"NOAGENT {' '.join(gone)} (no agent in herdr: `orch team up`)")
    for tid in fix_jobs(st):  # fixes first: reviewed work merges sooner and unlocks dependents
        print(f"FIX {tid} {st['tasks'][tid]['status']} {st['tasks'][tid]['title']}")
    for tid in out:
        print(f"READY {tid} {st['tasks'][tid]['title']}")
    for line in waits + ext_wait:
        print(line)


HOST_MIN_FREE_MB = int(os.environ.get("ORCH_MIN_FREE_MB", "2048"))
HOST_JOB_MB = max(int(os.environ.get("ORCH_JOB_MB", "1024")), 1)


def host_cores():
    with contextlib.suppress(AttributeError, OSError):
        return len(os.sched_getaffinity(0)) or 1        # the cores this process may use, as `nproc` counts them
    return os.cpu_count() or 1


def host_room():
    """(how many new jobs this computer has room for, why not more), or (None, None) when it has room for any.
    Free memory must stay above ORCH_MIN_FREE_MB after about ORCH_JOB_MB per new job (the coders are running
    already: a job adds its checks and builds); none while the 1-minute load is at ORCH_MAX_LOAD (default: the
    cores) or over. ORCH_HOST_CHECK=0 turns it off; a number it can't read (no /proc/meminfo on a Mac) limits nothing."""
    if os.environ.get("ORCH_HOST_CHECK", "1") == "0":
        return None, None
    room, why = None, []
    with contextlib.suppress(OSError, ValueError, AttributeError):
        mem = Path(os.environ.get("ORCH_MEMINFO", "/proc/meminfo")).read_text()
        free_mb = int(re.search(r"^MemAvailable:\s+(\d+)\s*kB", mem, re.M).group(1)) // 1024
        share = (free_mb - HOST_MIN_FREE_MB) / HOST_JOB_MB     # after the new jobs it must still be above the floor
        room = math.ceil(share) - 1 if share > 0 else 0
        why.append(f"{free_mb} MB memory free (ORCH_MIN_FREE_MB={HOST_MIN_FREE_MB}, ORCH_JOB_MB={HOST_JOB_MB} a job)")
    with contextlib.suppress(OSError, ValueError, IndexError):
        la = os.environ.get("ORCH_LOADAVG")
        load = float(Path(la).read_text().split()[0]) if la else os.getloadavg()[0]
        cap = float(os.environ.get("ORCH_MAX_LOAD") or host_cores())
        if load >= cap:
            room, why = 0, [f"load {load:.1f} (ORCH_MAX_LOAD={cap:g})"]
    return room, ", ".join(why)


def host_slots(st, slots, waits):
    """`slots` cut to the jobs this computer has room for, but one always when no coder works (that work never
    ends otherwise, so a run never stops for good). Says why in a WAIT line and, when it starts or ends, once in
    autopilot.log."""
    room, why = host_room()
    keep = slots if room is None else max(room, 0 if coders_busy(st) else 1)
    mark = ORCH / "host-busy"
    if keep >= slots:
        if mark.exists():
            with contextlib.suppress(OSError):
                mark.unlink()
            log_line("host: room for new work again")
        return slots
    waits.append(f"WAIT host busy: {why}; room for {keep} more now, the rest starts when running work ends")
    if not mark.exists():
        with contextlib.suppress(OSError):
            mark.write_text(why + "\n")
        log_line(f"host: {why}; holding new work until it eases")
    return keep


def cooling(name, info):
    """True while the agent is benched. A `gone` bench ends as soon as herdr can see the agent again."""
    if (info.get("cooldown_until") or 0) <= now():
        return False
    if info.get("cooldown_reason") == "gone" and info.get("detect", True) and herdr_state(name) is not None:
        return False
    return True


def worker_free(st, name, w):
    if w.get("task") or w.get("off") or cooling(name, w) or still_stopping(st, name, w) \
            or still_compacting(st, name, w):
        return False
    if not w.get("detect", True):      # herdr can't watch it: no task + no cooldown = free
        return True
    s = herdr_state(name)
    if s is None or word(s, "blocked", "working"):
        return False
    return True


# ---- AI quota before a dispatch (6.62.0). `ai-usage --json` (or ORCH_QUOTA_CMD) lists each tool's quota pools;
# orch reads only the active account's pools. A coder whose pool is ahead of pace (`pace` empty, hot or ahead) is
# tried last; one whose window resets within 30 minutes with quota left is tried first, since that quota is lost
# at the reset anyway. No command, a failure or bad JSON: no change. Every coder low: the normal order (no stall).
QUOTA_CMD = os.environ.get("ORCH_QUOTA_CMD", "ai-usage --json")
QUOTA_TTL_S = int(os.environ.get("ORCH_QUOTA_TTL_S", "300"))       # one read per 5 min; ai-usage caches too
QUOTA_TIMEOUT_S = float(os.environ.get("ORCH_QUOTA_TIMEOUT_S", "20"))
QUOTA_AGENTS = {"claude": "claude", "codex": "codex", "agy": "antigravity", "amp": "amp"}   # kind -> ai-usage agent
QUOTA_LOW = ("empty", "hot", "ahead")
# small work on small models (6.63.4): when only a coder above a milestone's tier is free and one closer to its tier is
# busy, autopilot waits this long for the closer one before it uses the stronger (dearer) one. 0 = never wait.
TIER_WAIT_S = int(os.environ.get("ORCH_TIER_WAIT_S", "300"))


def quota_pools():
    """The pools from the quota command, read at most once per QUOTA_TTL_S (a failure waits as long), or []."""
    if os.environ.get("ORCH_QUOTA", "1") == "0":
        return []
    try:
        argv = shlex.split(QUOTA_CMD)
    except ValueError:
        return []
    if not argv or not shutil.which(argv[0]):
        return []
    cache = ORCH / "quota.json"
    with contextlib.suppress(OSError, ValueError):
        c = json.loads(cache.read_text())
        if 0 <= now() - c.get("ts", 0) < QUOTA_TTL_S:
            return c.get("pools") or []
    pools, err = [], None
    try:
        r = subprocess.run(argv, text=True, capture_output=True, timeout=QUOTA_TIMEOUT_S)
        pools = json.loads(r.stdout) if r.returncode == 0 else None
        if not isinstance(pools, list):
            err, pools = f"exit {r.returncode}" if r.returncode else "not a JSON list", []
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        err = type(e).__name__
    pools = [p for p in pools if isinstance(p, dict)]
    with contextlib.suppress(OSError):
        cache.write_text(json.dumps({"ts": now(), "pools": pools, **({"error": err} if err else {})}))
    if err:
        log_line(f"quota: `{QUOTA_CMD}` gave no usable answer ({err}); dispatch ignores quota for now")
    return pools


def quota_of(pools, kind):
    """'low', 'soon' or None for the active account of agent `kind`. Active = the pools marked active; with no
    marks, the agent's only account. Several accounts and no mark: unknown (None)."""
    agent = QUOTA_AGENTS.get(kind)
    mine = [p for p in pools if str(p.get("agent", "")).lower() == agent and p.get("pool") != "orbs"]
    if any("active" in p for p in mine):
        mine = [p for p in mine if p.get("active") is True]
    elif len({p.get("account") for p in mine}) > 1:
        return None
    if any(p.get("pace") in QUOTA_LOW for p in mine):
        return "low"
    if any(p.get("status") == "usable" and any(isinstance(w, dict) and w.get("resetSoon")
                                               and isinstance(w.get("used"), (int, float)) and w["used"] < 1
                                               for w in p.get("rows") or []) for p in mine):
        return "soon"
    return None


def quota_order(st, t, names):
    """`names` (pick_order's order) with quota: its last coder stays first; then coders whose pool is ahead of pace
    go last (unless every coder is), and one whose quota resets soon comes before a closer-tier coder: that quota
    is lost at the reset anyway (the higher-tier coder can do the work: eligible_workers checked that)."""
    pools = quota_pools() if names else []
    if not pools:
        return names
    q = {n: quota_of(pools, st["workers"][n]["kind"]) for n in names}
    if len(set(q.values())) == 1:
        return names
    k = pick_key(st, t)   # (last coder, tier distance, Prefer): soon beats tier distance, never the last coder or Prefer
    out = sorted(names, key=lambda n: (k(n)[0], q[n] == "low", k(n)[2], q[n] != "soon", k(n)[1]))
    if out[:1] != names[:1]:
        log_line(f"quota: {t.get('id') or '?'} tries {out[0]} before {names[0]} "
                 f"({out[0]}: {q[out[0]] or 'on pace'}, {names[0]}: {q[names[0]] or 'on pace'})")
    return out


def tier_wait_for(st, t, order, choice):
    """`orch pick --hold-up`: the busy coder closer to t's tier that t should wait for instead of `choice`, a stronger
    (dearer) one, or None. No wait for t's last coder (its work is there), when the closer coders' quota is ahead of
    pace, or when `choice`'s quota resets soon (lost at the reset anyway): the reference's backup rule."""
    k = pick_key(st, t)
    if choice == t.get("last_worker") or not k(choice)[1]:
        return None
    ws = st["workers"]
    closer = [n for n in order if k(n)[1] < k(choice)[1]
              and (ws[n].get("task") or still_compacting(st, n, ws[n]) or still_stopping(st, n, ws[n]))]
    pools = quota_pools() if closer else []
    if pools:
        if quota_of(pools, ws[choice]["kind"]) == "soon":
            return None
        closer = [n for n in closer if quota_of(pools, ws[n]["kind"]) != "low"]
    return closer[0] if closer else None


def cmd_pick(args):
    hold = "--hold-up" in args             # autopilot, for its first TIER_WAIT_S: a closer-tier coder that is busy
    args = [a for a in args if a != "--hold-up"]    # is waited for before a stronger one is used
    need(args, 1, "pick <Mn> [--hold-up]")
    st = load()
    t = {**task(st, args[0]), "id": args[0]}
    # the last coder first (its work is in its folder), then the tier asked for before a stronger (dearer) one
    order = pick_order(st, t)
    first = next((n for n in order if worker_free(st, n, st["workers"][n])), None)
    if first:
        rest = [n for n in order[order.index(first) + 1:] if worker_free(st, n, st["workers"][n])] \
            if quota_pools() else []          # no quota answer: the first free coder, as before
        choice = quota_order(st, t, [first, *rest])[0] if rest else first
        wait = tier_wait_for(st, t, order, choice) if hold else None
        if wait:
            print(f"WAIT {wait} {choice}")    # <the closer coder it waits for> <the stronger one that is free>
            sys.exit(3)
        print(choice)
        return
    print("NONE")
    sys.exit(3)


def claim_done(st, tid):
    """If a pending task was parked under a coder that finished anyway (done-k exists for its last parked
    attempt), claim that completion and move to verifying instead of rebuilding from scratch."""
    t = st["tasks"][tid]
    k = t.get("attempt") or 0
    attempts = t.get("attempts") or []
    if t["status"] != "pending" or k <= 0 or not attempts \
            or attempts[-1].get("kind") != "coder" \
            or not attempts[-1].get("outcome", "").startswith("parked as pending"):
        return False
    prev_w = t.get("last_worker")
    if st["isolation"] == "shared":
        if any(holds(st, oid) for oid in st["tasks"] if oid != tid):
            return False
        prev_d = ROOT
    else:
        cand = t.get("dir") or (st["workers"].get(prev_w or "") or {}).get("dir")
        if not cand:
            return False
        prev_d = Path(cand)
        if any(ot.get("dir") == str(prev_d) and holds(st, oid) for oid, ot in st["tasks"].items() if oid != tid):
            return False
    if not (prev_d / TASK_DIR / tid / f"done-{k}").exists():
        return False
    if st["isolation"] == "shared":
        last = st.get("tree_task")
        if is_dirty(ROOT) and last not in (None, tid):
            if last in st["tasks"] and st["tasks"][last]["status"] in RESTING:
                print(shared_fold(st, last))
            else:
                return False
        if ref_ok(task_ref(st, tid)):
            if is_dirty(ROOT):
                shared_fold(st, tid)
            if ref_ok(task_ref(st, tid)):
                restore_stash(st, tid)
        st["tree_task"] = tid
    else:
        if is_dirty(prev_d):
            wip_commit(prev_d, f"orch wip {tid}: done-{k}")
        if ahead_of_branch(st, prev_d):
            git("update-ref", task_ref(st, tid), "HEAD", cwd=prev_d)
    t["dir"] = str(prev_d)
    report_p = str(prev_d / TASK_DIR / tid / f"report-{k}.md")
    result_p = str(prev_d / TASK_DIR / tid / f"result-{k}.json")
    t["last_report"] = report_p
    res, _ = read_result(result_p)
    t["last_result"] = result_p
    t["commit_msg"] = ((res or {}).get("commit") or "").strip()[:120] or \
        report_commit_line(report_p) or t.get("commit_msg")
    attempts[-1]["outcome"] = "done"
    move(st, tid, "verifying", f"completed by {prev_w or 'previous coder'} (done-{k})")
    t["wait"] = None
    save(st)
    return True


def cmd_prepare(args):
    need(args, 2, "prepare <Mn> <worker>")
    tid, worker = args[0], args[1]
    st = load()
    t = task(st, tid)
    if claim_done(st, tid):
        print(f"DONE_CLAIMED {tid}: already finished (done-{t['attempt']})")
        sys.exit(4)
    w = st["workers"].get(worker) or die(f"unknown worker {worker}")
    if t["status"] not in ("pending", "paused", "conflict", "needs-fix"):
        die(f"{tid} is {t['status']}, expected pending/paused/needs-fix/conflict")
    if w.get("task") and w["task"] != tid:
        die(f"{worker} is busy with {w['task']}")
    if still_stopping(st, worker, w):
        print(f"BUSY {worker} is still stopping {w['stopping'].get('task')}: herdr shows it working, or it stopped "
              f"less than {int(HALT_SETTLE_S)}s ago. Try again when `orch status` shows it free "
              f"(or `orch free {worker}` after you checked its pane)")
        sys.exit(3)
    w.pop("stopping", None)
    if still_compacting(st, worker, w):
        print(f"BUSY {worker} is {compacting_line(st, worker, w)}")
        sys.exit(3)
    squash = None if w.get("task") == tid else compact_due(st, worker, w, tid)
    if squash and start_compact(st, worker, w, squash, tid):
        save(st)
        print(f"BUSY {worker} is compacting its chat after {w['compacting']['after']} first ({squash}); {tid} starts "
              f"there once herdr shows it idle")
        sys.exit(3)
    if not holds(st, tid) and free_slots(st) <= 0 and not (st["isolation"] == "shared" and t["status"] in ("conflict", "needs-fix")):
        die("no free slot (max parallel reached)")
    d = Path(w["dir"] or ROOT)
    if st["isolation"] == "worktree":
        in_place = w.get("task") == tid and is_dirty(d)    # its own work in progress: it carries on right there
        if is_dirty(d) and not in_place:   # never refuse: save what is there first, then hand the folder over
            print(save_stray(st, worker))
        src = work_ref(st, tid)
        if src and src != task_ref(st, tid):       # pre-4.5 task branch: carry its work over to the hidden ref
            git("update-ref", task_ref(st, tid), src, cwd=ROOT)
            src = task_ref(st, tid)
        if not in_place:
            git("switch", "-q", "--detach", src or st["branch"], cwd=d)
        for rel in onboard_overlay(d):      # project setup kept on this machine: git can't bring it there
            print(f"LINKED {rel} into {worker}'s folder (project setup, hidden from git)")
    else:
        if git("rev-parse", "--abbrev-ref", "HEAD", cwd=ROOT).stdout.strip() != st["branch"]:
            die(f"main tree is not on {st['branch']}")
        mine = False
        if is_dirty(ROOT) and not holds(st, tid) and not coders_busy(st):
            # files written after a milestone was parked belong to the milestone that had the folder last
            last = st.get("tree_task")
            if last == tid:
                mine = True
                if ref_ok(task_ref(st, tid)):
                    print(shared_fold(st, tid))
            elif last in st["tasks"] and st["tasks"][last]["status"] in RESTING:
                print(shared_fold(st, last))
        if ref_ok(task_ref(st, tid)):
            if is_dirty(ROOT):
                die(f"main tree has uncommitted changes, so {tid}'s parked work ({task_ref(st, tid)}) can't be "
                    f"restored — finish or discard them first")
            restore_stash(st, tid)
        elif is_dirty(ROOT) and t["status"] == "pending" and not holds(st, tid) and not mine:
            die("main tree has uncommitted changes that no milestone owns — commit, stash or discard them first")
        st["tree_task"] = tid
    (d / TASK_DIR / tid).mkdir(parents=True, exist_ok=True)
    t.update(worker=worker, last_worker=worker, dir=str(d))
    if t.get("assign") == worker and t.get("assign_by") == "lead":   # orch sentinel: the lead's call, never a finding
        t["lead_picked"] = (t.get("lead_picked") or [])[-10:] + [worker]
    t.pop("assign", None)
    t.pop("assign_by", None)          # a lead's "this coder" holds for one dispatch; later retries may move
    move(st, tid, "conflict" if t["status"] == "conflict" else "coding")
    w["task"] = tid
    save(st)
    print(f"DIR {d}")
    print(f"TASKDIR {d / TASK_DIR / tid}")
    if st["isolation"] == "worktree" and st["setup"].lower() != "none":
        h = setup_hash(st, d)
        if not w.get("setup_done") or w.get("setup_hash") != h:
            why = " (dependency files changed since its last setup)" if w.get("setup_done") else ""
            print(f"SETUP_NEEDED run `{st['setup']}` in {d}, then `orch setup-done {worker}`{why}")


def cmd_setup_done(args):
    need(args, 1, "setup-done <worker>")
    st = load()
    w = st["workers"].get(args[0]) or die(f"unknown worker {args[0]}")
    w["setup_done"] = True
    w["setup_hash"] = setup_hash(st, Path(w["dir"])) if w.get("dir") and Path(w["dir"]).exists() else None
    save(st)
    print("OK")


def sleep_meter():
    """Returns a function that tells how many seconds the computer was suspended since its last call (0 when
    less than DOWN_MIN_S). The wall clock keeps going while a laptop sleeps and the monotonic clock does not,
    so the difference is the time this process could not run. (ORCH_TEST_SLEPT_S: a test's pretend sleep.)"""
    last = [time.time(), time.monotonic()]
    fake = [float(os.environ.get("ORCH_TEST_SLEPT_S") or 0)]

    def slept():
        wall, mono = time.time(), time.monotonic()
        s = (wall - last[0]) - (mono - last[1]) + fake[0]
        last[0], last[1], fake[0] = wall, mono, 0
        return int(s) if s >= DOWN_MIN_S else 0
    return slept


def account_downtime(st, slept=0):
    """The event manager writes a heartbeat (`run.beat`) every loop. A heartbeat older than DOWN_MIN_S when it
    starts again means nothing was watching the run meanwhile (computer off, herdr closed, manager killed).
    `slept` is the same thing found while running: the computer was suspended for that many seconds until now.
    That time is nobody's working time: every open wait is moved forward by it, so no task is paused as "over
    its time budget" for time orch was not there, and the window is kept in `run.downs` for the time report.
    Returns the seconds newly taken out (0 = orch was not down, or that time was taken out already)."""
    run = st.setdefault("run", {})
    t = now()
    beat = t - slept if slept else run.get("beat")
    run["beat"] = t
    if not beat or t - beat < DOWN_MIN_S:
        return 0
    # never the same time twice: `orch poll` and the event manager both notice one sleep, seconds apart
    known = sum(max(0, min(t, d["to"]) - max(beat, d["from"])) for d in run.get("downs") or [])
    if t - beat - known < (DOWN_MIN_S if slept else 1):
        return 0
    beat += known
    run.setdefault("downs", []).append({"from": beat, "to": t})
    del run["downs"][:-100]
    for task_ in st["tasks"].values():
        w = task_.get("wait")
        if w:
            w["down_s"] = w.get("down_s", 0) + max(0, t - max(beat, w.get("started", w["since"])))
            w["since"] += max(0, t - max(beat, w["since"]))
            if w.get("blocked_since"):
                w["blocked_since"] += max(0, t - max(beat, w["blocked_since"]))
            for k in ("idle_since", "bg_wait_since"):
                if w.get(k):
                    w[k] += max(0, t - max(beat, w[k]))
        if task_.get("ready_ts"):              # the lead could not dispatch while orch was down either
            task_["ready_ts"] += max(0, t - max(beat, task_["ready_ts"]))
    return t - beat


def needs_manager(st):
    """True when the run has work only the event manager can move on: an agent being waited on, a step in
    progress, or a milestone that is ready and released."""
    if not (st.get("run") or {}).get("started"):
        return False                           # never driven yet: `orch autopilot` (or a dispatch) starts it
    for t in st["tasks"].values():
        if t.get("wait") or (t["status"] in ACTIVE and t["status"] != "held"):
            return True
        if t["status"] == "pending" and deps_met(st, t) and (t.get("go") or not lead_on(st)):
            return True
    return False


def _clock(ts):
    """11:42 for today, else 2026-11-14 11:42."""
    lt = time.localtime(ts)
    return time.strftime("%H:%M" if lt[:3] == time.localtime()[:3] else "%Y-%m-%d %H:%M", lt)


def _chars(path):
    """Size of a file orch wrote for an agent, in characters (0 when it can't be read)."""
    try:
        return len(Path(path).read_text(errors="replace"))
    except OSError:
        return 0


def brief_sections(text):
    """{"## heading": chars} of a task file, so `orch sentinel tokens` can tell which part of orch's text is big."""
    out, cur = {}, "(top)"
    for line in text.splitlines():
        if line.startswith("## "):
            cur = re.sub(r"\s*\(.*$", "", line[3:].strip())[:60] or cur
        elif line.startswith("Title: ") and cur != "Plan text":       # the milestone's own plan section
            cur = "Plan text"
        out[cur] = out.get(cur, 0) + len(line) + 1
    return out


def record_attempt(t, outcome, usage=None):
    """Close the task's current wait as one attempt in its metrics (Phase 3: orch report)."""
    w = t.get("wait")
    if not w:
        return
    start = w.get("started", w.get("since", now()))
    down = min(w.get("down_s", 0), max(0, now() - start))     # orch was not running: not the agent's time
    a = {"kind": w.get("kind"), "agent": w.get("agent"), "file": w.get("file"), "start": start, "end": now(),
         "secs": max(0, now() - start - down), "nudges": w.get("nudges", 0), "outcome": outcome}
    if down:
        a["down_s"] = down
    if w.get("model"):
        a["model"], a["tier"] = w["model"], w.get("tier")
    if w.get("brief"):
        a["brief"] = w["brief"]              # orch sentinel tokens: chars orch handed this job (file + prompt)
    if "team_top" in w:
        a["planned_tier"], a["team_top"] = w.get("planned_tier"), w["team_top"]
    blocked = w.get("blocked_s", 0) + (now() - w["blocked_since"] if w.get("blocked_since") else 0)
    if blocked:
        a["blocked_s"] = min(blocked, a["secs"])      # time herdr showed the agent stopped at a prompt in its pane
    if usage:
        a["usage"] = usage
    mk = token_marker(w.get("prompt")) if outcome != "not delivered" else None
    if mk:
        a["tok_marker"] = mk                 # the job's own prompt: how orch finds its tokens in the tool's log
    t.setdefault("attempts", []).append(a)
    del t["attempts"][:-100]


def _delivered(st, agent):
    info = agent_info(st, agent)
    if info:
        info["delivery_fails"] = 0


def _lost(st, tid, status, reason):
    """Count a lost attempt (agent unreachable, gone, rate-limited, stopped). At MAX_LOST the task fails."""
    t = st["tasks"][tid]
    t["lost"] = t.get("lost", 0) + 1
    if t["lost"] >= MAX_LOST:
        return "failed", f"lost {t['lost']} attempts (last: {reason}) — check the agents, then `orch set {tid} pending`"
    return status, reason


def _delivery_failed(st, tid, fname, path, err):
    """The prompt never reached the coder: put the task back where it was, keep its job, bench the coder briefly."""
    t = st["tasks"][tid]
    agent = t["worker"]
    record_attempt(t, "not delivered")
    t["wait"] = None
    job = t.get("job")
    if job and job.get("file") == fname:
        status = "conflict" if fname.startswith("conflict-") else "needs-fix"
    elif fname == "task.md":
        status = "pending"
    else:                                        # e.g. fix-2.md: keep it as a job for the next free coder
        t["job"] = {"file": fname, "body": path.read_text()}
        status = "needs-fix"
    w = st["workers"].get(agent)
    if w:
        w["delivery_fails"] = w.get("delivery_fails", 0) + 1
        bench = UNREACHABLE_MIN * 60 if w["delivery_fails"] >= UNREACHABLE_AFTER else SEND_RETRY_S
        w["cooldown_until"], w["cooldown_reason"] = now() + bench, "unreachable"
        if w["delivery_fails"] >= UNREACHABLE_AFTER:
            print(f"BENCHED {agent} for {UNREACHABLE_MIN} min: {w['delivery_fails']} prompts in a row did not reach it")
    status, reason = _lost(st, tid, status, f"could not prompt {agent}: {err.splitlines()[0] if err else 'herdr failed'}")
    _park(st, tid, status, reason)
    print(f"DELIVERY_FAILED {tid} -> {agent}: {err}" + (f"\nFAILED {tid}: {reason}" if status == "failed" else ""))
    sys.exit(5)


def fix_result_shape(skills, door):
    """The result file's shape on one line, for fix-round prompts (task.md has the long form with examples)."""
    shape = {"status": "done|question|blocked", "commit": "<message>", "files_changed": [],
             "check": {"ran": True, "passed": True, "summary": ""},
             "criteria": [{"id": "AC1", "met": True, "evidence": ""}], "questions": []}
    if skills:
        shape["skills"] = [{"name": "<skill>", "followed": "<how>"}]
    if door:
        shape["proof"] = "<what you ran and what it showed>"
    return json.dumps(shape, separators=(",", ":"))


def cmd_send(args):
    """orch send Mn <file-name-in-TASKDIR>  -> prompt the task's worker."""
    need(args, 2, "send <Mn> <file>")
    tid, fname = args[0], args[1]
    st = load()
    t = task(st, tid)
    if not t.get("worker"):
        die(f"{tid} has no worker — run `orch prepare` first")
    d = task_dir(t, tid)
    rel = f"{TASK_DIR}/{tid}"
    if not (d / rel / fname).exists():
        die(f"{d / rel / fname} does not exist — write it first")
    k = t["attempt"] + 1
    sentinel = d / rel / f"done-{k}"
    sentinel.unlink(missing_ok=True)
    if fname != "task.md":                       # fix / review-fix / conflict / integration-fix job: say which
        kind = re.sub(r"-\d+\.md$", "", fname)
        (d / rel / f"job-{k}.json").write_text(json.dumps(
            {"schema": 1, "task_id": tid, "kind": kind, "file": fname, "contract": "task.json", "attempt": k}, indent=2))
    hint, shape, sk = "", "in the Result shape from task.md", []
    if fname != "task.md":     # a fix round carries the shape itself, so no file is opened only to look it up
        contract = read_json(d / rel / "task.json")[0] or {}
        sk = contract.get("skills") or []
        hint = f" (the milestone, if you don't have it: {rel}/task.md)"
        shape = "shaped as `" + fix_result_shape(sk, contract.get("door") or contract.get("guard")) + "`"
    text = (f"Read {rel}/{fname} and carry it out exactly{hint}. When "
            f"completely finished, write {rel}/result-{k}.json {shape}, and a "
            f"short report {rel}/report-{k}.md (max 20 lines: files changed, what you did; if something "
            f"was ambiguous, status `question` in the result, a line starting QUESTION: here, and stop; last line "
            f"`COMMIT: <one-line commit message for the change>`), then create the empty file {rel}/done-{k} as your "
            f"very last action.")
    if sk:                                       # a fix round keeps the milestone's skills (6.52.0)
        text += f" Keep following this milestone's skills (task.md): {', '.join(sk)}."
    # record the intent first: after a crash, a `delivering` wait is confirmed or re-sent to the SAME agent,
    # never handed to another coder as an orphan
    t["attempt"] = k
    move(st, tid, "coding")
    t["wait"] = {"agent": t["worker"], "sentinel": str(sentinel), "report": str(d / rel / f"report-{k}.md"),
                 "result": str(d / rel / f"result-{k}.json"), "since": now(), "started": now(), "kind": "coder",
                 "prompt": text, "nudges": 0, "file": fname, "delivering": True,
                 "brief": _chars(d / rel / fname) + len(text),
                 "model": st["workers"][t["worker"]].get("model"), "tier": st["workers"][t["worker"]].get("tier"),
                 # orch sentinel: the plan's tier and the strongest coder on the team when this job started
                 "planned_tier": t.get("tier"), "team_top": max([rank(w.get("tier")) for w in st["workers"].values()
                                                                 if not w.get("off")] or [0])}
    end_compact(st, t["worker"], st["workers"][t["worker"]])   # compacted before this job: say so, once
    st["workers"][t["worker"]]["ctx"] = tid          # its chat now holds this milestone (compacted before another)
    save(st)
    try:
        deliver(st, t["worker"], text)
    except DeliveryError as e:
        _delivery_failed(st, tid, fname, d / rel / fname, str(e))
    _delivered(st, t["worker"])
    fault("after-deliver")
    if (t.get("job") or {}).get("file") == fname:
        t["job"] = None                          # delivered: the job is now the coder's
    t["wait"]["delivering"] = False
    save(st)
    print(f"SENT {tid} -> {t['worker']} (attempt {k})")


def cmd_send_job(args):
    """orch send-job Mn -> write the queued fix/conflict job into TASKDIR and send it to the task's coder."""
    need(args, 1, "send-job <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    job = t.get("job") or die(f"{tid} has no queued job")
    if not holds(st, tid):
        die(f"{tid} has no coder yet — `orch pick {tid}` then `orch prepare {tid} <worker>` first")
    d = task_dir(t, tid) / TASK_DIR / tid
    d.mkdir(parents=True, exist_ok=True)
    (d / job["file"]).write_text(job["body"])
    cmd_send([tid, job["file"]])                 # clears the job only once it is delivered


def cmd_handoff(args):
    """orch handoff Mn -> (worktree mode) save the milestone to its hidden ref and free the coder,
    so it can take other work while the reviewer reviews."""
    need(args, 1, "handoff <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    if st["isolation"] != "worktree":
        print("SKIP shared mode keeps the coder until the task lands")
        return
    if not holds(st, tid):
        if st["isolation"] == "worktree" and (work_ref(st, tid) or t["status"] in ("verifying", "awaiting-review", "reviewing")):
            print(f"SKIP {tid}: no coder held")
            return
        die(f"{tid} does not hold a coder")
    d = task_dir(t, tid)
    wip_commit(d, f"orch wip {tid}: for review")
    git("update-ref", task_ref(st, tid), "HEAD", cwd=d)
    st["workers"][t["worker"]]["task"] = None
    t["last_worker"], t["worker"], t["handed_off"] = t["worker"], None, True
    save(st)
    print(f"HANDED_OFF {tid}: saved to {task_ref(st, tid)}; {t['last_worker']} is free")


def cmd_needs_fix(args):
    """orch needs-fix Mn -> queue the latest review's BLOCKER lines as a fix job for any free coder."""
    need(args, 1, "needs-fix <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    k = t["review_round"]
    blockers, _, _ = review_findings(tid, k)
    if not blockers:
        die(f"no blockers in review round {k} of {tid} (.orchestrate/review/{tid}/review-{k}.json or .md)")
    t["job"] = {"file": f"review-fix-{k}.md", "body":
                f"# Review findings for {tid}: {t['title']} (round {k})\n\n"
                "The reviewer found the problems below. You own the fix: investigate each one and decide how to "
                f"solve it. Keep every acceptance criterion in {TASK_DIR}/{tid}/task.md, then run `{run_line(st, tid)}`.\n"
                "If you think a finding is wrong, explain why in your report instead of changing code for it.\n\n"
                + "\n".join(blockers) + "\n"}
    move(st, tid, "needs-fix")
    t["review_ok"], t["wait"] = False, None
    save(st)
    print(f"QUEUED fix job for {tid} ({len(blockers)} blocker(s))" + ("" if holds(st, tid) else " — any free coder"))


def cmd_review_ok(args):
    """orch review-ok Mn -> record that the reviewer approved Mn (later conflict fixes won't need re-review)."""
    need(args, 1, "review-ok <Mn>")
    st = load()
    t = task(st, args[0])
    t["review_ok"] = True
    t.pop("pre_conflict", None)
    save(st)
    print(f"OK {args[0]} review approved")


def review_spec_hash(t):
    """What the reviewer judges against: the plan text the task is written from, and the deferred criteria. A new
    attempt of the same task keeps it; a milestone changed in plan.md, or a criterion deferred, sends all again."""
    return hashlib.sha1(json.dumps([t.get("task_src"), sorted(deferred_of(t))]).encode()).hexdigest()[:12]


def review_delta(st, tid, k, base, tree):
    """What changed since the version the reviewer looked at in round k-1, or "" when it must get everything again:
    the first round, another reviewer, a chat that went on to another milestone, a moved base, no usable last review,
    or no change at all."""
    seen = st["tasks"][tid].get("seen") or {}
    if not (k > 1 and tree and seen.get("round") == k - 1 and seen.get("by") == st["reviewer"]
            and seen.get("base") == base and seen.get("spec") == review_spec_hash(st["tasks"][tid])
            and (st.get("reviewer_info") or {}).get("ctx") == tid
            and review_findings(tid, k - 1)[2]):
        return ""
    r = git("diff", seen["tree"], tree, "--", ".", f":(exclude){TASK_DIR}", ":(exclude).orchestrate", cwd=ROOT,
            check=False)
    return r.stdout if r.returncode == 0 else ""


def latest_proof(td):
    """The coder's newest proof in task folder td: `proof` in its last result-k.json, else a PROOF: report line."""
    num = lambda p: int(re.sub(r"\D", "", p.stem) or 0)
    for r in sorted(td.glob("result-*.json"), key=num, reverse=True):
        res = read_json(r)[0]
        pf = str(res.get("proof") or "").strip() if isinstance(res, dict) else ""
        if pf:
            return pf[:500]
    for r in sorted(td.glob("report-*.md"), key=num, reverse=True):
        pf = next((l.split(":", 1)[1].strip() for l in r.read_text(errors="replace").splitlines()
                   if l.strip().upper().startswith("PROOF:")), "")
        if pf:
            return pf[:500]
    return ""


def delta_review_task(tid, title, k, rel, full, earlier, scope_txt, skills):
    """The review task of a later round: the new changes only. `full` is the last round that sent everything."""
    shape = json.dumps({"verdict": "approve|changes", "criteria": [{"id": "AC1", "met": True, "note": ""}],
                        "findings": [{"severity": "blocker|suggestion", "axis": "spec|rules", "file": "", "line": 1,
                                      "problem": "", "why": "", "criterion": "", "rule": ""}]},
                       separators=(",", ":"))
    sk = ""
    if skills:      # the list again, with what the coder says now; not an order to open every file again
        sk = "\n".join(["Skills the coder had to follow (open a SKILL.md again only if you no longer remember it):",
                        *skills[1:], "Check the new changes against the skills listed above (name a broken one in "
                        "`rule` as `skill <name>: <its instruction>`)."]) + "\n\n"
    return (f"# Review {tid}: {title} (round {k}, only what changed)\n\n"
            f"Changes since your round {k - 1} review: {rel}/delta-{k}.patch. Review these. The task and the rules "
            f"are already in your chat: open them again only if you no longer remember them "
            f"({rel}/review-task-{full}.md; the full diff as it is now: {rel}/diff.patch). Open a code file only when a change needs it.\n\n"
            + earlier + sk +
            "Same rules as before, security too (secrets, authorization, input validation: each problem is a "
            "`blocker`)." + scope_txt + "\nDo NOT edit any code. Never commit, push or merge.\n"
            f"Write {rel}/review-{k}.json with a verdict and EVERY acceptance criterion, for the whole milestone as it "
            f"is now: `{shape}`\nThen create the empty file {rel}/done-{k} as your very last action.\n")


def cmd_review(args):
    """orch review Mn  -> snapshot diff into main .orchestrate and prompt the reviewer."""
    need(args, 1, "review <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    if not st["reviewer"]:
        die("no reviewer configured")
    ri = st.get("reviewer_info") or {}
    busy = st.get("reviewer_busy") and st["reviewer_busy"] != tid
    squash = None if busy or cooling(st["reviewer"], ri) or still_compacting(st, st["reviewer"], ri) else \
        compact_due(st, st["reviewer"], ri, tid)
    if squash and not start_compact(st, st["reviewer"], ri, squash, tid):
        squash = None
    if busy or cooling(st["reviewer"], ri) or still_compacting(st, st["reviewer"], ri):
        move(st, tid, "awaiting-review")
        save(st)
        why = (f"is on {st['reviewer_busy']}" if busy else "is benched (cooldown)" if cooling(st["reviewer"], ri)
               else compacting_line(st, st["reviewer"], ri))
        print(f"BUSY reviewer {why}; {tid} queued as awaiting-review")
        sys.exit(3)
    d = task_dir(t, tid)
    rd = ORCH / "review" / tid
    rd.mkdir(parents=True, exist_ok=True)
    if st["isolation"] == "worktree" and not holds(st, tid):
        src = work_ref(st, tid) or die(f"{tid} has no saved work ({task_ref(st, tid)}) — run `orch handoff {tid}` first")
        mb = git("merge-base", st["branch"], src, cwd=ROOT).stdout.strip()
        diff = git("diff", mb, src, cwd=ROOT).stdout
        base, tree = mb, git("rev-parse", f"{src}^{{tree}}", cwd=ROOT).stdout.strip()
    else:
        against = st["branch"] if st["isolation"] == "worktree" else "HEAD"
        diff = snapshot_diff(d, against)
        base, tree = git("merge-base", against, "HEAD", cwd=d, check=False).stdout.strip(), tree_of(d)
    (rd / "diff.patch").write_text(diff)
    resolution = ""
    if t.get("pre_conflict") and st["isolation"] == "worktree" and work_ref(st, tid):
        (rd / "resolution.patch").write_text(git("diff", t["pre_conflict"], work_ref(st, tid), cwd=ROOT).stdout)
        resolution = (f"This round reviews a MERGE-CONFLICT RESOLUTION: you approved this milestone before, then it "
                      f"conflicted with work that landed meanwhile. What the coder changed to resolve it: "
                      f"{{rel}}/resolution.patch (the whole milestone is still in diff.patch).\n\n")
    task_md = d / TASK_DIR / tid / "task.md"
    if task_md.exists():
        shutil.copy(task_md, rd / "task.md")
    task_json = d / TASK_DIR / tid / "task.json"
    if task_json.exists():
        shutil.copy(task_json, rd / "task.json")
    k = t["review_round"] + 1
    rel = f".orchestrate/review/{tid}"
    earlier = ""                              # round 2+: the blockers of the round before, so the target stays put
    if k > 1 and review_findings(tid, k - 1)[0]:
        ef = f"review-{k - 1}.json" if (rd / f"review-{k - 1}.json").exists() else f"review-{k - 1}.md"
        earlier = (f"Round {k - 1} blockers are in {rel}/{ef}; the coder has worked on them. Check each one: still "
                   f"there is a blocker again. A new blocker must be a real problem, not taste.\n\n")
    dfr = deferred_of(t)
    deferred_txt = ("DEFERRED by the developer (approved; NOT part of this milestone): "
                    + "; ".join(f"{c} \"{v.get('text', '')}\" (why: {v.get('reason', '')})" for c, v in dfr.items())
                    + ". Report each as `met: false` with a note; it is not a blocker. Don't raise a blocker for the "
                    "missing deferred part. Do review everything that WAS built, including partial work on it.\n\n"
                    ) if dfr else ""
    if t.get("guard"):                        # pass-fail-pass: a guard nobody saw fail is not proven
        deferred_txt += (f"GUARD: this milestone adds a guard ({t['guard']}). The coder's proof that it fails when "
                         f"the guard is broken: {latest_proof(d / TASK_DIR / tid) or t.get('proof') or 'none given'}. "
                         "No such proof is a blocker.\n\n")
    try:
        rules = project_rules(st, plan_sections()[0].get(tid, ""))
    except OSError:
        rules = project_rules(st, "")
    rules_txt = "\n".join(project_rules_lines(st, rules))
    prof = task_profile(st, tid)
    prof_rv = reviewer_profile_lines(st, prof)
    if prof_rv:
        rules_txt = (rules_txt + "\n" if rules_txt else "") + "\n".join(prof_rv) + "\n"
    sk_rv = review_skill_lines(rd, d, tid)
    if sk_rv:
        rules_txt = (rules_txt + "\n" if rules_txt else "") + "\n".join(sk_rv) + "\n"
    scope = t.get("out_of_scope") or []
    oo = []                                   # the milestone's real diff against its profile's folders (`Owns:`)
    ok_ = [o for o in (prof or {}).get("owns", []) if not owns_problem(o)]
    if ok_:
        oo = [f for f in sorted(set(re.findall(r"^diff --git a/.+ b/(.+)$", diff, re.M)))
              if not _skip_path(f) and not owns_match(f, ok_)]
    owns_txt = (f" It also changed files outside profile `{prof['name']}`'s folders ({', '.join(prof['owns'])}): "
                f"{', '.join(oo)}. Say whether each one was needed." if oo else "")
    delta = "" if resolution else review_delta(st, tid, k, base, tree)
    (rd / f"delta-{k}.patch").unlink(missing_ok=True)
    scope_txt = (f" orch saw changes outside the milestone's Likely files: {', '.join(scope)}. Say whether each one was "
                 "needed." if scope else "") + owns_txt
    body = (
        f"# Review {tid}: {t['title']} (round {k})\n\n"
        f"Spec and acceptance criteria: {rel}/task.md (criteria ids AC1, AC2… in {rel}/task.json)\n"
        f"Changes: {rel}/diff.patch\n\n" + resolution.replace("{rel}", rel) + earlier + deferred_txt
        + (rules_txt + "\n" if rules_txt else "") +
        "Answer two questions, separately, and give every finding the `axis` of the one it answers:\n"
        "1. `spec`: did it build what the task asks, no more and no less? Every acceptance criterion met, nothing "
        "missing, no behaviour the task did not ask for. Correctness, API/contract consistency, UI/UX, security, "
        "edge cases and missing tests belong here.\n"
        "   Security, check all three every time, each problem is a `blocker`:\n"
        "   - secrets: no API key, token, password or private key in code, config, tests, fixtures or logs (it "
        "belongs in an environment variable or the secret store the project already uses);\n"
        "   - authorization: every new or changed endpoint, action or query checks that the caller may do it "
        "(logged in, the right role, only their own data), not just that the request is well formed;\n"
        "   - input validation: input from users, requests, files or other services is checked before it reaches a "
        "database query, a shell command, a file path, HTML or a redirect (injection, path traversal, XSS).\n"
        "   When one does not apply (e.g. no new endpoint), there is nothing to report for it."
        + scope_txt + "\n"
        "2. `rules`: does it follow the project's own written rules: "
        + (f"{rules['standards']}" if rules["standards"] else "AGENTS.md / CLAUDE.md when the repo has them")
        + (", the decisions listed above" if rules["adrs"] else "")
        + (", the words listed above" if rules["glossary"] else "")
        + (f", the house rules of profile `{prof['name']}` in task.md" if prof and prof["rules"] else "")
        + (", the rules for every coder in task.md" if all_profile_lines(st) else "")
        + (", the reviewer profile above" if prof_rv else "") +
        (", the skills listed above (name a broken one in `rule` as `skill <name>: <its instruction>`)" if sk_rv else "")
        +
        "? A `rules` finding names the rule it breaks in `rule`. Only written rules count: a matter of taste is at "
        "most a suggestion.\n"
        f"The check command (`{check_for(st, tid)}`) runs on this work by itself: don't report what lint, type checks or "
        "tests already catch.\n"
        "Do NOT edit any code. Never commit, push or merge: no agent ever pushes to main or merges a PR, even when "
        "asked.\n"
        "Report PROBLEMS, not solutions: the coder decides how to fix. At most 15 findings. A `blocker` must be "
        "fixed before merge; a `suggestion` is optional. Say for EVERY acceptance criterion whether it is met; an "
        "unmet criterion counts as a blocker.\n"
        f"Write your review to {rel}/review-{k}.json in exactly this shape (`verdict` is required: `approve` only "
        f"when no finding is a blocker and every criterion is met):\n\n```json\n{json.dumps(REVIEW_FORMAT, indent=2)}\n```\n\n"
        f"Then create the empty file {rel}/done-{k} as your very last action.\n")
    if delta:                    # the reviewer still has the task, the rules and the diff it saw: send what is new
        (rd / f"delta-{k}.patch").write_text(delta)
        body = delta_review_task(tid, t["title"], k, rel, t["seen"]["full"], earlier + deferred_txt, scope_txt, sk_rv)
    (rd / f"review-task-{k}.md").write_text(body)
    sentinel = rd / f"done-{k}"
    sentinel.unlink(missing_ok=True)
    rtext = f"Read {rel}/review-task-{k}.md and do exactly what it says."
    t["review_round"] = k
    st["reviewer_busy"] = tid
    if st.get("reviewer_info") is not None:
        end_compact(st, st["reviewer"], st["reviewer_info"])
        st["reviewer_info"]["ctx"] = tid             # its chat now holds this milestone (compacted before another)
    move(st, tid, "reviewing")
    t["wait"] = {"agent": st["reviewer"], "sentinel": str(sentinel), "report": str(rd / f"review-{k}.md"),
                 "result": str(rd / f"review-{k}.json"), "since": now(), "started": now(), "kind": "reviewer",
                 "prompt": rtext, "nudges": 0, "delivering": True,
                 "brief": _chars(rd / f"review-task-{k}.md") + _chars(rd / (f"delta-{k}.patch" if delta else "diff.patch"))
                 + len(rtext),
                 "model": (st.get("reviewer_info") or {}).get("model"), "tier": (st.get("reviewer_info") or {}).get("tier")}
    save(st)
    try:
        deliver(st, st["reviewer"], rtext)
    except DeliveryError as e:
        _review_undelivered(st, tid)
        save(st)
        print(f"DELIVERY_FAILED review {tid} -> {st['reviewer']}: {e}")
        sys.exit(5)
    _delivered(st, st["reviewer"])
    fault("after-deliver")
    t["wait"]["delivering"] = False
    t["seen"] = {"round": k, "tree": tree, "base": base, "by": st["reviewer"], "spec": review_spec_hash(t),     # what the reviewer has in its chat
                 "full": t["seen"]["full"] if delta else k}
    save(st)
    print(f"SENT review {tid} -> {st['reviewer']} (round {k})")


def _review_undelivered(st, tid):
    """The review prompt never reached the reviewer: the same round waits for review again; bench the reviewer."""
    t = st["tasks"][tid]
    record_attempt(t, "not delivered")
    t["review_round"] = max(0, t["review_round"] - 1)
    t["wait"] = None
    if st.get("reviewer_busy") == tid:
        st["reviewer_busy"] = None
    move(st, tid, "awaiting-review")
    ri = st.get("reviewer_info")
    if ri is None:
        return
    name = st["reviewer"]
    n = ri["delivery_fails"] = ri.get("delivery_fails", 0) + 1
    # herdr can't find the name (pane closed, agent restarted in a new pane without its name): a `gone` bench, which
    # ends the moment herdr sees the name again, so a rename is picked up on the next loop instead of minutes later
    gone = ri.get("detect", True) and herdr_state(name) is None
    ri["cooldown_until"] = now() + (UNREACHABLE_MIN * 60 if n >= UNREACHABLE_AFTER else SEND_RETRY_S)
    ri["cooldown_reason"] = "gone" if gone else "unreachable"
    fix = reviewer_fix_hint(st)
    if n in (1, UNREACHABLE_AFTER):              # the lead hears of it on the first failure, and once more later
        lead_event(st, "reviewer-lost", tid, f"the review prompt could not reach {name} ({n} tries). {fix}")
    print(f"REVIEWER_LOST {name} (try {n}): {tid} waits for review, its work is kept. {fix}")


def reviewer_fix_hint(st):
    name = st["reviewer"]
    pane = (st.get("reviewer_info") or {}).get("pane")
    if pane:
        return f"Check that pane {pane} still exists (`herdr pane get {pane}`)."
    return (f"herdr has no agent named `{name}`. Find its pane with `herdr agent list`, then "
            f"`herdr agent rename <pane> {name}`, and check it with `herdr agent get {name}`.")


def cmd_resend(args):
    """orch resend Mn -> a prompt was recorded but never confirmed (crash, or herdr unsure): send it again to the
    SAME agent with the same attempt and done file. Not a nudge."""
    need(args, 1, "resend <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    w = t.get("wait") or die(f"{tid} is not waiting on anyone")
    try:
        deliver(st, w["agent"], w["prompt"])
    except DeliveryError as e:
        if w.get("kind") == "reviewer":
            _review_undelivered(st, tid)
            save(st)
            print(f"DELIVERY_FAILED review {tid} -> {w['agent']}: {e}")
            sys.exit(5)
        fname = w.get("file") or "task.md"
        _delivery_failed(st, tid, fname, task_dir(t, tid) / TASK_DIR / tid / fname, str(e))
    _delivered(st, w["agent"])
    w["delivering"], w["since"] = False, now()
    save(st)
    print(f"RESENT {tid} -> {w['agent']}")


def cmd_requeue_review(args):
    """orch requeue-review Mn -> the reviewer vanished mid-review: queue the same round again (no coder needed)."""
    need(args, 1, "requeue-review <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    if t["status"] != "reviewing":
        die(f"{tid} is {t['status']}, expected reviewing")
    t["review_round"] = max(0, t["review_round"] - 1)
    move(st, tid, "awaiting-review")
    t["wait"] = None
    if st.get("reviewer_busy") == tid:
        st["reviewer_busy"] = None
    save(st)
    print(f"REQUEUED {tid} for review")


def orphaned(st, tid):
    """A task that looks in progress, but nothing is waiting on an agent and no job is queued (an interrupted send)."""
    t = st["tasks"][tid]
    if t.get("wait") or t.get("job"):
        return False
    return t["status"] in ("coding", "reviewing") or (t["status"] in ("conflict", "needs-fix") and holds(st, tid))


def cmd_poll(args):
    secs = int(args[0]) if args else 100
    start = time.time()
    end = start + secs
    slept = sleep_meter()
    while True:
        with state_lock():
            st = load()
            events, changed = [], False
            asleep = slept()
            if asleep and account_downtime(st, asleep):
                changed = True                 # the computer was asleep: that time is not on any agent's clock
            for tid in st["order"]:
                t = st["tasks"][tid]
                w = t.get("wait")
                if orphaned(st, tid):
                    events.append(f"ORPHAN {tid} status={t['status']} (no agent was prompted — re-send or park it)")
                    continue
                if t["status"] not in ("coding", "reviewing", "conflict") or not w:
                    continue
                agent, sentinel = w["agent"], Path(w["sentinel"])
                age = now() - w["since"]
                if sentinel.exists():
                    record_attempt(t, "done")
                    if w["kind"] == "coder":
                        move(st, tid, "verifying")
                        t["last_report"] = w["report"]
                        res, _ = read_result(w.get("result"))
                        t["last_result"] = w.get("result")
                        t["commit_msg"] = ((res or {}).get("commit") or "").strip()[:120] or \
                            report_commit_line(w["report"]) or t.get("commit_msg")
                        events.append(f"DONE {tid} worker={agent} dir={t['dir']} report={w['report']}")
                    else:
                        move(st, tid, "reviewed")
                        st["reviewer_busy"] = None
                        events.append(f"REVIEWED {tid} review={w['report']}")
                    t["wait"] = None
                    continue
                if w.get("delivering"):        # recorded but never confirmed (a crash between save and send)
                    if age < CONFIRM_S:
                        continue
                    s = herdr_state(agent) if watched(st, agent) else ""
                    if s is None:
                        events.append(f"GONE {tid} agent={agent}")
                    elif word(s, "working", "blocked"):
                        w["delivering"] = False
                        changed = True
                    else:
                        events.append(f"UNCONFIRMED {tid} agent={agent} (prompt recorded, not confirmed)")
                    continue
                budget = (CODER_BUDGET_MIN if w["kind"] == "coder" else REVIEW_BUDGET_MIN) * 60
                if not watched(st, agent):     # herdr can't watch it: only the done file and the time budget count
                    if age > budget:
                        events.append(f"TIMEOUT {tid} agent={agent} after {age // 60} min")
                    continue
                s = herdr_state(agent)
                if s is not None and word(s, "blocked") and not w.get("blocked_since"):
                    w["blocked_since"], changed = now(), True       # stopped at a permission prompt / question
                elif w.get("blocked_since") and not (s is not None and word(s, "blocked")):
                    w["blocked_s"] = w.get("blocked_s", 0) + now() - w.pop("blocked_since")
                    changed = True
                if s is None or word(s, "working", "blocked"):
                    if (w.pop("idle_since", None) is not None) | (w.pop("bg_wait_since", None) is not None):
                        changed = True
                if s is None:
                    events.append(f"GONE {tid} agent={agent}")
                elif word(s, "blocked"):
                    events.append(f"BLOCKED {tid} agent={agent}")
                elif word(s, "idle", "done") and not word(s, "working"):
                    if "idle_since" not in w:
                        w["idle_since"], changed = now(), True
                    bg_since = w.get("bg_wait_since")
                    holding_bg = bg_since is not None and now() - bg_since < BG_WAIT_MAX_S
                    if not holding_bg and age > IDLE_GRACE_S and now() - w["idle_since"] >= IDLE_SETTLE_S:
                        events.append(f"IDLE {tid} agent={agent} (no sentinel after {age}s)")
                    elif age > budget:
                        events.append(f"TIMEOUT {tid} agent={agent} after {age // 60} min")
                elif age > budget:
                    events.append(f"TIMEOUT {tid} agent={agent} after {age // 60} min")
            if BG_DIR.is_dir() and any(BG_DIR.glob("*.exit")):
                events.append("BG_DONE - (a background check or merge of the event manager ended)")
            if events or changed:
                save(st)
            if not any(t.get("wait") for t in st["tasks"].values()):
                end = min(end, start + 5)      # nobody is working: don't sit out the whole wait (benches end sooner)
        if events:
            print("\n".join(events))
            return
        # an agent that got /compact and is idle again can take its next milestone now: back to the event manager
        squashed = [n for n, w, holding in compact_agents(st) if w.get("compacting") and not holding
                    and not still_compacting(st, n, w)]
        if squashed:
            print(f"WAITING compacted: {' '.join(squashed)} (free for new work)")
            sys.exit(10)
        if time.time() >= end:
            running = [f"{tid}:{st['tasks'][tid]['status']}" for tid in st["order"]
                       if st["tasks"][tid]["status"] in ("coding", "reviewing", "conflict")]
            print("WAITING " + (" ".join(running) if running else "(nothing running)"))
            sys.exit(10)
        time.sleep(POLL_STEP_S)


def cmd_bump(args):
    need(args, 2, "bump <Mn> fix|review")
    tid, kind = args[0], args[1]
    if kind not in ("fix", "review"):
        die("usage: orch bump <Mn> fix|review")
    st = load()
    t = task(st, tid)
    key, cap = ("fix", MAX_FIX) if kind == "fix" else ("review_round", MAX_REVIEW)
    if kind == "fix":
        t["fix"] += 1
    used = t[key] - t.get("fix_base" if kind == "fix" else "review_base", 0)   # rounds since an escalation
    over = used > cap if kind == "fix" else used >= cap
    if over:
        save(st)
        print(f"CAP {tid} {kind} rounds exceeded ({t[key]}/{cap}) — park it and ask the developer")
        sys.exit(3)
    save(st)
    print(f"OK {tid} {kind} round {t[key]}/{cap}")


def cmd_commit(args):
    need(args, 1, "commit <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    if st["isolation"] == "worktree" and not holds(st, tid):
        if not work_ref(st, tid):
            die(f"{tid} has no saved work ({task_ref(st, tid)})")
        move(st, tid, "committed")
        save(st)
        print(f"COMMITTED {tid} (saved in {task_ref(st, tid)} since handoff)")
        return
    d = task_dir(t, tid)
    if st["isolation"] == "shared":
        git("add", "-A", cwd=d)
        t["blast"] = blast_radius(st, tid, ["--cached", "HEAD"], d)
        risks = [] if t.get("approved") else risk_flags(st, tid, ["--cached", "HEAD"], d)
        if risks:
            git("reset", "-q", cwd=d)                # unstage; the work stays in the tree until approved
            _hold(st, tid, risks)
        r = git("commit", "-q", "-m", commit_message(st, tid), cwd=d, check=False)
        if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
            die(r.stdout + r.stderr)
        _finish(st, tid)
        print(f"MERGED {tid} (shared mode: committed on {st['branch']})")
        return
    wip_commit(d, f"orch wip {tid}: ready to land")
    git("update-ref", task_ref(st, tid), "HEAD", cwd=d)
    move(st, tid, "committed")
    save(st)
    print(f"COMMITTED {tid} (saved in {task_ref(st, tid)})")


def _finish(st, tid):
    t = st["tasks"][tid]
    move(st, tid, "merged", "")
    note_landed(st, tid)           # the commit it landed as, for `orch changes` / the board / `orch view`
    t["wait"] = None
    if (st.get("merging") or {}).get("tid") == tid:
        st["merging"] = None
    if t.get("worker") and st["workers"].get(t["worker"], {}).get("task") == tid:
        st["workers"][t["worker"]]["task"] = None
    save(st)


def merge_check_needed(st, tid):
    """Whether landing Mn must run the check again on the feature branch. Not when the branch would hold exactly the
    files whose check already passed in the coder's folder: nothing else landed since the coder started (the branch
    head is part of its saved work) and its saved work is the very tree that was checked. Then a second check would
    run on the same files and can only say the same thing."""
    t = st["tasks"][tid]
    chk = t.get("chk") or {}
    if st["isolation"] != "worktree" or not check_for(st, tid) or not chk.get("ok") or not chk.get("tree"):
        return True
    if st.get("branch_check") == "always":    # the check depends on more than the files (the folder, the branch)
        return True
    src = work_ref(st, tid)
    if not src:
        return True
    tree = git("rev-parse", f"{src}^{{tree}}", cwd=ROOT, check=False).stdout.strip()
    if tree != chk["tree"]:
        return True                       # the work changed after its check (or the check left files behind)
    return git("merge-base", "--is-ancestor", st["branch"], src, cwd=ROOT, check=False).returncode != 0


def cmd_merge(args):
    """orch merge Mn -> land a committed milestone on the feature branch, checked first so nothing red lands.
    The state lock is held only while the run's state or the main folder change, not while the check runs, so the
    event manager and the lead keep working meanwhile (the `merging` journal covers a crash in between)."""
    need(args, 1, "merge <Mn>")
    tid = args[0]
    with state_lock():
        st, need_check = _merge_start(tid)
    if need_check is None:
        return
    ok, tail = ensure_root_setup(st)
    secs = 0
    if ok:
        ok, tail, secs = run_check(st, ROOT, tid)
    with state_lock():
        st2 = load()
        t = st2["tasks"][tid]
        if st.get("root_setup_hash") != st2.get("root_setup_hash"):
            st2["root_setup_hash"] = st["root_setup_hash"]
        t.setdefault("checks", []).append({"where": "branch", "ok": ok, "secs": secs, "ts": now()})
        fault("after-check")
        if not ok:
            git("reset", "--hard", "-q", "HEAD", cwd=ROOT)
            st2["merging"] = None
            _integration_failed(st2, tid, tail)
        git("commit", "-q", "-m", commit_message(st2, tid), cwd=ROOT)
        note_green(st2, ROOT, True, tid)
        fault("after-merge-commit")
        git("update-ref", "-d", task_ref(st2, tid), cwd=ROOT, check=False)
        _finish(st2, tid)
        print(f"MERGED {tid} into {st2['branch']}")


def _merge_start(tid):
    """cmd_merge's first part, under the state lock: squash Mn into the main folder. Returns (state, need_check):
    need_check None means it is done already (no changes, or no second check needed: committed and merged)."""
    st = load()
    t = task(st, tid)
    if st["isolation"] == "shared":
        die("shared mode has no merge step (orch commit already landed it)")
    if t["status"] != "committed":
        die(f"{tid} is {t['status']}, expected committed")
    if git("rev-parse", "--abbrev-ref", "HEAD", cwd=ROOT).stdout.strip() != st["branch"] or is_dirty(ROOT):
        die(f"main tree must be clean and on {st['branch']}")
    src = work_ref(st, tid) or die(f"{tid} has no saved work ({task_ref(st, tid)}) — run `orch commit {tid}` first")
    src_sha = git("rev-parse", src, cwd=ROOT).stdout.strip()
    mb = git("merge-base", st["branch"], src_sha, cwd=ROOT).stdout.strip()
    t["blast"] = blast_radius(st, tid, [mb, src_sha], ROOT)
    if not t.get("approved"):
        risks = risk_flags(st, tid, [mb, src_sha], ROOT)
        if risks:
            _hold(st, tid, risks)
    head = git("rev-parse", "HEAD", cwd=ROOT).stdout.strip()
    st["merging"] = {"tid": tid, "head_before": head, "src": src_sha}   # journal: a crash from here is recoverable
    save(st)
    r = git("merge", "--squash", src, cwd=ROOT, check=False)
    fault("after-squash")
    if r.returncode != 0:
        files = git("diff", "--name-only", "--diff-filter=U", cwd=ROOT, check=False).stdout.split()
        git("reset", "--hard", "-q", "HEAD", cwd=ROOT)
        st["merging"] = None
        move(st, tid, "conflict", "merge conflict in " + (", ".join(files) or "(see git status)"))
        t["conflicts"] = t.get("conflicts", 0) + 1
        if t.get("review") and t.get("review_ok"):
            # an approved milestone changes again while its conflict is resolved: the reviewer sees the resolution
            t["review_ok"], t["pre_conflict"] = False, src_sha
        t["job"] = {"file": f"conflict-{t['conflicts']}.md", "body":
                    f"# Merge conflict for {tid}: {t['title']}\n\n"
                    f"Other milestones landed on `{st['branch']}` while you worked, and they conflict with "
                    f"yours in: {', '.join(files) or 'see git status'}.\n"
                    f"In this folder run `git merge --no-commit {st['branch']}`, resolve every conflict so BOTH "
                    f"sides keep working (you own the resolution), then run `{run_line(st, tid)}`. Do not commit.\n"}
        save(st)
        who = t["worker"] if holds(st, tid) else "any free coder"
        print(f"CONFLICT {tid} files={','.join(files)} -> conflict job queued for {who} (`orch send-job {tid}`)")
        sys.exit(4)
    if git("diff", "--cached", "--quiet", cwd=ROOT, check=False).returncode == 0:
        print(f"NOTE {tid} had no changes to merge")
    elif merge_check_needed(st, tid):
        save(st)
        return st, True
    else:
        ok, tail = ensure_root_setup(st)      # keep the main folder's dependencies current all the same
        if not ok:
            print(f"WARN {tail.splitlines()[0] if tail else 'setup failed in the main folder'}")
        print(f"SKIPPED_CHECK {tid}: the branch gets exactly the files whose check passed in the coder's folder "
              f"(nothing else landed meanwhile), so the check was not run again")
        fault("after-check")
        git("commit", "-q", "-m", commit_message(st, tid), cwd=ROOT)
        note_green(st, ROOT, True, tid)
        fault("after-merge-commit")
    git("update-ref", "-d", task_ref(st, tid), cwd=ROOT, check=False)
    _finish(st, tid)
    print(f"MERGED {tid} into {st['branch']}")
    return st, None


def _hold(st, tid, risks):
    """Stop a milestone before it lands until the developer runs `orch approve Mn` (exit 7)."""
    t = st["tasks"][tid]
    t["risks"] = risks
    t["hold_by"] = by = hold_by(risks)
    if st["isolation"] == "worktree" and holds(st, tid):      # its work is saved in the hidden ref: free the coder
        st["workers"][t["worker"]]["task"] = None
        t["last_worker"], t["worker"] = t["worker"], None
    b = t.get("blast") or {}
    proof = ((t.get("proof") or ("the coder's PROOF: line, in the lead's chat" if run_mode(st) == "subagent"
                                 else "none given by the coder")) if t.get("door") == "one-way" else None)
    who = (f"only the developer may approve (`orch approve {tid}`)" if by == "developer" else
           f"the lead may approve after reading the change (`orch approve {tid} --lead \"<why it is safe>\"`)")
    move(st, tid, "held", f"waiting for an OK, {who}: " + "; ".join(risks[:3])
         + (f" (+{len(risks) - 3} more)" if len(risks) > 3 else "")
         + (f" · could break: {b['level']}" if b else "") + (f" · proof: {proof[:200]}" if proof else ""))
    save(st)
    print(f"HELD {tid} for approval — " + "; ".join(risks))
    if b:
        print(f"Could break: {b['level']} ({'; '.join(b['why'])})")
    if proof:
        print(f"Proof from the coder: {proof}")
    print("Who approves: " + (f"only the developer: they run `orch approve {tid}`, or tell the lead \"approve {tid}\" "
                              f"in its chat" if by == "developer" else
                              f"the lead may, after reading the change: `orch approve {tid} --lead \"<why it is safe>\"`"
                              f" (or the developer: `orch approve {tid}`)"))
    print(f"Look at it, then run `orch approve {tid}` (or `orch set {tid} paused` to stop it)")
    sys.exit(7)


def _integration_failed(st, tid, tail):
    """The squash merged cleanly but the check fails on the feature branch: queue a fix job, commit nothing."""
    t = st["tasks"][tid]
    t["fix"] = t.get("fix", 0) + 1
    if t["fix"] > MAX_FIX:
        _park(st, tid, "failed", f"passes alone but fails the check on {st['branch']} after {MAX_FIX} fix rounds")
        print(f"CAP {tid}: still fails the check on {st['branch']} after {MAX_FIX} fix rounds\n{tail}")
        sys.exit(3)
    n = t["fix"]
    t["job"] = {"file": f"integration-fix-{n}.md", "body":
                f"# {tid} fails the check once merged onto `{st['branch']}` (round {n})\n\n"
                f"Your milestone passes `{check_for(st, tid)}` on its own, but fails once it is merged with what landed on "
                f"`{st['branch']}` since you started. In this folder run `git merge --no-commit {st['branch']}`, find "
                f"the cause and fix it (you decide how, and keep both sides working), then run `{run_line(st, tid)}`. "
                f"Don't commit, and don't weaken or skip tests.\n\n```\n{tail}\n```\n"}
    move(st, tid, "needs-fix", f"fails the check on {st['branch']} once merged (round {n})")
    t["wait"] = None
    save(st)
    who = t["worker"] if holds(st, tid) else "any free coder"
    print(f"CHECK_FAILED {tid} on {st['branch']} -> fix job queued for {who} (`orch send-job {tid}`); "
          f"nothing was committed\n{tail}")
    sys.exit(6)


def recover_merge(st):
    """Finish or undo a merge that a crash interrupted (see the `merging` journal in cmd_merge)."""
    m = st.get("merging")
    if not m:
        return
    tid = m["tid"]
    t = st["tasks"].get(tid)
    head = git("rev-parse", "HEAD", cwd=ROOT).stdout.strip()
    if head != m["head_before"]:
        body = git("log", "-1", "--format=%B", cwd=ROOT).stdout
        if t and t["status"] == "committed" and re.search(rf"(?m)^Milestone: {re.escape(tid)}$", body):
            git("update-ref", "-d", task_ref(st, tid), cwd=ROOT, check=False)
            _finish(st, tid)
            print(f"RECOVERED {tid}: its commit had landed before the crash")
            return
        st["merging"] = None                     # HEAD moved for another reason: leave it alone
        save(st)
        return
    if is_dirty(ROOT):
        if not ref_ok(m["src"]):
            die(f"an interrupted merge of {tid} left changes in the main folder, and its saved work {m['src']} is "
                f"gone — look at `git status` before doing anything else")
        git("reset", "--hard", "-q", m["head_before"], cwd=ROOT)
        print(f"RECOVERED {tid}: undid the half-done merge; it will be merged again from its saved work")
    st["merging"] = None
    save(st)


def cmd_approve(args):
    """orch approve Mn -> let a held milestone land (the developer looked at its risky changes).
    orch approve Mn --lead "<why it is safe>" -> the lead approves it, only when nothing in it needs the developer."""
    lead_why = None
    if "--lead" in args:
        i = args.index("--lead")
        lead_why = " ".join(args[i + 1:]).strip()
        args = args[:i]
        if not lead_why:
            die('approve <Mn> --lead "<why it is safe>": say what you read in the change and why it is safe')
    need(args, 1, "approve <Mn> [--lead \"<why it is safe>\"]")
    tid = args[0]
    st = load()
    t = task(st, tid)
    if t["status"] != "held":
        die(f"{tid} is {t['status']}, not held")
    by = t.get("hold_by") or hold_by(t.get("risks") or [])
    if lead_why is not None and by == "developer":
        need_dev = [r for r in t.get("risks") or [] if r.startswith(DEVELOPER_ONLY)]
        die(f"{tid} needs the developer's OK, not the lead's: " + "; ".join(need_dev[:5])
            + f". Ask them; when they tell you \"approve {tid}\", run `orch approve {tid}` for them.")
    t["approved"] = True
    t["approved_by"] = ({"who": "lead", "reason": lead_why[:300], "ts": now()} if lead_why is not None
                        else {"who": "developer", "ts": now()})
    move(st, tid, "committed", f"approved by the lead: {lead_why[:200]}" if lead_why is not None
         else "approved by the developer")
    if lead_why is not None:
        story_note(st, f"{tid} ({t['title']}): the lead approved its risky change: {lead_why[:200]}")
    save(st)
    print(f"APPROVED {tid}" + (" by the lead" if lead_why is not None else "")
          + f": it lands on the next autopilot step (or `orch merge {tid}`)")


def _park(st, tid, status, reason, force=False):
    """Free the task's coder (and the reviewer) and keep its work in its hidden ref."""
    t = st["tasks"][tid]
    record_attempt(t, f"parked as {status}: {reason}" if reason else f"parked as {status}")
    d, w = t.get("dir"), t.get("worker")
    wait, note_to = t.get("wait") or {}, None
    if w and holds(st, tid):
        if status in ("paused", "failed", "pending") and wait.get("kind") == "coder" and wait.get("agent") == w \
                and not Path(wait["sentinel"]).exists():
            note_to = w                        # parked under a coder that had not finished: tell it to stop
        if st["isolation"] == "worktree" and d and Path(d).exists():
            if is_dirty(d):
                wip_commit(d, f"orch wip {tid}: parked — {reason or status}")
            if ahead_of_branch(st, d):
                git("update-ref", task_ref(st, tid), "HEAD", cwd=d)
        elif st["isolation"] == "shared":
            stash_to_ref(st, tid)              # the tree is clean again, so the next milestone can start
        st["workers"][w]["task"] = None
    elif t["status"] in RESTING:
        # already parked, but its coder may have kept writing since: that work is saved too, never skipped
        saved = None
        if st["isolation"] == "worktree":
            saved = save_stray(st, w or t.get("last_worker"), rescue=False)
        elif st.get("tree_task") == tid and not coders_busy(st) and is_dirty(ROOT):
            saved = shared_fold(st, tid)
        if saved:
            print(saved)
    if w:
        t["last_worker"], t["worker"] = w, None
    if st.get("reviewer_busy") == tid:
        st["reviewer_busy"] = None
    move(st, tid, status, reason, force=force)
    t["wait"] = None
    save(st)
    if note_to:
        res = stop_coder(st, note_to, tid, status, reason)
        if res:
            keys = "+".join(res["keys"]) if res["keys"] else None
            if res["note"]:
                print(f"STOP_NOTE {tid} -> {note_to}: " + (f"interrupted ({keys}) and " if keys else "")
                      + "told to stop and not change more files")
            if res["watched"]:
                st["workers"][note_to]["stopping"] = {"task": tid, "ts": now(), "keys": res["keys"] or [],
                                                      "again": 0}
                save(st)
                print(f"STOPPING {note_to}: " + ("herdr shows it idle now; " if res["idle"] else
                      "herdr still shows it working; ") + f"it stays busy (no new work) until it has been idle "
                      f"{int(HALT_SETTLE_S)}s. `orch status` says when it is free"
                      + ("" if keys else f" — the interrupt key could not be sent: press Esc in its pane"))
            else:
                print(f"CHECK   {note_to}: herdr can't watch {agent_info(st, note_to).get('kind')}, so orch can't "
                      f"tell when it has stopped: look at its pane before you give it new work")


def cmd_park(args):
    """orch park Mn paused|failed|pending [--lost] [reason...] — free the worker, keep work in the milestone's hidden
    ref. --lost counts a lost attempt (agent gone, rate-limited, stopped); at ORCH_MAX_LOST the task fails."""
    lost = "--lost" in args
    args = [a for a in args if a != "--lost"]
    need(args, 2, "park <Mn> paused|failed|pending [--lost] [reason]")
    tid, status, reason = args[0], args[1], " ".join(args[2:])
    if status not in ("paused", "failed", "pending"):
        die("status must be paused, failed or pending")
    st = load()
    task(st, tid)
    if lost:
        status, reason = _lost(st, tid, status, reason)
    _park(st, tid, status, reason)
    print(f"PARKED {tid} as {status}: {reason}")


def cmd_cooldown(args):
    """orch cooldown <worker|reviewer> <min> [reason] — bench an agent; reason `gone` ends once herdr sees it again."""
    need(args, 2, "cooldown <agent> <minutes> [reason]")
    name, reason = args[0], (args[2] if len(args) > 2 else "")
    if not args[1].isdigit():
        die(f"cooldown minutes must be a whole number, got {args[1]!r}")
    st = load()
    info = st["workers"].get(name) or (st.get("reviewer_info") if name == st.get("reviewer") else None)
    if info is None:
        die(f"unknown agent {name!r} — workers: {', '.join(st['workers'])}; reviewer: {st.get('reviewer') or 'none'}")
    info["cooldown_until"], info["cooldown_reason"] = now() + int(args[1]) * 60, reason
    save(st)
    print(f"COOLDOWN {name} for {args[1]} min" + (f" ({reason})" if reason else ""))


def cmd_bench(args):
    """orch bench <worker> off [reason] | on -> keep a coder out of the run until the developer says otherwise.
    Unlike a cooldown it never ends by itself: not after a restart, `orch sync`, `orch resume` or `orch team up`."""
    need(args, 2, "bench <worker> off [reason] | bench <worker> on")
    name, mode, reason = args[0], args[1], " ".join(args[2:]).strip()
    if mode not in ("off", "on"):
        die("usage: orch bench <worker> off [reason] | orch bench <worker> on")
    with state_lock():
        st = load()
        if name not in st["workers"]:
            die(f"unknown worker {name!r} — workers: {', '.join(st['workers'])}"
                + (" (the reviewer can't be benched this way: change `Reviewer:` in plan.md)"
                   if name == st.get("reviewer") else ""))
        w = st["workers"][name]
        if mode == "on":
            was = w.pop("off", None)
            save(st)
            print(f"ON      {name} takes work again" if was else f"ON      {name} was not off")
            return
        w["off"] = {"ts": now(), "why": reason or "the developer said so"}
        moved = [tid for tid in st["order"] if st["tasks"][tid].get("assign") == name
                 and st["tasks"][tid]["status"] not in ("merged", "skipped")]
        for tid in moved:
            st["tasks"][tid].pop("assign", None)        # `--to <this worker>` no longer holds it back
        save(st)
        print(f"OFF     {name}: gets no new work until `orch bench {name} on` ({w['off']['why']})")
        if moved:
            print(f"        {', '.join(moved)} no longer wait for {name}: the next free coder takes them")
        if w.get("task"):
            print(f"        it still holds {w['task']}: that one finishes here. To move it now: "
                  f"`orch set {w['task']} paused`, then `orch dispatch {w['task']}`")
        if not eligible_workers(st, {"tier": None, "min_tier": None}):
            print("WARN    every coder is off now: nothing new starts until one is back on")


def cmd_free(args):
    """orch free <worker> -> you looked at its pane: the coder that was told to stop HAS stopped, so it can take work
    again now (orch otherwise waits until herdr shows it idle)."""
    need(args, 1, "free <worker>")
    name = args[0]
    with state_lock():
        st = load()
        w = st["workers"].get(name) or die(f"unknown worker {name!r} — workers: {', '.join(st['workers'])}")
        if w.get("task"):
            die(f"{name} holds {w['task']}: to take it away, `orch set {w['task']} paused` (it is then told to stop)")
        h = w.pop("stopping", None)
        save(st)
    print(f"FREE    {name}: " + (f"no longer waits to stop {h.get('task')}; it can take new work" if h else
                                 "it was not stopping anything"))


def cmd_stop(args):
    """orch stop [--now] -> stop the event manager cleanly: it finishes the step it is on (a check, a merge) and
    exits; every event and all work are kept. Then change the run (plan.md + `orch sync`, `orch team up`) and
    start it again with `orch resume`. --now also stops the step it is on."""
    if not driver_alive():
        print("the event manager is not running")
        return
    info = driver_info()
    pid = info.get("pid")
    if info.get("host") not in (None, socket.gethostname()):
        die(f"the event manager runs on {info.get('host')}: stop it there")
    if not isinstance(pid, int):
        die("can't tell the event manager's process id from .orchestrate/driver.lock")
    (ORCH / "stop.request").write_text(json.dumps({"ts": now(), "now": "--now" in args}))
    for _ in range(2 if "--now" in args else 1):
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
        time.sleep(0.3)
    end = time.time() + STOP_WAIT_S
    while time.time() < end and driver_alive():
        time.sleep(0.25)
    if driver_alive():
        print(f"STOPPING the event manager (pid {pid}) is finishing its current step and stops right after it. "
              f"`orch status` shows when it has; `orch stop --now` stops it at once.")
        sys.exit(3)
    print(f"STOPPED the event manager (pid {pid}). Nothing is lost. Change what you need (plan.md + `orch sync`, "
          f"`orch team up`), then start it again with `orch resume`.")


STATUSES = {"pending", "coding", "verifying", "awaiting-review", "reviewing", "reviewed", "committed", "merged",
            "needs-answer", "paused", "failed", "conflict", "skipped", "needs-fix", "held"}


def cmd_set(args):
    """orch set Mn <status> [reason] [--force] — manual override. pending/paused/failed also free the coder like
    `park`. Only pending, paused, failed and skipped are allowed without --force; a forced change is logged."""
    force = "--force" in args
    args = [a for a in args if a != "--force"]
    need(args, 2, "set <Mn> <status> [reason] [--force]")
    tid, status, reason = args[0], args[1], " ".join(args[2:])
    if status not in STATUSES:
        die(f"unknown status {status!r} — one of {', '.join(sorted(STATUSES))}")
    if status not in SET_OK and not force:
        die(f"`orch set` only moves a task to {', '.join(sorted(SET_OK))}; setting {status!r} by hand skips the "
            f"steps that make it true — add --force if you really mean it")
    st = load()
    task(st, tid)
    if force:
        reason = ("manual override: " + reason).strip()
    if status in ("pending", "paused", "failed"):
        _park(st, tid, status, reason, force=force)
    else:
        move(st, tid, status, reason, force=force)
        save(st)
    print("OK")


def cmd_status(args):
    if "--json" in args:
        print(json.dumps(view_model(None if board_workspace() else load() if STATE.exists() else None), indent=2))
        return
    st = load()
    dead = None if driver_alive() else note_dead_manager(st)
    here = {n: presence_word(st, n) for n in st["workers"]}    # ask herdr first, then print in one go
    if dead:
        print("!! " + dead.replace("\n", "\n!! "))
    if driver_alive():
        print(f"driven by {driver_line(driver_info())}")
    elif needs_manager(st):
        beat = (st.get("run") or {}).get("beat")
        print("!! EVENT MANAGER NOT RUNNING"
              + (f" since {_clock(beat)} ({_dur(now() - beat)} ago)" if beat else "")
              + " — nothing is watching this run, so it will not move.\n"
              "!! Run `orch resume` (after a restart it also finds the agents again and re-sends their tasks).")
    if st.get("mode") == "quick":
        print(f"QUICK RUN because: {st.get('quick_because') or '-'}")
    print(f"branch={st['branch']} base={st.get('base')} isolation={st['isolation']} "
          f"max_parallel={st['max_parallel']} reviewer={st['reviewer']} (busy: {st.get('reviewer_busy')})"
          + (f" — reviewer {compacting_line(st, st['reviewer'], st['reviewer_info'])}"
             if st.get("reviewer") and still_compacting(st, st["reviewer"], st.get("reviewer_info") or {}) else ""))
    vu = view_url()
    print(f"live view: {vu}" if vu else "live view: off — `orch view` shows this run as a picture in your browser")
    for n in run_notices(st):
        print("note: " + n["text"])
    if st.get("integration_broken"):
        print(f"  INTEGRATION BROKEN: the check failed on {st['branch']} after merging "
              f"{st['integration_broken']} — fix it; autopilot re-checks before it continues")
    for n, w in st["workers"].items():
        cd = max(0, w.get("cooldown_until", 0) - now())
        h = here[n]
        state = ("OFF (" + (w["off"].get("why") or "developer") + ")" if w.get("off") else
                 f"coding {w['task']}" if w.get("task") else
                 stopping_line(st, n, w) if still_stopping(st, n, w) else
                 compacting_line(st, n, w) if still_compacting(st, n, w) else
                 f"benched {cd // 60}m ({w.get('cooldown_reason') or 'cooldown'})" if cd else "free")
        if state == "free" and h == "ok" and w.get("detect", True) and busy_word(herdr_state(n)):
            state = "free, but herdr shows it working: look at its pane before it gets new work"
        print(f"  worker {n:<12} {w['kind']:<8} task={w.get('task') or '-':<5} "
              + (f"model={w['model']} ({w.get('tier') or 'unrated'}) " if w.get("model") else "")
              + f"{'cooldown ' + str(cd // 60) + 'm' if cd else ''}"
              f"{'' if w.get('detect', True) else ' detect:off'}"
              + f"  herdr={h} state={state}"
              + ("  !! no agent: `orch team up` (or `orch resume` after a restart)" if h in ("NO AGENT", "SHELL ONLY")
                 else ""))
    for tid in st["order"]:
        t = st["tasks"][tid]
        print(f"  {tid:<4} {t['status']:<15} deps={','.join(t['deps'] + [e['repo'] + ':' + e['id'] for e in t.get('ext_deps') or []]) or '-':<10} "
              f"worker={t.get('worker') or '-':<10} "
              + (f"tier={t['tier'] if rank(t.get('min_tier')) <= rank(t.get('tier')) else t['min_tier'] + '^'} "
                 if need_rank(t) else "") + t["title"]
              + (f"  [{t['reason']}]" if t.get("reason") else "")
              + (f"  [check running {_fmt_secs(now() - c['since'])} in "
                 f"{'the main folder (before landing)' if c['where'] == 'branch' else 'its folder'}]"
                 if (c := t.get("checking")) else "")
              + (f"  [waiting {_fmt_secs(now() - w['since'])} for {w.get('behind') or w['what']}]"
                 if (w := t.get("waiting")) else "")
              + (f"  !! but {t['worker']} has no agent in herdr ({here[t['worker']]}): nothing is working on it — "
                 f"`orch resume`" if t["status"] in ("coding", "conflict") and here.get(t.get("worker"))
                 in ("NO AGENT", "SHELL ONLY") else ""))
    if lead_on(st):
        ev = [e for e in st["lead_events"] if event_open(st, e)]
        hold = undispatched(st)
        gone = lead_missing(st)
        if gone:
            print(f"!! LEAD NOT FOUND: the event manager can't wake the lead `{st['lead']['name']}` ({gone}). In the "
                  f"lead's pane: herdr agent rename <its pane id> {st['lead']['name']}   (`orch lead whoami` there "
                  f"shows the id)")
        print(f"  lead {st['lead']['name']}: {len(unread_events(st))} unread event(s), {len(ev)} open"
              + ("  !! LEAD NOT FOUND" if gone else "")
              + (f"; waiting for `orch dispatch`: {', '.join(hold)}" if hold else "")
              + (f"; wake-up sent {lw['n']}x (last {_fmt_secs(now() - lw.get('ts', now()))} ago), not picked up yet"
                 if unread_events(st) and (lw := st.get("lead_wake") or {}).get("n") else "")
              + ("" if driver_alive() else "; the event manager is NOT running (`orch resume`)"))
    if all(t["status"] in ("merged", "skipped") for t in st["tasks"].values()):
        print(f"ALL_DONE — run `orch finish` to push {st['branch']} and open a PR into {st.get('base')}")
    elif lead_on(st) and (undispatched(st) or any(event_open(st, e) for e in st["lead_events"])):
        pass
    elif not any(t["status"] in ACTIVE for t in st["tasks"].values()) and (ext := [
            f"{k} waits for {ext_line(ext_waits(t))}" for k, t in st["tasks"].items()
            if t["status"] == "pending" and ext_waits(t)]):
        print("WAITING FOR ANOTHER REPO — " + "; ".join(ext))
    elif not any(t["status"] in ACTIVE for t in st["tasks"].values()) and not any(
            t["status"] == "pending" and deps_met(st, t) for t in st["tasks"].values()):
        print("STUCK — nothing running and nothing ready; resolve paused/needs-answer/failed tasks with the developer")
    update_notice(network=False)       # from the last daily check only: status never waits for the network


def remove_worktrees(st):
    for n in st["workers"]:
        p = wt_path(n)
        if p.exists():
            if is_dirty(p):
                print(f"SKIP {p}: has uncommitted changes")
                continue
            git("worktree", "remove", str(p), cwd=ROOT)
            print(f"REMOVED {p}")
    git("worktree", "prune", cwd=ROOT)


# files agents and orch leave in a coder's folder that are not work: settings an agent saves when a permission
# is approved, its local skills, orch's task files. `orch finish` removes a folder that holds only these.
AGENT_LEFTOVERS = (".claude/", ".codex/", ".agents/", ".opencode/", ".gemini/", ".hermes/", ".amp/", ".agy/",
                   ".orchestrate/", f"{TASK_DIR}/")


def finish_worktrees():
    """orch finish (every milestone landed): remove every coder folder under <repo>-wt, the folders of coders no
    longer in the plan too, then the empty <repo>-wt folder. A folder that holds only agent or orch files goes;
    one with real changes no milestone has is kept and named, with the command that deletes it."""
    top = ROOT.parent / f"{ROOT.name}-wt"
    git("worktree", "prune", cwd=ROOT)
    if not top.is_dir():
        return
    listed = git("worktree", "list", "--porcelain", cwd=ROOT).stdout.splitlines()
    paths = [Path(x[len("worktree "):]) for x in listed if x.startswith("worktree ")]
    for p in sorted(x for x in paths if x.resolve().parent == top.resolve()):
        lines = git("status", "--porcelain", "--untracked-files=all", cwd=p).stdout.splitlines()
        real = [x[3:] for x in lines if not (x.startswith("?? ") and x[3:].startswith(AGENT_LEFTOVERS))]
        if real:
            print(f"KEPT {p}: changes no milestone has ({', '.join(real[:5])}{', ...' if len(real) > 5 else ''}) "
                  f"— look, then delete it with `git worktree remove --force {p}`")
            continue
        git("worktree", "remove", "--force", str(p), cwd=ROOT)
        junk = sorted({x[3:].split("/", 1)[0] + "/" for x in lines})
        print(f"REMOVED {p}" + (f" (only agent files: {', '.join(junk)})" if junk else ""))
    git("worktree", "prune", cwd=ROOT)
    with contextlib.suppress(OSError):
        top.rmdir()                       # only when nothing is left in it
    if top.exists():
        print(f"KEPT {top}: still holds {', '.join(sorted(x.name for x in top.iterdir()))}")
    else:
        print(f"REMOVED {top}")


def cmd_cleanup(args):
    st = load()
    if st["isolation"] != "worktree":
        print("nothing to clean (shared mode)")
        return
    remove_worktrees(st)


def github_compare_url(remote, base, branch):
    m = re.match(r"(?:git@github\.com:|https://(?:[^@/]+@)?github\.com/)([^/]+/[^/]+?)(?:\.git)?/?$", remote)
    return f"https://github.com/{m.group(1)}/compare/{base}...{branch}?expand=1" if m else None


# AI tools sign their own commits and PRs ("Co-Authored-By: Claude ...", "Generated with Claude Code"). A run's
# commits and PR are the developer's: orch never adds such lines, and keeps them out of what it publishes.
AI_CREDIT_RE = re.compile(
    r"(?im)^[ \t]*(?:co-authored-by:[^\n]*(?:claude|anthropic|openai|codex|copilot|gemini|cursor|aider|devin|"
    r"opencode|antigravity|noreply@anthropic|noreply@openai)[^\n]*|claude-session:[^\n]*|(?:🤖\s*)?generated (?:with|by) \[?(?:claude|codex|"
    r"copilot|gemini|cursor|aider|opencode|antigravity)[^\n]*|https?://claude\.ai/code/session_\S*)[ \t]*\n?")
AI_AUTHOR_RE = re.compile(r"(?i)noreply@anthropic\.com|noreply@openai\.com|^(?:claude|copilot|codex)\s*<")


def strip_ai_credit(text):
    """The text without lines that credit an AI tool, and without the blank lines they leave at the end."""
    return AI_CREDIT_RE.sub("", text).rstrip() + "\n"


def ai_credited_commits(base):
    """Commits on the run's branch that credit an AI tool (as author, or with a Co-Authored-By line). orch never
    makes them: a coder or the lead committed by itself."""
    mb = git("merge-base", base, "HEAD", cwd=ROOT, check=False).stdout.strip()
    if not mb:
        return []
    out = git("log", "--format=%h%x1f%an <%ae>%x1f%B%x1e", f"{mb}..HEAD", cwd=ROOT, check=False).stdout
    found = []
    for rec in out.split("\x1e"):
        parts = rec.strip("\n").split("\x1f")
        if len(parts) == 3 and (AI_AUTHOR_RE.search(parts[1]) or AI_CREDIT_RE.search(parts[2] + "\n")):
            found.append(f"{parts[0]} {parts[2].strip().splitlines()[0] if parts[2].strip() else ''}")
    return found


# ---------------------------------------------------------------- manual tests: what the developer tries by hand
MANUAL_HEAD_RE = re.compile(r"^\s*(#{1,6}\s+|\*\*)\s*manual (verification checklist|tests?\b)", re.I)
MANUAL_ITEM_RE = re.compile(r"^(\s*)(?:[-*+]\s+(?:\[[ xX]\]\s*)?|\d+[.)]\s+)(.*\S)\s*$")


def manual_tests(text):
    """The summary's "Manual verification checklist" (the lead writes it at ALL_DONE): (items, note). items are
    the things to try by hand, in order (a sub-bullet or a wrapped line stays with its item); note is the lead's
    `Nothing to check by hand: ...` line when there are none. (None, None): the summary has no such section yet."""
    lines, start, level = text.splitlines(), None, 0
    for i, l in enumerate(lines):
        m = MANUAL_HEAD_RE.match(l)
        if m:
            start, level = i + 1, (len(m.group(1).strip()) if m.group(1).strip().startswith("#") else 0)
    if start is None:
        return None, None
    items, note = [], None
    for l in lines[start:]:
        h = re.match(r"^(#{1,6})\s", l)
        if (h and (not level or len(h.group(1)) <= level)) or (not level and l.startswith("**")):
            break
        m = MANUAL_ITEM_RE.match(l)
        if m and not m.group(1):
            items.append(m.group(2).strip())
        elif l.strip() and items and (m or l[:1].isspace()):
            items[-1] += ("; " + m.group(2).strip()) if m else (" " + l.strip())
        elif re.search(r"nothing to (check|test) by hand", l, re.I) and not note:
            note = l.strip().strip("-*_ ")
    return items, note


def manual_block(st=None):
    """The manual test list for a person, as printed by `orch finish` and `orch manual` (and saved in
    .orchestrate/manual-tests.md): numbered, word for word from the summary. Returns (lines, count or None)."""
    summary = ORCH / "summary.md"
    items, note = manual_tests(summary.read_text()) if summary.exists() else (None, None)
    if items:
        out = [f"MANUAL TESTS: {len(items)} to try by hand before you merge (from the summary's Manual "
               f"verification checklist):"] + [f"  {i}. {x}" for i, x in enumerate(items, 1)]
    elif items is not None:
        out = ["MANUAL TESTS: none. " + (note or "The lead's Manual verification checklist is empty.")]
    else:
        out = ["MANUAL TESTS: not written yet. .orchestrate/summary.md has no \"Manual verification checklist\": "
               "ask the lead to finish the summary (ALL_DONE), then `orch manual` prints the list."]
    with contextlib.suppress(OSError):
        if ORCH.is_dir():
            (ORCH / "manual-tests.md").write_text(
                f"# Manual tests: {(st or {}).get('title') or (st or {}).get('branch') or 'this run'}\n\n"
                "Try these by hand. They come from the Manual verification checklist in summary.md.\n\n"
                + ("".join(f"{i}. {x}\n" for i, x in enumerate(items, 1)) if items else out[0] + "\n"))
    return out, (len(items) if items is not None else None)


def cmd_manual(args):
    """orch manual -> the manual test list from the summary, numbered, for the developer (and the lead's chat)."""
    st = load() if STATE.exists() else None
    print("\n".join(manual_block(st)[0]))


def tell_lead_finished(st, outcome, count):
    """After `orch finish`: queue a FINISHED event for the lead, so it posts the manual test list in its chat. When
    the lead ran `orch finish` itself (this pane is the lead's), it has the list in front of it: no wake-up."""
    if not lead_on(st):
        if run_mode(st) == "subagent":
            print("LEAD: post the MANUAL TESTS list above in your chat, numbered, word for word.")
        return
    text = outcome + ("" if count is None else f"; {count} manual test(s) to try by hand")
    with state_lock():
        s_ = load()
        lead_event(s_, "finished", None, text)
        save(s_)
    lead = st["lead"]["name"]
    pid = os.environ.get("HC_TERMINAL_ID") if _use_hc() else os.environ.get("HERDR_PANE_ID")
    if pid and pid in (st["lead"].get("pane"), agent_pane(lead)):
        print("LEAD: you ran `orch finish` yourself: post the MANUAL TESTS list above in your chat now, numbered, "
              "word for word, then run `orch events` to mark FINISHED read.")
        return
    try:
        deliver(st, lead, f"orch: `orch finish` ran on {st['branch']}. Run `orch events` and post the manual test "
                          f"list it prints in your chat, then stop.")
        print(f"TOLD THE LEAD ({lead}): it posts the manual test list in its chat")
    except DeliveryError as e:
        print(f"NOTE could not tell the lead ({lead}): {e} — tell it: run `orch events`")


def finish_push(st, base, title, pr_body, args):
    """Push the feature branch and open the PR. Returns one line on what happened, for the lead's FINISHED event."""
    if "--no-push" in args:
        print(f"NOT PUSHED (--no-push): push {st['branch']} and open a PR into {base} when ready")
        return f"cleaned up, not pushed (--no-push): {st['branch']} still needs a push and a PR into {base}"
    remote = git("remote", "get-url", "origin", cwd=ROOT, check=False)
    if remote.returncode != 0:
        print(f"NO REMOTE: no `origin` remote — merge {st['branch']} into {base} yourself")
        return f"no `origin` remote: {st['branch']} is to be merged into {base} by hand"
    url = remote.stdout.strip()
    refuse_protected(st["branch"], "orch finish")    # never reached by a plan orch accepted: belt and braces
    git("push", "-q", "-u", "origin", st["branch"], cwd=ROOT)
    print(f"PUSHED {st['branch']} to origin")
    compare = github_compare_url(url, base, st["branch"])
    if compare and shutil.which("gh"):
        try:
            r = subprocess.run(["gh", "pr", "create", "--base", base, "--head", st["branch"], "--title", title,
                                "--body-file", str(pr_body)],
                               cwd=ROOT, text=True, capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            r = subprocess.CompletedProcess([], 1, "", str(e))
        if r.returncode == 0:
            pr = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "created"
            print(f"PR {pr}")
            return f"pushed {st['branch']}, PR into {base}: {pr}"
        print(f"NOTE gh pr create failed: {(r.stdout + r.stderr).strip()}")
    print(f"OPEN A PR from {st['branch']} into {base}" + (f": {compare}" if compare else "")
          + f" — title: {title!r}, text: .orchestrate/pr-body.md (use them as they are: add no \"Generated with\" or "
            f"Co-Authored-By line)")
    return f"pushed {st['branch']}; the PR into {base} is still to open" + (f": {compare}" if compare else "")


def cmd_finish(args):
    """orch finish [--no-push] [--recheck] -> final check (reused when it already passed on exactly these files;
    --recheck runs it anyway), drop hidden refs and worktrees, push the feature branch, open a PR."""
    st = load()
    left = [f"{k} ({v['status']})" for k, v in st["tasks"].items() if v["status"] not in ("merged", "skipped")]
    if left:
        die("not every milestone has landed: " + ", ".join(left))
    sidebar_clear_now(st)                # the run is over: herdr's sidebar shows the agents' own names again
    if git("rev-parse", "--abbrev-ref", "HEAD", cwd=ROOT).stdout.strip() != st["branch"] or is_dirty(ROOT):
        die(f"main tree must be clean and on {st['branch']}")
    base = st.get("base") or default_base(st)
    if "--recheck" not in args and green_still(st, ROOT):
        print(f"CHECK reused: it already passed on exactly these files ({st['green_tree'][:10]}), not run again")
    elif st.get("check"):
        r = subprocess.run(st["check"], shell=True, cwd=ROOT, text=True, capture_output=True, env=check_env(st))
        if r.returncode != 0:
            die(f"the check fails on {st['branch']} — fix it before finishing:\n"
                + "\n".join((r.stdout + r.stderr).splitlines()[-30:]))
    title = st.get("title") or st["branch"]
    if st.get("commits") == "single":
        mb = git("merge-base", base, "HEAD", cwd=ROOT).stdout.strip()
        subjects = git("log", "--reverse", "--format=%s", f"{mb}..HEAD", cwd=ROOT).stdout.split("\n")
        subjects = [s for s in subjects if s]
        if len(subjects) > 1:
            landed = [k for k in st["order"] if st["tasks"][k]["status"] == "merged"]
            git("reset", "--soft", "-q", mb, cwd=ROOT)
            git("commit", "-q", "-m", f"{title}\n\n" + "\n".join(f"- {s}" for s in subjects)
                + f"\n\nMilestones: {', '.join(landed)}", cwd=ROOT)
            print(f"SQUASHED {len(subjects)} commits into one (Commits: single)")
    refs = git("for-each-ref", "--format=%(refname)", f"{REF_NS}/{st['branch'].replace('/', '-')}/",
               cwd=ROOT).stdout.split()
    finish_worktrees()                            # every milestone landed: no coder folder is needed any more
    rescued = [r for r in refs if "/rescue-" in r]
    refs = [r for r in refs if r not in rescued]
    for ref in refs:
        git("update-ref", "-d", ref, cwd=ROOT)
    for tid in st["order"]:                       # task branches left by orch < 4.5
        if branch_exists(f"{st['branch']}-{tid}"):
            git("branch", "-D", "-q", f"{st['branch']}-{tid}", cwd=ROOT, check=False)
    print(f"CLEAN {st['branch']} is the only branch this run made ({len(refs)} hidden ref(s) removed)")
    credited = ai_credited_commits(base)
    if credited:
        print(f"WARN {len(credited)} commit(s) on {st['branch']} credit an AI tool (a Claude author or a "
              f"Co-Authored-By line). orch did not make them: an agent committed by itself. They go into the PR as "
              f"they are; to drop the credit, reword them before you push: " + "; ".join(credited[:5]))
    summary = ORCH / "summary.md"
    pr_body = ORCH / "pr-body.md"                 # the PR text: the summary, without any AI tool's credit line
    pr_body.write_text(strip_ai_credit(summary.read_text()) if summary.exists() else
                       f"Built by herdr-orchestra from .orchestrate/plan.md ({len(st['order'])} milestones).\n")
    for ref in rescued:
        print(f"KEPT {ref}: unsaved files orch rescued during the run and no milestone used — look with "
              f"`git show --stat {ref}`, delete with `git update-ref -d {ref}`")
    outcome = finish_push(st, base, title, pr_body, args)
    lines, count = manual_block(st)
    print("\n".join(lines))
    with state_lock():
        s_ = load()
        s_["finished_at"] = now()
        save(s_)
    tell_lead_finished(st, outcome, count)
    d = run_to_drafts()                 # 6.52.2: the board starts clean; nothing is deleted
    if d:
        print(f"MOVED this run to .orchestrate/drafts/{d.name}/ (plan, summary, reviews, logs): the board starts "
              f"clean for the next plan. `orch fix` brings it back; `orch drafts` lists the old runs")
    elif lead_on(st):
        print("This run moves to .orchestrate/drafts/ once the lead has read FINISHED (`orch events`): the board then "
              "starts clean")


# ---------------------------------------------------------------- v4: task files, nudge, autopilot
TASK_SRC_SKIP = ("notes from user", "plain")   # answers reach the coder by their own prompt; Plain is not in task.md


def task_source(section, glob=""):
    """A fingerprint of what task.md is written from (the milestone's plan text + Global instructions), so `orch
    sync` can tell when plan.md changed under a coder that is already working from an older task.md."""
    _, ts = parse_plan(section)
    f = {k: v for k, v in (ts[0]["fields"] if ts else {}).items() if k not in TASK_SRC_SKIP}
    title = ts[0]["title"] if ts else section.split("\n", 1)[0]
    return hashlib.sha1(json.dumps([title, f, glob.strip()], sort_keys=True).encode()).hexdigest()[:12]


def plan_sections():
    """Return ({task_id: section_text}, global_instructions_text) straight from plan.md."""
    text = (ORCH / "plan.md").read_text()
    secs, glob, cur, buf = {}, "", None, []
    def flush():
        nonlocal glob
        if cur == "__global__":
            glob = "\n".join(buf).strip()
        elif cur:
            secs[cur] = "\n".join(buf).strip()
    for line in text.splitlines():
        m = HEAD_RE.match(line)
        if m or line.startswith("## "):
            flush()
            buf = [line]
            cur = m.group(2) if m else ("__global__" if line.lower().startswith("## global") else None)
            if cur == "__global__":
                buf = []
            continue
        buf.append(line)
    flush()
    return secs, glob


# ---------------------------------------------------------------- the repo's own rules: words, decisions, coding rules
# Optional files in the repo (plan header `Docs: <folder>`, default docs/): glossary.md, adr/*.md, coding-standards.md.
# A repo without them gets nothing new. Nothing here is AI: orch reads the files and matches words.
GLOSS_BOLD_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?\*\*([^*]+?)\*\*\s*(?:[:—–-]\s*)?(.*)$")
GLOSS_HEAD_RE = re.compile(r"^#{2,4}\s+(.+?)\s*#*\s*$")
AVOID_RE = re.compile(r"\bavoid\s*:\s*([^.\n;]+)", re.I)


def glossary_additions(plan_text):
    """The `- **Word**: meaning` lines under the plan's `## Glossary additions`: new words this feature brings."""
    m = re.search(r"(?ims)^##\s+glossary additions\s*$(.*?)(?=^##\s|\Z)", plan_text or "")
    items = [re.sub(r"^[-*+]\s+", "", l.strip()).strip() for l in (m.group(1).splitlines() if m else [])]
    return [i for i in items if i and i.lower().strip("<>\"") != "none"]


def docs_root(st=None):
    """(absolute folder, folder as written) of the repo's rules files: plan header `Docs:`, default `docs`."""
    rel = str((st or {}).get("docs") or "docs").strip().strip("`").strip("/") or "docs"
    return ROOT / rel, rel


def word_in(word, text):
    """`word` (or its plural) appears in `text` as a whole word, any case."""
    word = (word or "").strip()
    return bool(word) and bool(re.search(r"(?<![\w-])" + re.escape(word) + r"(?:e?s)?(?![\w-])", text or "", re.I))


def glossary(st=None):
    """docs/glossary.md -> [{"term", "text", "avoid": [words]}]. An entry is a bold word at the start of a line
    (`- **Discount**: money taken off an order total, in paise. Avoid: coupon, promo`); a glossary with no bold
    entries uses its `##` / `###` headings as the words, with the text under each one."""
    p = docs_root(st)[0] / "glossary.md"
    try:
        lines = p.read_text(errors="replace").splitlines() if p.is_file() else []
    except OSError:
        lines = []
    bold = any(GLOSS_BOLD_RE.match(l) for l in lines)
    out, cur = [], None
    for line in lines:
        m = GLOSS_BOLD_RE.match(line) if bold else None
        h = GLOSS_HEAD_RE.match(line)
        if m:
            cur = {"term": m.group(1).strip().rstrip(":").strip(), "text": m.group(2).strip()}
            out.append(cur)
        elif h:
            cur = {"term": h.group(1).strip().rstrip(":").strip(), "text": ""} if not bold else None
            if cur:
                out.append(cur)
        elif cur is not None and line.strip() and (not bold or line[:1] in (" ", "\t")):
            cur["text"] = (cur["text"] + " " + line.strip()).strip()
        elif bold and not line.strip():
            cur = None
    for g in out:
        g["avoid"] = [w for m in AVOID_RE.findall(g["text"])
                      for w in (x.strip(" \t`'\"*") for x in re.split(r",|/|\bor\b", m)) if w]
    return [g for g in out if g["term"]]


def adrs(st=None):
    """docs/adr/*.md -> [(path as the repo writes it, title)]: the decisions already made, one line each."""
    root, rel = docs_root(st)
    out = []
    d = root / "adr"
    for p in sorted(d.glob("*.md")) if d.is_dir() else []:
        if p.name.lower() in ("readme.md", "template.md", "index.md") or "template" in p.stem.lower():
            continue
        try:
            title = next((l[2:].strip() for l in p.read_text(errors="replace").splitlines() if l.startswith("# ")), "")
        except OSError:
            title = ""
        out.append((f"{rel}/adr/{p.name}", title or p.stem))
    return out


def standards_file(st=None):
    root, rel = docs_root(st)
    return f"{rel}/coding-standards.md" if (root / "coding-standards.md").is_file() else None


def project_rules(st, text):
    """The repo's rules for one milestone: the glossary words that appear in its text (or a word the glossary says to
    avoid), every decision record's title, and the coding rules file. Empty lists / None when the repo has none."""
    words = [g for g in glossary(st) if word_in(g["term"], text) or any(word_in(a, text) for a in g["avoid"])]
    return {"glossary": words, "adrs": adrs(st), "standards": standards_file(st)}


def project_rules_lines(st, rules):
    """The `## Project rules` block of a coder's task file and of a review task, or [] when the repo has no rules."""
    if not (rules["glossary"] or rules["adrs"] or rules["standards"]):
        return []
    rel = docs_root(st)[1]
    out = ["## Project rules", "This repo's own words, decisions and coding rules. Follow them: the review checks them."]
    if rules["glossary"]:
        out.append(f"Words (from {rel}/glossary.md): use these names exactly, in code, UI text and messages.")
        out += [f"- **{g['term']}**" + (f": {g['text'][:300]}" if g["text"] else "") for g in rules["glossary"]]
    if rules["adrs"]:
        out.append(f"Decisions already made ({rel}/adr/): read the one your change touches; don't go against one "
                   f"without asking (status `question`).")
        out += [f"- {p}: {title}" for p, title in rules["adrs"]]
    if rules["standards"]:
        out.append(f"Coding rules: {rules['standards']}")
    return out + [""]


# ---------------------------------------------------------------- agent profiles: one project's specialists (6.49.0)
# .orchestrate/profiles.md (only on this machine, never committed): `## <name>` sections, each with Role, Owns, Check,
# Skills, Rules and Review. A milestone's `Profile: <name>` brings that profile's role, house rules, folders, skills
# and check; what the milestone writes itself wins. `## reviewer` is added to every review. No file = nothing changes.
PROFILES_FILE = "profiles.md"
PROFILE_MAX_CHARS = 1200                     # one profile's text; longer ones bloat every brief they go into
PROFILE_LIST_FIELDS = ("owns", "skills", "rules", "review", "hide keys")
PROFILE_FIELDS = ("role", "check", "repo", *PROFILE_LIST_FIELDS)
PROFILE_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def profiles_path(st=None):
    """The profiles file of this run: .orchestrate/profiles.md, else (a repo of a workspace) the workspace's. None
    when there is none."""
    cands = [ORCH / PROFILES_FILE] if ORCH else []
    ws = (st or {}).get("workspace")
    if ws:
        cands.append(Path(ws) / ".orchestrate" / PROFILES_FILE)
    return next((p for p in cands if p.is_file()), None)


def parse_profiles(text):
    """profiles.md -> {name: {name, role, check, repo, owns, skills, rules, review, size, unknown}}. A field is
    `Key: value`; Rules and Review take one item per following line (a bullet starts a new one)."""
    out, cur, key = {}, None, None
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        m = re.match(r"^##\s+(.+?)\s*#*$", line)
        if m:
            name = m.group(1).strip().strip("`*").strip().lower()
            cur = {"name": name, **{k: "" for k in ("role", "check", "repo")}, **{k: [] for k in PROFILE_LIST_FIELDS},
                   "size": 0, "unknown": [], "dup": name in out}      # a second `## web` replaces the first
            out[name], key = cur, None
            continue
        if cur is None or not line.strip() or line.lstrip().startswith("<!--"):
            continue
        cur["size"] += len(line.strip()) + 1
        fm = re.match(r"^([A-Za-z][A-Za-z ]*):\s*(.*)$", line)
        if fm and not PROFILE_BULLET_RE.match(line) and not line.startswith((" ", "\t")):
            k = fm.group(1).strip().lower()
            if k not in PROFILE_FIELDS and key in ("rules", "review"):
                _profile_add(cur, key, line.strip(), inline=False)   # "Note: ..." or a URL is a rule, not a field
                continue
            if k not in PROFILE_FIELDS:
                cur["unknown"].append(fm.group(1).strip())
                key = None
                continue
            key, val = k, fm.group(2).strip()
            if val:
                _profile_add(cur, key, val, inline=True)
            continue
        if key:
            _profile_add(cur, key, line.strip(), inline=False, bullet=bool(PROFILE_BULLET_RE.match(line)))
    return out


def _profile_add(p, key, val, inline, bullet=True):
    if key in ("role", "check", "repo"):
        p[key] = (p[key] + " " + val).strip()
    elif key in ("owns", "skills", "hide keys"):
        # comma or space separated; `apps/my web/` in backticks keeps its space
        toks = re.findall(r"`([^`]+)`|([^,\s`]+)", PROFILE_BULLET_RE.sub("", val))
        p[key] += [w for w in ((a or b).strip().strip("*") for a, b in toks) if w]
    else:                                     # rules, review
        items = [x.strip() for x in val.split(";")] if inline and key == "review" else [val]
        for it in items:
            it = PROFILE_BULLET_RE.sub("", it).strip()
            if not it:
                continue
            if not bullet and not inline and p[key]:
                p[key][-1] = p[key][-1] + " " + it          # a wrapped line belongs to the item above
            else:
                p[key].append(it)


def load_profiles(st=None):
    """(path, {name: profile}) of this run, or (None, {}) without a profiles file."""
    p = profiles_path(st)
    if not p:
        return None, {}
    hide_orch_dir(p.parent.parent)
    try:
        return p, parse_profiles(p.read_text(errors="replace"))
    except OSError:
        return None, {}


def hide_orch_dir(root):
    """Hide .orchestrate/ (and so profiles.md) from git on this machine (.git/info/exclude), the way `orch start`
    does, so `git add -A` never picks it up. Nothing happens outside a git repo or when it is hidden already."""
    with contextlib.suppress(Exception):
        gd = git_common_dir(root)
        if not gd or Path(gd).resolve().parent != Path(root).resolve():
            return                            # a workspace folder that is not itself a repo
        ex = Path(gd) / "info" / "exclude"
        lines = ex.read_text().splitlines() if ex.exists() else []
        if not {".orchestrate/", "/.orchestrate/", ".orchestrate", "/.orchestrate"} & set(lines):
            ex.parent.mkdir(parents=True, exist_ok=True)
            ex.write_text("\n".join(lines + [".orchestrate/"]) + "\n")


def check_env(st=None):
    """The environment for a check orch runs: this one without the keys the `## all` profile lists under `Hide
    keys:` (OPENAI_API_KEY, ...), so a test that forgot its mock fails instead of calling a paid service. None
    (this environment, unchanged) when no profile lists any."""
    keys = set(((load_profiles(st)[1].get("all") or {}).get("hide keys")) or [])
    return {k: v for k, v in os.environ.items() if k not in keys} if keys else None


def run_line(st, tid=None):
    """The check command as coders are told to run it: when the `## all` profile hides keys, wrapped so their own run
    goes without them too (`env -u OPENAI_API_KEY sh -c '<check>'`); otherwise the check command unchanged."""
    cmd = check_for(st, tid)
    keys = sorted(((load_profiles(st)[1].get("all") or {}).get("hide keys")) or [])
    return f"env {' '.join('-u ' + k for k in keys)} sh -c {shlex.quote(cmd)}" if cmd and keys else cmd


def all_profile_lines(st):
    """The `## all` profile's rules, for every coder's task file whatever its milestone's profile ([] without)."""
    a = load_profiles(st)[1].get("all")
    if not a or not a["rules"]:
        return []
    return ["## Rules for every coder in this project (the review checks them)", *[f"- {r}" for r in a["rules"]], ""]


def owns_problem(o):
    """Why an `Owns:` entry can't be used (an absolute path, or one that leaves the repo), else None."""
    if o.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:[\\/]", o):
        return "is an absolute path: write it from the repo's top folder, like apps/web/"
    if ".." in re.split(r"[\\/]", o):
        return "leaves the repo (..): write a folder inside it, like apps/web/"
    return None


def owns_match(path, owns):
    """True when repo path `path` is inside one of the profile's folders. A folder may be a glob: `apps/*/` holds
    apps/web/a.ts. Entries owns_problem refuses never match."""
    parts = path.strip("/").split("/")
    for o in owns:
        o2 = o.strip().rstrip("/")
        if not o2 or owns_problem(o):
            continue
        if path == o2 or path.startswith(o2 + "/"):
            return True
        if any(c in o2 for c in "*?["):
            if any(fnmatch.fnmatchcase("/".join(parts[:i]), o2) for i in range(1, len(parts) + 1)):
                return True
    return False


def plan_profile(t):
    """The profile name a plan milestone gives (`Profile: web`), None for none or no line."""
    v = field(t, "profile").strip().strip("`").split()
    return None if not v or v[0].lower() in ("none", "-", "n/a") else v[0].lower().strip("`")


def task_profile(st, tid):
    """The profile dict of milestone tid in this run, or None."""
    name = (st["tasks"].get(tid) or {}).get("profile")
    return load_profiles(st)[1].get(name) if name else None


def profile_lines(p):
    """The house rules block of a coder's task file for profile p ([] when it has no rules and no folders)."""
    if not (p["rules"] or p["owns"]):
        return []
    out = [f"House rules for this part of the repo (profile `{p['name']}`; the review checks them)."
           + (f" Your folders: {', '.join(p['owns'])} (ask before you change anything outside them)." if p["owns"] else "")]
    return out + [f"- {r}" for r in p["rules"]]


def reviewer_profile_lines(st, prof):
    """What a review adds from the profiles: the `reviewer` profile (every review) and the milestone's own profile's
    `Review:` points. [] when there is neither."""
    rp = load_profiles(st)[1].get("reviewer")
    out = []
    if rp and (rp["role"] or rp["rules"]):
        out.append("This project's reviewer profile" + (f": review as {rp['role']}" if rp["role"] else "")
                   + (". Check these in every review:" if rp["rules"] else "."))
        out += [f"- {r}" for r in rp["rules"]]
    if prof and prof["review"]:
        out.append(f"Also check for this part (profile `{prof['name']}`):")
        out += [f"- {r}" for r in prof["review"]]
    if rp and rp.get("skills"):              # the reviewer profile's own skills (6.52.0): open each one for every review
        out.append("Skills for every review (open each SKILL.md and use it):")
        for n in rp["skills"]:
            f, bad = skill_file(n)
            out.append(f"- {n}: " + (f"SKILL-MISSING ({bad}): say so in your review" if bad else skill_shown(f)))
    return out


def _norm_rule(s):
    """A rule line for comparing: lower case, no bullet, no markdown, single spaces, no end punctuation."""
    s = PROFILE_BULLET_RE.sub("", s or "")
    s = re.sub(r"[`*_]", "", s).lower()
    return re.sub(r"\s+", " ", s).strip(" .;:!")


def house_rule_lines(st=None):
    """{normalized line: file} of AGENTS.md, CLAUDE.md and coding-standards.md, for finding rules a profile repeats."""
    out = {}
    files = [ROOT / "AGENTS.md", ROOT / "CLAUDE.md", docs_root(st)[0] / "coding-standards.md"]
    for f in files:
        try:
            lines = f.read_text(errors="replace").splitlines() if f.is_file() else []
        except OSError:
            lines = []
        for l in lines:
            n = _norm_rule(l)
            if len(n) >= 12 and not l.lstrip().startswith("#"):
                out.setdefault(n, f.name)
    return out


def outside_skill(name):
    """(kind, path or None, folder or None) of a skill named outside the repo: `~/...` or `/...` (a personal skill)
    or `plugin:<plugin>:<skill>`. kind is None for an ordinary project skill name."""
    if name.startswith(("~", "/")):
        p = Path(os.path.expanduser(name))
        f = p / "SKILL.md" if p.is_dir() or p.name != "SKILL.md" else p
        return "path", (f if f.is_file() else None), f.parent.parent
    m = re.fullmatch(r"plugin:([\w.-]+):([\w.-]+)", name)
    if m:
        return "plugin", plugin_skill(m.group(1), m.group(2))[0], None
    return None, None, None


def _plugin_version_key(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))) or (0,)


def plugin_skill(plugin, skill):
    """(SKILL.md path or None, plugin id `<plugin>@<marketplace>` or None) of a skill in an INSTALLED Claude Code
    plugin: from installed_plugins.json (its installPath), else the newest version in the plugin cache
    (cache/<marketplace>/<plugin>/<version>/). A marketplace's own copy is not an install and is never used."""
    base = Path(os.environ.get("CLAUDE_CODE_PLUGIN_CACHE_DIR") or Path.home() / ".claude" / "plugins")
    found = []                                # (version key, path, id)
    with contextlib.suppress(Exception):
        data = json.loads((base / "installed_plugins.json").read_text())
        for pid, ents in (data.get("plugins") or {}).items():
            if pid.split("@")[0] != plugin:
                continue
            for e in ents if isinstance(ents, list) else [ents]:
                f = Path(os.path.expanduser(str((e or {}).get("installPath") or ""))) / "skills" / skill / "SKILL.md"
                if (e or {}).get("installPath") and f.is_file():
                    found.append((_plugin_version_key(e.get("version")), f, pid))
    if not found:
        with contextlib.suppress(Exception):
            for f in (base / "cache").glob(f"*/{plugin}/*/skills/{skill}/SKILL.md"):
                found.append((_plugin_version_key(f.parents[2].name), f, f"{plugin}@{f.parents[4].name}"))
    if not found:
        return None, None
    _, f, pid = max(found, key=lambda x: x[0])
    return f, pid


def plugin_enabled(pid):
    """True / False when a Claude Code settings file turns plugin `pid` on or off (the most specific file wins:
    the repo's .claude/settings.local.json, then .claude/settings.json, then ~/.claude/settings.json); None when
    none says."""
    val = None
    for f in (Path.home() / ".claude" / "settings.json", ROOT / ".claude" / "settings.json",
              ROOT / ".claude" / "settings.local.json"):
        with contextlib.suppress(Exception):
            ep = json.loads(f.read_text()).get("enabledPlugins") or {}
            if pid in ep:
                val = bool(ep[pid])
    return val


def outside_clash(name, path):
    """Why a skill outside the repo (`~/...`, `plugin:`) does orch's job in a run, like clash_skills does for the
    repo's own skills; None when it doesn't."""
    nm, desc = skill_front(path) if path else (None, "")
    n = nm or (Path(path).parent.name if path else name.rsplit(":", 1)[-1].rstrip("/").rsplit("/", 1)[-1])
    why = CLASH_SKILLS.get(n)
    if not why and CLASH_RE.search(desc or ""):
        why = "it runs the work itself (its own branch, worktree or helper agents); orch does that in a run"
    return why


# ---------------------------------------------------------------- onboard: set a project up for its agents (6.33.0)
# `orch onboard` looks at a repo (stack, commands, rule files, the skills each agent can see) with no AI. The lead then
# proposes only what is missing (`orch lead onboard`), the developer ticks what they want, and `orch onboard done`
# keeps it on their machine only (.git/info/exclude) or puts it on its own branch with a PR. `orch lead plan` runs the
# look by itself, so the developer never has to remember the command.
ONBOARD_FILE = "onboard.json"          # .orchestrate/onboard.json: done or skipped, the mode, the files orch wrote
ONBOARD_NOTES = "onboard-notes.md"     # .orchestrate/onboard-notes.md: notes for coders that a tracked file can't take
ONBOARD_MARK = ("<!-- orch-onboard -->", "<!-- /orch-onboard -->")
ONBOARD_BRANCH = "orch/onboard"
# project skill folders orch looks in (each agent's own list is `project_skills_reads` in the agent registry)
PROJECT_SKILL_DIRS = (".agent/skills", ".agents/skills", ".claude/skills", ".pi/skills", ".opencode/skills")
RULE_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".agent/rules", ".agents/rules", ".cursor/rules", ".cursorrules",
              ".github/copilot-instructions.md")
# skills that run the work themselves (their own git folder, merging, helper agents): in a run orch does that
CLASH_SKILLS = {
    "using-git-worktrees": "it makes its own git worktree; orch already gave you a folder",
    "finishing-a-development-branch": "it merges or pushes the branch; orch lands your work and a person merges the PR",
    "dispatching-parallel-agents": "it starts helper agents; orch already split the work into milestones",
    "subagent-driven-development": "it starts helper agents; orch already split the work into milestones",
}
CLASH_RE = re.compile(r"git worktree|\bworktrees?\b|\bmerg(?:e|es|ing) (?:the |a |this |your )?(?:feature |development )?"
                      r"branch|\bparallel (?:sub)?agents\b", re.I)
# package.json dependency -> what it means, in the words a developer uses
STACK_NPM = (("next", "Next.js"), ("react-native", "React Native"), ("expo", "Expo"), ("react", "React"),
             ("nuxt", "Nuxt"), ("vue", "Vue"), ("@sveltejs/kit", "SvelteKit"), ("svelte", "Svelte"),
             ("@angular/core", "Angular"), ("@nestjs/core", "NestJS"), ("express", "Express"), ("fastify", "Fastify"),
             ("hono", "Hono"), ("@supabase/supabase-js", "Supabase"), ("@supabase/ssr", "Supabase"),
             ("firebase", "Firebase"), ("@prisma/client", "Prisma"), ("prisma", "Prisma"),
             ("drizzle-orm", "Drizzle"), ("mongoose", "MongoDB (Mongoose)"), ("@trpc/server", "tRPC"),
             ("tailwindcss", "Tailwind"), ("@tanstack/react-query", "TanStack Query"), ("zod", "Zod"),
             ("stripe", "Stripe"), ("razorpay", "Razorpay"), ("next-intl", "i18n (next-intl)"),
             ("i18next", "i18n (i18next)"), ("vitest", "Vitest"), ("jest", "Jest"),
             ("@playwright/test", "Playwright"), ("cypress", "Cypress"), ("typescript", "TypeScript"))
# a file in the repo -> what it means
STACK_FILES = (("go.mod", "Go"),
               ("Cargo.toml", "Rust"), ("pubspec.yaml", "Flutter"), ("Gemfile", "Ruby"), ("composer.json", "PHP"),
               ("pyproject.toml", "Python"), ("requirements.txt", "Python"), ("docker-compose.yml", "Docker Compose"),
               ("compose.yaml", "Docker Compose"))
STACK_PY = (("django", "Django"), ("fastapi", "FastAPI"), ("flask", "Flask"), ("pytest", "pytest"))
SCRIPT_KEYS = ("dev", "build", "test", "lint", "typecheck", "type-check", "check", "format", "e2e")


def onboard_root(cwd=None):
    """The repo's main folder (a coder's worktree counts as its main repo), or None outside a git repo."""
    gd = git_common_dir(cwd or Path.cwd())
    return Path(gd).parent if gd else None


def onboard_state(root):
    p = Path(root) / ".orchestrate" / ONBOARD_FILE
    try:
        d = json.loads(p.read_text()) if p.is_file() else {}
    except (OSError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def onboard_save(root, d):
    p = Path(root) / ".orchestrate" / ONBOARD_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    ex = exclude_file(root)                    # .orchestrate/ is orch's own: never shown by git (as `orch start` does)
    lines = ex.read_text().splitlines() if ex.exists() else []
    if ".orchestrate/" not in lines:
        ex.parent.mkdir(parents=True, exist_ok=True)
        ex.write_text("\n".join(lines + [".orchestrate/"]) + "\n")
    p.write_text(json.dumps(d, indent=2) + "\n")


def skill_front(path):
    """SKILL.md -> (name, description) from its front matter (plain `key: value` lines, quoted or folded)."""
    try:
        text = Path(path).read_text(errors="replace")
    except OSError:
        return None, ""
    m = re.match(r"﻿?---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return None, ""
    out, key = {}, None
    for line in m.group(1).splitlines():
        km = re.match(r"([A-Za-z_-]+):\s*(.*)$", line)
        if km and not line.startswith((" ", "\t")):
            key, val = km.group(1).lower(), km.group(2).strip()
            out[key] = "" if val in (">", "|", ">-", "|-") else val.strip("'\"")
        elif key and line.strip():
            out[key] = (out[key] + " " + line.strip()).strip()
    return out.get("name") or None, out.get("description", "")


def project_skill_dirs(reg):
    """Every project skill folder orch knows of: its own list plus each agent's `project_skills_reads`."""
    out = list(PROJECT_SKILL_DIRS)
    for v in (reg or {}).values():
        for d in v.get("project_skills_reads", []) or []:
            if d not in out:
                out.append(d)
    return out


def project_skills(root, reg):
    """[{name, description, folder, path, real}] of every SKILL.md in the repo's project skill folders. `folder` is the
    folder as the repo writes it (`.agent/skills`); `real` is where the skill really is (a link counts once)."""
    out, real_dirs = [], set()
    for d in project_skill_dirs(reg):
        base = Path(root) / d
        if not base.is_dir() or os.path.realpath(base) in real_dirs:    # a linked folder holds the same skills
            continue
        real_dirs.add(os.path.realpath(base))
        for child in sorted(base.iterdir(), key=lambda p: p.name):
            f = child / "SKILL.md"
            if not f.is_file():
                continue
            name, desc = skill_front(f)
            out.append({"name": name or child.name, "description": desc, "folder": d, "path": f"{d}/{child.name}",
                        "real": os.path.realpath(child)})
    return out


def global_skill_names(v):
    """Names of the skills in the home folders an agent reads (orch's own and the developer's)."""
    names = set()
    for d in agent_reads(v, "skills"):
        if d.is_dir():
            names |= {c.name for c in d.iterdir() if (c / "SKILL.md").is_file()}
    return names


def agent_project_view(root, kind, v, skills):
    """What one agent sees of the repo's skills: {reads, skills (one per real folder), twice: names it sees twice}."""
    reads = list(v.get("project_skills_reads", []) or [])
    real_dirs, seen, twice = set(), {}, set()
    for d in reads:
        p = Path(root) / d
        if not p.is_dir():
            continue
        rd = os.path.realpath(p)
        if rd in real_dirs:            # two names for one folder (a link): one copy
            continue
        real_dirs.add(rd)
        for s in skills:
            if os.path.realpath(Path(root) / s["folder"]) != rd:
                continue
            if s["name"] in seen and seen[s["name"]]["real"] != s["real"]:
                twice.add(s["name"])
            seen.setdefault(s["name"], s)
    home = {n for n in global_skill_names(v) if not n.startswith("orch-")}
    if v.get("skills_one_wins") is not True:
        twice |= set(seen) & home      # a project skill with the name of one in its home folder: listed twice
    return {"reads": reads, "skills": list(seen.values()), "twice": sorted(twice)}


def stack_of(root):
    """(stack names, commands, package manager) found in the repo's manifests. Plain file reading, no AI."""
    root = Path(root)
    stack, cmds, pm = [], [], None
    pj = root / "package.json"
    if pj.is_file():
        try:
            data = json.loads(pj.read_text(errors="replace"))
        except ValueError:
            data = {}
        deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
        for dep, label in STACK_NPM:
            if dep in deps and label not in stack:
                stack.append(label)
        pm = ("pnpm" if (root / "pnpm-lock.yaml").exists() else "yarn" if (root / "yarn.lock").exists()
              else "bun" if (root / "bun.lockb").exists() or (root / "bun.lock").exists() else "npm")
        scripts = data.get("scripts") or {}
        for k in SCRIPT_KEYS:
            if k in scripts:
                cmds.append(f"{pm} test" if k == "test" and pm in ("npm", "yarn", "pnpm") else f"{pm} run {k}")
    for f, label in STACK_FILES:
        if (root / f).exists() and label not in stack:
            stack.append(label)
    py = " ".join((root / f).read_text(errors="replace").lower() for f in ("pyproject.toml", "requirements.txt")
                  if (root / f).is_file())
    for word, label in STACK_PY:
        if re.search(r"\b" + word + r"\b", py) and label not in stack:
            stack.append(label)
    if "pytest" in stack:
        cmds.append("pytest")
    if (root / "go.mod").exists():
        cmds.append("go test ./...")
    if (root / "Cargo.toml").exists():
        cmds.append("cargo test")
    mk = root / "Makefile"
    if mk.is_file():
        targets = re.findall(r"^([A-Za-z][\w-]*):", mk.read_text(errors="replace"), re.M)
        cmds += [f"make {t}" for t in ("test", "lint", "check", "build") if t in targets]
    return stack, cmds, pm


def rule_files(root):
    return [f for f in RULE_FILES if (Path(root) / f).exists()] + \
           [f"docs/{f}" for f in ("glossary.md", "coding-standards.md", "adr") if (Path(root) / "docs" / f).exists()]


def clash_skills(skills):
    """The repo's skills that run the work themselves, with why they clash with a run: {name: why}."""
    out = {}
    for s in skills:
        why = CLASH_SKILLS.get(s["name"])
        if not why and CLASH_RE.search(s["description"] or ""):
            why = "it runs the work itself (its own branch, worktree or helper agents); orch does that in a run"
        if why:
            out[s["name"]] = why
    return out


def is_tracked(root, rel):
    return git("ls-files", "--error-unmatch", "--", rel, cwd=root, check=False).returncode == 0


AGENT_KIND_NAMES = {"antigravity": "agy", "gemini": "agy", "claude-code": "claude", "claude_code": "claude"}


def onboard_team(root):
    """The agent kinds in use for this repo: the lead (the agent running this command) and every herdr pane whose
    folder is this repo or one of its worktrees. Empty when orch can't tell (no agent mark, not inside herdr)."""
    kinds = set()
    with contextlib.suppress(Exception):
        lk = lead_kind()
        if lk:
            kinds.add(lk)
    if os.environ.get("ORCH_ONBOARD_TEAM") is not None:      # tests and scripts: name the team by hand
        return {k.strip().lower() for k in os.environ["ORCH_ONBOARD_TEAM"].split(",") if k.strip()} | kinds
    if not (os.environ.get("HERDR_ENV") or os.environ.get("HERDR_PANE_ID") or os.environ.get("HC_TERMINAL_ID")):
        return kinds
    common = None
    with contextlib.suppress(Exception):
        common = os.path.realpath(git_common_dir(root) or "")
    with contextlib.suppress(Exception):
        for p in (herdr_panes() or {}).values():
            kind = p.get("kind")
            if not kind:
                continue
            for c in p.get("cwds", []):
                here = _inside(c, root)
                if not here and common and os.path.isdir(c):
                    gd = git_common_dir(c)
                    here = bool(gd) and os.path.realpath(gd) == common
                if here:
                    kinds.add(AGENT_KIND_NAMES.get(kind, kind))
                    break
    return kinds


def onboard_scan(root, reg=None, everyone=False, extra_profiles=None):
    """The whole look at one repo, as a dict (`orch onboard --json`): stack, commands, rule files, skills, what each
    agent in use sees, the gaps, and what to do now: full (no project skills: set it up), gaps (never set up, and
    something is missing), quiet (set up or skipped before, or nothing missing).
    Only the agents in use are checked (the lead and the panes open on this repo, see onboard_team): a tool that is
    installed but not in this team (Antigravity on a Codex-only team) gets no gap and is never named. When orch can't
    tell the team, or `everyone` (`orch onboard --all`), every installed agent is checked."""
    root = Path(root)
    reg = reg if reg is not None else (registry(required=False) or {})
    stack, cmds, pm = stack_of(root)
    rules = rule_files(root)
    skills = project_skills(root, reg)
    on_path = {k: v for k, v in reg.items() if shutil.which(v.get("binary", k))}
    team = set() if everyone else onboard_team(root)
    installed = {k: v for k, v in on_path.items() if k in team} if team & set(on_path) else on_path
    left_out = sorted(set(on_path) - set(installed))
    agents = {k: agent_project_view(root, k, v, skills) for k, v in sorted(installed.items())}
    clashes = clash_skills(skills)
    rules_text = ""
    for f in rules:
        p = root / f
        files = [p] if p.is_file() else sorted(p.rglob("*.md")) if p.is_dir() else []
        for q in files[:50]:
            try:
                rules_text += q.read_text(errors="replace") + "\n"
            except OSError:
                pass
    gaps = []
    if not skills:
        gaps.append({"id": "skills", "say": "no project skills: no agent here has a skill about this project"})
    non_claude = [k for k in installed if k != "claude"]
    if "AGENTS.md" not in rules and (non_claude or "CLAUDE.md" not in rules):
        gaps.append({"id": "agents-md", "say": "no AGENTS.md: coders don't know the commands and where things live"})
    elif [c for c in cmds if c not in rules_text]:     # 6.52.1: each command, not just one of them
        miss = [c for c in cmds if c not in rules_text]
        gaps.append({"id": "commands", "keys": [f"cmd:{c}" for c in miss],
                     "say": f"the rule files don't name {'the commands' if len(miss) == len(cmds) else 'these commands'}"
                            f" ({', '.join(miss[:4])})"})
    names = {s["name"] for s in skills}
    for k, a in agents.items():
        if skills and a["reads"] and not a["skills"]:
            src = sorted({s["folder"] for s in skills})[0]
            gaps.append({"id": f"link:{k}", "say": f"{k} can't see the {len(names)} skill(s) in {src} (it reads "
                         f"{', '.join(a['reads'])})", "link": [a["reads"][0], src]})
        elif skills and a["reads"] and len({x["name"] for x in a["skills"]}) < len(names):   # 6.52.1: only some
            miss = sorted(names - {x["name"] for x in a["skills"]})
            src = sorted({s["folder"] for s in skills if s["name"] in miss})
            gaps.append({"id": f"see:{k}", "keys": [f"see:{k}:{n}" for n in miss],
                         "short": f"{k} can't see {len(miss)} skill(s)",
                         "say": f"{k} can't see {len(miss)} of the {len(names)} skills: {', '.join(miss[:6])} (in "
                                f"{', '.join(src)}; it reads {', '.join(a['reads'])})"})
        if a["twice"]:
            gaps.append({"id": f"twice:{k}", "say": f"{k} sees these skills twice: {', '.join(a['twice'])}"})
    if clashes:
        gaps.append({"id": "clash", "say": f"{len(clashes)} skill(s) clash with orch in a run: {', '.join(clashes)}"})
    hidden = []
    prof_sugg = profile_suggestions(root, pm, hidden)
    # 6.52.1 / 6.52.0: which existing skills fit each suggested profile, from what their SKILL.md says (its folders or
    # the part's stack); an empty skill is a gap, never "covered"
    cards = skill_cards(root, reg, skills) if skills else {}
    for p_ in prof_sugg:
        dirs = [o.rstrip("/") for o in p_["owns"] if o.endswith("/")]
        if not dirs:
            continue
        stk = {w for d in dirs for w in stack_of(root / d)[0]} or ({"ui": UI_STACKS, "api": API_STACKS | {"Next.js"}}.get(
            p_["name"], set()) & set(stack) if p_.get("layer") else set())
        here = lambda c: any(pa == d or pa.startswith(d + "/") or d.startswith(pa + "/") for pa in c["paths"]
                             for d in dirs)
        p_["skills_fit"] = [n for n, c in cards.items() if c and not c["empty"] and (here(c) or stk & set(c["terms"]))]
        # 6.52.1: only a skill that names this part's folders is about how THIS repo does it there; a general one
        # (it only names the stack) fits, but leaves the part uncovered
        p_["skills_cover"] = [n for n, c in cards.items() if c and not c["empty"] and here(c)]
    empty = [n for n, c in cards.items() if c and c["empty"]]
    if empty:
        gaps.append({"id": "empty-skills", "keys": [f"empty:{n}" for n in empty],
                     "short": f"{len(empty)} empty skill(s)",
                     "say": f"{len(empty)} skill(s) have almost nothing in their SKILL.md (a gap, not covered): "
                            f"{', '.join(empty)}"})
    have = {**(extra_profiles or {}), **existing_profiles(root)}   # a workspace's profiles for this repo too
    gaps += profile_gaps(root, prof_sugg, have, {s["name"] for s in skills}, set(empty), hidden)
    st = onboard_state(root)
    seen = set(st.get("seen") or [])
    new = [g for g in gaps if g["id"] != "clash" and any(k not in seen for k in g.get("keys", [g["id"]]))]
    if st.get("status") in ("done", "skipped"):
        decide = "gaps" if new else "quiet"   # 6.52.1: what is new since setup comes back; what they said no to doesn't
    elif not skills:
        decide = "full"
    else:
        decide = "gaps" if new else "quiet"
    return {"root": str(root), "stack": stack, "commands": cmds, "package_manager": pm, "rules": rules,
            "skills": [{k: s[k] for k in ("name", "description", "path")} for s in skills],
            "agents": {k: {"reads": a["reads"], "sees": len(a["skills"]), "twice": a["twice"]} for k, a in agents.items()},
            "clash": clashes, "gaps": gaps, "state": st.get("status") or "never", "when": st.get("when"),
            "decide": decide, "team": sorted(installed) if left_out else None, "not_in_team": left_out,
            "profiles": [p_ for p_ in prof_sugg if not p_.get("have")], "profiles_have": sorted(have),
            "new_gaps": [g.get("short") or g["say"] for g in new], "hidden_parts": hidden,
            "profiles_file": (root / ".orchestrate" / PROFILES_FILE).is_file(),
            "part_lines": part_only_lines(root, prof_sugg)}


def existing_profiles(root):
    """{name: profile} of the repo's .orchestrate/profiles.md ({} when there is none)."""
    p = Path(root) / ".orchestrate" / PROFILES_FILE
    try:
        return parse_profiles(p.read_text(errors="replace")) if p.is_file() else {}
    except OSError:
        return {}


def profile_skill_names(prof):
    """(skills, declined) of a profile's `Skills:` line; `(not x: why)` is a skill left out on purpose."""
    raw = " ".join(prof.get("skills") or [])
    declined = {w.strip(" `*-") for m in re.finditer(r"\(\s*not\s+([^):]+)(?::[^)]*)?\)", raw, re.I)
                for w in re.split(r"[,;\s]|\band\b", m.group(1)) if w.strip(" `*-")}
    names = [w.strip(" `*-,;") for w in re.sub(r"\([^)]*\)", " ", raw).split()]
    return [w for w in names if w and w.lower() not in ("none", "n/a")], declined


def profile_gaps(root, sugg, have, skill_names, empty, hidden):
    """6.52.1: every place where the repo's code and its profiles don't match, as onboard gaps. A suggested profile
    that profiles.md has (same name, or a profile that owns its folder) is marked `have`; then: a part or area with
    no profile, a profile without the skills whose SKILL.md fits its part, a part no skill covers, a part with no test
    command, a profile that owns a folder that is gone or names a skill that is missing or empty, and parts left out
    over PART_MAX."""
    root, gaps = Path(root), []
    folders = lambda p: {o.strip().rstrip("/*") for o in p.get("owns", []) if o.strip().rstrip("/*")}
    for s_ in sugg:
        hit = have.get(s_["name"])
        if not hit and s_["owns"]:
            mine = folders(s_)
            hit = next((h for h in have.values() if folders(h) & mine), None)
        if hit:
            s_["have"] = hit["name"]
    miss = [s_ for s_ in sugg if not s_.get("have")]
    if have and miss:
        gaps.append({"id": "profiles", "keys": [f"profile:{s_['name']}" for s_ in miss],
                     "short": f"{len(miss)} profile(s) the code needs are missing",
                     "say": f"{len(miss)} profile(s) this repo's code needs are missing: " + ", ".join(
                         s_["name"] + (f" ({', '.join(s_['owns'][:2])})" if s_["owns"] else "") for s_ in miss)})
    elif not have and [s_ for s_ in sugg if s_["owns"]]:
        areas = [s_["name"] for s_ in sugg if s_["owns"]]
        gaps.append({"id": "profiles", "keys": [f"profile:{s_['name']}" for s_ in miss],
                     "short": "no agent profiles yet",
                     "say": f"no agent profiles yet, though the code has {len(areas)} part(s) or area(s) for one: "
                            + ", ".join(areas)})
    fit = []
    for s_ in sugg:
        h = have.get(s_.get("have") or "")
        if h and s_.get("skills_fit"):
            names, declined = profile_skill_names(h)
            lack = [n for n in s_["skills_fit"] if n not in names and n not in declined]
            fit += [(h["name"], n) for n in lack]
    if fit:
        gaps.append({"id": "profile-skills", "keys": [f"fit:{p_}:{n}" for p_, n in fit],
                     "short": f"{len({p_ for p_, _ in fit})} profile(s) lack skills that fit their part",
                     "say": "profiles without skills whose SKILL.md fits their part (add them, or write "
                            "`(not <skill>: why)`): " + "; ".join(f"{p_} + {n}" for p_, n in fit[:8])})
    if skill_names:
        bare = [s_ for s_ in sugg if s_["owns"] and s_["name"] not in ("reviewer", "all") and not s_.get("skills_cover")]
        if bare:
            gaps.append({"id": "uncovered", "keys": [f"uncovered:{s_['name']}" for s_ in bare],
                         "short": f"no skill covers {len(bare)} part(s)",
                         "say": "no skill about this repo covers " + ", ".join(
                             f"{s_['name']} ({s_['owns'][0]}" + (f"; only general: {', '.join(s_['skills_fit'][:3])}"
                                                                 if s_.get("skills_fit") else "") + ")" for s_ in bare)
                                + ": propose a skill for each, from its code"})
    nocheck = [s_ for s_ in sugg if s_.get("part") and not s_["check"] and not (
        have.get(s_.get("have") or "") or {}).get("check")]
    if nocheck:
        gaps.append({"id": "no-check", "keys": [f"check:{s_['name']}" for s_ in nocheck],
                     "short": f"no test command for {len(nocheck)} part(s)",
                     "say": "no test command found for " + ", ".join(f"{s_['name']} ({s_['owns'][0]})" for s_ in nocheck)
                            + ": its profile's `Check:` stays empty unless you name one"})
    bad = []
    for h in have.values():
        for o in h.get("owns", []):
            o = o.strip()
            if o and not (any(root.glob(o.rstrip("/"))) if any(ch in o for ch in "*?[") else
                          (root / o.rstrip("/")).exists()):
                bad.append((f"pf:{h['name']}:owns:{o}", f"{h['name']} owns {o}, which is gone"))
        names, _ = profile_skill_names(h)
        for n in names:
            if n not in skill_names and not outside_skill(n)[1]:
                bad.append((f"pf:{h['name']}:skill:{n}", f"{h['name']} lists skill {n}, which isn't in this repo"))
            elif n in empty:
                bad.append((f"pf:{h['name']}:empty:{n}", f"{h['name']} lists skill {n}, whose SKILL.md is empty"))
    if bad:
        gaps.append({"id": "profile-file", "keys": [k for k, _ in bad],
                     "short": f"profiles.md names {len(bad)} folder(s) or skill(s) that are gone or empty",
                     "say": "profiles.md: " + "; ".join(w for _, w in bad[:6])})
    lost = [r for r in hidden if not any(r in folders(h) for h in have.values())]
    if lost:
        gaps.append({"id": "parts-hidden", "keys": [f"hidden:{r}" for r in lost],
                     "short": f"{len(lost)} part(s) not offered",
                     "say": f"{len(lost)} more part(s) not offered (at most {PART_MAX}): {', '.join(lost[:6])}; add a "
                            "profile by hand if one needs it"})
    return gaps


def gap_keys(r):
    """Every gap of a scan as keys (what `orch onboard done` / `skip` remembers as already offered)."""
    return sorted({k for g in r["gaps"] if g["id"] != "clash" for k in g.get("keys", [g["id"]])})


# components: the parts of a repo found from what is in each folder (code, its own manifest, a Dockerfile, a
# docker-compose service built from it), never from a list of folder names
CODE_EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".cs",
            ".swift", ".vue", ".svelte", ".scala", ".ex", ".exs", ".dart"}
MANIFESTS = ("package.json", "pyproject.toml", "requirements.txt", "setup.py", "go.mod", "Cargo.toml", "pom.xml",
             "build.gradle", "build.gradle.kts", "Gemfile", "composer.json", "mix.exs", "pubspec.yaml")
PART_MIN_FILES = 5                           # a folder without a manifest or Dockerfile needs this much code
PART_MAX = 8                                 # never offer more than this many part profiles (the biggest first)
# what a component does, from the packages it imports and its name: (words in imports/deps, words in the name, does)
PART_ROLES = (                               # (packages it imports, what it does): never its folder name
    (r"celery|dramatiq|\brq\b|bullmq|\bbull\b|\barq\b|kafka|pika|aio_pika|temporalio|sidekiq|apscheduler",
     "background jobs"),
    (r"qdrant|pinecone|chromadb|weaviate|faiss|pgvector|elasticsearch|opensearch|llama_index|llama-index|milvus",
     "search and retrieval"),
    (r"airflow|prefect|dagster|luigi|apache_beam|airbyte", "data pipeline"),
    (r"pypdf|pdfplumber|pymupdf|fitz|unstructured|docx|tesseract|pdfminer|textract", "document processing"),
    (r"fastapi|flask|django|express|hono|fastify|@nestjs|starlette|gin-gonic|actix|axum|\bkoa\b", "HTTP API"),
    (r"openai|anthropic|google\.genai|google-genai|generativeai|langchain|litellm", "AI model calls"),
)
API_STACKS = {"NestJS", "Express", "Fastify", "Hono", "Django", "FastAPI", "Flask"}
# 6.52.1: which folders a look at the code skips comes from the repo, never from a list of names: what git ignores
# (build output, dependencies, virtualenvs: whatever its .gitignore says), git's own folder, orch's own, and a folder
# that marks itself as installed packages or a cache (npm's .package-lock.json, a venv's pyvenv.cfg, CACHEDIR.TAG)
_IGNORED = {}


def git_ignored(root):
    """Folders (relative, no trailing /) git ignores in this repo; cached per repo."""
    key = os.path.realpath(root)
    if key not in _IGNORED:
        out = set()
        with contextlib.suppress(Exception):
            r = subprocess.run(["git", "ls-files", "-o", "-i", "--exclude-standard", "--directory"], cwd=key,
                               capture_output=True, text=True, timeout=20)
            out = {l.rstrip("/") for l in r.stdout.splitlines() if l.endswith("/")}
        _IGNORED[key] = out
    return _IGNORED[key]


def walk_skip(root, rel, hidden=True):
    """True for a folder the look at the code skips (see above); hidden: also folders whose name starts with a dot."""
    name = rel.rsplit("/", 1)[-1]
    if name in (".git", ".orchestrate") or (hidden and name.startswith(".")) or rel in git_ignored(root):
        return True
    d = Path(root) / rel
    return any((d / m).exists() for m in (".package-lock.json", "pyvenv.cfg", "CACHEDIR.TAG"))
# 6.52.1: the database, end-to-end tests and CI/deploy files are found from what the files ARE, never from a list of
# folder names: a migration file (001_x.sql, V1__x.sql, a Python file with `def upgrade(` or `migrations.Migration`,
# a JS/TS one with `exports.up` / `MigrationInterface`), a Prisma schema; a Playwright or Cypress config or a test that
# imports them; a Dockerfile, compose file, CI workflow, Terraform, Helm chart or Kubernetes manifest
MIGRATION_NAME = re.compile(r"^(\d{3,}|\d+[_-]|V\d+__)")
MIGRATION_CODE = re.compile(r"def upgrade\(|migrations\.Migration\b|exports\.up\b|MigrationInterface|"
                            r"export (async )?function up\b|async up\(")
E2E_CODE = re.compile(r"""@playwright/test|\bcy\.(visit|get|request)\(|from ["']cypress""")
CI_YAML = re.compile(r"(?m)^(jobs|stages|pipelines|workflows|steps):")      # a CI file's top-level keys
COMPOSE_YAML = re.compile(r"(?m)^services:\s*$")
DOCKER_FROM = re.compile(r"^\s*(#.*\n|ARG .*\n|\s*\n)*FROM\s+\S", re.I)


def is_dockerfile(path):
    """A file whose first instruction is FROM (a Dockerfile, worker.Dockerfile, a Containerfile, whatever its name);
    code, docs and config files are not read."""
    p = Path(path)
    if p.suffix.lower() in CODE_EXT | {".md", ".json", ".yml", ".yaml", ".txt", ".lock", ".toml", ".sql", ".html", ".css",
                                       ".svg", ".png", ".jpg", ".ico", ".map", ".csv", ".xml", ".sh", ".env"}:
        return False
    try:
        return p.is_file() and p.stat().st_size < 50000 and bool(DOCKER_FROM.match(p.read_text(errors="replace")[:4000]))
    except OSError:
        return False
K8S_KINDS = re.compile(r"(?m)^kind:\s*(Deployment|Service|StatefulSet|Ingress|CronJob|DaemonSet|ConfigMap)\b")


def code_areas(root, parts=()):
    """{"db": [folders], "e2e": [folders or config files], "infra": [paths]} of a repo, from the files themselves
    (one walk, at most 5 deep, the first 3000 files read). Folders and files inside a component (parts) belong to it:
    a component's own Dockerfile is not infra."""
    root, out, read = Path(root), {"db": [], "e2e": [], "infra": []}, 0
    inside = lambda rel: any(rel == p or rel.startswith(p + "/") for p in parts)

    def add(kind, rel):
        if rel not in out[kind] and not any(rel.startswith(x.rstrip("/") + "/") for x in out[kind]):
            out[kind] = [x for x in out[kind] if not x.startswith(rel.rstrip("/") + "/")] + [rel]

    for cur, dirs, files in os.walk(root):
        rel = os.path.relpath(cur, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel
        depth = rel.count("/") + 1 if rel else 0
        here = lambda f: f"{rel}/{f}" if rel else f
        dirs[:] = sorted(d for d in dirs if not walk_skip(root, here(d), hidden=False)) if depth < 5 else []
        for fn in sorted(files):
            ext = os.path.splitext(fn)[1]
            if ext == ".sql" and MIGRATION_NAME.match(fn) or ext == ".prisma":
                add("db", (rel or ".") + "/")
                continue
            if re.match(r"(playwright|cypress)\.config\.\w+$|cypress\.json$", fn):
                add("e2e", here(fn))
                continue
            if not inside(rel):
                if is_dockerfile(Path(cur) / fn):
                    add("infra", here(fn))
                    continue
                if ext == ".tf" or fn == "Chart.yaml":
                    add("infra", (rel or ".") + "/")
                    continue
            if read >= 3000 or ext not in (".py", ".js", ".ts", ".mjs", ".cjs", ".tsx", ".jsx", ".yaml", ".yml"):
                continue
            if ext in (".yaml", ".yml") and (inside(rel) or os.path.getsize(os.path.join(cur, fn)) > 200000):
                continue
            read += 1
            try:
                with open(os.path.join(cur, fn), errors="replace") as fh:
                    head = fh.read(4000)
            except OSError:
                continue
            if ext in (".yaml", ".yml"):
                if "apiVersion:" in head and K8S_KINDS.search(head) or CI_YAML.search(head):
                    add("infra", (rel or ".") + "/")
                elif COMPOSE_YAML.search(head) and re.search(r"(?m)^\s+(image|build):", head):
                    add("infra", here(fn))
            elif MIGRATION_CODE.search(head) and (ext == ".py" or MIGRATION_NAME.match(fn)):
                add("db", (rel or ".") + "/")
            elif re.search(r"\.(spec|test|cy|e2e)\.\w+$", fn) and E2E_CODE.search(head):
                add("e2e", (rel or ".") + "/")
    for k in out:                              # folders of a kind: the ones nearest the top first, at most 4
        out[k] = sorted(out[k], key=lambda x: (x.count("/") - x.endswith("/"), x))[:4]
    return out


# the `## all` profile /orch-onboard offers in every repo: tests never spend money on outside services
NO_COST_RULES = (
    "Tests (unit, integration, E2E, Playwright; frontend and backend) never call a paid outside service (AI, "
    "payments, SMS, email): mock it",
    "Mock the backend too: a Playwright mock alone still lets the backend call the real API",
    "A missing mock fails the test; never fall back to the real service",
    "A live test against the real service is skipped by default: ask the developer before running it")
UI_STACKS = {"Next.js", "React", "React Native", "Expo", "Nuxt", "Vue", "SvelteKit", "Svelte", "Angular"}
PLAYWRIGHT_RULE = ("A meaningful UI flow gets a Playwright test with outside APIs mocked, e.g. a chat message gets a "
                   "mocked AI reply")
# 6.56.0: the developer's own rule for every part that has UI code, word for word
PREVIEW_RULE = ("Before building any new screen, first make one HTML preview file showing every state: empty (no data), "
                "with data, loading, error, and any other state the screen can have. Do not write the real screen code "
                "until the lead or developer approves the preview. If they ask for changes, update the preview and ask "
                "again. Small fixes to an existing screen do not need a preview.")
# packages that call a paid service -> the key they read (only the names; no .env file is ever read)
PAID_KEYS = (("openai", "OPENAI_API_KEY"), ("@anthropic-ai/sdk", "ANTHROPIC_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY"),
             ("@google/generative-ai", "GEMINI_API_KEY"), ("@google/genai", "GEMINI_API_KEY"),
             ("google-generativeai", "GEMINI_API_KEY"), ("google-genai", "GEMINI_API_KEY"),
             ("stripe", "STRIPE_SECRET_KEY"), ("razorpay", "RAZORPAY_KEY_SECRET"), ("twilio", "TWILIO_AUTH_TOKEN"),
             ("@sendgrid/mail", "SENDGRID_API_KEY"), ("sendgrid", "SENDGRID_API_KEY"), ("resend", "RESEND_API_KEY"))
KEY_NAME_RE = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*(?:API_KEY|SECRET_KEY|SECRET|AUTH_TOKEN|ACCESS_TOKEN))\s*=", re.M)


def paid_keys(root, rels=("",)):
    """Key names for paid outside services this repo uses: from its package.json / Python dependencies and the
    NAMES in .env.example-style files (never a real .env file, never a value)."""
    root, out = Path(root), []
    for rel in rels:
        d = root / rel
        deps = ""
        with contextlib.suppress(Exception):
            pj = json.loads((d / "package.json").read_text())
            deps += " ".join({**(pj.get("dependencies") or {}), **(pj.get("devDependencies") or {})}) + " "
        for f in ("requirements.txt", "pyproject.toml"):
            with contextlib.suppress(Exception):
                deps += (d / f).read_text(errors="replace").lower() + " "
        for pkg, key in PAID_KEYS:
            if re.search(r"(?<![\w@/-])" + re.escape(pkg) + r"(?![\w/-])", deps) and key not in out:
                out.append(key)
        for f in (".env.example", ".env.sample", ".env.template", ".env.dist"):
            with contextlib.suppress(Exception):
                out += [k for k in KEY_NAME_RE.findall((d / f).read_text(errors="replace")) if k not in out]
    return out


JS_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte"}
# import lines: (regex, kind). kinds ending in "dyn" are loaded at run time (a guess, never a fact)
IMPORT_RES = {
    "py": ((re.compile(r"^[ \t]*from[ \t]+(\.*[\w.]*)[ \t]+import\b", re.M), "py"),
           (re.compile(r"^[ \t]*import[ \t]+([\w.]+(?:[ \t]*,[ \t]*[\w.]+)*)", re.M), "py"),
           (re.compile(r"(?:import_module|__import__)\(\s*['\"]([\w.]+)['\"]"), "pydyn")),
    "js": ((re.compile(r"\bfrom\s*['\"]([^'\"\n]+)['\"]|^[ \t]*import\s*['\"]([^'\"\n]+)['\"]|\brequire\(\s*['\"]([^'\"\n]+)['\"]",
                       re.M), "js"),
           (re.compile(r"\bimport\(\s*['\"]([^'\"\n]+)['\"]"), "jsdyn")),
    "go": ((re.compile(r"^[ \t]*(?:import[ \t]+)?(?:[\w.]+[ \t]+)?\"([\w.-]+(?:/[\w.-]+)+)\"", re.M), "go"),),
}
START_SKIP = re.compile(r"lint|format|test|type|check|build|clean|prettier|prepare|install|release|docs?$")


def _part_facts(d, root=None):
    """What one folder holds: (code files, its dependencies and imports as text, has an entry point, has tests, its
    code's imports [(file path from root, import, kind)]). Has tests is how many of its code files are tests."""
    n, text, entry, tests, seen, imps = 0, "", False, 0, 0, []
    root = Path(root or d)
    for f in MANIFESTS:
        with contextlib.suppress(Exception):
            text += (d / f).read_text(errors="replace")[:20000].lower() + "\n"
    for cur, dirs, files in os.walk(d):
        crel = os.path.relpath(cur, root).replace(os.sep, "/")
        dirs[:] = sorted(x for x in dirs if not walk_skip(root, x if crel == "." else f"{crel}/{x}"))
        if cur.count(os.sep) - str(d).count(os.sep) > 5:
            dirs[:] = []
        for fn in sorted(files):
            ext = os.path.splitext(fn)[1]
            if ext not in CODE_EXT:
                continue
            n += 1
            low = fn.lower()
            entry = entry or low.split(".")[0] in ("main", "app", "server", "index", "manage", "worker", "cli",
                                                  "__main__", "wsgi", "asgi")
            tests += bool(low.startswith("test_") or ".test." in low or ".spec." in low or low.endswith("_test.go"))
            kind = "py" if ext == ".py" else "js" if ext in JS_EXT else "go" if ext == ".go" else ""
            if kind and seen < 200:           # the imports of the first files are enough to tell what it uses
                seen += 1
                with contextlib.suppress(Exception):
                    with open(os.path.join(cur, fn), errors="replace") as fh:
                        head = fh.read(4000)
                    fr = os.path.relpath(os.path.join(cur, fn), root).replace(os.sep, "/")
                    for rx, k in IMPORT_RES[kind]:
                        for m in rx.findall(head):
                            for spec in ([m] if isinstance(m, str) else [x for x in m if x]):
                                for s in (spec.split(",") if k == "py" and not spec.startswith(".") else [spec]):
                                    if s.strip():
                                        imps.append((fr, s.strip(), k))
            if n >= 3000:
                break
        if n >= 3000:
            break
    text += " ".join(s.lower() for _, s, _ in imps)
    return n, text, entry, tests, imps


def compose_contexts(root):
    """Folders a docker-compose file builds a service from (`build: ./worker`, `context: ./services/core`)."""
    out = set()
    for f in sorted(x.name for x in Path(root).iterdir() if x.suffix in (".yml", ".yaml")):
        with contextlib.suppress(Exception):
            if not COMPOSE_YAML.search((Path(root) / f).read_text(errors="replace")[:20000]):
                continue
            for m in re.findall(r"^[ \t]*(?:build|context):[ \t]*['\"]?(?:\./)?([\w./-]+)", (Path(root) / f).read_text(),
                                re.M):
                m = m.rstrip("/")
                if m and m not in (".", "..") and not m.startswith("../"):
                    out.add(m)
    return out


def _root_app(root):
    """True when the repo root is itself one app (its own manifest with code dependencies), not a monorepo root: then
    a folder without its own manifest or Dockerfile is a folder of that app, not a component."""
    if any((root / f).exists() for f in ("pnpm-workspace.yaml", "lerna.json", "nx.json", "turbo.json", "go.work",
                                         "rush.json")):
        return False
    for f in ("Cargo.toml", "pyproject.toml"):
        with contextlib.suppress(Exception):
            if re.search(r"^\[(?:workspace|tool\.uv\.workspace)\]", (root / f).read_text(errors="replace"), re.M):
                return False
    if (root / "package.json").exists():
        with contextlib.suppress(Exception):
            pj = json.loads((root / "package.json").read_text())
            if not pj.get("workspaces") and (pj.get("dependencies") or pj.get("main") or pj.get("bin")):
                return True
    return any((root / m).exists() for m in MANIFESTS if m != "package.json")


def _started_dirs(root):
    """Top-level folders the root project starts on their own: named in a start-like package.json script, a Procfile
    line or a pyproject script (`worker = "worker.main:run"`)."""
    cmds = []
    with contextlib.suppress(Exception):
        sc = json.loads((root / "package.json").read_text()).get("scripts") or {}
        cmds += [v for k, v in sc.items() if isinstance(v, str) and not START_SKIP.search(k)]
    with contextlib.suppress(Exception):
        cmds += (root / "Procfile").read_text().splitlines()
    with contextlib.suppress(Exception):
        py = (root / "pyproject.toml").read_text()
        for blk in re.findall(r"^\[(?:project\.scripts|tool\.poetry\.scripts)\]\n((?:[^\[\n].*\n?)*)", py, re.M):
            cmds += [v.replace(".", "/") for v in re.findall(r"=\s*['\"]([\w.]+):", blk)]
    return {m for c in cmds for m in re.findall(r"(?:^|[\s'\"=(])(?:\./)?([\w.-]+)(?=$|[\s'\"/)])", c)
            if (root / m).is_dir()}


def _runs_alone(d):
    """A folder of code that is started by itself: a __main__.py, or a top-level file with `if __name__ ==
    "__main__"` or `package main`."""
    if (d / "__main__.py").exists():
        return True
    for p in sorted(d.iterdir()):
        if p.is_file() and p.suffix in (".py", ".go"):
            with contextlib.suppress(Exception):
                if re.search(r"__name__\s*==\s*['\"]__main__['\"]|^package main\b", p.read_text(errors="replace")[:20000],
                             re.M):
                    return True
    return False


def _ts_paths(root, rel):
    """The import aliases of a component (tsconfig/jsconfig `paths` and `baseUrl`): [(prefix, target path from root,
    star)] and the baseUrl folder from root (None when not set)."""
    out, base_dir = [], None
    for where in (rel, ""):
        for fn in ("tsconfig.json", "jsconfig.json"):
            p = root / where / fn
            if not p.is_file():
                continue
            with contextlib.suppress(Exception):
                raw = re.sub(r"//[^\n]*|/\*.*?\*/", "", p.read_text(errors="replace"), flags=re.S)
                co = json.loads(re.sub(r",(\s*[}\]])", r"\1", raw)).get("compilerOptions") or {}
                base = posixpath.normpath(posixpath.join(where or ".", co.get("baseUrl") or "."))
                if co.get("baseUrl") and base_dir is None:
                    base_dir = base
                for pat, tg in (co.get("paths") or {}).items():
                    if tg:
                        star = pat.endswith("*")
                        out.append((pat[:-1] if star else pat, posixpath.normpath(posixpath.join(base, tg[0])), star))
        if out or base_dir:
            break
    return out, base_dir


def _owner(path, rels):
    """The component (rel) that holds a path from the repo root, or None."""
    path = posixpath.normpath(path)
    return next((r for r in sorted(rels, key=len, reverse=True) if path == r or path.startswith(r + "/")), None)


def part_links(root, comps):
    """Which components import which: {rel: (sure, maybe)}, each a set of rels. Sure: the import leads to a file in
    the other component (a relative path, a tsconfig alias, its package name, its go module, or a top-level Python
    package). Maybe: only the name matches, or the import is dynamic (`import("...")`, `importlib.import_module`)."""
    rels = [r for r, _ in comps]
    names = {}                                # package names a component is imported by
    for r, _ in comps:
        d = root / r
        with contextlib.suppress(Exception):
            nm = json.loads((d / "package.json").read_text()).get("name")
            if nm:
                names[nm.lower()] = r
        for fn, rx in (("pyproject.toml", r"^name\s*=\s*['\"]([\w.-]+)"), ("go.mod", r"^module\s+(\S+)"),
                       ("Cargo.toml", r"^name\s*=\s*['\"]([\w-]+)")):
            with contextlib.suppress(Exception):
                m = re.search(rx, (d / fn).read_text(), re.M)
                if m:
                    names[m.group(1).lower().replace("-", "_") if fn != "go.mod" else m.group(1).lower()] = r
    out = {}
    for r, f in comps:
        sure, maybe = set(), set()
        aliases, base_dir = _ts_paths(root, r)
        for fr, spec, kind in f["imports"]:
            dyn, tgt, guess = kind.endswith("dyn"), None, None
            if kind.startswith("py"):
                if spec.startswith("."):
                    lvl = len(spec) - len(spec.lstrip("."))
                    base = posixpath.dirname(fr)
                    for _ in range(lvl - 1):
                        base = posixpath.dirname(base)
                    tgt = posixpath.join(base, spec.lstrip(".").replace(".", "/"))
                else:
                    first = spec.split(".")[0].lower()
                    here = posixpath.dirname(fr)
                    local = any((root / x / first).exists() or (root / x / (first + ".py")).exists()
                                for x in {here, r})
                    if not local and first in names:
                        tgt = names[first]
                    elif not local and (root / first).is_dir() and first in rels:
                        tgt = first
                    elif not local:
                        guess = next((x for x in rels if posixpath.basename(x).lower() == first), None)
            elif kind.startswith("js"):
                s = spec.lower()
                if spec.startswith("."):
                    tgt = posixpath.join(posixpath.dirname(fr), spec)
                elif (nm := next((n for n in sorted(names, key=len, reverse=True) if s == n or s.startswith(n + "/")),
                                 None)):
                    tgt = names[nm]
                else:
                    for pre, path, star in aliases:
                        if (star and spec.startswith(pre)) or (not star and spec == pre):
                            tgt = path.replace("*", spec[len(pre):]) if star else path
                            break
                    if tgt is None and base_dir and _owner(posixpath.join(base_dir, spec), rels) and (
                            root / base_dir / spec.split("/")[0]).exists():
                        tgt = posixpath.join(base_dir, spec)
                    if tgt is None and not re.match(r"[@~#]/", spec):
                        bare = re.sub(r"^@[\w.-]+/", "", s).split("/")[0]
                        guess = next((x for x in rels if posixpath.basename(x).lower() == bare), None)
            elif kind == "go":
                nm = next((n for n in sorted(names, key=len, reverse=True) if spec.lower() == n or
                           spec.lower().startswith(n + "/")), None)
                tgt = names[nm] if nm else None
            o = _owner(tgt, rels) if tgt else None
            if o and o != r:
                (maybe if dyn else sure).add(o)
            elif guess and guess != r:
                maybe.add(guess)
        out[r] = (sure, maybe - sure)
    return out


def _own_packages(root):
    """The names a repo (or folder) publishes its code under: package.json name, pyproject name, go.mod module."""
    root, out = Path(root), set()
    with contextlib.suppress(Exception):
        n = json.loads((root / "package.json").read_text()).get("name")
        if n:
            out.add(n)
    with contextlib.suppress(Exception):
        m = re.search(r"(?ms)^\[project\].*?^name\s*=\s*[\"']([^\"']+)", (root / "pyproject.toml").read_text())
        if m:
            out |= {m.group(1), m.group(1).replace("-", "_")}
    with contextlib.suppress(Exception):
        m = re.search(r"^module\s+(\S+)", (root / "go.mod").read_text(), re.M)
        if m:
            out.add(m.group(1))
    return out


def _imports_pkg(spec, kind, names):
    sep = "." if kind == "py" else "/"
    return any(spec == n or spec.startswith(n + sep) for n in names)


def repo_parts(root, hidden=None):
    """The repo's components: [(name, rel, facts)]. A folder is one when it has its own manifest, or code and either a
    Dockerfile, a docker-compose service built from it, or at least PART_MIN_FILES code files. When the root is
    itself one app (its own manifest), its folders (src/, lib/ ...) are that app, not components: such a folder
    counts only when it is started by itself or is code that two components import. A folder of tests only, code that
    imports this repo's own package (examples), and loose files nothing imports are not components (6.52.1: from the
    code, never from folder names). A folder with no code of its own but components inside is looked into, up to
    three levels down."""
    root = Path(root)
    ctx, one_app = compose_contexts(root), _root_app(root)
    started = _started_dirs(root) if one_app else set()

    def judge(d, rel):
        if walk_skip(root, rel):
            return None
        n, text, entry, tests, imps = _part_facts(d, root)
        manifest = any((d / m).exists() for m in MANIFESTS)
        if not n and not manifest:            # no code and nothing that builds: data, config or docs
            return None
        docker = any(is_dockerfile(x) for x in d.iterdir()) or rel in ctx
        if not (manifest or docker or n >= PART_MIN_FILES):
            return None
        alone = manifest or docker or (one_app and "/" not in rel and (rel in started or _runs_alone(d)))
        return {"files": n, "text": text, "entry": entry, "tests": tests, "manifest": manifest, "docker": docker,
                "imports": imps, "alone": alone}

    def own_code(d):
        return any(p.suffix in CODE_EXT for p in d.iterdir() if p.is_file())

    def kids_of(d, rel, depth):
        out = []
        if walk_skip(root, rel):
            return out
        for c in sorted((x for x in d.iterdir() if x.is_dir()), key=lambda x: x.name):
            g = judge(c, f"{rel}/{c.name}")
            if g and (g["manifest"] or g["docker"]):
                out.append((c.name, f"{rel}/{c.name}", g))
            elif depth > 1 and not walk_skip(root, f"{rel}/{c.name}") and not own_code(c):
                out += kids_of(c, f"{rel}/{c.name}", depth - 1)
        return out

    out = []
    for d in sorted((x for x in root.iterdir() if x.is_dir()), key=lambda x: x.name) if root.is_dir() else []:
        f = judge(d, d.name)
        kids = [] if (f and (f["manifest"] or f["docker"] or own_code(d))) else kids_of(d, d.name, 3)
        if len(kids) >= 2 or (kids and not f):
            out += kids
        elif f:
            out.append((d.name, d.name, f))
    links = part_links(root, [(r, f) for _, r, f in out])
    # 6.52.1, from the code, never from folder names: a folder of tests only is the tests area; code that imports this
    # repo's own package is an example of using it; loose files (no manifest or Dockerfile, no entry point, imported by
    # nothing) are helpers: none of them is a component
    used = {t for r in links for t in links[r][0] | links[r][1]}
    own = _own_packages(root)

    def helper(r, f):
        if f["files"] and f["tests"] >= f["files"] and not f["docker"]:
            return True
        if own and not f["docker"] and not (own & _own_packages(root / r)) and \
                any(_imports_pkg(s_, k, own) for _, s_, k in f["imports"]):
            return True
        return not (f["manifest"] or f["docker"]) and not f["entry"] and r not in used and not f["alone"]
    out = [x for x in out if not helper(x[1], x[2])]
    if one_app:                               # the root app's own folders: only ones run alone, or shared by two
        alone = {r for _, r, f in out if f["alone"]}
        out = [x for x in out if x[1] in alone or len({r for r in alone if x[1] in links[r][0]}) >= 2]
    out_all = out
    if len(out) > PART_MAX:                   # deployed ones, then the biggest; the developer can add the rest by hand
        keep = {r for _, r, _ in sorted(out, key=lambda x: (not x[2]["docker"], -x[2]["files"]))[:PART_MAX]}
        out = [x for x in out if x[1] in keep]
        if hidden is not None:                # 6.52.1: said, never dropped quietly
            hidden += [r for _, r, _ in out_all if r not in keep]
    names = [n.lower() for n, _, _ in out]
    final = {r: re.sub(r"[^a-z0-9_-]+", "-", (r.replace("/", "-") if names.count(n.lower()) > 1 else n).lower())
             for n, r, _ in out}
    for _, r, f in out:                       # how the components use each other, sure or only a guess
        sure, maybe = links[r]
        f["uses"] = sorted(final[x] for x in sure if x in final)
        f["maybe_uses"] = sorted(final[x] for x in maybe if x in final)
        f["used_by"] = sorted(final[x] for x in final if x != r and r in links[x][0])
        f["maybe_used_by"] = sorted(final[x] for x in final if x != r and r in links[x][1])
    return [(final[r], r, f) for _, r, f in out]


def part_does(name, facts, stack):
    """What a component does, in words, from what it imports ([] when nothing tells). A link found only
    by name or by a dynamic import says "maybe"."""
    out = []
    for deps, does in PART_ROLES:
        if does == "HTTP API" and API_STACKS & set(stack):
            continue                          # the stack already says it
        if re.search(deps, facts["text"]):       # 6.52.1: from what it imports only, never its folder name
            out.append(does)
    if not out and facts.get("used_by") and not (facts["entry"] or facts["docker"] or UI_STACKS & set(stack)):
        out.append("shared code")
    out = out[:2]
    lst = lambda xs: ", ".join(xs[:3]) + (" ..." if len(xs) > 3 else "")
    for key, say in (("used_by", "used by "), ("maybe_used_by", "maybe used by "), ("uses", "uses "),
                     ("maybe_uses", "maybe uses ")):
        if facts.get(key):
            out.append(say + lst(facts[key]))
    return out


# 6.52.1: the layers of one app, found from what its files do (never from folder names): HTTP routes, UI components,
# an MCP server. Offered as profiles when the repo is one app (repo_parts finds no two components).
LAYER_CODE = (
    ("api", "HTTP routes", 2, re.compile(
        r"export\s+(async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE)\b|export\s+const\s+(GET|POST|PUT|PATCH|DELETE)\s*="
        r"|\b(express\.)?Router\(\)|\b\w+\.(get|post|put|patch|delete)\(\s*['\"`]/"
        r"|\bAPIRouter\(|@\w+\.(get|post|put|patch|delete|route)\(\s*['\"]/|\bBlueprint\(|new Hono\("
        r"|export\s+default\s+(async\s+)?function\s+\w*\(\s*req\s*,\s*res\b")),
    ("mcp", "MCP server", 1, re.compile(r"@modelcontextprotocol/sdk|^\s*from\s+(fastmcp|mcp(\.\w+)*)\s+import|"
                                        r"^\s*import\s+(fastmcp|mcp)\b|\bMcpServer\(|\bFastMCP\(", re.M)),
    ("ui", "UI components", 5, re.compile(r"<[A-Z][\w.]*[\s/>]|<(div|span|section|button|form|main|ul|p)[\s>]|className=")),
)


def app_layers(root):
    """[(name, owns, why)] of the layers in a one-app repo, from its code files (at most 3000 read, 5 folders deep).
    A file belongs to the first layer its code shows (an MCP server before API routes before UI); test files don't
    count. A layer owns the folders its files share: the common folder of all of them, else one per top folder."""
    root, hits, read = Path(root), {k: [] for k, _, _, _ in LAYER_CODE}, 0
    for cur, dirs, files in os.walk(root):
        rel = os.path.relpath(cur, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel
        dirs[:] = sorted(d for d in dirs if not walk_skip(root, f"{rel}/{d}" if rel else d)) if rel.count("/") < 5 else []
        for fn in sorted(files):
            ext = os.path.splitext(fn)[1]
            if ext not in CODE_EXT | {".vue", ".svelte"} or re.search(r"(\.|_)(test|spec|cy|e2e|stories)\.\w+$|^test_",
                                                                       fn) or read >= 3000:
                continue
            read += 1
            if ext in (".vue", ".svelte"):
                hits["ui"].append(rel)
                continue
            try:
                with open(os.path.join(cur, fn), errors="replace") as fh:
                    text = fh.read(8000)
            except OSError:
                continue
            for k, _, _, rx in LAYER_CODE:
                if k == "ui" and ext not in (".tsx", ".jsx", ".js"):
                    continue
                if rx.search(text):
                    hits[k].append(rel)
                    break
    out = []
    for k, what, least, _ in LAYER_CODE:
        dirs_ = hits[k]
        if len(dirs_) < least:
            continue
        common = posixpath.commonpath(dirs_) if all(dirs_) else ""
        if common:
            owns = [common + "/"]
        else:
            tops = sorted({d.split("/")[0] for d in dirs_ if d})
            owns = [posixpath.commonpath([d for d in dirs_ if d.split("/")[0] == t]) + "/" for t in tops][:4]
            if not owns:
                continue
        out.append((k, owns, f"{what} ({len(dirs_)} files)"))
    return out


def part_check(root, rel, facts, pm=None):
    """The test command of one component, from its own manifest; else, when it has tests of its own, the repo's
    runner pointed at its folder (`pytest core`, `go test ./core/...`). "" when orch can't tell."""
    root = Path(root)
    stk, cmds, apm = stack_of(root / rel)
    test = next((c for c in cmds if c.split()[-1] == "test" or c in ("pytest", "go test ./...", "cargo test")), "")
    if test and apm == "npm" and pm and pm != "npm" and not (root / rel / "package-lock.json").exists():
        test = test.replace("npm", pm, 1)
    if test:
        return f"cd {shlex.quote(rel)} && {test}"
    rcmds = stack_of(root)[1]
    if "go test ./..." in rcmds and any((root / rel).rglob("*_test.go")):
        return f"go test ./{rel}/..."
    if facts.get("tests") and ("pytest" in rcmds or "pytest" in facts.get("text", "")):
        return f"pytest {shlex.quote(rel)}"
    return ""


def profile_suggestions(root, pm=None, hidden=None):
    """Profiles worth offering for this repo, from its real folders, manifests and files (no AI, no fixed list):
    [{name, owns, check, why}]. Parts of the repo (apps/*, services/*, or frontend/ + backend/ ...) only when there
    are two or more (one app needs no split); a database, tests and infra profile whenever the code has them (6.52.1:
    found from the files, see code_areas). The `reviewer` and `all` profiles are always offered. `hidden` gets the
    parts left out over PART_MAX."""
    root = Path(root)
    pm = pm or next((m for f, m in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"),
                                     ("bun.lock", "bun")) if (root / f).exists()), None)
    parts = repo_parts(root, hidden=hidden)
    apps = [(n, r) for n, r, _ in parts]
    out = []
    if len(apps) >= 2:
        for name, rel, facts in parts:
            stk = stack_of(root / rel)[0]
            out.append({"name": name, "owns": [rel + "/"], "check": part_check(root, rel, facts, pm), "part": True,
                        "why": ", ".join(stk[:3] + part_does(name, facts, stk)) or "a part of the repo",
                        **({"rules": [PLAYWRIGHT_RULE, PREVIEW_RULE]} if UI_STACKS & set(stk) else {})})
    if len(apps) < 2:                         # one app: its layers, from what its files do (6.52.1)
        taken = {n for n, _, _ in parts}
        for k, owns, why in app_layers(root):
            name = k if k not in taken else f"{k}-layer"
            out.append({"name": name, "owns": owns, "check": "", "why": why, "layer": True,
                        **({"rules": [PREVIEW_RULE]} if k == "ui" else {})})
    areas = code_areas(root, [r for _, r in apps] if len(apps) >= 2 else ())
    if areas["db"]:
        out.append({"name": "database", "owns": areas["db"], "check": "",
                    "why": "migrations in " + ", ".join(x.rstrip("/") for x in areas["db"])})
    if areas["e2e"]:
        out.append({"name": "tests", "owns": areas["e2e"], "check": "", "why": "end-to-end tests"})
    if areas["infra"]:
        out.append({"name": "infra", "owns": areas["infra"], "check": "", "why": "CI and deployment files"})
    out.append({"name": "reviewer", "owns": [], "check": "", "why": "goes into every review"})
    one_ui = len(apps) < 2 and bool(UI_STACKS & set(stack_of(root)[0]))   # one UI app: its Playwright line goes in `all`
    keys = paid_keys(root, ["", *(rel for _, rel in apps)])
    out.append({"name": "all", "owns": [], "check": "", "why": "goes into every coder task: tests never spend money",
                "rules": list(NO_COST_RULES) + ([PLAYWRIGHT_RULE] if one_ui else []), "hide_keys": keys})
    return out


def part_only_lines(root, sugg):
    """AGENTS.md / CLAUDE.md lines that name exactly one suggested part's folder: [(profile, file, line)]. Only a
    suggestion to move them into that profile; orch never edits those files."""
    parts = {s["name"]: [o.rstrip("/*") for o in s["owns"] if o.endswith("/")] for s in sugg
             if s["name"] not in ("reviewer", "all")}
    out = []
    for f in ("AGENTS.md", "CLAUDE.md"):
        try:
            lines = (Path(root) / f).read_text(errors="replace").splitlines() if (Path(root) / f).is_file() else []
        except OSError:
            lines = []
        for l in lines:
            if l.lstrip().startswith("#") or len(l.strip()) < 12:
                continue
            hit = [n for n, os_ in parts.items() if any(re.search(r"(?<![\w/.-])" + re.escape(o) + r"(?![\w-])", l)
                                                       for o in os_)]
            if len(hit) == 1:
                out.append((hit[0], f, l.strip()[:160]))
    return out[:8]


def onboard_report_lines(r):
    out = [f"Stack: {', '.join(r['stack']) or 'nothing found in the manifests'}",
           f"Commands: {', '.join(r['commands']) or 'none found'}",
           f"Rule files: {', '.join(r['rules']) or 'none'}",
           f"Project skills: {len(r['skills'])}" + (f" ({', '.join(sorted({s['path'].rsplit('/', 1)[0] for s in r['skills']}))})"
                                                   if r["skills"] else "")]
    if r.get("not_in_team"):
        out.append(f"Agents in this team: {', '.join(r['team'])} (only these are checked and named; installed but not "
                   f"in this team, left out: {', '.join(r['not_in_team'])}; `orch onboard --all` checks them too)")
    for k, a in r["agents"].items():
        out.append(f"  {k} reads {', '.join(a['reads']) or 'no project folder (not known)'}: sees {a['sees']}"
                   + (f", TWICE: {', '.join(a['twice'])}" if a["twice"] else ""))
    out.append("Gaps:" if r["gaps"] else "Gaps: none")
    out += [f"  - {g['say']}" for g in r["gaps"]]
    if r.get("profiles"):
        out.append("Profiles you could add (.orchestrate/profiles.md, only on this machine; " +
                   ("profiles.md exists" if r.get("profiles_file") else "none yet") + "):")
        out += [f"  - {p['name']}: " + (", ".join(f"`{o}`" if " " in o else o for o in p["owns"]) + "; "
                                         if p["owns"] else "") + p["why"]
                + (f"; check `{p['check']}`" if p["check"] else "")
                + (f"\n      Skills that fit (their SKILL.md names its folder or stack): {', '.join(p['skills_fit'])}"
                   if p.get("skills_fit") else "")
                + ("\n      Rules:" + "".join(f"\n      - {x}" for x in p["rules"]) if p.get("rules") else "")
                + (f"\n      Hide keys: {', '.join(p['hide_keys'])}" if p.get("hide_keys") else "") for p in r["profiles"]]
    if r.get("profiles_have"):
        out.append(f"Profiles you have: {', '.join(r['profiles_have'])} (not offered again)")
    if r.get("part_lines"):
        out.append("AGENTS.md / CLAUDE.md lines about one part only (suggest moving each to that profile; orch never "
                   "edits these files):")
        out += [f"  - {n} ({f}): {l}" for n, f, l in r["part_lines"]]
    out.append(f"Set up before: {r['state']}" + (f" ({r['when']})" if r.get("when") else ""))
    return out


def onboard_plan_note(cwd=None):
    """What `orch lead plan` prints about project setup before the playbook: the ONBOARD step when the project needs
    it, the project's skills for `Skills:` lines, or nothing. Never stops the plan."""
    if os.environ.get("ORCH_ONBOARD") == "0":
        return ""
    try:
        root = onboard_root(cwd)
        ws = find_workspace(Path.cwd())
        if ws is not None:                    # 6.52.1: a workspace checks each of its repos
            return onboard_ws_note(ws)
        if root is None:
            return ""
        r = onboard_scan(root)
    except Exception as e:                    # a problem here never stops the plan
        return f"NOTE project setup check failed ({e}); planning goes on without it.\n\n"
    out = []
    if r["decide"] in ("full", "gaps"):
        why = ("this project has no skills for its agents yet" if r["decide"] == "full"
               else ("new since the last project setup: " if r["state"] in ("done", "skipped") else
                     "this project was never checked for its agents: ") + "; ".join(r["new_gaps"]))
        out += [f"PROJECT SETUP: {why}.",
                "  Do this right after step 1 (preflight), before step 2: run `orch lead onboard` and follow it. It asks the developer in one "
                "list and writes nothing without their tick; the developer can say skip.",
                "  Then come back here and plan the feature request as usual, in the same turn."]
    if r["skills"]:
        names = ", ".join(s["name"] for s in r["skills"][:40]) + (" ..." if len(r["skills"]) > 40 else "")
        out.append(f"PROJECT SKILLS ({len(r['skills'])}, `orch onboard skills` shows what each is for): {names}")
        if r["clash"]:
            out.append(f"  Never give a milestone these (orch does their job in a run): {', '.join(r['clash'])}")
    return ("\n".join(out) + "\n\n") if out else ""


def onboard_ws_note(ws):
    """onboard_plan_note for a workspace: one PROJECT SETUP line per repo that needs it ("" when none does)."""
    try:
        cfg, _ = parse_plan((Path(ws) / ".orchestrate" / "plan.md").read_text())
        repos = ws_plan_repos(ws, cfg)
    except Exception:
        return ""
    out = []
    for name, path in sorted(repos.items()):
        with contextlib.suppress(Exception):
            wsp = {n: x for n, x in existing_profiles(ws).items() if x.get("repo", "").lower() in ("", name)}
            r = onboard_scan(Path(path), extra_profiles=wsp)
            if r["decide"] in ("full", "gaps"):
                out.append(f"  {name}: " + ("no skills for its agents yet" if r["decide"] == "full"
                                             else "; ".join(r["new_gaps"])))
    if not out:
        return ""
    return ("PROJECT SETUP (repos of this workspace):\n" + "\n".join(out) + "\n  Right after step 1 (preflight): in "
            "each repo named, `cd <repo> && orch lead onboard` and follow it (the developer can say skip). Then plan "
            "here as usual.\n\n")


def profiles_plan_note():
    """What `orch lead plan` prints about the project's agent profiles, or "" when it has no profiles file."""
    try:
        ws = find_workspace(Path.cwd())
        root = ws or onboard_root()           # `orch lead` runs before ROOT is set
        p = (root / ".orchestrate" / PROFILES_FILE) if root else None
        p = p if p and p.is_file() else None
        if p:
            hide_orch_dir(root)               # a profiles file written by hand: never committed
        profs = parse_profiles(p.read_text(errors="replace")) if p else {}
    except Exception:                         # a problem here never stops the plan
        return ""
    coders = [x for n, x in profs.items() if n not in ("reviewer", "all")]
    if not coders and "reviewer" not in profs and "all" not in profs:
        return ""
    out = ["AGENT PROFILES (.orchestrate/profiles.md): " + (", ".join(
        x["name"] + (f" ({', '.join(x['owns'][:3])})" if x["owns"] else "") for x in coders) or "none for coders")
        + ("; `reviewer` goes into every review by itself" if "reviewer" in profs else "")
        + ("; `all` goes into every coder task by itself" if "all" in profs else "") + "."]
    if coders:
        out.append("  Give a milestone that fits one `Profile: <name>`: it brings that part's Role, Skills, Check and "
                   "house rules to the coder, so leave those lines out unless this milestone needs other ones (its "
                   "own line wins). No line or `Profile: none` = no profile.")
    return "\n".join(out) + "\n\n"


def exclude_file(root):
    return Path(git_common_dir(root)) / "info" / "exclude"


def exclude_add(root, rels):
    """Hide paths from git on this machine only: .git/info/exclude (the repo's .gitignore is never touched)."""
    ex = exclude_file(root)
    ex.parent.mkdir(parents=True, exist_ok=True)
    lines = ex.read_text().splitlines() if ex.exists() else []
    added = []
    for rel in rels:
        pat = "/" + rel.strip("/")
        if pat not in lines:
            if "# orch onboard: only on this machine" not in lines:
                lines.append("# orch onboard: only on this machine")
            lines.append(pat)
            added.append(pat)
    ex.write_text("\n".join(lines) + "\n")
    return added


def take_marked_block(root, rel):
    """A tracked file the lead added an orch-onboard block to: take the block out (the file is as git has it again)
    and return its text, so it reaches the coders through the notes file instead of a quiet change to a tracked file."""
    p = Path(root) / rel
    text = p.read_text(errors="replace") if p.is_file() else ""
    a, b = ONBOARD_MARK
    i, j = text.find(a), text.find(b)
    if i < 0 or j < i:
        return None
    block = text[i + len(a):j].strip()
    git("checkout", "-q", "--", rel, cwd=root)
    return block


def onboard_links(root, d):
    return [x for x in d.get("files", []) if x.get("type") == "link"]


def cmd_onboard(args):
    """orch onboard [scan] [--json] [--all] | skills [--json] | check | link <folder> <to> | done --mode local|shared [paths]
    | skip | status."""
    args = list(args)
    root = onboard_root() or die("not inside a git repository")
    sub = args[0] if args and not args[0].startswith("-") else "scan"
    rest = args[1:] if args and not args[0].startswith("-") else args
    reg = registry(required=False) or {}
    if sub == "scan":
        hide_orch_dir(root)                    # it suggests profiles: .orchestrate/profiles.md is never committed
        r = onboard_scan(root, reg, everyone="--all" in rest)
        if "--json" in rest:
            print(json.dumps(r, indent=2))
            return
        print("\n".join(onboard_report_lines(r)))
        print({"full": "NEEDED this project has no skills for its agents: `orch lead onboard` sets it up",
               "gaps": "NEEDED some things are missing: `orch lead onboard` offers them",
               "quiet": "OK nothing to set up now"}[r["decide"]])
        return
    if sub == "skills":
        skills = project_skills(root, reg)
        clashes = clash_skills(skills)
        cards = skill_cards(root, reg, skills)   # what each SKILL.md covers, read from its body (6.52.0)
        if "--json" in rest:
            print(json.dumps([{**{k: s[k] for k in ("name", "description", "path")}, "clash": s["name"] in clashes,
                               **({"covers": cards[s["name"]]} if cards.get(s["name"]) else {})}
                              for s in skills], indent=2))
            return
        if not skills:
            print("no project skills (`orch lead onboard` can write some)")
        for s in skills:
            c = cards.get(s["name"])
            cov = ", ".join(c["heads"][1:] if len(c["heads"]) > 1 else c["heads"]) if c else ""
            print(f"{s['name']} ({s['path']}){' [clashes with orch in a run]' if s['name'] in clashes else ''}"
                  f"{' [empty]' if c and c['empty'] else ' [general]' if c and c['general'] else ''}: {s['description'][:160]}"
                  + (f" (covers: {cov[:70]})" if cov else ""))
        if any(c and c["empty"] for c in cards.values()):
            print(f"[empty]: its SKILL.md has under {SKILL_MIN_WORDS} words, so a coder gets nothing from it: never "
                  "matched; fill it in, or don't give it to a milestone")
        if any(c and c["general"] and not c["empty"] for c in cards.values()):
            print("[general]: names no path, file type or library, so orch can't match it: decide on it for every "
                  "milestone it fits")
        return
    if sub == "check":
        r = onboard_scan(root, reg)
        bad = False
        for k, a in r["agents"].items():
            if a["twice"]:
                bad = True
                print(f"TWICE {k} sees {', '.join(a['twice'])} twice (in two folders it reads)")
            else:
                print(f"OK {k} sees {a['sees']} project skill(s), each once")
        sys.exit(1 if bad else 0)
    if sub == "link":
        if len(rest) < 2:
            die("usage: orch onboard link <folder> <to-folder>   e.g. orch onboard link .agents/skills .agent/skills")
        link, to = rest[0].strip("/"), rest[1].strip("/")
        lp, tp = root / link, root / to
        if not tp.is_dir():
            die(f"{to} is not a folder in this repo")
        if lp.exists() or lp.is_symlink():
            die(f"{link} already exists: orch never replaces a folder (put the skills in one of them by hand)")
        lp.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(os.path.relpath(tp, lp.parent), lp)
        twice = {k: a["twice"] for k, a in onboard_scan(root, reg, everyone=True)["agents"].items() if a["twice"]}
        if twice:
            lp.unlink()
            die("not linked: then " + "; ".join(f"{k} would see {', '.join(n)} twice" for k, n in twice.items()))
        d = onboard_state(root)
        d.setdefault("files", []).append({"path": link, "type": "link", "to": to})
        onboard_save(root, d)
        print(f"LINKED {link} -> {to} (one copy of the skills; no file copied)")
        return
    if sub == "skip":
        d = onboard_state(root)
        d.update({"status": "skipped", "when": time.strftime("%Y-%m-%d"), "seen": gap_keys(onboard_scan(root, reg))})
        onboard_save(root, d)
        print("SKIPPED project setup: orch won't ask about these again here; only something new in the code brings it "
              "back (`orch lead onboard` sets it up by hand)")
        return
    if sub == "status":
        d = onboard_state(root)
        print(f"{d.get('status') or 'never'}" + (f" {d.get('when')}" if d.get("when") else "")
              + (f", mode {d['mode']}" if d.get("mode") else ""))
        for x in d.get("files", []):
            print(f"  {x['path']}" + (f" -> {x['to']}" if x.get("type") == "link" else ""))
        return
    if sub == "done":
        cmd_onboard_done(root, rest)
        return
    die("usage: orch onboard [scan|skills|check|link <folder> <to>|done --mode local|shared <paths>|skip|status]")


def cmd_onboard_done(root, args):
    """Record what onboarding wrote. local: hide each new path with .git/info/exclude. shared: commit them on their own
    branch (the working folder and the current branch stay as they are), push it and open a PR. Either way a tracked
    file's orch-onboard block moves to .orchestrate/onboard-notes.md for this run's coders."""
    args = list(args)
    mode = None
    if "--mode" in args:
        i = args.index("--mode")
        mode = args[i + 1] if i + 1 < len(args) else None
        del args[i:i + 2]
    no_push = "--no-push" in args
    no_clash = "--no-clash-note" in args
    paths = [a.strip("/") for a in args if not a.startswith("--")]
    if mode not in ("local", "shared"):
        die("usage: orch onboard done --mode local|shared [--no-push] [--no-clash-note] <path>...")
    orchd = (root / ".orchestrate").resolve()
    own = [p for p in paths if (root / p).resolve() == orchd or orchd in (root / p).resolve().parents]
    if own:                                   # profiles.md and the rest of .orchestrate/ stay on this machine
        die(f"{', '.join(own)}: .orchestrate/ is orch's own folder (profiles.md included) and stays on this machine "
            f"— never committed, never pushed. Leave it out of `orch onboard done`")
    d = onboard_state(root)
    links = [x["path"] for x in onboard_links(root, d)]
    missing = [p for p in paths if not (root / p).exists() and not (root / p).is_symlink()]
    if missing:
        die(f"not found: {', '.join(missing)}")
    notes, new, changed, marked = [], [], [], []
    for p in paths:
        if (root / p).is_file() and is_tracked(root, p):
            text = (root / p).read_text(errors="replace")
            if ONBOARD_MARK[0] in text and ONBOARD_MARK[1] in text:
                marked.append(p)
            elif mode == "local":
                die(f"{p} is tracked by git and has no {ONBOARD_MARK[0]} block: orch never changes a tracked file "
                    f"quietly. Put the lines between {ONBOARD_MARK[0]} and {ONBOARD_MARK[1]}.")
            changed.append(p)
        elif p not in links:
            new.append(p)
    if mode == "local":
        for p in marked:
            notes.append((p, take_marked_block(root, p)))
    pr = None
    if mode == "local":
        exclude_add(root, new + links)
    else:
        pr = onboard_commit(root, new + changed + links, no_push)
        for p in changed:                    # committed on the branch; here the file is as git has it again
            block = take_marked_block(root, p) if p in marked else None
            if block:
                notes.append((p, block))
            else:
                git("checkout", "-q", "--", p, cwd=root)
        exclude_add(root, new + links)       # until the PR merges, this run's coders still get them
    if notes:
        np = root / ".orchestrate" / ONBOARD_NOTES
        np.write_text("".join(f"From orch onboard (for {p}):\n{b}\n\n" for p, b in notes))
    d.update({"status": "done", "when": time.strftime("%Y-%m-%d"), "mode": mode, "clash_note": not no_clash,
              "files": [x for x in d.get("files", []) if x.get("type") == "link"]
              + [{"path": p, "type": "file"} for p in new]})
    if pr:
        d["branch"] = pr["branch"]
    with contextlib.suppress(Exception):      # what is still open now was offered and not ticked: not asked again
        d["seen"] = gap_keys(onboard_scan(root, registry(required=False) or {}))
    onboard_save(root, d)
    print(f"DONE project setup ({'only on this machine' if mode == 'local' else 'shared with the repo'}): "
          f"{len(new)} new, {len(links)} link(s)" + (f", notes for {', '.join(p for p, _ in notes)}" if notes else ""))
    if mode == "local":
        print("  hidden from git on this machine only (.git/info/exclude); the repo's .gitignore is unchanged")
    print("  every coder's folder gets them when its milestone starts")


def onboard_commit(root, rels, no_push):
    """Commit `rels` (as they are in the working folder) on top of HEAD into branch orch/onboard, without switching
    branch or touching the index: a separate index file. Push it and open a PR when there is an origin."""
    head = git("rev-parse", "HEAD", cwd=root).stdout.strip()
    base = git("rev-parse", "--abbrev-ref", "HEAD", cwd=root).stdout.strip()
    branch, n = ONBOARD_BRANCH, 1
    while git("rev-parse", "-q", "--verify", f"refs/heads/{branch}", cwd=root, check=False).returncode == 0:
        n += 1
        branch = f"{ONBOARD_BRANCH}-{n}"
    fd, idx = tempfile.mkstemp(prefix="orch-onboard-index-")
    os.close(fd)
    env = {**os.environ, "GIT_INDEX_FILE": idx}
    try:
        subprocess.run(["git", "read-tree", head], cwd=root, env=env, check=True, capture_output=True)
        subprocess.run(["git", "add", "-f", "--", *rels], cwd=root, env=env, check=True, capture_output=True)
        tree = subprocess.run(["git", "write-tree"], cwd=root, env=env, check=True, capture_output=True,
                              text=True).stdout.strip()
    finally:
        with contextlib.suppress(OSError):
            os.unlink(idx)
    msg = "chore: set up agent rules and skills (orch onboard)"
    commit = git("commit-tree", tree, "-p", head, "-m", msg, cwd=root).stdout.strip()
    git("update-ref", f"refs/heads/{branch}", commit, cwd=root)
    print(f"COMMITTED {len(rels)} path(s) on branch {branch} (your branch {base} and folder are unchanged)")
    if no_push:
        print(f"NOT PUSHED (--no-push): push {branch} and open a PR into {base} when ready")
        return {"branch": branch}
    remote = git("remote", "get-url", "origin", cwd=root, check=False)
    if remote.returncode != 0:
        print(f"NO REMOTE: no `origin` remote — merge {branch} into {base} yourself")
        return {"branch": branch}
    r = git("push", "-q", "-u", "origin", branch, cwd=root, check=False)
    if r.returncode != 0:
        print(f"NOTE push failed: {(r.stdout + r.stderr).strip()} — push {branch} yourself")
        return {"branch": branch}
    print(f"PUSHED {branch} to origin")
    compare = github_compare_url(remote.stdout.strip(), base, branch)
    if compare and shutil.which("gh"):
        body = ("Agent rules and skills for this repo, set up by `orch onboard`. Nothing in the app changes.\n\n"
                + "".join(f"- `{p}`\n" for p in rels))
        try:
            g = subprocess.run(["gh", "pr", "create", "--base", base, "--head", branch, "--title", msg, "--body", body],
                               cwd=root, text=True, capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            g = subprocess.CompletedProcess([], 1, "", str(e))
        if g.returncode == 0:
            print(f"PR {g.stdout.strip().splitlines()[-1] if g.stdout.strip() else 'created'}")
            return {"branch": branch}
        print(f"NOTE gh pr create failed: {(g.stdout + g.stderr).strip()}")
    print(f"OPEN A PR from {branch} into {base}" + (f": {compare}" if compare else ""))
    return {"branch": branch}


def onboard_overlay(dest):
    """Put what onboarding kept on this machine into a coder's folder: a link to each new file or skill (git can't
    carry them, they are hidden from it), and the same folder links. Paths that already exist there are left alone."""
    if ROOT is None or Path(dest).resolve() == Path(ROOT).resolve():
        return []
    d = onboard_state(ROOT)
    if d.get("status") != "done":
        return []
    made = []
    for x in d.get("files", []):
        rel = x["path"]
        dst = Path(dest) / rel
        if dst.exists() or dst.is_symlink():
            continue
        if x.get("type") == "link":
            target = os.readlink(ROOT / rel) if (ROOT / rel).is_symlink() else None
            if not target:
                continue
        else:
            src = ROOT / rel
            if not src.exists():
                continue
            target = str(src)
        with contextlib.suppress(OSError):
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, dst)
            made.append(rel)
    return made


def skills_field(section):
    """A milestone's `Skills:` line -> (names, declined, given). `Skills: a, b (not c: why)` -> ([a, b], {c}, True):
    a skill the lead left out on purpose is written `(not <name>: <why>)`; `Skills: none` -> ([], set(), True);
    no line -> ([], set(), False). Any other `( ... )` is a comment."""
    _, tasks = parse_plan(section)
    vals = tasks[0]["fields"].get("skills", []) if tasks else []
    if not vals:
        return [], set(), False
    raw, declined = " ".join(vals), set()
    for m in re.finditer(r"\(\s*not\s+([^):]+)(?::[^)]*)?\)", raw, re.I):
        declined |= {w.strip(" `*-") for w in re.split(r"[,;]|\band\b", m.group(1)) if w.strip(" `*-")}
    names = [w.strip(" `*-") for w in re.split(r"[,;]", re.sub(r"\([^)]*\)", " ", raw))]
    return [w for w in names if w and w.lower() not in ("none", "n/a")], declined, True


def plan_skills(section):
    """The skill names a milestone's `Skills:` line gives (`Skills: supabase-changes, test-driven-development`)."""
    return skills_field(section)[0]


# ---------------------------------------------------------------- skills per milestone (6.52.0)
# orch reads each skill's SKILL.md BODY, not only its name, into a "skill card": the repo paths, file types,
# libraries and tools it names, and its headings. `orch sync` compares every milestone with every card. A strong match
# (the milestone's Likely files under a path the skill names, or two kinds of signal) is added by itself when the
# plan left the choice to orch (no `Skills:` line); every match the plan left out is shown to the lead, who opens that
# SKILL.md and decides. A skill that names nothing concrete (accessibility, security) is `general`: orch can't match
# it, so `orch onboard skills` marks it and the lead decides on it for each milestone.
SKILL_TERMS_EXTRA = ("GraphQL", "OpenAPI", "gRPC", "WebSocket", "Docker", "Kubernetes", "Helm", "Terraform",
                     "PostgreSQL", "Postgres", "MySQL", "SQLite", "Redis", "Kafka", "RabbitMQ", "Celery", "Alembic",
                     "SQLAlchemy", "Pydantic", "Redux", "Zustand", "Vite", "Webpack", "Storybook", "ESLint",
                     "Prettier", "Sass", "GitHub Actions", "Recharts", "Chart.js", "shadcn", "Radix", "Material UI",
                     "Chakra", "dbt", "Airflow", "pandas")
SKILL_EXTS = ("tsx", "jsx", "ts", "js", "mjs", "py", "go", "rs", "sql", "css", "scss", "vue", "svelte", "rb", "php",
              "java", "kt", "swift", "dart", "html", "tf", "proto", "graphql")
SKILL_HEAD_SKIP = {"using", "about", "these", "their", "there", "which", "should", "would", "every", "other", "where",
                   "rule", "note", "guide", "overview", "example", "before", "after", "step", "workflow", "checklist",
                   "general", "skill", "project", "when", "what", "with", "from", "that", "this", "your", "into",
                   "always", "never", "instruction", "reference", "summary", "introduction", "purpose", "usage",
                   "the", "and", "for", "how", "common", "mistake", "pattern", "test", "code", "file"}


SKILL_MIN_WORDS = 8                  # a SKILL.md with fewer words (headings left out) gives a coder nothing to follow


def _skill_terms():
    out = set(SKILL_TERMS_EXTRA)
    for _, name in (*STACK_NPM, *STACK_FILES, *STACK_PY):
        out |= {w.strip() for w in re.split(r"[()]", name) if len(w.strip()) > 2}
    return sorted(out, key=str.lower)


def _stems(text):
    """The words of `text` for comparing topics: lower case, 4+ letters, a plural `s` dropped."""
    out = set()
    for w in re.findall(r"[A-Za-z][A-Za-z-]{3,}", text or ""):
        w = w.lower()
        out.add(w[:-1] if w.endswith("s") and len(w) > 5 else w)
    return out


def skill_card(path, root=None):
    """What a SKILL.md covers, read from its body: {"paths", "exts", "terms", "heads", "general"}; None when it
    can't be read. A path counts only when its first folder is in the repo (or it is a glob), so `and/or` is no path."""
    root = Path(root or ROOT)
    try:
        text = Path(path).read_text(errors="replace")
    except OSError:
        return None
    body = re.sub(r"\A﻿?---\s*\n.*?\n---[^\n]*\n?", "", text, count=1, flags=re.S)
    paths, exts = [], set()
    for tok in re.findall(r"(?<![\w/.:@-])((?:\.?[\w*-][\w.*-]*/)+[\w.*-]*|[\w-]+\.[A-Za-z]{1,5})(?![\w/])", body):
        t = (tok[2:] if tok.startswith("./") else tok).rstrip(".")
        first = t.split("/")[0]
        if "://" in t or first in (".agents", ".agent", ".claude", ".pi", ".opencode"):
            continue
        with contextlib.suppress(OSError, ValueError):
            if "*" not in t and not (first and (root / first).exists()):
                continue
            m = re.search(r"\*\.(\w+)$", t)
            if m and m.group(1).lower() in SKILL_EXTS:
                exts.add(m.group(1).lower())
            pre = t.split("*")[0].rstrip("/")
            if pre and pre not in paths:
                paths.append(pre)
    exts |= {e.lower() for e in re.findall(r"(?<![\w/*])\.(" + "|".join(SKILL_EXTS) + r")\b", body)}
    terms = [w for w in _skill_terms() if word_in(w, body)]
    heads = [h.strip() for h in re.findall(r"(?m)^#{1,3}\s+(.+?)\s*#*\s*$", body)][:12]
    words = len(re.findall(r"\w+", re.sub(r"(?m)^#.*$", "", body)))
    return {"paths": paths[:20], "exts": sorted(exts), "terms": terms, "heads": heads,
            "general": not (paths or exts or terms), "empty": words < SKILL_MIN_WORDS, "words": words}


def skill_cards(root=None, reg=None, skills=None):
    """{name: card} of the repo's own skills, without those that do orch's job in a run (never matched)."""
    root = Path(root or ROOT)
    if skills is None:
        skills = project_skills(root, reg if reg is not None else (registry(required=False) or {}))
    clash = clash_skills(skills)
    out, real_root = {}, os.path.realpath(root)
    for s in skills:                          # a skill linked in from outside the repo is not this repo's: not matched
        if s["name"] not in clash and s["name"] not in out and (s["real"] + os.sep).startswith(real_root + os.sep):
            out[s["name"]] = skill_card(root / s["path"] / "SKILL.md", root)
    return out


def skill_signals(card, text, files):
    """Why a skill fits a milestone: {kind: what}, kinds path (its Likely files are under a path the skill names),
    type (a file type it names), tool (a library or tool it names), topic (one of its headings)."""
    sig = {}
    hit = [p for p in card["paths"] if any(f == p or f.startswith(p + "/") or fnmatch.fnmatch(f, p) for f in files)]
    if hit:
        sig["path"] = "covers " + ", ".join(hit[:2])
    ex = sorted({f.rsplit(".", 1)[-1].lower() for f in files if "." in f.rsplit("/", 1)[-1]} & set(card["exts"]))
    if ex:
        sig["type"] = ", ".join("." + e for e in ex) + " files"
    tm = [t for t in card["terms"] if word_in(t, text)]
    if tm:
        sig["tool"] = ", ".join(tm[:3])
    words = _stems(text)
    hd = [h for h in card["heads"] if (_stems(h) - SKILL_HEAD_SKIP) & words]
    if hd:
        sig["topic"] = "about " + ", ".join(hd[:2])
    return sig


def resolve_skills(section, prof=None, cards=None):
    """The skills a milestone gets, and the matches the plan left out for the lead to decide on.
    -> ([{"name", "from": plan|profile|auto, "why"}], [(name, why, strong)]).
    An explicit `Skills:` line is used as written (`Skills: none`: nothing, and nothing is suggested); with no line,
    the profile's skills plus orch's strong matches."""
    names, declined, given = skills_field(section)
    if cards is None:
        cards = skill_cards()
    _, tasks = parse_plan(section)
    files = ({f.strip().strip("`") for f in re.split(r"[,\s]+", field(tasks[0], "likely files")) if f.strip()}
             if tasks else set())
    text = re.sub(r"(?im)^(skills|skill gap):.*$", "", section)
    found = []
    for name, card in cards.items():
        sig = skill_signals(card, text, files) if card and not card["empty"] else {}
        if sig:
            found.append((name, "; ".join(sig.values()), "path" in sig or len(sig) >= 2))
    if given:
        out = [{"name": n, "from": "plan", "why": ""} for n in names]
    else:
        base = list(prof["skills"]) if prof else []
        out = [{"name": n, "from": "profile", "why": ""} for n in base]
        out += [{"name": n, "from": "auto", "why": why} for n, why, strong in found if strong and n not in base]
    have = {o["name"] for o in out}
    left = [] if given and not names else [x for x in found if x[0] not in have and x[0] not in declined]
    return out, left


def skill_file(name, skills=None):
    """(SKILL.md path or None, why it can't be handed over or None) of a skill a milestone names."""
    okind, path, _ = outside_skill(name)
    if okind:
        if not path:
            return None, "not on this machine"
        f = Path(path)
    else:
        if skills is None:
            skills = project_skills(ROOT, registry(required=False) or {})
        s = next((x for x in skills if x["name"] == name), None)
        if not s:
            return None, "not in this repo"
        f = ROOT / s["path"] / "SKILL.md"
    try:
        with open(f, "rb") as fh:
            fh.read(1)
    except OSError as e:
        return f, f"its SKILL.md can't be read ({e.strerror or e})"
    return f, None


def skills_missing(names, skills=None):
    """[(name, why)] of the named skills orch can't hand over (not there, or SKILL.md unreadable). Skills that do
    orch's job are left to the clash warnings."""
    if skills is None:
        skills = project_skills(ROOT, registry(required=False) or {})
    clash = clash_skills(skills)
    out = []
    for n in names:
        if n in clash or (outside_skill(n)[0] and outside_skill(n)[1] and outside_clash(n, outside_skill(n)[1])):
            continue
        why = skill_file(n, skills)[1]
        if why:
            out.append((n, why))
    return out


def skill_shown(f):
    """A SKILL.md path as a coder or reviewer reads it: from the repo's folder when it is in the repo, else ~/..."""
    with contextlib.suppress(ValueError, OSError):
        return str(Path(f).relative_to(ROOT))
    return short(f)


def review_skill_lines(rd, d, tid):
    """The review task's skills block: the skills the coder had (its task.json), each with its SKILL.md, and what
    the coder says it did with each (its latest result). [] when the milestone had none."""
    try:
        names = json.loads((rd / "task.json").read_text()).get("skills") or []
    except (OSError, ValueError, AttributeError):
        names = []
    if not names:
        return []
    out = ["Skills the coder had to follow: open each SKILL.md and check the change against it:"]
    for n in names:
        f, bad = skill_file(n)
        out.append(f"- {n}: " + (f"SKILL-MISSING ({bad}): say so as a `rules` finding" if bad else skill_shown(f)))
    res = sorted((Path(d) / TASK_DIR / tid).glob("result-*.json"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    with contextlib.suppress(OSError, ValueError, AttributeError, IndexError):
        said = [x for x in json.loads(res[-1].read_text()).get("skills") or [] if isinstance(x, dict)]
        if said:
            out.append("The coder says: " + "; ".join(f"{x.get('name')}: {str(x.get('followed', ''))[:150]}" for x in said))
    return out


def skill_gaps(root=None, skills=None):
    """[(milestone, what)] of repo know-how the plan needs and no skill has: a milestone's `Skill gap:` line, and a
    repo part (component) a milestone's Likely files are in that no skill's SKILL.md names. Only with a plan.md; the
    parts only when the repo has skills (otherwise onboard offers skills anyway)."""
    root = Path(root or ROOT)
    try:
        _, tasks = parse_plan((root / ".orchestrate" / "plan.md").read_text())
    except OSError:
        return []
    out = []
    for t in tasks:
        g = field(t, "skill gap")
        if t["enabled"] and g and g.lower() not in ("none", "-"):
            out.append((t["id"], g))
    if skills is None:
        skills = project_skills(root, registry(required=False) or {})
    if not skills:
        return out
    paths = [p for c in skill_cards(root, skills=skills).values() if c for p in c["paths"]]
    with contextlib.suppress(Exception):
        parts = [(n, rel) for n, rel, _ in repo_parts(root) if rel not in (".", "")]
        for t in tasks:
            files = [f.strip().strip("`") for f in re.split(r"[,\s]+", field(t, "likely files")) if f.strip()]
            for n, rel in parts:
                if t["enabled"] and any(f == rel or f.startswith(rel + "/") for f in files) and not any(
                        p == rel or p.startswith(rel + "/") or rel.startswith(p + "/") for p in paths):
                    out.append((t["id"], f"no skill covers {rel}/ ({n})"))
    return out


def _safe_skills_view(st):
    try:
        return skills_view(st)
    except Exception:                          # the board never stops for this
        return {"list": [], "missing": [], "gaps": [], "agents": [], "outside": 0}


def skills_view(st):
    """The board's Skills tab (6.52.0): this repo's skills (a link to a folder outside the repo is not this repo's),
    each `relevant` when a milestone of this run uses it (and why) or `available`, with the agents that load it by
    themselves; and what is `missing`: skills a milestone names that can't be handed over, and the skill gaps."""
    reg = registry(required=False) or {}
    skills = project_skills(ROOT, reg)
    real_root = os.path.realpath(ROOT)
    mine = [x for x in skills if (x["real"] + os.sep).startswith(real_root + os.sep)]
    cards = skill_cards(ROOT, reg, mine)
    clash = clash_skills(mine)
    kinds = sorted({w.get("kind") for w in (st or {}).get("workers", {}).values() if w.get("kind")}
                   | ({(st.get("reviewer_info") or {}).get("kind")} - {None} if st else set()))
    sees = {}
    for k in kinds:
        v = reg.get(k)
        if v and v.get("project_skills_reads"):
            for x in agent_project_view(ROOT, k, v, skills)["skills"]:
                sees.setdefault(x["name"], []).append(k)
    used, named = {}, {}
    secs = None
    for tid in (st or {}).get("order", []):
        t = st["tasks"].get(tid) or {}
        if t.get("status") == "skipped":
            continue
        chosen = t.get("skills")
        if not isinstance(chosen, list):
            if secs is None:
                with contextlib.suppress(OSError):
                    secs = plan_sections()[0]
            chosen = [{"name": n, "from": "plan", "why": ""} for n in plan_skills((secs or {}).get(tid, ""))]
        for c in chosen:
            used.setdefault(c["name"], []).append({"task": tid, "from": c.get("from", "plan"), "why": c.get("why", "")})
            named.setdefault(c["name"], []).append(tid)
    rows = []
    for x in mine:
        c = cards.get(x["name"])
        rows.append({"name": x["name"], "path": x["path"] + "/SKILL.md", "purpose": x["description"],
                     "covers": (c["heads"][1:] or c["heads"]) if c else [], "general": bool(c and c["general"]),
                     "empty": bool(c and c["empty"]), "names": {k: (c or {}).get(k) or [] for k in ("paths", "exts", "terms")},
                     "clash": x["name"] in clash, "sees": sees.get(x["name"], []),
                     "status": "relevant" if x["name"] in used else "available", "used": used.get(x["name"], [])})
    missing = [{"task": tid, "name": n, "why": why} for n, why in skills_missing(list(named), skills)
               for tid in named[n]]
    gaps = [{"task": m, "what": w} for m, w in skill_gaps(ROOT, mine)] if st else []
    return {"list": rows, "missing": missing, "gaps": gaps, "agents": kinds,
            "outside": len(skills) - len(mine)}


def milestone_skills(st, tid, section=None, prof=None):
    """The milestone's skill set: the one `orch sync` saved (it stays the same through fixes and review rounds),
    else worked out now (a run synced by an older orch)."""
    t = st["tasks"].get(tid) or {}
    if isinstance(t.get("skills"), list):
        return t["skills"]
    if section is None:
        with contextlib.suppress(OSError):
            section = plan_sections()[0].get(tid)
    return resolve_skills(section, prof)[0] if section else []


def task_skill_lines(section, prof=None, kind=None, chosen=None):
    """The task file's skills blocks: the milestone's skill set (`chosen`, as `orch sync` saved it; else the plan's
    `Skills:`, else its profile's), and the skills the coder must not use in a run because orch does their job. Every
    skill is given with its SKILL.md, so any tool can open it; one orch matched says why. A skill outside the repo
    (`~/...`, `plugin:<plugin>:<skill>`) is named when the coder's tool reads it by itself, else given as a file to
    read. A skill orch can't hand over is said plainly (SKILL-MISSING), never left out."""
    root = ROOT
    reg = registry(required=False) or {}
    skills = project_skills(root, reg)
    by_name = {s["name"]: s for s in skills}
    if chosen is None:
        want = plan_skills(section) or (list(prof["skills"]) if prof else [])
        chosen = [{"name": w, "from": "plan", "why": ""} for w in want]
    want = [c["name"] for c in chosen]
    whys = {c["name"]: c.get("why") for c in chosen if c.get("from") == "auto" and c.get("why")}
    out, use, seen, oclash = [], [], set(), {}
    miss = "SKILL-MISSING ({}): tell the lead (status `question`); don't guess what it says"
    if want:
        v = reg.get(kind) if kind else None
        reads = {os.path.realpath(d) for d in agent_reads(v, "skills")} if v else set()
        for w in want:
            okind, path, folder = outside_skill(w)
            if okind:
                key = os.path.realpath(path) if path else w
                if key in seen:                   # the same skill named twice (its folder and its SKILL.md)
                    continue
                seen.add(key)
                nm, desc = skill_front(path) if path else (None, "")
                why = outside_clash(w, path)
                if why:                           # a personal or plugin skill that does orch's job: never "use it"
                    oclash[nm or w] = why
                    continue
                label = (nm or path.parent.name) if okind == "path" and path else w
                bad = skill_file(w, skills)[1]
                if bad:
                    use.append(f"- {label}: " + miss.format(bad))
                    continue
                if okind == "plugin" and path:
                    pid = plugin_skill(*w.split(":")[1:3])[1]
                    if kind == "claude" and pid and plugin_enabled(pid):
                        use.append(f"- {w.split(':', 1)[1]} (your tool lists it; {path}): {desc[:200]}")
                        continue
                if okind == "path" and folder and os.path.realpath(folder) in reads:
                    use.append(f"- {label} (your tool lists it; {path}): {desc[:200]}")
                else:
                    use.append(f"- {label}: open {path} and follow it: {desc[:200]}")
                continue
            if w in seen:
                continue
            seen.add(w)
            s = by_name.get(w)
            bad = skill_file(w, skills)[1]
            if bad:
                use.append(f"- {w}: " + miss.format(bad))
                continue
            use.append(f"- {w} ({s['path']}/SKILL.md): {s['description'][:200]}"
                       + (f" (orch matched it: {whys[w]})" if w in whys else ""))
    if use:
        out += ["## Skills for this step", "Before you start, open each SKILL.md below and follow it while you work; "
                "your result's `skills` says how you followed each one:", *use, ""]
    clashes = {**(clash_skills(skills) if onboard_state(root).get("clash_note", True) else {}), **oclash}
    if clashes:
        out += ["## Skills orch does for you",
                "orch handles your folder, the branch, merging and splitting the work. In this task don't use:"]
        out += [f"- {n}: {why}" for n, why in clashes.items()]
        out.append("")
    np = root / ".orchestrate" / ONBOARD_NOTES
    if np.is_file() and np.read_text(errors="replace").strip():
        out += ["## Project notes (orch onboard)", np.read_text(errors="replace").strip(), ""]
    return out, want


WORKER_RULES = """## Rules for you (the coder)
- You own the HOW: the approach, the design inside this milestone, the code, the tests and every fix. This file says what and why; it deliberately doesn't say how.
- Follow the repo's existing patterns (AGENTS.md / CLAUDE.md) and any Interfaces listed above exactly; other milestones rely on them.
- Change only what this task needs. No unrelated refactors.
- Do NOT commit, push, or switch branches. orch commits your work for you.
- Never push to main (or master, or the repo's default branch) and never merge a PR, in any situation, even when the developer or the lead asks you to. Say no and offer the run's branch and a PR instead; a person merges by hand. The repo's pre-push guard refuses such a push anyway: never get around it (no `--no-verify`, no editing or deleting `.git/hooks`).
- Stay inside the files listed under Likely files (`files_allowed` in task.json) unless the task can't be done otherwise; say why in your report if you leave them. orch compares your diff with that list.
- Finish with a result file (the prompt names it) in the `Result shape` JSON below (`status`: done / question / blocked, `commit`, `files_changed`, the `check` you ran, and one entry per acceptance criterion: `id`, `met`, `evidence`). Everything you need is in this file — you don't need to read `task.json`.
- The commit message (`commit` in the result, and the last report line `COMMIT: <commit message>`) says what changed, in the repo's commit style (for example `feat(api): add categories endpoint`). It becomes the commit message, so describe the change, not the milestone.
- If anything is ambiguous, do not guess: set status `question`, put the question in `questions` and on a report line starting `QUESTION:`, finish the files and the done file, and stop.
- If an acceptance criterion can't be met in this repo (it needs an outside API, service or account that doesn't exist), don't keep trying: ask (status `question`), name the criterion and why, and offer to build the rest. A criterion marked DEFERRED above was approved to stay undone: don't build it, and report it `met: false`.
- Before finishing, run the check command below and record the result (pass/fail + the failing lines).
"""


# plan.md lines that are for the lead and orch, not the coder: they stay in plan.md and task.json
LEAD_ONLY_FIELDS = {"depends on", "why separate", "prefer", "model", "tier", "needs", "model why", "estimate", "role", "door", "guard", "skills",
                    "review", "parallel", "plain", "side", "repo", "profile", "skill gap"}


def coder_section(text, drop_criteria):
    """A milestone's plan section as the coder sees it: without the lead-only fields (Role is shown above as
    "Your role"), and without the plain criteria list when the criteria are listed below with their ids.
    Everything from "Notes from user" on is kept as written: that is how the developer's answers reach the coder."""
    out, drop, notes = [], False, False
    for line in text.splitlines():
        fm = FIELD_RE.match(line.strip())
        if not notes and fm and not line.startswith((" ", "\t", "-")):
            key = fm.group(1).strip().lower()
            notes = bool(NOTES_RE.match(line))
            drop = not notes and (key in LEAD_ONLY_FIELDS or (drop_criteria and key == "acceptance criteria"))
        if not (drop and not notes):
            out.append(line)
    return "\n".join(out)


def cmd_write_task(args):
    """orch write-task Mn  -> generate TASKDIR/task.md from the plan (+ dependency reports)."""
    need(args, 1, "write-task <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    d = task_dir(t, tid)
    secs, glob = plan_sections()
    if tid not in secs:
        die(f"{tid} not found in plan.md")
    parts = [f"# Task {tid}: {t['title']}", ""]
    prof = task_profile(st, tid)
    house = profile_lines(prof) if prof else []
    if t.get("role"):
        parts += ["## Your role", f"For this task you are: **{t['role']}**.",
                  "Work the way that person would. Before you write anything, read the code around the change and "
                  "the patterns it already follows. Then build it to the standard that specialist would put their "
                  "name on: \"the check passes\" is the floor, not the goal. Before you finish, look at your own "
                  "result as that specialist reviewing someone else's work, and fix what they would send back.",
                  *house, ""]
    elif house:
        parts += ["## House rules", *house, ""]
    parts += all_profile_lines(st)
    contract = task_contract(st, tid)
    parts += [coder_section(secs[tid].replace(f"## [x] {tid}:", "Title:", 1),
                            drop_criteria=bool(contract["acceptance_criteria"])), ""]
    if glob and glob.lower() not in ("none", "<empty — user may fill in>"):
        parts += ["## Global instructions", glob, ""]
    rules = project_rules(st, secs[tid] + "\n" + (glob or ""))
    parts += project_rules_lines(st, rules)
    kind = (st["workers"].get(t.get("worker") or "") or {}).get("kind")
    chosen_skills = milestone_skills(st, tid, secs[tid], prof)
    skill_lines, skill_names = task_skill_lines(secs[tid], prof, kind, chosen_skills)
    parts += skill_lines
    rv = reviewer_profile_lines(st, prof) if st.get("orch_mode") == "subagent" and t.get("review") else []
    if rv:                                    # Pi's reviewer subagent reads only this file
        parts += ["## For the reviewer (coder: you may skip this)", *rv, ""]
    if skill_names:
        contract["skills"] = skill_names
        contract["result_format"] = {**contract["result_format"],
                                     "skills": [{"name": "<skill>", "followed": "how you followed it, one line"}]}
    if t.get("door") == "one-way":
        parts += ["## Hard to undo: show proof",
                  "This milestone is hard to undo once it runs" + (f" ({t['door_why']})" if t.get("door_why") else "")
                  + ". The check is not enough: the developer approves it before it lands, and decides from your "
                  "proof. Run something that shows it is safe, and put what you ran and what it showed in `proof` in "
                  "your result file, and on a last report line `PROOF: <the same, short>`. For example: the migration "
                  "run on a copy of the data (rows, time, no lock), a rollback test, the exact request the new API "
                  "answers, a screenshot path.", ""]
        contract["door"] = {"kind": "one-way", "why": t.get("door_why")}
    if t.get("guard"):
        parts += ["## Guard: prove it catches the bad case",
                  f"This milestone adds a guard: {t['guard']}. A passing test is not enough; show it fails without the "
                  "guard. 1. Run the test that covers it: it passes. 2. Break the guard on purpose (comment out the "
                  "check), never by doing the harmful thing for real. 3. Run it again: it fails, for this reason. "
                  "4. Put the guard back: it passes. Try one likely way around it too. Put each run (command and "
                  "result) in `proof` in your result file, and on a last report line `PROOF: <the same, short>`. "
                  "Leave nothing broken.", ""]
        contract["guard"] = t["guard"]
    if rules["glossary"] or rules["adrs"] or rules["standards"]:
        contract["project_rules"] = {"glossary": [g["term"] for g in rules["glossary"]],
                                     "decisions": [p for p, _ in rules["adrs"]], "coding_rules": rules["standards"]}
    ctx = []
    for dep in t["deps"]:
        dd = st["tasks"][dep].get("dir")
        reps = sorted((Path(dd) / TASK_DIR / dep).glob("report-*.md"),
                      key=lambda p: int(re.sub(r"\D", "", p.stem) or 0)) if dd else []
        lines = report_context(reps)
        if lines:
            ctx += [f"### {dep}: {st['tasks'][dep]['title']} (already merged into your branch)",
                    "\n".join(lines), ""]
    if ctx:
        parts += ["## Context: what the tasks you depend on built", *ctx]
    if contract["acceptance_criteria"]:
        parts += ["## Acceptance criteria (ids for your result file)",
                  *[f"- {c['id']}: {c['text']}" + (f" — DEFERRED by the developer: don't build it in this milestone, "
                                                    f"report it `met: false` (why: {c['deferred']['reason']})"
                                                    if c.get("deferred") else "")
                    for c in contract["acceptance_criteria"]], ""]
    if contract["previous_work"]:
        parts += ["## Earlier work", f"An earlier attempt ({contract['previous_work']['by'] or 'another coder'}) left "
                  "work in this folder. Look at it first and continue from it unless it is wrong.", ""]
    parts += prototype_lines(st, tid, secs[tid], d)
    parts += [f"## Check command\n`{run_line(st, tid)}`", "",
              "## Result shape (valid JSON to the result file named in your prompt)",
              f"```json\n{json.dumps(contract['result_format'], indent=2)}\n```", "",
              WORKER_RULES]
    out = d / TASK_DIR / tid / "task.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts))
    (out.parent / "task.json").write_text(json.dumps(contract, indent=2))
    t["task_src"] = task_source(secs[tid], glob)
    with contextlib.suppress(Exception):           # for orch sentinel: what this task file really holds
        t["sent"] = sentinel_delivery("\n".join(parts), prof, t.get("role"), chosen_skills)
        t["sent"]["sections"] = brief_sections("\n".join(parts))
    save(st)
    print(f"WROTE {out}")
    print(f"WROTE {out.parent / 'task.json'}")


def prototype_lines(st, tid, section, d):
    """The approved UI preview, for a milestone whose plan text names it (6.56.0): orch copies the file next to the
    task (a worktree has no .orchestrate/), and the coder builds to it. [] for every other milestone."""
    pr = st.get("prototype") or {}
    src = ROOT / pr.get("path", "")
    if pr.get("status") != "approved" or not re.search(r"\bprototype\b|ui preview", section, re.I) or not src.is_file():
        return []
    dst = d / TASK_DIR / tid / "prototype.html"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dst)
    return ["## Approved UI preview", f"The developer approved `{TASK_DIR}/{tid}/prototype.html`: build these screens "
            "to match its roles and states. It is this milestone's preview, so make no new one.", ""]


def task_contract(st, tid):
    """task.json: the milestone as data, generated from plan.md (plan.md stays the human-edited source)."""
    t = st["tasks"][tid]
    _, ptasks = parse_plan((ORCH / "plan.md").read_text())
    pt = next((x for x in ptasks if x["id"] == tid), {"fields": {}})

    def items(key):
        vals = [v.lstrip("- ").strip() for v in pt["fields"].get(key, [])]
        return [v for v in vals if v and v.lower() != "none"]
    deps = []
    for dep in t["deps"]:
        sha = git("log", "-1", "--format=%H", f"--grep=^Milestone: {dep}$", st["branch"], cwd=ROOT,
                  check=False).stdout.strip()
        deps.append({"task": dep, "title": st["tasks"][dep]["title"], "commit": sha or None})
    return {
        "schema": 1, "task_id": tid, "title": t["title"], "kind": "task",
        "goal": field(pt, "goal"), "why": field(pt, "why"),
        "acceptance_criteria": [{"id": f"AC{i}", "text": c,
                                 **({"deferred": {"approved_by": "developer",
                                                  "reason": deferred_of(t)[f"AC{i}"].get("reason", "")}}
                                    if f"AC{i}" in deferred_of(t) else {})}
                                for i, c in enumerate(items("acceptance criteria"), 1)],
        "files_allowed": t.get("files") or [], "scope": st.get("scope", "warn"),
        "tier": t.get("tier"), "needs": t.get("needs") or [], "role": t.get("role") or None,
        "interfaces": items("interfaces"), "constraints": items("constraints"), "out_of_scope": items("out of scope"),
        "depends_on": deps, "check": run_line(st, tid), "attempt": t.get("attempt", 0) + 1, "lost_attempts": t.get("lost", 0),
        "previous_work": {"by": t.get("last_worker")} if work_ref(st, tid) else None,
        "result_format": RESULT_FORMAT,
    }


def start_manager():
    """The lead's dispatch or answer needs the event manager (`orch autopilot`) to carry it out: start one,
    detached from this shell, when none is running. Says what happened."""
    if driver_alive():
        return f"the event manager is running ({driver_line(driver_info())})"
    with contextlib.suppress(OSError, ValueError):
        if STATE.exists() and run_mode(json.loads(STATE.read_text())) == "subagent":
            return "subagent mode: no event manager (the lead drives the run with `orch sub next`)"
    if os.environ.get("ORCH_NO_AUTOSTART") == "1":
        return "the event manager is NOT running — ask the developer to run `orch autopilot` in a terminal"
    _rotate(ORCH / "manager.out", LOG_MAX_B // 2)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_DRIVER")}
    cmd = [sys.executable, os.path.abspath(__file__), "autopilot"]
    # In its own systemd scope the manager is not part of the terminal (or herdr pane) it was started from: when the
    # memory guard closes that terminal, or herdr restarts, the manager keeps watching and says what it saw.
    unit = f"orch-{re.sub(r'[^A-Za-z0-9]', '-', ROOT.name)[:30]}-{os.getpid()}"
    tries = []
    if os.environ.get("ORCH_NO_SCOPE") != "1" and shutil.which("systemd-run"):
        tries.append((["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}"] + cmd,
                      {**env, "ORCH_SCOPE": unit}))
    tries.append((cmd, env))
    for argv, e in tries:
        with open(ORCH / "manager.out", "a") as out:
            p = subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                 start_new_session=True, env=e)
        for _ in range(20):
            time.sleep(0.25)
            if driver_alive():
                return ("started the event manager (`orch autopilot`" + (f", in its own scope {unit} so a closed "
                        f"terminal does not stop it" if argv[0] == "systemd-run" else "")
                        + ", log: .orchestrate/autopilot.log)")
            if p.poll() is not None:
                break                     # systemd-run can't reach the user session: start it the plain way
    return ("could NOT start the event manager from here (see .orchestrate/manager.out) — ask the developer to run "
            "`orch autopilot` in a terminal")


def cmd_dispatch(args):
    """orch dispatch Mn [Mn...] [--to <worker>] [--tier small|medium|high]
    The lead's request to start (or restart) milestones. The event manager sends them when a coder is free."""
    opts = {}
    for flag in ("--to", "--tier"):
        if flag in args:
            i = args.index(flag)
            opts[flag] = args[i + 1] if len(args) > i + 1 else die(f"{flag} needs a value")
            del args[i:i + 2]
    need(args, 1, "dispatch <Mn> [Mn...] [--to <worker>] [--tier small|medium|high]")
    with state_lock():
        st = load()
        if run_mode(st) == "subagent":
            die("this run is in subagent mode: the lead starts milestones with `orch sub next` (no event manager); "
                "`orch mode panes` switches back while nothing is in progress")
        require_lead(st, "orch dispatch")
        prototype_waits(st, "orch dispatch")
        if opts.get("--to") and opts["--to"] not in st["workers"]:
            die(f"unknown worker {opts['--to']!r} — workers: {', '.join(st['workers'])}")
        if opts.get("--to"):
            to = opts["--to"]
            if st["workers"][to].get("off"):
                die(f"{to} is off ({st['workers'][to]['off'].get('why')}): `orch bench {to} on` first, or pick another "
                    f"worker")
            if still_stopping(st, to):
                print(f"NOTE     {to} is still stopping {st['workers'][to]['stopping'].get('task')}: the work starts "
                      f"there once herdr shows it idle (`orch status`)")
            here = presence_word(st, to)
            if here not in ("ok", "detect:off"):
                die(f"{to} has no agent in herdr ({here}" + (": only a plain shell is left in its pane" if here ==
                    "SHELL ONLY" else "") + f"). Run `orch team up` (or `orch resume` after a restart), check that "
                    f"`orch status` shows {to} as ok, then dispatch again")
        if opts.get("--tier") and opts["--tier"] not in TIERS:
            die("--tier must be small, medium or high")
        for tid in args:
            t = task(st, tid)
            lock = t.get("model")
            if lock and opts.get("--to") and (st["workers"][opts["--to"]].get("model") or "") != lock:
                die(f"{tid} is locked to {lock} by the developer, and {opts['--to']} runs "
                    f"{st['workers'][opts['--to']].get('model') or 'another model'}. Only the developer changes the "
                    f"lock: when they ask, `orch plan model {tid} <model>`")
            if lock and opts.get("--tier"):
                die(f"{tid} is locked to {lock} by the developer, so --tier does not apply. Only the developer "
                    f"changes the lock: when they ask, `orch plan model {tid} <model>`")
            if t["status"] not in ("pending", "paused", "failed"):
                die(f"{tid} is {t['status']} — only pending, paused or failed milestones can be dispatched"
                    + ((f" ({t['reason']})" if t.get("reason", "").startswith("SKILL-MISSING") else
                       " (answer its open questions in plan.md, then `orch sync`)") if t["status"] == "needs-answer" else ""))
        for tid in args:
            t = st["tasks"][tid]
            t["go"] = True
            t["go_ts"] = now()
            rt = t.pop("ready_ts", None)
            if rt and t["status"] == "pending":         # it was ready and waited for this dispatch
                ws = t.setdefault("waits", {})
                ws["lead"] = ws.get("lead", 0) + max(0, now() - rt)
                t["lead_wait_s"] = max(0, now() - rt)
            if opts.get("--to"):
                t["assign"], t["assign_by"] = opts["--to"], "lead"
            if opts.get("--tier"):
                t["min_tier"] = opts["--tier"]
            if t["status"] in ("paused", "failed"):         # a fresh round, decided by the lead
                t["fix_base"], t["review_base"] = t.get("fix", 0), t.get("review_round", 0)
                _park(st, tid, "pending", "dispatched again by the lead")
            who = [n for n in eligible_workers(st, t)]
            waits = [d for d in t["deps"] if st["tasks"][d]["status"] != "merged"]
            print(f"DISPATCH {tid} -> {' or '.join(who) or 'nobody (every coder is off)'}"
                  + (f" (tier {TIERS[need_rank(t) - 1]})" if need_rank(t) else "")
                  + (f" — starts when {', '.join(waits)} merged" if waits else ""))
            story_note(st, f"{tid} ({t['title']}) was sent to start" + (f" on {opts['--to']}" if opts.get("--to") else "")
                       + (f", on a {opts['--tier']} model" if opts.get("--tier") else "")
                       + (f"; it starts when {', '.join(waits)} has landed" if waits else ""))
            if who and not opts.get("--to"):
                missing = [n for n in who if presence_word(st, n) not in ("ok", "detect:off")]
                if len(missing) == len(who):
                    print(f"WARN     none of them has an agent in herdr right now ({', '.join(missing)}): {tid} waits "
                          f"until one does. Run `orch team up` (or `orch resume` after a restart)")
        save(st)
    print(start_manager())
    print("You will be woken with `orch events` when something needs you. Stop here; do not poll.")


NOTES_RE = re.compile(r"(?mi)^Notes from user:[ \t]*")


def plan_criteria(tid):
    """[(AC id, text)] of a milestone's acceptance criteria in plan.md, numbered the way task.json numbers them."""
    try:
        _, ptasks = parse_plan((ORCH / "plan.md").read_text())
    except OSError:
        return []
    pt = next((x for x in ptasks if x["id"] == tid), {"fields": {}})
    vals = [v.lstrip("- ").strip() for v in pt["fields"].get("acceptance criteria", [])]
    return [(f"AC{i}", v) for i, v in enumerate([v for v in vals if v and v.lower() != "none"], 1)]


def deferred_of(t):
    """{AC id: {"text", "reason", "ts"}}: criteria the developer approved leaving undone in this milestone."""
    d = t.get("deferred")
    return d if isinstance(d, dict) else {}


def parse_defer_ids(tid, raw):
    """'AC2,AC3' (or 'ac2 3') -> ['AC2', 'AC3'], each checked against the milestone's criteria in plan.md."""
    crit = dict(plan_criteria(tid))
    ids = []
    for p in re.split(r"[,\s]+", raw.strip()):
        if not p:
            continue
        cid = "AC" + p[2:] if p.upper().startswith("AC") else "AC" + p
        if cid not in crit:
            die(f"{tid} has no acceptance criterion {p!r} — its criteria: "
                + (", ".join(f"{k} ({v[:40]})" for k, v in crit.items()) or "none in plan.md"))
        if cid not in ids:
            ids.append(cid)
    return ids or die("name the criteria to defer, for example AC2 or AC2,AC3")


def record_deferral(t, tid, ids, reason):
    """Remember, with the developer's reason, that these criteria are approved to stay undone in this milestone."""
    crit = dict(plan_criteria(tid))
    d = dict(deferred_of(t))
    for cid in ids:
        d[cid] = {"text": crit.get(cid, ""), "reason": reason, "ts": now()}
    t["deferred"] = d


def add_plan_note(tid, text):
    """Add `- text` under the milestone's "Notes from user" in plan.md (the line is created when missing)."""
    plan = ORCH / "plan.md"
    lines, out, cur, done = plan.read_text().split("\n"), [], None, False
    note = f"- {text}"
    for line in lines:
        m = HEAD_RE.match(line)
        if (m or line.startswith("## ")) and cur == tid and not done:       # section ended without a notes line
            while out and not out[-1].strip():
                out.pop()
            out += ["Notes from user:", note, ""]
            done = True
        if m or line.startswith("## "):
            cur = m.group(2) if m else None
        out.append(line)
        if cur == tid and not done and NOTES_RE.match(line):
            out.append(note)
            done = True
    if not done:
        if cur != tid:
            die(f"{tid} not found in plan.md")
        while out and not out[-1].strip():
            out.pop()
        out += ["Notes from user:", note, ""]
    plan.write_text("\n".join(out))


def defer_note(t, ids, reason):
    return ("Deferred with the developer's approval (NOT built in this milestone, a follow-up): "
            + "; ".join(f"{c} \"{deferred_of(t).get(c, {}).get('text', '')}\"" for c in ids) + f". Why: {reason}")


def cmd_defer(args):
    """orch defer Mn AC2[,AC3] <the developer's reason> -> the developer approved leaving these criteria undone in
    Mn. A coder that reports them `met: false` gets no fix round for them (so no escalation either), the reviewer
    does not block on them, and the summary lists them as NOT done, with a follow-up. Only with the developer's yes."""
    need(args, 3, "defer <Mn> <AC ids, e.g. AC2,AC3> <the developer's reason>")
    tid, raw, reason = args[0], args[1], " ".join(" ".join(args[2:]).split())
    with state_lock():
        st = load()
        t = task(st, tid)
        if t["status"] in ("merged", "skipped"):
            die(f"{tid} is {t['status']} — nothing left to defer (a later change: `orch fix {tid} \"<text>\"`)")
        ids = parse_defer_ids(tid, raw)
        record_deferral(t, tid, ids, reason)
        add_plan_note(tid, defer_note(t, ids, reason))
        story_note(st, f"{tid} ({t['title']}): {', '.join(ids)} left undone, as you approved ({reason[:200]})")
        save(st)
        print(f"DEFERRED {tid} {','.join(ids)}: no fix rounds for them; the summary lists them as not done "
              f"(follow-up). Why: {reason}")
        if t["status"] in ("paused", "failed"):
            print(f"NEXT     {tid} is {t['status']}: `orch dispatch {tid}` sends it on with the rest of its criteria")


def cmd_answer(args):
    """orch answer Mn [--defer AC2,AC3] <the developer's answer> -> write it under the milestone's "Notes from user"
    in plan.md and send the milestone back to the SAME coder, which carries on from its saved work. --defer also
    records that the developer approved leaving those criteria undone (see `orch defer`)."""
    defer = None
    if "--defer" in args:
        i = args.index("--defer")
        defer = args[i + 1] if len(args) > i + 1 else die("--defer needs criteria ids, for example AC2 or AC2,AC3")
        del args[i:i + 2]
    need(args, 2, "answer <Mn> [--defer AC2,AC3] <answer text>")
    tid, text = args[0], " ".join(args[1:]).strip()
    with state_lock():
        st = load()
        t = task(st, tid)
        if t["status"] != "paused":
            die(f"{tid} is {t['status']}, not paused" + (
                " — its questions are in plan.md: answer them under \"Notes from user\", set \"Open questions:\" to "
                "`- none`, then `orch sync`" if t["status"] == "needs-answer" else "")
                + (f" (to record the approved deferral anyway: `orch defer {tid} {defer} \"<reason>\"`)" if defer else ""))
        ids = parse_defer_ids(tid, defer) if defer else []
        add_plan_note(tid, text)
        if ids:
            record_deferral(t, tid, ids, text)
            add_plan_note(tid, defer_note(t, ids, text))
        last = t.get("last_worker")
        t["go"] = True
        t["go_ts"] = now()
        if last in st["workers"]:
            t["assign"], t["assign_by"] = last, "orch"     # back to the coder who asked (orch's choice, not the lead's)
        t.setdefault("answers", []).append({"ts": now(), "text": text, **({"deferred": ids} if ids else {})})
        story_note(st, f"{tid} ({t['title']}) got the answer \"{text[:200]}\" and goes back to "
                       f"{last or 'the next free coder'}" + (f"; {', '.join(ids)} left undone, as you approved" if ids else ""))
        _park(st, tid, "pending", f"answered: {text[:200]}")      # saves the state
        print(f"ANSWERED {tid}: written to plan.md; it goes back to {last or 'the next free coder'} with its work so far")
        if ids:
            print(f"DEFERRED {tid} {','.join(ids)}: no fix rounds for them; the summary lists them as not done (follow-up)")
    print(start_manager())
    print("You will be woken with `orch events` when something needs you. Stop here; do not poll.")


def cmd_fix(args):
    """orch fix Mn <what should change> [--to <worker>] -> a small follow-up milestone for something Mn built, sent
    straight to the coder who built Mn. No new planning round: the check, the review (when Mn had one) and the
    summary still apply. Works after ALL_DONE and while a run is going; the developer or the lead may run it."""
    to = None
    if "--to" in args:
        i = args.index("--to")
        to = args[i + 1] if len(args) > i + 1 else die("--to needs a value")
        del args[i:i + 2]
    need(args, 2, "fix <Mn> <what should change> [--to <worker>]")
    if not STATE.exists() and drafts_list():  # the finished run is in drafts (6.52.2): bring the newest back
        d = draft_restore()
        print(f"BROUGHT BACK the finished run from .orchestrate/drafts/{d.name} for this fix")
    tid, text = args[0], " ".join(" ".join(args[1:]).split())
    if not text:
        die("say what should change: orch fix <Mn> \"<what should change>\"")
    with state_lock():
        st = load()
        t = task(st, tid)
        if t["status"] != "merged":
            die(f"{tid} is {t['status']}, not landed yet — `orch fix` is for work that already landed"
                + (f" (a paused milestone takes `orch answer {tid} \"<text>\"`)" if t["status"] == "paused" else ""))
        if to and to not in st["workers"]:
            die(f"unknown worker {to!r} — workers: {', '.join(st['workers'])}")
        plan = ORCH / "plan.md"
        _, ptasks = parse_plan(plan.read_text())
        src = next((x for x in ptasks if x["id"] == tid), None)
        if src is None:
            die(f"{tid} not found in plan.md")
        nums = [int(k[1:]) for k in list(st["tasks"]) + [x["id"] for x in ptasks]]
        new = f"M{max(nums) + 1}"
        built = [a.get("agent") for a in t.get("attempts") or [] if a.get("kind") == "coder" and a.get("agent")]
        who = to or next((w for w in (t.get("worker"), t.get("last_worker"), *reversed(built)) if w in st["workers"]), None)
        title = f"Fix for {tid}: {text[:60]}" + ("..." if len(text) > 60 else "")
        review = field(src, "review", "no")
        sec = [f"## [x] {new}: {title}", f"Depends on: {tid} (a fix to what {tid} built)",
               f"Why separate: a change the developer asked for after {tid} landed.", f"Review: {review}",
               "Estimate: none"]
        if field(src, "role"):
            sec.append(f"Role: {field(src, 'role')}")
        if field(src, "profile"):              # the same profile: its house rules, folders, check and Review points
            sec.append(f"Profile: {field(src, 'profile')}")
        if field(src, "likely files"):
            sec.append(f"Likely files: {field(src, 'likely files')}")
        if t.get("tier"):
            sec += [f"Tier: {t['tier']}", f"Model why: a fix to {tid}, for the coder who built it."]
        sec += [f"Goal: {text}", f"Why: the developer asked for this after {tid} landed.", "Acceptance criteria:",
                f"- {text}", f"- nothing else that {tid} built changes, and the check command passes",
                "Open questions:", "- none", ""]
        # the same skills as Mn (the set it was built with), plus any the fix's own words match (6.52.0)
        keep = [dict(c, **{"from": "plan"}) for c in milestone_skills(st, tid)]
        extra = [c for c in resolve_skills("\n".join(sec))[0] if c["name"] not in {k["name"] for k in keep}]
        fix_skills = keep + extra
        if fix_skills:
            sec.insert(next(i for i, x in enumerate(sec) if x.startswith("Goal:")),
                       "Skills: " + ", ".join(c["name"] for c in fix_skills))
        body = plan.read_text()
        plan.write_text(body.rstrip("\n") + "\n\n" + "\n".join(sec))
        st["order"].append(new)
        st["tasks"][new] = {
            "title": title, "deps": [tid], "prefer": "any",
            "review": review.lower().startswith("y") and st.get("reviewer") is not None,
            "status": "pending", "reason": f"fix for {tid}", "worker": None, "dir": None, "attempt": 0, "fix": 0,
            "review_round": 0, "wait": None, "files": list(t.get("files") or []), "parallel": False,
            "tier": t.get("tier"), "needs": [], "model_why": f"a fix to {tid}, for the coder who built it." if t.get("tier") else "",
            "go": True, "fix_of": tid, "role": field(src, "role") or (t.get("role") if t.get("profile") else ""),
        }
        for k in ("profile", "pcheck"):          # what `orch sync` gives it from the Profile: line
            if t.get(k):
                st["tasks"][new][k] = t[k]
        if fix_skills:
            st["tasks"][new]["skills"] = fix_skills
        if who:
            st["tasks"][new]["assign"] = who
            st["tasks"][new]["assign_by"] = "lead" if to else "orch"
        story_note(st, f"{new} added: a follow-up to {tid} (\"{text[:200]}\"), sent to {who or 'the next free coder'}")
        save(st)
        print(f"FIX {new} \"{title}\" -> {who or 'the next free coder (nobody on the team built ' + tid + ')'}; "
              f"added to plan.md, the check" + (" and the review" if st["tasks"][new]["review"] else "") + " still run")
        # like `orch start`: make sure herdr still runs the agents this fix goes to. After a finished run the
        # developer may have closed and reopened their panes, which come back without their names; a fix sent to a
        # name herdr doesn't know would wait with nobody working on it, while everyone thinks it runs.
        coders = [who] if who else [n for n in eligible_workers(st, st["tasks"][new])]
        needed = coders + ([st["reviewer"]] if st["tasks"][new]["review"] else [])
        missing = not_in_herdr(st, needed)
        if missing:
            lead_pane = agent_pane(st["lead"]["name"]) if st.get("lead") and watched(st, st["lead"]["name"]) else None
            rename_lost(st, keep_out=[lead_pane] if lead_pane else [])
            missing = not_in_herdr(st, needed)
        for n, w in missing.items():
            if w == "SHELL ONLY":
                print(f"LOST    {n}: its pane is there, but only a plain shell is left in it (the agent quit). "
                      f"`orch team up` starts it again there")
    print(start_manager())
    print(f"It lands like any milestone: `orch status` shows {new}, and the summary is written again when it is in.")
    stuck = [n for n in coders if n in missing]
    if stuck and len(stuck) == len(coders) or (missing and st["tasks"][new]["review"] and st["reviewer"] in missing):
        print(f"WAITS   {new}: " + ", ".join(f"{n} ({missing[n]})" for n in missing) + " not found in herdr, so "
              f"{new} " + ("can't start" if stuck and len(stuck) == len(coders) else "can't be reviewed")
              + ". Do what the LOST lines above say (`orch resume` names panes again by folder; `orch team up` "
              f"opens the ones that are really gone); then {new} goes on by itself"
              + (f", or send it to another coder: `orch dispatch {new} --to <worker>`" if len(st["workers"]) > 1 else ""))
        sys.exit(3)


EVENT_HELP = {
    "paused": "a coder's question, or an agent that stopped. A question only the developer can settle: ask them, "
              "then `orch answer {t} \"<their answer>\"`. If they approve building the rest and leaving a criterion undone, add `--defer AC<n>` so it costs no fix rounds. An agent problem: tell the developer what to look at, then "
              "`orch dispatch {t}`.",
    "failed": "still failing after its rounds. Read the last report and check or review output, add the missing "
              "FACT or constraint to the plan (never a how-to), then `orch dispatch {t}` (add `--tier high` or "
              "`--to <worker>` to give it a stronger model). If a criterion can't be met (a missing outside API) and the developer approves leaving it out: `orch defer {t} AC<n> \"<their reason>\"`, then `orch dispatch {t}`.",
    "held": "a risky change waits for an OK. The event says who may give it. `the lead may approve`: read the change "
            "(`orch changes {t}`, and the reasons in `orch status`); if it is safe, `orch approve {t} --lead \"<what you "
            "read and why it is safe>\"`; if you are not sure, ask the developer instead. `only the developer may "
            "approve` (hard to undo, deletes files, secrets): show them the reasons and ask; run `orch approve {t}` "
            "only after they tell you to in your chat (\"approve {t}\"), never on your own.",
    "needs-answer": "open questions in plan.md: ask the developer, write the answers under \"Notes from user\", set "
                    "\"Open questions:\" to `- none`, `orch sync`, then `orch dispatch {t}`.",
    "merged": "landed on the feature branch. Nothing to do unless it unlocked work listed under READY.",
    "ready": "milestones are ready for you: `orch dispatch <Mn>...`.",
    "escalated": "moved to a stronger model after its rounds ran out. Nothing to do.",
    "auto-dispatched": "already started by the event manager (the reason is on the line above). Nothing to do.",
    "reviewer-lost": "the reviewer can't be reached, so the milestone waits for review (its work is kept). Tell the "
                     "developer the fix in the event text (usually: rename the reviewer's new pane). Review resumes "
                     "by itself once herdr finds the reviewer again.",
    "worker-lost": "a coder vanished while it worked (pane closed, agent quit, herdr restarted), or a ready "
                   "milestone can't start because herdr has no agent for the coder(s) it may go to (e.g. panes "
                   "reopened after a finished run, without their names). The milestone waits with its work so far. "
                   "This is NOT routine: tell the developer at once, with the exact fix from the event text "
                   "(`herdr agent rename`, `orch resume` or `orch team up`); it goes on by itself once herdr finds "
                   "the coder. If the developer does not want that coder any more: `orch bench <worker> off`.",
    "herdr-restart": "most agents vanished at once: herdr was probably restarted or closed. Tell the developer to "
                     "run `orch resume` (it names the panes again and re-sends the work); then `orch team up` for "
                     "any agent it reports LOST.",
    "all_done": "every milestone landed. Finish .orchestrate/summary.md: the steps (section 3, ALL_DONE) are printed below.",
    "stopped": "the event manager stopped. Tell the developer why; they run `orch resume` (or `orch autopilot`).",
    "finished": "the developer ran `orch finish`. Post the MANUAL TESTS list printed below in your chat, numbered and "
                "word for word, under \"Try these by hand before you merge\" (or say there is nothing to try by hand). "
                "Add nothing else to the run.",
}


def say_line(st, e):
    """The event in plain words, for the developer: the lead says it in its chat, and `orch story` keeps it."""
    tid, text = e.get("task"), (e.get("text") or "").strip()
    t = st["tasks"].get(tid or "", {})
    name = f"{tid} ({t.get('title', '')})" if tid else ""
    k = e["kind"]
    if k == "merged":
        how = "its check passed" + (" and the reviewer approved it" if t.get("review") else "")
        return f"{name} is done: {how}, and it is on {st['branch']}."
    if k == "ready":
        ids = re.findall(r"M\d+", text)
        return ("Ready to start: " + ", ".join(f"{i} ({st['tasks'][i]['title']})" if i in st["tasks"] else i
                                                for i in ids) + ".")
    if k == "auto-dispatched":
        m = re.search(r"as soon as (.+?) landed", text)
        return (f"{name} has started by itself, because {m.group(1)} landed." if m else
                f"{name} has started by itself: {text}.")
    if k == "paused":
        if "?" in text and not text.startswith(("orch error", "result file", "review output")):
            return f"{name} is paused: the coder asks: {text}"
        return f"{name} is paused: {text}."
    if k == "failed":
        return f"{name} failed: {text}."
    if k == "held":
        if t.get("hold_by") == "lead":
            return f"{name} is finished but has a risky change, so the lead reads it before it lands: {text}."
        return f"{name} is finished but waits for your OK, because it has a risky change: {text}."
    if k == "needs-answer":
        if text.startswith("SKILL-MISSING"):
            return f"{name} can't start yet: a skill it needs can't be handed to the coder: {text}."
        return f"{name} can't start yet: the plan has open questions only you can answer."
    if k == "escalated":
        return f"{name} moved to a stronger model: {text}."
    if k == "reviewer-lost":
        return f"The reviewer can't be reached, so {name} waits for its review: {text}"
    if k == "worker-lost":
        if "can't start" in text:
            return f"{name} can't start, because its coder is not in herdr: {text}"
        return f"A coder disappeared while working on {name}: {text}"
    if k == "herdr-restart":
        return f"Most agents disappeared at once (herdr was probably restarted): {text}"
    if k == "all_done":
        return f"Every milestone is done: {text}."
    if k == "stopped":
        return f"The event manager stopped: {text}."
    if k == "finished":
        return f"The run is finished: {text}."
    return f"{k} {name}: {text}".strip()


def story_lines(st):
    """The run diary: every event in plain words, and what the lead did, in time order."""
    items = [(e["ts"], "event", say_line(st, e)) for e in st.get("lead_events", [])]
    items += [(n["ts"], n.get("who", "lead"), n["text"]) for n in st.get("story", [])]
    return [f"{time.strftime('%H:%M', time.localtime(ts))}  {'what happened' if who == 'event' else 'the ' + who + ' did'}: {txt}"
            for ts, who, txt in sorted(items, key=lambda x: x[0])]


def write_story(st):
    lines = story_lines(st)
    with contextlib.suppress(OSError):
        (ORCH / "story.md").write_text(f"# Run diary: {st.get('title') or st['branch']} ({st['branch']})\n\n"
                                       "What happened, in plain words, and what the lead did about it. "
                                       "`orch story` prints it; the detail is in autopilot.log.\n\n"
                                       + "".join(f"- {l}\n" for l in lines))
    return lines


def cmd_story(args):
    """orch story -> the run diary in plain words (also saved as .orchestrate/story.md)."""
    st = load()
    lines = write_story(st)
    print(f"RUN DIARY: {st.get('title') or st['branch']} ({st['branch']})")
    print("\n".join(lines) if lines else "Nothing yet: the diary fills as the run goes (events go to the lead only "
                                          "with a `Lead:` line in the plan).")


def _short_dur(s):
    s = int(s or 0)
    return (f"{s // 3600}h{s % 3600 // 60:02d}m" if s % 3600 // 60 else f"{s // 3600}h") if s >= 3600 else f"{max(1, s // 60)}m"


def plan_steps(st, tids):
    """The plan's shape for a person: which milestones start together, step by step (a milestone starts once
    everything it depends on has landed). Milestones that already landed count as done."""
    level = {}

    def lv(tid, seen=()):
        if tid not in level:
            deps = [d for d in st["tasks"][tid]["deps"] if d in tids and d not in seen]
            level[tid] = 1 + max((lv(d, seen + (tid,)) for d in deps), default=0)
        return level[tid]
    for tid in tids:
        lv(tid)
    return [[t for t in tids if level[t] == n] for n in range(1, max(level.values(), default=0) + 1)]


PLAN_USAGE = ("usage: orch plan show  |  orch plan team  |  orch plan model <Mn|reviewer> <model>[@<thinking>] "
              "(or `<model> <thinking>`; `auto` unlocks a milestone)")


def pick_order(st, t):
    """The coders that may take t, in the order `orch pick` tries them (free or not): its last coder, then the
    closest tier, then its Prefer."""
    names = eligible_workers(st, t)
    names.sort(key=pick_key(st, t))
    return names


def pick_key(st, t):
    """pick_order's sort key: (not its last coder, distance above its tier, not its Prefer)."""
    pref, last, nr = t.get("prefer") or "any", t.get("last_worker"), need_rank(t)
    return lambda n: (0 if n == last else 1, (rank(st["workers"][n].get("tier")) or nr) - nr if nr else 0,
                      0 if pref in ("any", st["workers"][n]["kind"], n) else 1)


def model_choices(kind):
    """(models, thinking levels) a developer can pick for an agent of `kind`: the models the tool itself lists
    (`codex debug models`) when orch asked it, else the catalog's. The policy's denied models never show."""
    cat = models_catalog() or {}
    reg = (registry(required=False) or {}).get(kind) or {}
    models = []
    cfg = (cat.get("discover") or {}).get(kind) or {}
    if (cat.get("found") or {}).get(kind) and cfg.get("cmd"):
        rows = _tool_models(kind, cfg["cmd"]) or []
        models = [m["slug"].lower() for m in rows if m.get("visibility") != "hide" and not m.get("upgrade")
                  and not LEGACY_RE.search(m.get("description") or "")]
    if not models:
        models = [split_effort(mid)[0] for mid, m in (cat.get("models") or {}).items() if kind in (m.get("kinds") or [])]
    models = [m for m in dict.fromkeys(models) if not model_denied(cat, m)]
    efforts = [str(e).lower() for e in reg.get("efforts") or []] if reg.get("effort_flag") else []
    return models, efforts


def _thinking(mid):
    base, eff = split_effort(mid or "")
    return (base or "?"), (eff or "default")


def cmd_plan_team(st, summary=False):
    """orch plan team -> one row per milestone and one for the reviewer: which coder builds it, on which model and
    thinking level, and whether the developer locked it. Then what can be picked instead, and the "Keep this team?"
    question with the team in one line. summary=True returns only that line (no printing)."""
    if run_mode(st) == "subagent":
        if summary:
            return ""
        print("SUBAGENT MODE: the subagents run on the models in your orch config (`/orch-mode` in Pi sets them), "
              "not on a team of panels, so there is no team table to change here.")
        return
    tids = [t for t in st["order"] if st["tasks"][t]["status"] != "skipped"]
    rows = []
    for tid in tids:
        t = st["tasks"][tid]
        who = pick_order(st, t)
        mid = t.get("model") or (st["workers"][who[0]].get("model") if who else None)
        base, eff = _thinking(mid) if mid else ("?", "?")
        how = ("locked by you" if t.get("model") else
               f"by level ({t['tier']})" if t.get("tier") else "first free coder")
        rows.append((tid, t["title"], " or ".join(who) if who else "NOBODY", base, eff, how))
    if st.get("reviewer"):
        ri = st.get("reviewer_info") or {}
        base, eff = _thinking(ri.get("model")) if ri.get("model") else ("?", "?")
        rows.append(("Reviewer", "checks the reviewed steps", st["reviewer"], base, eff,
                     "" if ri.get("model") else "model not written in the plan"))
    if summary:
        return "; ".join(f"{r[0]} {r[2]} {r[3]}" + (f" {r[4]}" if r[4] not in ("", "?", "-") else "") for r in rows)
    head = ("Step", "What", "Coder", "Model", "Thinking", "Chosen")
    cut = lambda x: x if len(x) <= 30 else x[:29] + "…"
    rows = [tuple(cut(str(c)) for c in r) for r in rows]
    wid = [max(len(r[i]) for r in rows + [head]) for i in range(len(head))]
    fmt = lambda r: "  ".join(c.ljust(wid[i]) for i, c in enumerate(r)).rstrip()
    print(f"TEAM for {st.get('title') or st['branch']}: who builds each step, on which model and thinking level")
    print(fmt(head))
    for r in rows:
        print(fmt(r))
    if any(r[2] == "NOBODY" for r in rows):
        print("WARN a step has no coder on its model: `orch plan model <Mn> <model>` adds one")
    kinds = list(dict.fromkeys([w["kind"] for w in st["workers"].values()]
                               + [(st.get("reviewer_info") or {}).get("kind")]))
    for kind in [k for k in kinds if k]:
        models, efforts = model_choices(kind)
        if models:
            print(f"You can pick ({kind}): models {', '.join(models)}"
                  + (f" · thinking {', '.join(efforts)}" if efforts else " · no thinking setting"))
    deny = (models_catalog() or {}).get("policy", {}).get("deny") or []
    if deny:
        print(f"Never allowed: {', '.join(deny)}")
    print("Change one: orch plan model <Mn|reviewer> <model>@<thinking>   (`auto` gives a step back to its level)")
    print(f"ASK: Keep this team? ({cmd_plan_team(st, summary=True)})   (the question for your picker, with the team "
          f"in it, after the plan cards and this table are in your chat)")


def plan_not_started(st):
    return all(st["tasks"][t]["status"] in ("pending", "needs-answer", "skipped") for t in st["order"])


def _plan_section(lines, tid):
    i0 = next(i for i, ln in enumerate(lines) if (m := HEAD_RE.match(ln)) and m.group(2) == tid)
    i1 = next((i for i in range(i0 + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return i0, i1


def cmd_plan_model(args):
    """orch plan model <Mn|reviewer> <model>[@<thinking>] -> the developer's choice, written into plan.md: `Model:`
    on the milestone (a lock: only coders on that model take it, orch never moves it to another model), or the
    model on the Reviewer line. When no coder runs that model, a new coder joins Workers; `orch team up` opens its
    panel. `auto` takes a milestone's lock off again. Then `orch sync`."""
    if len(args) == 3 and "@" not in args[1] and re.fullmatch(r"[A-Za-z]+", args[2]):
        args = [args[0], f"{args[1]}@{args[2]}"]            # `M3 gpt-6.2-sol low` -> `M3 gpt-6.2-sol@low`
    if len(args) != 2:
        die(PLAN_USAGE)
    target, mid = args[0], args[1].strip("`").lower()
    is_rev = target.lower() == "reviewer"
    if not is_rev and not re.fullmatch(r"M\d+", target):
        die(PLAN_USAGE)
    plan = ORCH / "plan.md"
    if not plan.exists():
        die("missing .orchestrate/plan.md — write the plan first")
    text = plan.read_text()
    cfg, tasks = parse_plan(text)
    get = lambda k: " ".join(cfg.get(k, [])).strip()
    if get("repos"):
        die("this is a workspace of several repos: run `orch plan model` inside the repo the milestone belongs to")
    if not is_rev and target not in {t["id"] for t in tasks}:
        die(f"{target} is not in plan.md")
    workers_s, rev_s, lead_s = get("workers"), get("reviewer"), get("lead")
    workers, models = parse_agents(workers_s), parse_models(workers_s)
    rname = None
    if rev_s and not rev_s.lower().startswith("none"):
        rm = re.match(r"([\w.-]+)\s*\(", rev_s)
        rname = rm.group(1) if rm else None
    lines = text.split("\n")
    old_st = json.loads(STATE.read_text()) if STATE.exists() else {}
    cat = models_catalog()
    reg = registry(required=False) or {}
    notes = []
    if run_mode(old_st) == "subagent":
        die("this plan is in subagent mode: its subagents run on the models in your orch config, not on panels "
            "(`/orch-mode` in Pi sets them)")
    old_lock = None if is_rev else (field(next(t for t in tasks if t["id"] == target), "model").split() or [""])[0].lower()
    still = {(field(t, "model").split() or [""])[0].lower() for t in tasks if t["id"] != target}
    if old_lock and old_lock != mid and old_lock not in still:
        left = [n for n, m in models.items() if m == old_lock]
        if left:
            notes.append(f"NOTE    {', '.join(left)} ({old_lock}) stays in the team and may take other steps of its "
                         f"level; take it out of Workers in plan.md if you don't want its panel")
    if mid in ("auto", "any", "none"):
        if is_rev:
            die("the reviewer always runs a model: name one (`orch plan team` lists them)")
        i0, i1 = _plan_section(lines, target)
        lines = lines[:i0] + [ln for ln in lines[i0:i1] if not re.match(r"Model:\s", ln)] + lines[i1:]
        plan.write_text("\n".join(lines))
        print(f"UNLOCKED {target}: it goes to a coder of its level again")
        for n in notes:
            print(n)
        cmd_sync([])
        return
    why = model_denied(cat, mid)
    if why:
        die(f"{mid} is not allowed by the model policy (pattern {why!r}) — `orch plan team` lists what you can pick")
    base, eff = split_effort(mid)
    team_kinds = list(dict.fromkeys(k for k, _ in workers.values()))
    if is_rev:
        if not rname:
            die("the plan has no reviewer (`Reviewer: none`)")
        kind = parse_agents(rev_s)[rname][0]
    else:
        same = [workers[n][0] for n, m in models.items() if m and split_effort(m)[0] == base and n in workers]
        in_cat = [k for x, m in ((cat or {}).get("models") or {}).items() if split_effort(x)[0] == base
                  for k in m.get("kinds") or []]
        lead_kind = next(iter(parse_agents(lead_s).values()), (None,))[0]
        kind = next((k for k in same + [k for k in in_cat if k in team_kinds] + [lead_kind] + team_kinds if k), None)
        if not kind:
            die("the plan has no Workers to add a coder to")
    v = reg.get(kind) or {}
    if eff and reg and not v.get("effort_flag"):
        die(f"{kind} has no thinking setting orch can start it with: name the model without @{eff}")
    efforts = [str(e).lower() for e in v.get("efforts") or []]
    if eff and efforts and eff not in efforts:
        die(f"{kind} has no thinking level {eff!r}: pick one of {', '.join(efforts)}")
    choices, _ = model_choices(kind)
    if choices and base not in choices:
        notes.append(f"NOTE    {base} is not in the list {kind} gives ({', '.join(choices)}): check the name")
    if cat and model_tier(cat, mid) is None:
        notes.append(f"NOTE    {mid} has no level (small / medium / high) in the catalog: fine for your choice, "
                     f"orch only can't compare it with the others")
    hend = next((i for i, ln in enumerate(lines) if ln.startswith("## ")), len(lines))
    if is_rev:
        i = next(i for i in range(hend) if lines[i].startswith("Reviewer:"))
        pane = parse_agents(rev_s)[rname][1]
        lines[i] = f"Reviewer: {rname} ({kind}: {mid}" + (f" @pane:{pane}" if pane else "") + ")"
        plan.write_text("\n".join(lines))
        print(f"REVIEWER {rname} now runs {base} on {eff or 'its default'} thinking")
        oldm = parse_models(rev_s).get(rname)
        if oldm != mid and herdr_state(rname) is not None:
            notes.append(f"NOTE    {rname}'s panel is open on {oldm or 'another model'}: quit the agent in that panel "
                         f"(or close it), then `orch team up` opens it again on {mid}")
    else:
        who = [n for n, m in models.items() if m == mid and n in workers]
        if not who:
            same_kind = [n for n, (k, _) in workers.items() if k == kind]
            pm = re.match(r"(.*?)(\d+)$", same_kind[0]) if same_kind else None
            prefix = pm.group(1) if pm else f"{kind}-"
            taken = set(workers) | ({rname} if rname else set()) | set(parse_agents(lead_s))
            nums = [int(m.group(1)) for n in taken if (m := re.fullmatch(re.escape(prefix) + r"(\d+)", n))]
            new = f"{prefix}{max(nums, default=0) + 1}"
            i = next(i for i in range(hend) if lines[i].startswith("Workers:"))
            lines[i] = lines[i].rstrip().rstrip(",") + f", {new} ({kind}: {mid})"
            who = [new]
            started = any((w or {}).get("dir") for w in (old_st.get("workers") or {}).values())
            notes.append(f"NEW     coder {new} ({kind}: {mid}) joins the team for {target}: "
                         + ("run `orch start` (it makes its folder), then `orch team up` opens its panel"
                            if started else "`orch team up` opens its panel when the run starts (on go)"))
        i0, i1 = _plan_section(lines, target)
        sec = [ln for ln in lines[i0 + 1:i1] if not re.match(r"Model:\s", ln)]
        at = next((k + 1 for k, ln in enumerate(sec) if ln.startswith("Tier:")), 0)
        sec.insert(at, f"Model: {mid}")
        lines = lines[:i0 + 1] + sec + lines[i1:]
        plan.write_text("\n".join(lines))
        print(f"LOCKED  {target} to {base} on {eff or 'its default'} thinking: only {' or '.join(who)} takes it, "
              f"and orch never moves it to another model (to change it: `orch plan model {target} <model>`)")
        ot = (old_st.get("tasks") or {}).get(target) or {}
        if ot.get("status") in ACTIVE:
            notes.append(f"NOTE    {target} is being worked on by {ot.get('worker')} now: your choice counts from its "
                         f"next start. To move it now: `orch set {target} paused`, then `orch dispatch {target}`")
        elif ot.get("status") == "merged":
            notes.append(f"NOTE    {target} has already landed: for a change to it on this model, "
                         f"`orch fix {target} \"<the change>\" --to {who[0]}`")
    for n in notes:
        print(n)
    cmd_sync([])


def cmd_plan(args):
    """orch plan show -> the plan for a person: one short card per milestone in plain words (from each milestone's
    `Plain:` line), what it waits for and why, who builds it on which model, how long it should take, and which
    milestones run together. plan.md keeps every detail; this is the part a developer reads.
    orch plan team -> the model table; orch plan model -> the developer's choice of model for a step or the reviewer."""
    if args[:1] == ["team"]:
        return cmd_plan_team(load())
    if args[:1] == ["model"]:
        return cmd_plan_model(args[1:])
    if args[:1] != ["show"]:
        die(PLAN_USAGE)
    st = load()
    tids = [t for t in st["order"] if st["tasks"][t]["status"] != "skipped"]
    print(f"PLAN in plain words: {st.get('title') or st['branch']} — {len(tids)} milestone(s) on {st['branch']}"
          + (f", about {_short_dur(st['estimate_s'])} in all" if st.get("estimate_s") else ""))
    missing = []
    for tid in tids:
        t = st["tasks"][tid]
        plain = (t.get("plain") or "").strip()
        if not plain:
            missing.append(tid)
        print(f"\n{tid} {t['title']}" + (f" — {plain}" if plain else ""))
        if t.get("why_sep") and len(tids) > 1:
            print(f"   Why its own step: {t['why_sep']}")
        deps = [d for d in t["deps"]]
        if deps:
            why = re.sub(r"^(M\d+[\s,]*)+", "", t.get("deps_text") or "").strip(" ()") if len(deps) == 1 else ""
            m = re.findall(r"M\d+\s*\(([^)]*)\)", t.get("deps_text") or "")
            why = "; ".join(m) or why
            print(f"   Waits for: {', '.join(deps)}" + (f" ({why})" if why else ""))
        else:
            print("   Waits for: nothing, it can start first")
        who = []
        for n in eligible_workers(st, t):
            w = st["workers"][n]
            who.append(f"{n} ({w['model']})" if w.get("model") else n)
        bits = [f"Built by: {' or '.join(who) if who else 'the next free coder'}"]
        if t.get("model"):
            bits.append(f"locked by you to {t['model']}")
        elif t.get("tier"):
            bits.append(f"{t['tier']} model")
        if t.get("estimate_s"):
            bits.append(f"about {_short_dur(t['estimate_s'])}")
        bits.append(f"reviewed by {st['reviewer']}" if t.get("review") and st.get("reviewer") else "no review")
        print("   " + " · ".join(bits))
        if t.get("door") == "one-way":
            print("   Hard to undo" + (f": {t['door_why']}" if t.get("door_why") else "") + ". It waits for your OK "
                  f"(`orch approve {tid}`) before it lands, with the coder's proof that it is safe.")
        if t.get("guard"):
            print(f"   Guard: {t['guard']}. Its coder shows the check fails when the guard is broken, then passes.")
        if t["status"] != "pending":
            now_ = {"merged": "done, on the branch", "coding": "being built", "verifying": "being checked",
                    "awaiting-review": "waiting for the reviewer", "reviewing": "being reviewed",
                    "reviewed": "reviewed, landing next", "committed": "landing", "needs-fix": "being fixed",
                    "paused": "paused", "failed": "failed", "held": "waiting for your OK",
                    "needs-answer": "waiting for your answer"}.get(t["status"], t["status"])
            print(f"   Now: {now_}" + (f" ({t['reason']})" if t.get("reason") and t["status"] != "merged" else ""))
    steps = plan_steps(st, tids)
    if len(tids) > 1:
        print("\nOrder:")
        for i, g in enumerate(steps, 1):
            print(f"  {i}. {' and '.join(g)}" + (" at the same time" if len(g) > 1 else "")
                  + ("" if i == 1 else f" (after {' and '.join(steps[i - 2])})"))
    if st.get("glossary_additions"):
        print(f"\nNew words this feature adds to {docs_root(st)[1]}/glossary.md:")
        for g in st["glossary_additions"]:
            print(f"  - {g}")
    if missing:
        print(f"\nWARN no `Plain:` line for {', '.join(missing)}: add one sentence in plain words to each "
              f"(what the developer will get, no code words), then `orch sync`.")
    print("\nEvery detail (files, criteria, models, notes) stays in .orchestrate/plan.md.")
    if plan_not_started(st):
        if run_mode(st) != "subagent":
            print()
            cmd_plan_team(st)
        print("\nSHOW IN CHAT: the developer does not see this output: your tool folds command output away (Antigravity, "
              "Claude Code, Codex, Pi). Write these cards" + ("" if run_mode(st) == "subagent" else " and the team table")
              + " in your own reply, as they are, before you ask anything or say go.")


def cmd_events(args):
    """orch events [--peek] -> what the lead was woken for. Reading the events acknowledges them (not with --peek).
    Once the lead has read FINISHED, the finished run moves to .orchestrate/drafts/ (6.52.2; nothing more printed)."""
    _cmd_events(args)
    if "--peek" not in args:
        with contextlib.suppress(Exception):
            run_to_drafts()


def _cmd_events(args):
    peek = "--peek" in args
    with state_lock():
        st = load()
        if not lead_on(st):
            print("This run has no lead events (plan header: `Lead: lead (<kind>)`, and not `Lead mode: off`).")
            return
        if not peek and lead_missing(st):
            if _use_hc():
                if os.environ.get("HC_TERMINAL_ID"):
                    _, line = name_lead(st["lead"]["name"], st)
                    print(line)
                else:
                    print(f"LEAD    the lead ({st['lead']['name']}) is not in hc: run `orch lead run` from the lead "
                          f"terminal, or `hc label <its address> orch_lead={st['lead']['name']}`")
            elif os.environ.get("HERDR_PANE_ID"):
                _, line = name_lead(st["lead"]["name"], st)
                print(line)
            else:
                print(f"LEAD    the lead ({st['lead']['name']}) is not in herdr: run `orch lead run` from the lead "
                      f"pane, or `herdr agent rename <its pane id> {st['lead']['name']}`")
        new = unread_events(st)
        old = [e for e in st["lead_events"] if e.get("read") and e["kind"] in LEAD_BLOCKING and event_open(st, e)]

        def show(e):
            tt = st["tasks"].get(e.get("task") or "", {})
            head = f"#{e['id']} {e['kind'].upper()}" + (f" {e['task']} \"{tt.get('title', '')}\"" if e.get("task") else "")
            print(head + (f": {e['text']}" if e.get("text") else ""))
            print("    -> " + EVENT_HELP.get(e["kind"], "").format(t=e.get("task") or "<Mn>"))
            print("    SAY: " + say_line(st, e))
            if e.get("task") and e["kind"] in LEAD_BLOCKING and (vu := view_url(e["task"])):
                print(f"    SEE: {vu}   (give the developer this link with the SAY line)")
            if e["kind"] == "finished":
                print("\n".join("    " + x for x in manual_block(st)[0]))
        print(f"EVENTS for the lead — run {st['branch']}: {len(new)} new, {len(old)} still open")
        for e in new:
            show(e)
        if old:
            print("STILL OPEN (you have seen these; they close when the milestone moves on):")
            for e in old:
                show(e)
        hold = undispatched(st)
        if hold:
            print("READY — waiting for your dispatch:")
            for tid in hold:
                t = st["tasks"][tid]
                print(f"  {tid} \"{t['title']}\"" + (f" tier {t['tier']}" if t.get("tier") else "")
                      + f" -> {' or '.join(eligible_workers(st, t))}:  orch dispatch {tid}")
        free = [n for n, w in st["workers"].items() if not w.get("task")]
        print("WORKERS: " + ", ".join(
            f"{n} ({w['kind']}" + (f": {w['model']}, {w.get('tier') or 'unrated'}" if w.get("model") else "") + ")"
            + (" free" if n in free else f" on {w['task']}") for n, w in st["workers"].items()))
        print("event manager: " + (driver_line(driver_info()) if driver_alive() else
                                   "NOT running — your next `orch dispatch` or `orch answer` starts it"
                                   + (" (work is in progress: run `orch resume` now)" if needs_manager(st) else "")))
        if not new and not old and not hold:
            print("Nothing needs you.")
        kinds = list(dict.fromkeys([e["kind"] for e in new + old] + (["ready"] if hold else [])))
        rules_given = False
        pb = asset("playbooks/run.md") if kinds else None
        if pb:                                   # the playbook's own words for these events: a wake-up never needs
            text = pb.read_text()                # `orch lead run` again, even after the lead's context was compacted
            print("\nWHAT TO DO (from `orch lead run`; you need no other part of the playbook for these events):")
            full = not st.get("lead_rules")
            print(run_playbook_part(text, "rules" if full else "short"), end="")
            if full and not peek:
                st["lead_rules"] = now()
                rules_given = True
            rows = "".join(run_playbook_part(text, k) for k in kinds if k != "all_done")
            if rows:
                print("| Event | What you do |\n|---|---|\n" + rows, end="")
            if "all_done" in kinds:
                print("\n" + run_playbook_part(text, "ALL_DONE"), end="")
        if not pb:
            print("Handle each event above, then STOP: you are woken again when something else happens. Never prompt a "
                  "coder yourself and never poll.")
        if new or old:
            print("BEFORE YOU STOP, tell the developer in your chat, one short line per event: its SAY line, then what "
                  "you did about it (or \"nothing for me to do\"). Never end a wake-up without saying it.")
        if not peek and new:
            for e in new:
                e["read"] = now()
            if st.get("lead_wake"):
                st["lead_wake"]["read_ts"] = now()        # for the event manager's timing line
            save(st)
            write_story(st)
        elif rules_given:
            save(st)


def cmd_escalate(args):
    """orch escalate Mn [reason] -> a milestone out of rounds gets one more go on a stronger model, if the team has
    one (exit 3: nothing stronger, or it was escalated before)."""
    need(args, 1, "escalate <Mn> [reason]")
    tid, reason = args[0], " ".join(args[1:])
    st = load()
    t = task(st, tid)
    if t.get("model"):
        print(f"NO_ESCALATION {tid} (the developer locked it to {t['model']}: only they change that, "
              f"with `orch plan model {tid} <model>`)")
        sys.exit(3)
    cur = rank(st["workers"].get(t.get("worker") or t.get("last_worker") or "", {}).get("tier"))
    above = sorted({rank(w.get("tier")) for w in st["workers"].values()} - set(range(0, max(cur, need_rank(t)) + 1)))
    if t.get("escalated") or not cur or not above:
        print(f"NO_ESCALATION {tid}")
        sys.exit(3)
    tier = TIERS[above[0] - 1]
    t.update(escalated=True, min_tier=tier, fix_base=t.get("fix", 0), review_base=t.get("review_round", 0))
    t.pop("assign", None)
    why = f"escalated to a {tier}-tier model: {reason}" if reason else f"escalated to a {tier}-tier model"
    _park(st, tid, "pending", why)
    lead_event(st, "escalated", tid, why)
    save(st)
    print(f"ESCALATED {tid} -> {tier}")


def cmd_nudge(args):
    """orch nudge Mn -> re-send the current prompt once; exit 3 if already nudged."""
    need(args, 1, "nudge <Mn>")
    tid = args[0]
    st = load()
    t = task(st, tid)
    w = t.get("wait") or die(f"{tid} is not waiting on anyone")
    if w.get("nudges", 0) >= 1:
        print(f"ALREADY_NUDGED {tid}")
        sys.exit(3)
    try:
        deliver(st, w["agent"], "You stopped before finishing. " + w["prompt"])
    except DeliveryError as e:
        die(f"could not nudge {w['agent']}: {e}")
    _delivered(st, w["agent"])
    w["nudges"] = w.get("nudges", 0) + 1
    w["since"] = now()
    w.pop("idle_since", None)
    w.pop("bg_wait_since", None)
    save(st)
    print(f"NUDGED {tid} -> {w['agent']}")


def auto_checked(st, final_ok):
    """What the run already verified without a person, for the summary: the check command, the reviews, and each
    acceptance criterion with the coder's and the reviewer's evidence. The lead builds on this, so the manual
    checklist holds only what a person must look at. Only recorded facts; a criterion nobody gave evidence for says so."""
    try:
        _, ptasks = parse_plan((ORCH / "plan.md").read_text())
    except OSError:
        ptasks = []
    out = [f"- Check command `{st['check']}` on the finished branch: {'PASS' if final_ok else 'FAIL'}"]
    for tid in st["order"]:
        t = st["tasks"][tid]
        if t["status"] != "merged":
            continue
        pt = next((x for x in ptasks if x["id"] == tid), {"fields": {}})
        crit = [v.lstrip("- ").strip() for v in pt["fields"].get("acceptance criteria", [])]
        crit = [v for v in crit if v and v.lower() != "none"]
        res, _ = read_result(t.get("last_result"))
        coder = {str(c.get("id")): c for c in (res or {}).get("criteria", []) if isinstance(c, dict)}
        k = t.get("review_round", 0)
        rev, _ = read_json(ORCH / "review" / tid / f"review-{k}.json") if k else (None, None)
        rcrit = rev.get("criteria", []) if isinstance(rev, dict) and isinstance(rev.get("criteria", []), list) else []
        reviewer = {str(c.get("id")): c for c in rcrit if isinstance(c, dict)}
        passed = sum(1 for c in t.get("checks") or [] if c.get("ok"))
        out.append(f"- {tid} \"{t['title']}\": check command passed" + (f" {passed}x" if passed > 1 else "")
                   + (f"; review passed (round {k})" if t.get("review") and k else "; no review planned"))
        for i, text in enumerate(crit, 1):
            cid, ev = f"AC{i}", []
            c, r = coder.get(cid), reviewer.get(cid)
            if c and c.get("met") is not None:
                ev.append(f"coder: {'met' if c['met'] else 'NOT met'}" + (f" ({c['evidence']})" if c.get("evidence") else ""))
            if r and r.get("met") is not None:
                ev.append(f"reviewer: {'met' if r['met'] else 'NOT met'}" + (f" ({r['note']})" if r.get("note") else ""))
            dv = deferred_of(t).get(cid)
            if dv and not (c and c.get("met")):
                out.append(f"  - {cid} {text} — DEFERRED, NOT done (approved by the developer: {dv.get('reason', '')}). "
                           f"See \"Deferred: not done, follow-ups\"")
                continue
            out.append(f"  - {cid} {text} — " + ("; ".join(ev) if ev else "no evidence recorded: the lead checks it, "
                                                 "or it goes on the manual list"))
    return "\n".join(out)


def deferred_lines(st):
    """The summary's list of criteria the developer approved leaving undone: each is NOT done and needs a follow-up.
    A deferred criterion the coder reports as met after all is left out (it was done)."""
    out = []
    for tid in st["order"]:
        t = st["tasks"][tid]
        dfr = deferred_of(t)
        if not dfr:
            continue
        res, _ = read_result(t.get("last_result"))
        met = {str(c.get("id")) for c in (res or {}).get("criteria", []) if isinstance(c, dict) and c.get("met")}
        for cid, v in dfr.items():
            if cid in met:
                continue
            out.append(f"- {tid} {cid} \"{v.get('text', '')}\": NOT done. Approved by the developer: "
                       f"{v.get('reason', '')}. Follow-up: when it can be built, `orch fix {tid} \"{v.get('text', '')}\"`")
    return out


RATE_RE = re.compile(r"usage limit|rate.?limit|quota|too many requests|\b429\b|limit reached|try again (in|at)|out of credits",
                     re.I)
BG_WAIT_RE = re.compile(
    r"\b(?:background\s+tasks?|task-\d+|one-shot\s+timers?|scheduled\s+(?:a\s+|\d+\s+)?(?:\d+\s*(?:s|sec|second|m|min|minute)s?\s+)?timers?|"
    r"waiting\s+(?:for|on)\s+(?:the\s+)?(?:background|tasks?|timers?|builds?|tests?|checks?|commands?|wakeups?)|"
    r"run_in_background|NotificationTimeoutSeconds|DurationSeconds)\b",
    re.I,
)


class _Stop(BaseException):
    """`orch stop` (or a closed terminal) asked the event manager to stop: unwinds to cmd_autopilot."""


_STOP = {"asked": None, "child": None}


def _on_stop_signal(signum, _frame):
    """First signal: stop at the next safe point (a running `orch poll` is ended, as it only waits). Second: now."""
    why = "terminal closed (SIGHUP)" if signum == getattr(signal, "SIGHUP", None) else "SIGTERM"
    try:
        req = json.loads((ORCH / "stop.request").read_text())
        if now() - req.get("ts", 0) < 120:
            why = "orch stop" + (" --now" if req.get("now") else "")
    except (OSError, ValueError):
        pass
    again = _STOP["asked"] is not None
    _STOP["asked"] = why
    child = _STOP["child"]
    if child is not None and child[0].poll() is None and (again or child[1] == "poll"):
        with contextlib.suppress(OSError):
            child[0].terminate()
    if again:
        raise _Stop()


def _stop_point():
    if _STOP["asked"]:
        raise _Stop()


def cmd_autopilot(args):
    """The event manager (see _autopilot). This wrapper records how it ends: every stop writes a last line to
    autopilot.log, a Python error writes the traceback, and a manager that was killed without a word (memory guard,
    a crash of the whole terminal) is found by the next one, which looks up why in the computer's own log."""
    with contextlib.suppress(OSError, ValueError):
        if STATE.exists() and run_mode(json.loads(STATE.read_text())) == "subagent":
            die("this run is in subagent mode: there is no event manager; the lead drives it with `orch sub next`")
    take_lease()
    if STATE.exists():
        manager_begin()
    tag = run_tag() if STATE.exists() else f"[{ROOT.name}]"
    with contextlib.suppress(ValueError, OSError):
        signal.signal(signal.SIGTERM, _on_stop_signal)
        signal.signal(signal.SIGHUP, _on_stop_signal)

    def ended(how, detail=""):
        nonlocal tag
        if STATE.exists():
            tag = run_tag()
        with contextlib.suppress(BaseException):
            with state_lock():
                s_ = load()
                m = s_["run"].get("manager") or {}
                if m.get("pid") == os.getpid():
                    m["ended"] = {"ts": now(), "how": how, "reason": detail[:300]}
                    s_["run"]["manager"] = m
                    save(s_)
    try:
        _autopilot(args)
        ended("finished")
        log_line(f"{tag} STOPPED: the event manager finished")
    except _Stop:
        why = _STOP["asked"] or "stop"
        ended("stopped", why)
        log_line(f"{tag} STOPPED: {why} — nothing is lost; `orch resume` starts it again")
        print(f"STOPPED ({why})", flush=True)
        with contextlib.suppress(OSError):
            (ORCH / "stop.request").unlink()
        sys.exit(0)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        unwoken = ""
        with contextlib.suppress(BaseException):
            unwoken = lead_unwoken(load()) if STATE.exists() else ""
        ended("exit", f"exit {code}" + (f"; {unwoken}" if unwoken else ""))
        log_line(f"{tag} STOPPED: " + ("the event manager finished the run (exit 0)" if code == 0 else
                                       f"the event manager exited (code {code}); the line above says why")
                 + (f" — but {unwoken}" if unwoken else ""))
        if unwoken and shutil.which("notify-send"):
            subprocess.run(["notify-send", "orch autopilot", f"{tag} {unwoken}"], capture_output=True)
        raise
    except KeyboardInterrupt:
        ended("stopped", "Ctrl-C")
        log_line(f"{tag} STOPPED: Ctrl-C")
        raise
    except BaseException as e:
        import traceback
        tb = traceback.format_exc()
        ended("crashed", f"{type(e).__name__}: {e}")
        log_line(f"{tag} CRASHED: {type(e).__name__}: {e}")
        for l in tb.rstrip().splitlines()[-40:]:
            log_line(f"{tag}   {l}")
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "orch autopilot", f"{tag} CRASHED: {type(e).__name__}: {e}"],
                           capture_output=True)
        raise


def lead_unwoken(st):
    """The event manager is leaving: if the lead still has unread events, one line that says so and why (it was never
    woken because herdr can't find it, or it did not read the wake-ups), with what to do. "" when all is read."""
    if not lead_on(st):
        return ""
    un = wake_events(st)
    if not un:
        return ""
    name, lw = st["lead"]["name"], st.get("lead_wake") or {}
    gone = lead_missing(st) if lw.get("gone") or not lw.get("n") else None
    what = ", ".join(dict.fromkeys(e["kind"].upper() + (f" {e['task']}" if e.get("task") else "") for e in un[:6]))
    if gone or lw.get("gone"):
        return (f"the lead `{name}` was never woken ({gone or 'herdr could not find it'}): {len(un)} event(s) wait "
                f"for it ({what}). Name the lead's pane (herdr agent rename <its pane id> {name}), then `orch resume` "
                f"wakes it; `orch events --peek` shows them")
    return (f"the lead `{name}` has not read {len(un)} event(s) ({what}) — tell it: run `orch events`")


def manager_begin():
    """The event manager starting: report a predecessor that died without a word, then record this one (pid, host,
    this run's processes) so the next one can do the same for it. Safe to call twice."""
    with state_lock():
        st = load()
        m = st["run"].get("manager") or {}
        if m.get("pid") == os.getpid():
            return
        dead = note_dead_manager(st, save_it=False, starting=True)
        if dead:
            print(dead, flush=True)
            if shutil.which("notify-send"):
                subprocess.run(["notify-send", "orch autopilot", dead.splitlines()[0]], capture_output=True)
        st["run"]["manager"] = {"pid": os.getpid(), "host": socket.gethostname(), "started": now(),
                                "scope": os.environ.get("ORCH_SCOPE") or None, **run_processes(st)}
        save(st)


def _autopilot(args):
    """The event manager: a plain script that watches the agents, runs checks, sends fixes and reviews, merges, and
    wakes the lead when something needs a decision. It is the only driver of a run: it holds the driver lease, and
    other processes can't change the run meanwhile (the lead's `orch dispatch` / `orch answer` are requests it
    carries out). Without a lead (`Lead mode: off`) it dispatches by itself and stops (exit 3) when a human is needed."""
    me = [sys.executable, os.path.abspath(__file__)]
    if os.environ.get("ORCH_FAULT") == "autopilot-error":
        raise ValueError("test crash")             # test hook: a Python error inside the event manager

    def say(msg, important=False):
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)
        log_line(msg)
        if important and shutil.which("notify-send"):
            subprocess.run(["notify-send", "orch autopilot", msg], capture_output=True)

    def run(*a, ok=(0,)):
        _stop_point()
        p = subprocess.Popen(me + [str(x) for x in a], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        _STOP["child"] = (p, str(a[0]))
        try:
            so, se = p.communicate()
        finally:
            _STOP["child"] = None
        r = subprocess.CompletedProcess(p.args, p.returncode, so, se)
        _stop_point()                    # `orch stop` came while it ran: the step is done, stop here
        out = (r.stdout + r.stderr).strip()
        if r.returncode not in ok:
            raise RuntimeError(f"orch {' '.join(str(x) for x in a)} -> exit {r.returncode}: {out}")
        if r.returncode == 0 and a[0] in ("send", "review"):
            # a job just started: tell herdr's sidebar now, not at the next round (a short review could be missed)
            with contextlib.suppress(NameError):
                if names:
                    names.update(load())
        return r.returncode, out

    def patch_state(fn):
        with state_lock():
            s_ = load()
            fn(s_)
            save(s_)

    def check(cwd, tid=None, where="worktree"):
        ok, tail, secs = run_check(load(), cwd, tid)
        patch_state(lambda s_: note_green(s_, cwd, ok, tid))
        if tid:
            patch_state(lambda s_: s_["tasks"][tid].setdefault("checks", []).append(
                {"where": where, "ok": ok, "secs": secs, "ts": now()}))
        return ok, tail

    def park(tid, status, reason, important=True, lost=False):
        run("park", tid, status, *(["--lost"] if lost else []), reason)
        t_ = load()["tasks"][tid]
        if t_["status"] == "failed" and status != "failed":
            say(f"{tid} failed: {t_.get('reason')}", True)
        else:
            say(f"{tid} {status}: {reason}", important)

    def fail(tid, reason):
        """Out of rounds: one more go on a stronger model when the team has one, else failed (the lead hears of it)."""
        code, out = run("escalate", tid, reason, ok=(0, 3))
        if code == 0:
            say(f"{tid}: {reason} -> {out.split('->')[-1].strip()}-tier model gets one fresh round, with the work so far", True)
        else:
            park(tid, "failed", reason)

    def wake_lead(force=False):
        """Tell the lead it has unread events, and make sure the wake-up became a turn. Sending the prompt proves
        nothing: it can sit in the pane's input box or collide with what the developer is typing. Only the lead
        reading its events (`orch events`) counts. A lead that is idle again with the events still unread did not
        pick the wake-up up, so it is sent again: after LEAD_CONFIRM_S, then twice that, and so on (never longer
        than LEAD_REWAKE_S), up to LEAD_MAX_WAKES; then the developer is told. A lead herdr can't watch is woken
        again every LEAD_REWAKE_S. The events themselves are already safe in state.json."""
        s_ = load()
        if not lead_on(s_):
            return
        un_all = unread_events(s_)
        un = wake_events(s_)
        lw = s_.get("lead_wake") or {}
        lead = s_["lead"]["name"]
        if not un_all:
            if lw.get("n") and not lw.get("ack"):
                patch_state(lambda s2: s2.update(lead_wake={**(s2.get("lead_wake") or {}), "ack": True}))
                rt, first = lw.get("read_ts"), lw.get("first_ts") or lw.get("ts")
                say(f"the lead ({lead}) picked up its events" + (
                    f" (read {max(0, rt - first)}s after the first wake-up, {max(0, rt - lw['oldest'])}s after the "
                    f"oldest event; seen here {max(0, now() - rt)}s later)" if rt and first and lw.get("oldest") else ""))
            return
        if not un:
            return                                    # news only: it comes with the next wake-up that needs the lead
        if lead_compacting(s_) and not force:
            return                                    # the lead is compacting its chat after go: wake it after that
        newest = max(e["id"] for e in un)
        # a wake the lead has not acted on yet covers newer events too: it reads the whole queue when it comes
        same = any(e["id"] <= lw.get("upto", 0) for e in un)
        n = lw.get("n", 0) if same else 0
        if same and now() - lw.get("ts", 0) < lw.get("wait", LEAD_REWAKE_S):
            return
        watch = watched(s_, lead)
        if watch and not force:
            hs = herdr_state(lead)
            if hs is None:
                if not lw.get("gone") or now() - lw.get("ts", 0) >= SEND_RETRY_S:
                    rename_lost(s_, hints=False)
                    hs = herdr_state(lead)
                if hs is None:
                    if not lw.get("gone"):
                        say(f"the lead ({lead}) is not in herdr — run `orch lead run` (or `orch events`) from the "
                            f"lead pane, or `herdr agent rename <pane> {lead}`; {len(un)} event(s) wait for it "
                            f"(`orch events --peek` shows them)", True)
                    patch_state(lambda s2: s2.update(lead_wake={**(s2.get("lead_wake") or {}), "gone": True,
                                                                "ts": now()}))
                    return
                say(f"reconnected to the lead ({lead}) in herdr — waking it now")
                patch_state(lambda s2: s2.update(lead_wake={k: v for k, v in (s2.get("lead_wake") or {}).items()
                                                            if k != "gone"}))
                lw = load().get("lead_wake") or {}
            if word(hs, "working", "blocked"):
                return                                # in a turn: the events wait in the queue, one wake when it is idle
        if n >= LEAD_MAX_WAKES:
            if not lw.get("told"):
                patch_state(lambda s2: s2["lead_wake"].update(told=True))
                say(f"the lead ({lead}) has not read its events after {LEAD_MAX_WAKES} wake-ups — look at its pane "
                    f"(if the wake-up text sits in its input box, press Enter), or tell it: run `orch events`. "
                    f"{len(un)} event(s) wait for it (`orch events --peek` shows them)", True)
            return
        text = (f"orch: {len(un_all)} new event(s) in the run on {s_['branch']} need the lead. Run `orch events` and "
                f"handle what it prints, then stop.")
        try:
            deliver(s_, lead, text)
        except DeliveryError as e:
            say(f"could not wake the lead ({lead}): {e} — will retry; the events are kept")
            gone = bool(lw.get("gone")) or "not_found" in str(e) or "not found" in str(e)   # herdr has no such agent
            patch_state(lambda s2: s2.update(lead_wake={"upto": newest, "ts": now(), "n": n, "wait": SEND_RETRY_S,
                                                        **({"gone": True} if gone else {})}))
            return
        wait = min(LEAD_REWAKE_S, LEAD_CONFIRM_S * 2 ** n) if watch else LEAD_REWAKE_S
        oldest = min(e["ts"] for e in un)
        first_ts = lw.get("first_ts", lw.get("ts")) if n else now()
        patch_state(lambda s2: s2.update(lead_wake={"upto": newest, "ts": now(), "n": n + 1, "wait": wait,
                                                    "first_ts": first_ts, "oldest": oldest}))
        what = ", ".join(f"{e['kind']}{' ' + e['task'] if e.get('task') else ''}" for e in un_all[:6])
        if n:
            say(f"the lead ({lead}) did not pick up its wake-up (" + ("idle again, " if watch else "")
                + f"events still unread after {now() - lw.get('ts', now())}s) -> sent it again "
                f"({n + 1} of {LEAD_MAX_WAKES}): {len(un_all)} event(s) — {what}")
        else:
            say(f"woke the lead ({lead}): {len(un_all)} event(s) — {what} (sent; it counts once the lead reads them; "
                f"oldest event {max(0, now() - oldest)}s old)")

    def tend_lead_compact():
        """Once per run, when the lead is idle after go, type its tool's compact command into its pane, so the
        planning does not ride along on every later call. Wake-ups wait until herdr shows it idle again."""
        s_ = load()
        if not lead_on(s_):
            return
        lead = s_["lead"]
        name = lead["name"]
        lc = s_.get("lead_compact") or {}
        if lc.get("done"):
            return
        if lc.get("sent"):
            hs = herdr_state(name)
            busy = hs is not None and busy_word(hs)
            late = now() - lc["sent"] > COMPACT_MAX_S
            if not late and (busy or hs is None):
                if lc.get("idle_since"):
                    patch_state(lambda s2: s2["lead_compact"].update(idle_since=None))
                return
            if not late and not lc.get("idle_since"):
                patch_state(lambda s2: s2["lead_compact"].update(idle_since=now()))
                return
            if not late and now() - lc["idle_since"] < COMPACT_SETTLE_S:
                return

            def done(s2):
                s2["lead_compact"].update(done=now())
                s2["lead_rules"] = None              # its next wake-up prints the full hard rules again
                story_note(s2, f"the lead's chat is now a short summary ({lc.get('cmd')}): the plan is in plan.md"
                           if not late else f"the lead was still busy {_fmt_secs(COMPACT_MAX_S)} after "
                           f"{lc.get('cmd')}: orch stopped waiting for its compact", who="event manager")
            patch_state(done)
            say(f"COMPACTED the lead ({name}): its chat after planning is now a short summary" if not late else
                f"the lead ({name}) is still busy {_fmt_secs(COMPACT_MAX_S)} after {lc.get('cmd')}: wake-ups go on")
            return
        tasks = s_["tasks"].values()
        if not any(t.get("go") for t in tasks) or all(t["status"] in ("merged", "skipped") for t in tasks):
            return                                        # not started yet, or already over: nothing to gain
        if any(e["kind"] == "all_done" for e in s_.get("lead_events", [])):
            return
        if not lead_compact_on() or not watched(s_, name):
            return
        cmd, why = compact_command(s_, lead.get("kind"))
        if not cmd:
            if not lc.get("told"):
                def told(s2, why=why):
                    s2["lead_compact"] = {"told": True, "done": now(), "skipped": why}
                    story_note(s2, f"the lead's chat is not compacted after go: {why}", who="event manager")
                patch_state(told)
                say(f"the lead's chat is not compacted after go: {why}")
            return
        if wake_events(s_):
            return                                        # it has news to read first; try again when it is idle
        hs = herdr_state(name)
        if hs is None or busy_word(hs):
            if lc.get("idle_seen"):
                patch_state(lambda s2: s2.update(lead_compact={**(s2.get("lead_compact") or {}), "idle_seen": None}))
            return
        if not lc.get("idle_seen"):
            patch_state(lambda s2: s2.update(lead_compact={**(s2.get("lead_compact") or {}), "idle_seen": now()}))
            return
        if now() - lc["idle_seen"] < LEAD_COMPACT_IDLE_S:
            return
        try:
            deliver(s_, name, cmd)
        except DeliveryError as e:
            say(f"could not send {cmd} to the lead ({name}): {e} — will retry")
            return

        def sent(s2):
            s2["lead_compact"] = {"sent": now(), "cmd": cmd}
            story_note(s2, f"the lead dispatched and stopped: orch sent it {cmd} so the planning does not ride along "
                           f"on every later call", who="event manager")
        patch_state(sent)
        say(f"the lead ({name}) is idle after go: sent {cmd} so its chat after planning becomes a short summary")

    def lead_ready():
        """Ready milestones the lead has not dispatched: tell it once per set; start them ourselves after LEAD_WAIT_S."""
        s_ = load()
        hold = undispatched(s_)
        if not hold:
            return
        # `Auto dispatch: on` (the default): a milestone that a landing unlocked starts at once; the lead hears of
        # it (AUTO-DISPATCHED) instead of being asked. The plan already says what it is and who may take it.
        auto = [k for k in hold if s_.get("auto_dispatch", True) and s_["tasks"][k]["deps"]
                and s_["run"].get("started")]
        late = [k for k in hold if k not in auto and now() - s_["tasks"][k].get("ready_ts", now()) > LEAD_WAIT_S]

        def upd(s2):
            for k in hold:
                s2["tasks"][k].setdefault("ready_ts", now())
            for k in auto:
                s2["tasks"][k]["go"] = True
                lead_event(s2, "auto-dispatched", k, f"started by the event manager as soon as "
                           f"{', '.join(s2['tasks'][k]['deps'])} landed (`Auto dispatch: on` in plan.md)")
            for k in late:
                s2["tasks"][k]["go"] = True
                lead_event(s2, "auto-dispatched", k, f"not dispatched by the lead within {LEAD_WAIT_S // 60} min")
            rest = [k for k in hold if k not in late and k not in auto]
            if rest and rest != s2.get("lead_ready_told"):       # once per set, not once per loop
                lead_event(s2, "ready", None, ", ".join(rest))
            s2["lead_ready_told"] = rest
        patch_state(upd)
        for k in late:
            say(f"{k}: the lead did not dispatch it within {LEAD_WAIT_S // 60} min -> started without it", True)
        for k in auto:
            say(f"{k}: {', '.join(s_['tasks'][k]['deps'])} landed, so it starts now (auto dispatch); the lead is told")

    def guarded(tid, fn):
        """One task's orch error never stops the run: that task is paused with the error, the rest carry on."""
        try:
            fn()
        except RuntimeError as e:
            first = next((l for l in str(e).splitlines() if l.strip().startswith("ERROR")), str(e).splitlines()[0])
            try:
                park(tid, "paused", f"orch error: {first.strip()[:300]}")
            except RuntimeError as e2:
                say(f"{tid}: could not park after an error — stopping.\n{e}\n{e2}", True)
                sys.exit(3)
            say(f"{tid} details:\n{e}")

    def sent(code, out, tid, who):
        if code == 5:
            t_ = load()["tasks"][tid]
            if t_["status"] == "failed":
                say(f"{tid} failed: {t_.get('reason')}\n{out}", True)
            else:
                say(f"{tid}: could not reach {who} — it is benched and the work is queued again\n{out}",
                    "BENCHED" in out)
            return False
        return True

    def write_and_send(tid, fname, body):
        s_ = load()
        if not holds(s_, tid):
            patch_state(lambda s2: (s2["tasks"][tid].update(job={"file": fname, "body": body}),
                                    move(s2, tid, "needs-fix")))
            return
        d = Path(s_["tasks"][tid]["dir"]) / TASK_DIR / tid
        (d / fname).write_text(body)
        code, out = run("send", tid, fname, ok=(0, 5))
        sent(code, out, tid, "the coder")

    def fix_round(tid, fname_prefix, body, cap_reason):
        """Count a fix round (capped by MAX_FIX), then send the coder a problem-only job."""
        code, _ = run("bump", tid, "fix", ok=(0, 3))
        if code == 3:
            fail(tid, cap_reason)
            return
        n = load()["tasks"][tid]["fix"]
        write_and_send(tid, f"{fname_prefix}-{n}.md", body(n))

    def held(tid, out):
        extra = [l.strip() for l in out.splitlines() if l.startswith(("Could break:", "Proof from the coder:"))]
        s_ = load()
        if s_["tasks"][tid].get("hold_by") == "developer":
            who = f"Only you can approve it: look at it, then run `orch approve {tid}` (or tell the lead \"approve {tid}\")"
        elif lead_on(s_):
            who = (f"The lead may approve it after reading the change (`orch approve {tid} --lead \"<why>\"`), "
                   f"or you can: `orch approve {tid}`")
        else:
            who = f"Look at it, then run `orch approve {tid}`"
        say(f"{tid} is HELD for your approval: {out.splitlines()[0].split('—', 1)[-1].strip()}. "
            + "".join(f"{l}. " for l in extra) + who + "; autopilot keeps going with the rest", True)

    # ---- background jobs: a check or a merge runs beside the event loop, and its end is one more event (like a
    # browser's fetch: the work happens elsewhere, the callback is queued). Nothing waits for a check to finish.
    bg = {}

    def check_slots():
        return max(1, load().get("parallel_checks", 1)) - sum(1 for j in bg.values() if j["uses_check"])

    def checking(tid):
        return any(j["tid"] == tid and j["kind"] == "check" for j in bg.values())

    def bg_start(name, tid, kind, shell_cmd, cwd, uses_check, on_done, timeout=None, env=None):
        log, ex = BG_DIR / f"{name}.log", BG_DIR / f"{name}.exit"
        ex.unlink(missing_ok=True)
        q = shlex.quote
        wrapped = (f"( {shell_cmd}\n) > {q(str(log))} 2>&1; echo $? > {q(str(ex))}.tmp; "
                   f"mv {q(str(ex))}.tmp {q(str(ex))}")
        p = subprocess.Popen(["/bin/sh", "-c", wrapped], cwd=cwd, stdin=subprocess.DEVNULL, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        bg[name] = {"p": p, "tid": tid, "kind": kind, "t0": time.time(), "log": log, "exit": ex,
                    "uses_check": uses_check, "on_done": on_done, "timeout": timeout}

    def bg_reap():
        """Collect the background jobs that ended and run what each one's end means."""
        for name, j in list(bg.items()):
            secs = round(time.time() - j["t0"], 1)
            timed_out = False
            if j["p"].poll() is None and j["exit"].exists():
                with contextlib.suppress(subprocess.TimeoutExpired):
                    j["p"].wait(timeout=5)            # it wrote its exit code: it is leaving
            if j["p"].poll() is None:
                if not (j["timeout"] and secs > j["timeout"]):
                    continue
                timed_out = True
                with contextlib.suppress(OSError):
                    os.killpg(j["p"].pid, signal.SIGTERM)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    j["p"].wait(timeout=30)
            try:
                code = int(j["exit"].read_text().strip())
            except (OSError, ValueError):
                code = 124 if timed_out else (j["p"].returncode or 1)
            try:
                out = j["log"].read_text(errors="replace")
            except OSError:
                out = ""
            if timed_out:
                code, out = 124, out + f"\ncheck command timed out after {j['timeout'] // 60} min"
            del bg[name]
            for f in (j["log"], j["exit"]):
                f.unlink(missing_ok=True)
            guarded(j["tid"], lambda: j["on_done"](code, out, secs))

    def bg_stop():
        """The event manager is leaving: stop the checks it started (a merge is left to finish: it is journaled)."""
        for j in bg.values():
            if j["kind"] == "check" and j["p"].poll() is None:
                with contextlib.suppress(OSError):
                    os.killpg(j["p"].pid, signal.SIGTERM)

    # ---- waits: time a finished or ready milestone sat still because something else had to happen first
    def start_wait(tid, what, behind):
        s_ = load()
        if (s_["tasks"][tid].get("waiting") or {}).get("what") == what:
            return
        patch_state(lambda s2: s2["tasks"][tid].update(waiting={"what": what, "since": now(), "behind": behind}))

    def end_wait(tid, what):
        """Close Mn's wait for `what`: add it to the milestone's waits (summary) and log it. Returns the seconds."""
        w = load()["tasks"][tid].get("waiting") or {}
        if w.get("what") != what:
            return 0
        secs = max(0, now() - w["since"])

        def upd(s2):
            t2 = s2["tasks"][tid]
            t2.pop("waiting", None)
            ws = t2.setdefault("waits", {})
            ws[what] = ws.get(what, 0) + secs
        patch_state(upd)
        if secs and what != "reviewer":           # the reviewer wait is said with the review it waited for
            say(f"{tid} waited {_fmt_secs(secs)} for {w.get('behind') or what}")
        return secs

    def start_check(tid, d):
        """Start Mn's check in its folder, in the background. False when every check slot is busy (it waits)."""
        s_ = load()
        t_ = s_["tasks"][tid]
        k = t_["attempt"]
        if not check_for(s_, tid):
            check_done(tid, k, d, None, 0, "", 0)
            return True
        if check_slots() <= 0:
            busy = [j["tid"] for j in bg.values() if j["uses_check"]]
            start_wait(tid, "check slot", f"{', '.join(busy)}'s check" if busy else "a free check slot")
            return False
        end_wait(tid, "check slot")
        tree0 = tree_of(d)
        patch_state(lambda s2: s2["tasks"][tid].update(checking={"since": now(), "where": "worktree"}))
        bg_start(f"check-{tid}-{k}", tid, "check", check_for(s_, tid), d, True,
                 lambda code, out, secs: check_done(tid, k, d, tree0, code, out, secs), CHECK_TIMEOUT_S,
                 env=check_env(s_))
        return True

    def check_done(tid, k, d, tree0, code, out, secs):
        ok = code == 0
        tail = output_tail(out)
        tree = tree_of(d) if ok and tree0 else None

        def upd(s2):
            t2 = s2["tasks"][tid]
            t2.pop("checking", None)
            if check_for(s2, tid):
                t2.setdefault("checks", []).append({"where": "worktree", "ok": ok, "secs": secs, "ts": now()})
            # the tree is kept only when the check left the files as it found them: then a branch that gets exactly
            # these files needs no second check (merge_check_needed)
            t2["chk"] = {"attempt": k, "ok": ok, "tail": tail, "tree": tree if tree and tree == tree0 else None,
                         "used": False}
            note_green(s2, d, ok, tid)
        patch_state(upd)
        if s_check := check_for(load(), tid):
            say(f"{tid} check {'passed' if ok else 'FAILED'} in {_fmt_secs(secs)} ({s_check})")

    def early_review_ok(tid, t):
        s_ = load()
        return (s_.get("early_review", True) and bool(check_for(s_, tid)) and bool(s_.get("reviewer"))
                and t["review"] and not t.get("review_ok") and not t.get("pre_conflict") and holds(s_, tid))

    def check_fix(tid, tail, blockers=()):
        """The check failed: one fix round for the coder that holds Mn, with the reviewer's blockers if there are."""
        code, _ = run("bump", tid, "fix", ok=(0, 3))
        if code == 3:
            fail(tid, f"checks still failing after {MAX_FIX} fix rounds")
            return
        n = load()["tasks"][tid]["fix"]
        say(f"{tid} checks failed -> fix round {n}" + (f" (with the reviewer's {len(blockers)} blocker(s))"
                                                        if blockers else ""))
        write_and_send(tid, f"fix-{n}.md",
                       f"# Checks failing for {tid} (round {n})\n\nThe check command `{check_for(st, tid)}` "
                       f"failed. Diagnose the cause and fix it; you decide how. Don't change unrelated "
                       f"code, and don't weaken or skip tests to make them pass.\n\n"
                       f"```\n{tail}\n```\n"
                       + ("\nThe reviewer also found these problems in the same version (it reviewed it while the "
                          "check ran). Investigate each one too; if you think one is wrong, say why in your report:\n"
                          + "\n".join(blockers) + "\n" if blockers else ""))

    def early_followup(tid, t):
        """Mn's review was sent alongside its check (`Early review: on`). Match the two up. True when handle()
        has nothing more to do for Mn now."""
        if t.get("early") != t.get("attempt"):
            return False
        if checking(tid):
            return t["status"] == "reviewed"      # the review is back first: it waits for the check
        chk = t.get("chk") if (t.get("chk") or {}).get("attempt") == t["attempt"] else None
        if chk is None:                           # the event manager restarted while the check ran: run it again
            start_check(tid, t["dir"])
            return t["status"] == "reviewed"
        if chk["ok"]:
            if not chk.get("used"):
                patch_state(lambda s_: s_["tasks"][tid]["chk"].update(used=True))
                if holds(load(), tid):
                    _, hout = run("handoff", tid)
                    if hout.startswith("HANDED_OFF"):
                        say(f"{tid} passed its check while being reviewed; {t['worker']} is free for other work")
            return False
        if t["status"] == "reviewing":
            return True                           # check failed: wait for the review, then one fix round for both
        blockers = []
        if t["status"] == "reviewed":
            blockers, _, _ = review_findings(tid, t["review_round"])
        why = "the check failed" + (" while it was being reviewed" if t["status"] == "reviewed" else "")

        def upd(s_):
            t2 = s_["tasks"][tid]
            t2["chk"]["used"] = True
            t2["early"] = None
            t2["review_ok"] = False
            if t["status"] == "reviewed":         # that review round looked at a version that fails its check:
                t2["review_base"] = t2.get("review_base", 0) + 1   # it does not count against the review cap
            move(s_, tid, "needs-fix", why)
        patch_state(upd)
        check_fix(tid, chk["tail"], blockers)
        return True

    def land(tid):
        """Land a milestone: commit it, then merge it onto the feature branch in the background (the merge runs the
        check there unless the files are the ones already checked). One merge at a time: they all go through the
        main folder. Waits are counted (see add_wait)."""
        st_ = load()
        t_ = st_["tasks"][tid]
        if st_["isolation"] == "shared":
            if any(j["kind"] == "check" for j in bg.values()):
                return False                      # a commit in the shared folder waits for a check running in it
            code, out = run("commit", tid, ok=(0, 7))
            if code == 7:
                held(tid, out)
                return False
            say(f"{tid} landed on {st_['branch']}")
            return True
        if any(j["kind"] == "merge" and j["tid"] == tid for j in bg.values()):
            return None                           # its merge is running
        if t_["status"] != "committed":
            code, out = run("commit", tid, ok=(0, 7))
            if code == 7:
                held(tid, out)
                return False
            st_ = load()
        uses = merge_check_needed(st_, tid)
        other = next((j["tid"] for j in bg.values() if j["kind"] == "merge"), None)
        if other or (uses and check_slots() <= 0):
            start_wait(tid, "merge", f"the merge of {other}" if other else "a free check slot")
            return None
        end_wait(tid, "merge")
        if uses:
            patch_state(lambda s_: s_["tasks"][tid].update(checking={"since": now(), "where": "branch"}))
        bg_start(f"merge-{tid}", tid, "merge", shlex.join([sys.executable, os.path.abspath(__file__), "merge", tid]),
                 ROOT, uses, lambda code, out, secs: merge_done(tid, code, out))
        return None

    def merge_done(tid, code, out):
        patch_state(lambda s_: s_["tasks"][tid].pop("checking", None))
        out = out.strip()
        for l in out.splitlines():
            if l.startswith(("SKIPPED_CHECK", "SETUP ", "WARN ")):
                say(l)
        if code == 7:
            held(tid, out)
            return
        if code == 3:
            say(f"{tid} failed: {out.splitlines()[0] if out else 'merge stopped'}", True)
            return
        if code in (4, 6):
            s_ = load()
            if code == 4 and s_["tasks"][tid].get("conflicts", 0) > MAX_CONFLICT:
                park(tid, "failed", f"merge conflict still unresolved after {MAX_CONFLICT} attempts")
                return
            what = "merge conflict" if code == 4 else f"passes alone but fails the check on {s_['branch']} (not committed)"
            if not s_["tasks"][tid].get("job"):   # the dispatch step sent its job already, while this was collected
                say(f"{tid} {what} -> sent to {s_['tasks'][tid].get('worker') or 'the next free coder'}")
            elif holds(s_, tid):
                say(f"{tid} {what} -> back to {s_['tasks'][tid]['worker']}")
                code, out = run("send-job", tid, ok=(0, 5))
                sent(code, out, tid, s_["tasks"][tid]["worker"])
            else:
                say(f"{tid} {what} -> queued for the next free coder")
            return
        if code != 0:
            raise RuntimeError(f"orch merge {tid} -> exit {code}: {out}")
        say(f"{tid} checked and merged into {load()['branch']}")

    def handle(tid, t):
        if t["status"] in ("awaiting-review", "reviewing", "reviewed") and early_followup(tid, t):
            return
        if t["status"] == "verifying":
            if checking(tid):
                return                            # its check runs in the background: its end is an event
            k = t["attempt"]
            chk = t.get("chk") if (t.get("chk") or {}).get("attempt") == k else None
            if chk is None:
                if t.get("prechecked") != k:
                    if not pre_check(tid, t):
                        return
                    patch_state(lambda s_: s_["tasks"][tid].update(prechecked=k))
                    t = load()["tasks"][tid]
                if early_review_ok(tid, t):
                    code, out = run("review", tid, ok=(0, 3, 5))
                    patch_state(lambda s_: s_["tasks"][tid].update(early=k))
                    say(out.splitlines()[-1] + (" (alongside its check: `Early review: on`)" if code == 0 else ""))
                start_check(tid, t["dir"])
                return
            post_check(tid, t, chk)
        elif t["status"] == "awaiting-review":
            code, out = run("review", tid, ok=(0, 3, 5))
            if code == 0:
                waited = end_wait(tid, "reviewer")
                say(out + (f" ({tid} waited {_fmt_secs(waited)} for the reviewer)" if waited else ""))
            elif code == 3:
                start_wait(tid, "reviewer", "the reviewer")
            elif code == 5:
                n = (load().get("reviewer_info") or {}).get("delivery_fails", 0)
                say(f"{tid}: could not reach the reviewer — retrying when herdr sees it again (or after "
                    f"{SEND_RETRY_S if n < UNREACHABLE_AFTER else UNREACHABLE_MIN * 60}s)\n{out}",
                    n in (1, UNREACHABLE_AFTER))
        else:
            handle_rest(tid, t)

    def pre_check(tid, t):
        """What a finished coder's work must pass before its check runs: a usable result file, no open question,
        its scope, its acceptance criteria. False when it went back to the coder or was parked."""
        if True:
            res, err = read_result(t.get("last_result"))
            if err and err != "missing":
                if t.get("result_fixes", 0) >= 1:
                    park(tid, "paused", f"result file still not usable ({err}): {t.get('last_result')}")
                    return False
                patch_state(lambda s_: s_["tasks"][tid].update(result_fixes=s_["tasks"][tid].get("result_fixes", 0) + 1))
                say(f"{tid}: result file not usable ({err}) -> asked the coder once to rewrite it")
                write_and_send(tid, "result-fix-1.md",
                               f"# Your result file for {tid} can't be used\n\n`{t.get('last_result')}`: {err}.\n\n"
                               "Don't change any code for this. Write the result file the prompt names, in the "
                               "Result shape from task.md (valid JSON), plus the report, then the done "
                               "file.\n")
                return False
            rp = t.get("last_report")
            rtext = Path(rp).read_text() if rp and Path(rp).exists() else ""
            if res:
                if res["status"] in ("question", "blocked"):
                    qs = [str(q) for q in res.get("questions", []) if q] or ["the coder is " + res["status"]]
                    park(tid, "paused", "; ".join(qs)[:400])
                    return False
            else:
                q = [l for l in rtext.splitlines() if l.strip().upper().startswith("QUESTION:")]
                if q:
                    park(tid, "paused", q[0].strip()[9:].strip() or "worker asked a question")
                    return False
            # proof that a hard-to-undo milestone is safe: the result's `proof`, else the report's PROOF: line
            pf = (str(res.get("proof") or "").strip() if res else "") or next(
                (l.split(":", 1)[1].strip() for l in rtext.splitlines() if l.strip().upper().startswith("PROOF:")), "")
            if pf:
                patch_state(lambda s2: s2["tasks"][tid].update(proof=pf[:500]))
            # scope: the real diff against the milestone's Likely files
            s_ = load()
            allowed = s_["tasks"][tid].get("files") or []
            if allowed:
                out_ = [f for f in changed_files(s_, s_["tasks"][tid]) if not path_allowed(f, allowed)]
                new = sorted(set(out_) - set(s_["tasks"][tid].get("out_of_scope") or []))
                if out_:
                    patch_state(lambda s2: s2["tasks"][tid].update(out_of_scope=out_))
                if new and s_.get("scope") == "strict":
                    say(f"{tid} changed files outside its Likely files: {', '.join(new)} -> fix round")
                    fix_round(tid, "scope-fix", lambda n: (
                        f"# {tid} changed files outside its scope (round {n})\n\n"
                        f"This milestone may change only: {', '.join(allowed)}. It also changed: "
                        f"{', '.join(new)}.\nUndo those changes, or, if the task truly can't be done without them, "
                        f"leave them and explain why in your report. Then run `{run_line(st, tid)}`.\n"),
                        f"still outside its scope after {MAX_FIX} fix rounds: {', '.join(new)}")
                    return False
                if new:
                    hot = [f for f in new if HOTSPOT_RE.search(f)]
                    say(f"{tid} changed files outside its Likely files: {', '.join(new)}" +
                        (f" (shared hotspot files: {', '.join(hot)})" if hot else ""), bool(hot))
            # a criterion the developer approved leaving undone (`orch defer`, `orch answer --defer`) is not a failure:
            # no fix round, no escalation; the summary lists it as not done, with a follow-up
            dfr = deferred_of(load()["tasks"][tid])
            unmet_all = [c for c in (res or {}).get("criteria", []) if c.get("met") is False]
            unmet = [c for c in unmet_all if str(c.get("id")) not in dfr]
            skipped = [str(c["id"]) for c in unmet_all if str(c.get("id")) in dfr]
            if skipped:
                say(f"{tid}: {', '.join(skipped)} not met, deferred with the developer's approval -> no fix round for "
                    f"{'it' if len(skipped) == 1 else 'them'} (listed as not done in the summary)")
            if unmet:
                say(f"{tid}: the coder reports {', '.join(str(c['id']) for c in unmet)} not met -> fix round")
                fix_round(tid, "criteria-fix", lambda n: (
                    f"# {tid}: acceptance criteria not met yet (round {n})\n\nYour result says these are not met:\n"
                    + "\n".join(f"- {c['id']}: {c.get('evidence', '')}" for c in unmet)
                    + (f"\n\nAlready deferred by the developer (leave them; keep them `met: false`): "
                       f"{', '.join(skipped)}." if skipped else "")
                    + f"\n\nFinish them (you decide how), run `{run_line(st, tid)}`, and write a new result.\n"
                    "If one truly can't be met in this repo (for example an outside API or service it needs does not "
                    "exist), don't try again: set status `question`, say which criterion and why, and offer to "
                    "build the rest and defer that one. The developer decides.\n"),
                    f"acceptance criteria still not met after {MAX_FIX} fix rounds")
                return False
            return True

    def post_check(tid, t, chk):
        """The check of a coder's work came back (verifying): on to review or landing, or a fix round."""
        patch_state(lambda s_: s_["tasks"][tid]["chk"].update(used=True))
        ok, tail = chk["ok"], chk["tail"]
        if True:
            if ok:
                if t["review"] and not t.get("review_ok"):
                    _, hout = run("handoff", tid)
                    if hout.startswith("HANDED_OFF"):
                        say(f"{tid} saved for review; {t['worker']} is free for other work")
                    code, out = run("review", tid, ok=(0, 3, 5))
                    say(out.splitlines()[-1])
                else:
                    land(tid)
            else:
                check_fix(tid, tail)

    def handle_rest(tid, t):
        if t["status"] == "reviewed":
            k = t["review_round"]
            blockers, _, known = review_findings(tid, k)
            where = f".orchestrate/review/{tid}/review-{k}.json"
            if not known:
                park(tid, "paused", f"review output not usable: {where} (or review-{k}.md) shows no clear approval "
                                    f"and no blocker")
            elif blockers:
                code, _ = run("bump", tid, "review", ok=(0, 3))
                if code == 3:
                    fail(tid, f"reviewer still has blockers after {MAX_REVIEW} rounds: {where}")
                else:
                    run("needs-fix", tid)
                    s_ = load()
                    if holds(s_, tid):
                        say(f"{tid} review: {len(blockers)} blocker(s) -> back to {s_['tasks'][tid]['worker']}")
                        code, out = run("send-job", tid, ok=(0, 5))
                        sent(code, out, tid, s_["tasks"][tid]["worker"])
                    else:
                        say(f"{tid} review: {len(blockers)} blocker(s) -> fix job queued (first free coder)")
            else:
                run("review-ok", tid)
                say(f"{tid} review passed")
                land(tid)
        elif t["status"] == "committed":
            land(tid)

    def tend_stops():
        """Coders told to stop: free once herdr shows them idle; interrupted again (twice at most) if they keep going."""
        st_ = load()
        for n, w in st_["workers"].items():
            h = w.get("stopping")
            if not h:
                continue
            s = herdr_state(n) if w.get("detect", True) else None
            busy = s is not None and busy_word(s)
            if busy and h.get("idle_since"):
                h["idle_since"] = None
                patch_state(lambda s_, n=n: n in s_["workers"] and s_["workers"][n].get("stopping") is not None
                            and s_["workers"][n]["stopping"].update(idle_since=None))
            elif s is not None and not busy and not h.get("idle_since"):
                h["idle_since"] = now()
                patch_state(lambda s_, n=n, t=h["idle_since"]: n in s_["workers"]
                            and s_["workers"][n].get("stopping") is not None
                            and s_["workers"][n]["stopping"].update(idle_since=t))
            if not still_stopping(st_, n, w):
                patch_state(lambda s_, n=n: n in s_["workers"] and s_["workers"][n].pop("stopping", None))
                say(f"STOPPED {n}: it is idle after the stop for {h.get('task')}, so it can take new work")
                continue
            if now() - h.get("last", h.get("ts", 0)) >= HALT_REPEAT_S and h.get("again", 0) < 2:
                keys = interrupt(st_, n)
                patch_state(lambda s_, n=n: n in s_["workers"] and s_["workers"][n].get("stopping") is not None
                            and s_["workers"][n]["stopping"].update(again=h.get("again", 0) + 1, last=now()))
                say(f"{n} is still working {_fmt_secs(now() - h.get('ts', now()))} after it was told to stop "
                    f"{h.get('task')}: " + (f"pressed {'+'.join(keys)} again" if keys else
                                             "the interrupt key could not be sent")
                    + f". It gets no new work until it is idle; look at its pane (`orch free {n}` once it has "
                    f"stopped)", h.get("again", 0) >= 1)

    def _agent_of(s_, name):
        return s_["workers"].get(name) if name in s_.get("workers", {}) else \
            (s_.get("reviewer_info") if name == s_.get("reviewer") else None)

    tok_tick = [0.0]

    def tend_tokens():
        """Read the tokens of jobs that finished (each tool's own log, read only) soon after they end, so the numbers
        are saved in state.json before the tool may delete its old logs. At most every 30s, only when a job waits."""
        if time.time() - tok_tick[0] < 30:
            return
        tok_tick[0] = time.time()
        st_ = load()
        if any("tokens" not in a and a.get("tok_marker") and now() - a.get("end", 0) >= TOKEN_GRACE_S
               for t in st_["tasks"].values() for a in t.get("attempts") or []):
            try:
                patch_state(lambda s_: token_fill(s_))
            except Exception as e:                 # a strange log must never stop the run
                say(f"token count skipped this time: {e}")

    def tend_compacts():
        """Coders and the reviewer whose milestone landed get their tool's compact command while they are idle and
        hold no job; one that is compacting is free again once herdr shows it idle (or after COMPACT_MAX_S)."""
        st_ = load()
        for n, w, holding in compact_agents(st_):
            if holding:
                continue
            h = w.get("compacting")
            if h:
                s = herdr_state(n) if w.get("detect", True) else None
                busy = s is not None and busy_word(s)
                if busy and h.get("idle_since"):
                    h["idle_since"] = None
                elif s is not None and not busy and not h.get("idle_since"):
                    h["idle_since"] = now()
                late = now() - h.get("ts", 0) > COMPACT_MAX_S
                done = not still_compacting(st_, n, w)

                ended = {}

                def upd(s_, n=n, idle=h.get("idle_since"), done=done, late=late, busy=busy):
                    a = _agent_of(s_, n)
                    if not a or not a.get("compacting"):
                        return                   # its next job was sent first: that step already said so
                    if not done:
                        a["compacting"]["idle_since"] = idle
                        return
                    ended["yes"] = end_compact(s_, n, a, note=not (late and busy))
                    if late and busy:
                        story_note(s_, f"{n} was still busy {_fmt_secs(COMPACT_MAX_S)} after {h.get('cmd')}: orch "
                                       f"stopped waiting for it", who="event manager")
                patch_state(upd)
                if ended:
                    say(f"{n} is still working {_fmt_secs(COMPACT_MAX_S)} after {h.get('cmd')}: look at its pane"
                        if late and busy else f"COMPACTED {n}: its chat after {h.get('after')} is now a short summary",
                        late and busy)
                continue
            if not compact_due(st_, n, w):
                why = w.get("ctx") and w.get("detect", True) and compact_unsupported(st_, n, w.get("kind"))
                if why and w.get("kind") not in st_.get("compact_told", []):
                    def told(s_, n=n, k=w.get("kind"), why=why):
                        if k not in s_.setdefault("compact_told", []):
                            s_["compact_told"].append(k)
                            story_note(s_, f"{n}'s chat is not compacted: {why}", who="event manager")
                    patch_state(told)
                    say(f"{n}'s chat is not compacted: {why}")
                continue
            sent_ = {}

            def go(s_, n=n, ctx=w.get("ctx")):
                a = _agent_of(s_, n)
                holds_ = (a or {}).get("task") if n in s_.get("workers", {}) else s_.get("reviewer_busy")
                if not a or holds_ or a.get("ctx") != ctx or a.get("compacting"):
                    return
                cmd, _ = compact_command(s_, a.get("kind"))
                if cmd and start_compact(s_, n, a, cmd):
                    sent_["cmd"] = cmd
            patch_state(go)
            if sent_:
                say(f"{n} finished {w.get('ctx')} and is idle: sent {sent_['cmd']} so its chat does not keep growing")

    def dispatch(kind, tid, worker):
        code, prep = run("prepare", tid, worker, ok=(0, 3, 4))
        if code == 3:                  # the coder is busy after all (still stopping its last milestone): next loop
            say(f"{tid}: {worker} is not free yet ({prep.splitlines()[-1][:160] if prep else 'busy'}) — tried again soon")
            return
        if code == 4:                  # previous coder already finished (done-k) before reassignment
            say(prep)
            return
        if "SETUP_NEEDED" in prep:
            d = load()["tasks"][tid]["dir"]
            say(f"installing dependencies in {d}" + (" (dependency files changed)" if "changed" in prep else ""))
            r = subprocess.run(st["setup"], shell=True, cwd=d, text=True, capture_output=True)
            if r.returncode != 0:
                park(tid, "pending", f"setup command failed in {d}")
                say(r.stdout[-2000:] + r.stderr[-2000:], True)
                sys.exit(3)
            run("setup-done", worker)
        run("write-task", tid)
        code, out = run("send-job" if kind == "FIX" else "send", tid, *([] if kind == "FIX" else ["task.md"]),
                        ok=(0, 5))
        if sent(code, out, tid, worker):
            t_ = load()["tasks"][tid]
            go_ts, lw = t_.get("go_ts"), t_.get("lead_wait_s")
            if go_ts or lw is not None:
                patch_state(lambda s_: [s_["tasks"][tid].pop(k, None) for k in ("go_ts", "lead_wait_s")])
            say(f"{tid} fix job -> {worker}" if kind == "FIX" else f"{tid} -> {worker}"
                + (f" ({max(0, now() - go_ts)}s after the lead's dispatch or answer)" if go_ts else "")
                + (f" — it waited {_fmt_secs(lw)} for the lead's dispatch" if lw else ""))

    def on_event(ev):
        parts = ev.split()
        if len(parts) < 2:
            return
        kind, tid = parts[0], parts[1]
        if kind == "BG_DONE":
            return                                # a background check or merge ended: the next loop collects it
        agent = (re.search(r"agent=(\S+)", ev) or re.search(r"worker=(\S+)", ev) or [None, None])[1]
        s_ = load()
        t = s_["tasks"].get(tid, {})
        w = t.get("wait") or {}
        reviewer = w.get("kind") == "reviewer"
        if kind == "DONE":
            say(f"{tid} done by {agent} -> running checks")
        elif kind == "REVIEWED":
            say(f"{tid} reviewed")
        elif kind == "UNCONFIRMED":
            code, out = run("resend", tid, ok=(0, 5))
            say(f"{tid}: the prompt to {agent} was recorded but not confirmed (interrupted run?) -> sent again to "
                f"the same agent" if code == 0 else f"{tid}: could not re-send to {agent}\n{out}")
        elif kind == "ORPHAN":
            if t.get("status") == "reviewing":
                run("requeue-review", tid)
                say(f"{tid}: the review prompt never went out -> queued for review again")
            elif t.get("status") == "coding":
                park(tid, "pending", "its prompt never went out (interrupted run) — will be sent again",
                     important=False, lost=True)
            else:
                park(tid, "paused", f"{t.get('status')} with no job and no agent working on it — check it and "
                                    f"`orch set {tid} pending`")
        elif kind == "BLOCKED":
            key = f"{tid}:{t.get('attempt')}:{w.get('kind')}"
            if key not in s_.get("notified", []):          # kept in state: a restart doesn't alert twice
                patch_state(lambda s2: s2["notified"].append(key))
                say(f"{agent} is waiting for a PERMISSION/QUESTION in its pane (task {tid}). "
                    f"Answer it there; autopilot keeps going.", True)
            time.sleep(20)
        elif kind == "IDLE":
            if w.get("sentinel") and Path(w["sentinel"]).exists():
                return
            if (w.get("report") and Path(w["report"]).exists()) or (w.get("result") and Path(w["result"]).exists()):
                Path(w["sentinel"]).touch()
                say(f"{tid}: {agent} wrote its report but no done file — accepting it")
                return
            pane = _agent_read_text(agent, 40)
            if RATE_RE.search(pane) and not reviewer:
                park(tid, "pending", f"{agent} hit a usage/rate limit", important=False, lost=True)
                run("cooldown", agent, os.environ.get("ORCH_COOLDOWN_MIN", "60"), "rate-limit")
                say(f"{agent} benched; {tid} will move to another coder with its work so far", True)
                return
            bg_since = w.get("bg_wait_since")
            if BG_WAIT_RE.search(pane) and (bg_since is None or now() - bg_since < BG_WAIT_MAX_S):
                if bg_since is None:
                    patch_state(lambda s2: (s2["tasks"][tid].get("wait") or {}).setdefault("bg_wait_since", now()))
                    say(f"{tid}: {agent} is idle waiting on a background task/timer — holding nudge")
                return
            code, _ = run("nudge", tid, ok=(0, 3))
            if code == 3:
                park(tid, "paused", f"{agent} stopped twice without finishing", lost=True)
            else:
                say(f"{tid}: {agent} went idle early -> nudged once")
        elif kind == "TIMEOUT":
            park(tid, "paused", f"{agent} over its time budget ({ev.split('after')[-1].strip()})")
        elif kind == "GONE":
            if reviewer:
                run("requeue-review", tid)
                run("cooldown", agent, GONE_COOLDOWN_MIN, "gone")
                say(f"reviewer {agent} is gone — restart it; {tid} waits for review (the coder's work is kept)", True)
            else:
                where, _ = herdr_presence(agent)
                shell = where == "shell"
                saved = save_screen(agent, f"no agent left in its pane while it worked on {tid}") if shell else None
                what = ("its pane is still there, but only a plain shell is left in it (the agent quit)" if shell
                        else "herdr can't find it (its pane was closed, or herdr restarted)")
                fix = ("run `orch team up`: it starts the agent again in that pane" if shell else
                       "run `orch resume` if herdr restarted (it finds the pane by folder and names it again), "
                       "else `orch team up` to open a new pane")
                park(tid, "pending", f"{agent} disappeared from herdr", important=False, lost=True)
                run("cooldown", agent, GONE_COOLDOWN_MIN, "gone")
                patch_state(lambda s2: lead_event(
                    s2, "worker-lost", tid, f"{agent} is gone: {what}. {tid} waits for the next free coder, with "
                                            f"its work so far. Fix: {fix}."))
                say(f"{run_tag()} LOST {agent}: {what}. {tid} goes to the next free coder. Fix: {fix}"
                    + (f" (its last screen: {short(saved)})" if saved else ""), True)

    run("sync")
    manager_begin()
    _, start_out = run("start")
    for line in start_out.splitlines():
        if line.startswith(("RECOVERED", "WARN agent")):
            say(line)
    stale = [l for l in start_out.splitlines() if "STALE pane" in l]
    if stale:
        say("A pane id in plan.md is stale. Stopping.\n" + "\n".join(stale), True)
        sys.exit(3)
    # after a gap (computer off, herdr closed, manager killed): don't count the gap, find the agents again, save
    # unsaved work and re-send what was in progress. Nothing happens when there was no gap.
    try:
        _, rout = run("resume", "--from-manager")
        if rout:
            say("back after a gap:\n" + rout, True)
    except RuntimeError as e:
        say(f"could not run the restart recovery — carrying on without it\n{e}")
    st = load()
    for name in [n for n in st["workers"] if not watched(st, n)] + (
            [st["reviewer"]] if st.get("reviewer") and not watched(st, st["reviewer"]) else []):
        say(f"can't watch {name} through herdr; relying on its done file (and its time budget)")
    if not (ORCH / "baseline.txt").exists():
        ok, tail = check(ROOT)
        (ORCH / "baseline.txt").write_text(tail)
        if not ok:
            (ORCH / "baseline.txt").unlink()
            cmd_s = st.get("check_cmd") or "check"
            snip = " | ".join(l.strip() for l in tail.splitlines()[-3:] if l.strip())[:240]
            say("Baseline check fails on the feature branch before any work. Autopilot needs a green check: fix "
                "the failures, or narrow the plan's `Check command` to what should pass (ask the lead: "
                "`orch lead run` helps with this), then run autopilot again. Stopping.\n" + tail, True)
            patch_state(lambda s2: lead_event(
                s2, "stopped", None,
                f"baseline check `{cmd_s}` failed before any work"
                + (f" ({snip})" if snip else "")
                + ". Full output: .orchestrate/autopilot.log. Fix the failures (or narrow `Check command` in "
                  "plan.md and `orch sync`), then run `orch resume` (or `orch autopilot`)."))
            wake_lead(force=True)
            sys.exit(3)
    if st.get("integration_broken"):
        ok, tail = check(ROOT)
        if not ok:
            say(f"{st['branch']} still fails its check (broken since {st['integration_broken']}). "
                f"Fix it, then run autopilot again. Stopping.\n{tail}", True)
            sys.exit(3)
        patch_state(lambda s_: s_.update(integration_broken=None))
        say(f"{st['branch']} passes its check again — carrying on")
    patch_state(lambda s_: s_["run"].setdefault("started", now()))
    say(f"autopilot started: {st['isolation']} mode, max {st['max_parallel']} parallel, workers "
        + str([n + (f" ({w['model']})" if w.get("model") else "") for n, w in st["workers"].items()])
        + (f", budget {st['budget_s'] // 60} min" if st.get("budget_s") else "")
        + (f"; events go to the lead ({st['lead']['name']})" if lead_on(st) else ""))
    gone = lead_missing(st)
    if gone:
        say(f"!! LEAD NOT FOUND: the lead ({st['lead']['name']}) can't be woken ({gone}). Its events are kept and wait "
            f"for it; in the lead's pane: herdr agent rename <its pane id> {st['lead']['name']}", True)
    BG_DIR.mkdir(exist_ok=True)
    for f in BG_DIR.glob("*"):                # left by a manager that stopped: its jobs are gone
        f.unlink(missing_ok=True)
    patch_state(lambda s_: [t_.pop("checking", None) for t_ in s_["tasks"].values()])
    atexit.register(bg_stop)
    last_tick = time.time()
    slept = sleep_meter()
    waiting_since = None       # set while nothing runs and the run waits for the lead or the developer
    ext_told = None            # what was last said about waiting for another repo of the workspace
    ext_since = time.time()
    seen = {"procs": time.time(), "check": 0.0, "present": None, "told": False}

    def watch_herdr():
        """Every VANISH_CHECK_S: which agents herdr still runs. When most of them vanish at once, herdr itself
        restarted (or was closed): say so loudly, once, instead of one quiet GONE per agent."""
        if time.time() - seen["check"] < VANISH_CHECK_S:
            return
        seen["check"] = time.time()
        s_ = load()
        names = [n for n in list(s_["workers"]) + ([s_["reviewer"]] if s_.get("reviewer") else [])
                 + ([s_["lead"]["name"]] if s_.get("lead") else []) if watched(s_, n) and not agent_info(s_, n).get("pane")]
        present = {n for n in names if herdr_state(n) is not None}
        before = seen["present"]
        seen["present"] = present
        if before is None:
            return
        gone = sorted(before - present)
        if len(gone) >= 2 and len(gone) * 2 >= len(before) and not seen["told"]:
            seen["told"] = True
            say(f"{run_tag(s_)} HERDR RESTART? {len(gone)} of {len(before)} agents vanished at once ({', '.join(gone)}). "
                f"If herdr was restarted or closed, run `orch resume`: it finds their panes again and re-sends the work",
                True)
            patch_state(lambda s2: lead_event(s2, "herdr-restart", None,
                                              f"{len(gone)} of {len(before)} agents vanished at once: "
                                              f"{', '.join(gone)}. Tell the developer to run `orch resume`."))
        elif not gone and present == before:
            seen["told"] = False

    seen["no_coder"], seen["tier_wait"] = {}, {}

    def no_coder(tid):
        """A ready milestone no coder can take. When that is because herdr has no agent for any coder it may go to
        (their panes were closed or came back without their names, e.g. reopened after a finished run), nobody will
        ever take it: say so once and wake the lead, instead of waiting in silence while the lead thinks it runs."""
        s_ = load()
        t_ = s_["tasks"][tid]
        who = [n for n in eligible_workers(s_, t_) if not s_["workers"][n].get("task")]
        if not who or len(who) < len(eligible_workers(s_, t_)):
            return                         # a coder of its own is busy: it starts when that one is free
        missing = not_in_herdr(s_, who)
        if len(missing) < len(who):
            seen["no_coder"].pop(tid, None)
            return
        key = tuple(sorted(missing.items()))
        if seen["no_coder"].get(tid) == key:
            return
        seen["no_coder"][tid] = key
        shell = [n for n, w in missing.items() if w == "SHELL ONLY"]
        names_ = ", ".join(f"{n} ({w})" for n, w in missing.items())
        fix = ("; ".join(f"herdr agent rename <its pane id> {n}" for n in missing if n not in shell)
               + " (or `orch resume`, which names panes again by folder)" if len(shell) < len(missing) else "")
        fix += ("; " if fix and shell else "") + (f"`orch team up` starts {', '.join(shell)} again" if shell else "")
        other = [n for n in s_["workers"] if n not in missing and not s_["workers"][n].get("off")]
        if other and t_.get("assign"):
            fix += f"; or move it: `orch dispatch {tid} --to {other[0]}`"
        what = (f"{tid} is ready but can't start: herdr has no agent for {names_}, the only coder(s) it can go to "
                f"(their panes were closed, or came back without their names)")
        patch_state(lambda s2: lead_event(s2, "worker-lost", tid, f"{what}. Fix: {fix}."))
        say(f"{run_tag(s_)} LOST {what}. Fix: {fix}", True)

    names = SidebarNames() if run_mode(load()) != "subagent" else None   # herdr's sidebar says what each agent does
    while True:
        _stop_point()
        st = load()
        if names:
            names.update(st)
        if time.time() - seen["procs"] > PROCS_EVERY_S:      # agents come and go: keep this run's processes current
            seen["procs"] = time.time()
            procs = run_processes(st)
            patch_state(lambda s_: (s_["run"].get("manager") or {}).update(procs))
        watch_herdr()
        tend_stops()
        tend_compacts()
        tend_tokens()
        # 0. budget: driving time adds up across restarts (time spent only waiting for an answer doesn't count)
        el, last_tick = time.time() - last_tick, time.time()
        asleep = slept()
        if asleep:                             # the computer was suspended: nobody's time, not the budget's either
            patch_state(lambda s_: account_downtime(s_, asleep))
            say(f"the computer was asleep for {_dur(asleep)}: that time is not counted against any task")
            el = max(0, el - asleep)
        if waiting_since:
            el = 0
        patch_state(lambda s_: s_["run"].update(driven_s=round(s_["run"].get("driven_s", 0) + el, 1), beat=now()))
        st = load()
        if st.get("budget_s") and st["run"].get("driven_s", 0) > st["budget_s"]:
            say(f"STOPPED — the run's budget ({st['budget_s'] // 60} min of autopilot time) is used up. Raise "
                f"`Budget:` in plan.md (or remove it) and run autopilot again; work in progress is kept.", True)
            sys.exit(3)

        # 1. act on tasks waiting for us: background jobs that ended first, then reviews (so the reviewer is never
        # idle while work waits for it), then the rest in plan order
        bg_reap()
        st = load()
        first = {"reviewed": 0, "awaiting-review": 1}
        for tid in sorted(st["order"], key=lambda k: first.get(st["tasks"][k]["status"], 2)):
            t = st["tasks"][tid]
            if t["status"] == "pending" and claim_done(st, tid):
                say(f"{tid}: {t.get('last_worker') or 'previous coder'} already finished (done-{t['attempt']}) -> verifying")
                t = st["tasks"][tid]
            guarded(tid, lambda: handle(tid, t))

        # 2. dispatch: queued fix/conflict jobs first, then new milestones, to free coders
        st = load()
        _, out = run("ready")
        slots = int(re.search(r"SLOTS (\d+)", out).group(1))
        jobs = [l for l in out.splitlines() if l.startswith("FIX ")] + \
               [l for l in out.splitlines() if l.startswith("READY ")]
        for line in jobs:
            kind, tid = line.split()[0], line.split()[1]
            if slots <= 0:            # (a coder herdr can't find takes no slot either: say so when that is why)
                no_coder(tid)
                continue
            tw_since = seen["tier_wait"].get(tid)      # (not `held`: that name is the risk-hold step above)
            tw_hold = TIER_WAIT_S > 0 and time.time() - (tw_since or time.time()) < TIER_WAIT_S
            code, worker = run("pick", tid, *(["--hold-up"] if tw_hold else []), ok=(0, 3))
            if worker.startswith("WAIT "):           # small work waits a little for its own coder, not a dearer one
                if not tw_since:
                    seen["tier_wait"][tid] = time.time()
                    log_line(f"tier: {tid} waits up to {_dur(TIER_WAIT_S)} for {worker.split()[1]} (closer to its "
                             f"tier) before it goes to {worker.split()[2]}")
                continue
            if code == 3:
                no_coder(tid)
                continue          # nobody of its tier (or its assigned coder) is free; others may still start
            seen["no_coder"].pop(tid, None)
            if tw_since:
                seen["tier_wait"].pop(tid)
                tw_secs = round(time.time() - tw_since)
                patch_state(lambda s_: s_["tasks"][tid].setdefault("waits", {}).update(
                    tier=s_["tasks"][tid].get("waits", {}).get("tier", 0) + tw_secs))
            guarded(tid, lambda: dispatch(kind, tid, worker))
            slots -= 1
        lead_ready()
        tend_lead_compact()
        wake_lead()

        # 3. finished or stuck?
        st = load()
        tasks = st["tasks"]
        if all(t["status"] in ("merged", "skipped") for t in tasks.values()):
            if green_still(st, ROOT):          # the last passing check ran on exactly these files
                ok, tail = True, ""
                say("final check: the check already passed on exactly these files, not run again")
            else:
                ok, tail = check(ROOT)
            if not ok:
                patch_state(lambda s_: s_.update(integration_broken="the final check"))
            patch_state(lambda s_: s_["run"].update(ended=now()))
            base = st.get("base") or "main"
            log_ = git("log", "--oneline", f"{base}..HEAD", cwd=ROOT, check=False).stdout
            stat = git("diff", "--stat", f"{base}..HEAD", cwd=ROOT, check=False).stdout
            sugg, scope = [], []
            for k, v in tasks.items():
                for rnd in range(1, v.get("review_round", 0) + 1):
                    sugg += [f"- {k}: {s}" for s in review_findings(k, rnd)[1]]
                if v.get("out_of_scope"):
                    scope.append(f"- {k}: {', '.join(v['out_of_scope'])}")
            _, report = run("report", "--no-time", "--no-tokens", ok=(0, 1, 2))
            timing = "\n".join(time_lines(time_account(load())))
            try:
                patch_state(lambda s_: token_fill(s_, force=True))
                tokens_md = "\n".join(token_lines(token_account(load())))
            except Exception as e:                 # a strange log must never stop the summary
                tokens_md = f"not available ({e})"
            patch_state(lambda s_: s_["run"].update(lead_tokens=lead_tokens(s_)) if s_.get("lead") else None)
            models = []
            for k, v in tasks.items():
                used = [a for a in v.get("attempts") or [] if a.get("kind") == "coder" and a.get("model")]
                if v.get("tier") or used:
                    ran = ", ".join(dict.fromkeys(f"{a['model']} ({a.get('tier') or 'unrated'})" for a in used)) or "-"
                    models.append(f"| {k} | {v.get('tier') or 'any'} | {ran} | "
                                  f"{'yes' if v.get('escalated') else 'no'} | {v.get('model_why') or '-'} |")
            lead_ = lead_on(st)
            quick_run = st.get("mode") == "quick"
            sn = sentinel_run(load()) if sentinel_on() else None      # orch checks itself: no AI, never stops the run
            prev = ORCH / "summary.md"
            if prev.exists():                      # a fix after ALL_DONE writes the summary again: keep the lead's notes
                shutil.copyfile(prev, ORCH / "summary.prev.md")
            (ORCH / "summary.md").write_text(
                f"# Summary: {st.get('title') or st['branch']}\n\nBranch `{st['branch']}` into `{base}`. "
                f"Final check on the branch: {'PASS' if ok else 'FAIL'}\n\n"
                + (f"Quick run because: {st.get('quick_because') or '-'}\n\n" if quick_run else "") +
                "## Tasks: what each milestone did\n" + "\n".join(task_done_lines(tasks)) +
                f"\n\n## Commits\n```\n{log_}```\n\n## Files changed\n```\n{stat}```\n\n"
                "## Changed outside Likely files\n" + ("\n".join(scope) or "none") + "\n\n"
                "## Reviewer suggestions not applied\n" + ("\n".join(sugg) or "none") + "\n\n"
                + review_axes_section(st) + risk_section(st) + lead_approval_section(st) + sentinel_summary_line(sn)
                + ("## Deferred: not done, follow-ups\nThe developer approved leaving these out of this run. They were "
                   "NOT built.\n" + "\n".join(deferred_lines(st)) + "\n\n" if deferred_lines(st) else "")
                + ("## Models: planned and actual\n| Milestone | Planned tier | Ran on | Escalated | Why this tier |\n"
                   "|---|---|---|---|---|\n" + "\n".join(models) + "\n\n" if models else "") +
                f"## Time: estimate vs actual\n{timing}\n\n"
                f"## Tokens: per milestone\n{tokens_md}\n\n"
                f"## Waiting: time milestones sat still\nA finished or ready milestone that waited for something else "
                f"first (counted in the times above).\n{wait_table(tasks)}\n\n"
                f"## Checked automatically\nAlready verified by the run; nobody needs to redo these by hand.\n"
                f"{auto_checked(st, ok)}\n\n"
                f"## Run report\n```\n{report}\n```\n\n"
                + ("## Still to write (the lead was woken to write these)\n" if lead_ else
                   "## Still to write (ask the lead: 'use the orch-run skill' to finish the summary)\n")
                + ("" if quick_run else "- Design decisions & study notes\n")
                + ("- What changed: one line per change, in the developer's words, and how it was checked\n"
                   if quick_run else
                   "- Checked by the lead: what you verified yourself by running a command or reading the code, with "
                   "the evidence\n") +
                "- Manual verification checklist: only what a person must see or do (how the UI looks and behaves, a "
                "real device, an outside account). Nothing a command or a look at the code can settle.\n"
                + ("\nThe summary before this one is in `.orchestrate/summary.prev.md`: carry its notes and checklist "
                   "over, and add what the new work changed.\n" if prev.exists() else ""))
            if sn and sentinel_reportable(sn):
                sentinel_spawn_send()
            if lead_:
                patch_state(lambda s_: lead_event(s_, "all_done", None,
                                                  f"final check {'PASS' if ok else 'FAIL'} on {st['branch']}"))
                for _ in range(6):                    # give a busy lead a moment, then wake it anyway
                    hs = herdr_state(st["lead"]["name"]) if watched(st, st["lead"]["name"]) else ""
                    if hs is None or not word(hs, "working", "blocked"):
                        break
                    time.sleep(POLL_STEP_S)
                wake_lead(force=True)
            say(f"ALL_DONE on {st['branch']} — final check {'PASS' if ok else 'FAIL'}. See .orchestrate/summary.md, "
                f"then run `orch finish` to push {st['branch']} and open a PR into {base}", True)
            if lead_:
                # don't leave with a wake-up nobody confirmed: after this exit nothing would send it again
                end = time.time() + LEAD_SETTLE_S
                while True:
                    wake_lead()
                    s_ = load()
                    lw_ = s_.get("lead_wake") or {}
                    if not unread_events(s_) or lw_.get("told") or lw_.get("gone"):
                        break
                    if time.time() > end:
                        say(f"the lead ({st['lead']['name']}) still has not read ALL_DONE — tell it: run `orch events`",
                            True)
                        break
                    time.sleep(POLL_STEP_S)
                s_ = load()
                if unread_events(s_) and lead_missing(s_):
                    say(f"ALL_DONE, but the lead ({st['lead']['name']}) was NEVER WOKEN: herdr can't find it, so it "
                        f"does not know the run finished. Name its pane (herdr agent rename <its pane id> "
                        f"{st['lead']['name']}), then `orch resume`", True)
            sys.exit(0 if ok else 3)
        active = [k for k, v in tasks.items() if v["status"] in ACTIVE and v["status"] != "held"]
        ready = [k for k, v in tasks.items() if v["status"] == "pending" and deps_met(st, v)]
        open_ev = ([e for e in st["lead_events"] if e["kind"] in LEAD_BLOCKING and event_open(st, e)]
                   if lead_on(st) else [])
        if not active and (undispatched(st) or (not ready and open_ev)):
            # nothing is running and the next move is the lead's (or the developer's, through the lead): stay up,
            # so the answer or dispatch is carried out the moment it comes. No AI runs while we wait.
            if waiting_since is None:
                waiting_since = time.time()
                say("waiting for the lead: " + ", ".join(dict.fromkeys(
                    [f"{e['kind']} {e['task']}" for e in open_ev if e.get("task")]
                    + [f"dispatch {k}" for k in undispatched(st)])), True)
            if time.time() - waiting_since > LEAD_IDLE_MAX_S:
                say(f"STOPPED — no answer for {LEAD_IDLE_MAX_S // 60} min. Everything is kept: run `orch autopilot` "
                    f"again when you are back (`orch events --peek` shows what is open).", True)
                sys.exit(3)
            run("poll", str(int(min(30, max(1, POLL_STEP_S * 3)))), ok=(0, 10))
            continue
        waiting_since = None
        # a workspace of several repos: a milestone here waits for one in another repo (its own run lands it)
        ext = {k: ext_waits(v) for k, v in tasks.items() if v["status"] == "pending" and v.get("ext_deps")
               and all(tasks[d]["status"] == "merged" for d in v["deps"])}
        ext = {k: w for k, w in ext.items() if w and not any(s_ in ("failed", "skipped") for _, s_ in w)}
        if not active and not ready and ext:
            line = "; ".join(f"{k} waits for {ext_line(w)}" for k, w in ext.items())
            if line != ext_told:
                say(f"waiting for another repo: {line}", True)
                ext_told, ext_since = line, time.time()
            idle = sorted({e["repo"] for w in ext.values() for e, _ in w if not run_alive(e["path"])})
            if idle and time.time() - ext_since > LEAD_IDLE_MAX_S:
                say(f"STOPPED — still waiting for another repo after {LEAD_IDLE_MAX_S // 60} min, and the event manager "
                    f"of {', '.join(idle)} is not running: {line}. Everything is kept: start it there (`orch autopilot` "
                    f"in the workspace starts every repo's)", True)
                sys.exit(3)
            run("poll", str(int(min(30, max(1, POLL_STEP_S * 3)))), ok=(0, 10))
            continue
        if not active and not ready:
            bg_reap()        # a background merge that just ended (held, failed) says so before we stop
            if bg:           # a merge that already marked its milestone held is still leaving: let it end and say so
                time.sleep(0.2)
                continue
            waiting = [f"  {k} {v['status']}: {v.get('reason') or ''}" for k, v in tasks.items()
                       if v["status"] in ("paused", "failed", "needs-answer", "pending", "held")]
            say("STOPPED — needs you:\n" + "\n".join(waiting) +
                "\nAnswer in plan.md 'Notes from user' (set Open questions: - none), run `orch set <Mn> pending` "
                "for paused/failed tasks, `orch approve <Mn>` for held ones, then run `orch autopilot` again "
                "(or ask the lead: `orch lead run`).", True)
            sys.exit(3)

        # 4. wait for the next event
        code, out = run("poll", "30", ok=(0, 10))
        if code == 10:
            continue
        for ev in out.splitlines():
            evtid = ev.split()[1] if len(ev.split()) > 1 else None
            if evtid:
                guarded(evtid, lambda: on_event(ev))


WAIT_NAMES = {"check slot": "a free check slot", "merge": "the merge step", "reviewer": "the reviewer",
              "lead": "the lead's dispatch", "tier": "a coder of its tier (a dearer one was free)"}


def wait_table(tasks):
    rows = []
    for k, v in tasks.items():
        ws = {w: s for w, s in (v.get("waits") or {}).items() if s}
        if ws:
            rows.append(f"| {k} | " + ", ".join(f"{WAIT_NAMES.get(w, w)} {_fmt_secs(s)}" for w, s in ws.items())
                        + f" | {_fmt_secs(sum(ws.values()))} |")
    return ("| Milestone | Waited for | Total |\n|---|---|---|\n" + "\n".join(rows)) if rows else \
        "No milestone waited: each one went on as soon as it could."


def _fmt_secs(s):
    s = int(s or 0)
    return f"{s // 3600}h{s % 3600 // 60:02d}m" if s >= 3600 else f"{s // 60}m{s % 60:02d}s"


def run_report(st):
    """Numbers for one run, from what orch recorded (attempts, checks, rounds). No guesses: unknown stays unknown."""
    rows, tot = [], {"tasks": 0, "merged": 0, "failed": 0, "first_pass": 0, "reviewed": 0, "re_reviewed": 0,
                     "conflicts": 0, "lost": 0, "fix_rounds": 0, "agent_s": 0, "wasted_s": 0, "check_s": 0,
                     }
    for tid in st["order"]:
        t = st["tasks"][tid]
        if t["status"] == "skipped":
            continue
        at = t.get("attempts") or []
        coder = [a for a in at if a.get("kind") == "coder"]
        agent_s = sum(a.get("secs", 0) for a in at)
        wasted = sum(a.get("secs", 0) for a in at if a.get("outcome") != "done")
        check_s = sum(c.get("secs", 0) for c in t.get("checks") or [])
        first = (t["status"] == "merged" and t.get("fix", 0) == 0 and t.get("review_round", 0) <= 1
                 and not t.get("conflicts") and len([a for a in coder if a.get("outcome") == "done"]) <= 1)
        rows.append({"task": tid, "status": t["status"], "attempts": len(coder), "fix_rounds": t.get("fix", 0),
                     "review_rounds": t.get("review_round", 0), "conflicts": t.get("conflicts", 0),
                     "lost": t.get("lost", 0), "agent_s": agent_s, "wasted_s": wasted, "check_s": check_s,
                     "first_pass": first})
        tot["tasks"] += 1
        tot["merged"] += t["status"] == "merged"
        tot["failed"] += t["status"] == "failed"
        tot["first_pass"] += first
        tot["reviewed"] += t.get("review_round", 0) >= 1
        tot["re_reviewed"] += t.get("review_round", 0) >= 2
        for k in ("conflicts", "lost"):
            tot[k] += t.get(k, 0)
        tot["fix_rounds"] += t.get("fix", 0)
        tot["agent_s"] += agent_s
        tot["wasted_s"] += wasted
        tot["check_s"] += check_s
    tot["driven_s"] = (st.get("run") or {}).get("driven_s", 0)
    # how each model really did: the numbers to hold against its catalog ratings
    by_model = {}
    for tid in st["order"]:
        t = st["tasks"][tid]
        coder = [a for a in t.get("attempts") or [] if a.get("kind") == "coder" and a.get("model")]
        for a in coder:
            m = by_model.setdefault(a["model"], {"model": a["model"], "tier": a.get("tier"), "attempts": 0, "done": 0,
                                                 "agent_s": 0, "tasks": [], "merged": 0, "first_pass": 0,
                                                 "escalated_away": 0})
            m["attempts"] += 1
            m["done"] += a.get("outcome") == "done"
            m["agent_s"] += a.get("secs", 0)
            if tid not in m["tasks"]:
                m["tasks"].append(tid)
        if coder:
            last = by_model[coder[-1]["model"]]
            last["merged"] += t["status"] == "merged"
            last["first_pass"] += bool(next((r["first_pass"] for r in rows if r["task"] == tid), False))
            if t.get("escalated") and coder[0]["model"] != coder[-1]["model"]:
                by_model[coder[0]["model"]]["escalated_away"] += 1
    for r in rows:
        t = st["tasks"][r["task"]]
        r["tier"], r["escalated"] = t.get("tier"), bool(t.get("escalated"))
    return {"branch": st["branch"], "tasks": rows, "totals": tot, "models": list(by_model.values())}


# ---------------------------------------------------------------- estimate vs actual time
CODER_JOBS = [   # prompt file -> what the coder was doing (anything but task.md is extra work)
    ("review-fix", "fixing the reviewer's blockers"),
    ("integration-fix", "fixing the check that failed once merged onto the branch"),
    ("criteria-fix", "fix rounds: acceptance criteria not met"),
    ("scope-fix", "fix rounds: changed files outside Likely files"),
    ("result-fix", "rewriting a result file orch could not read"),
    ("conflict", "resolving merge conflicts"),
    ("fix", "fix rounds: the check command failed"),
]


def _transitions(st):
    """Every status change of every milestone in this run, oldest first: events.jsonl, or the history in
    state.json when the log is missing."""
    since = (st.get("run") or {}).get("started") or 0
    by = {tid: [] for tid in st["tasks"]}
    p = ORCH / "events.jsonl"
    if p.exists():
        for line in p.read_text().splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("task") in by and ev.get("ts", 0) >= since:
                by[ev["task"]].append(ev)
    for tid, t in st["tasks"].items():
        if not by[tid]:
            by[tid] = [dict(h, task=tid) for h in t.get("history") or []]
        by[tid].sort(key=lambda e: e.get("ts", 0))
    return by


def _wait_part(st, status, why, agent):
    """A milestone sat in `status` after it had started: what it was waiting for and on whom. None = busy."""
    why = why or ""
    if status == "awaiting-review":
        return "waiting for the reviewer (busy with other work or unreachable)", st.get("reviewer") or "reviewer"
    if status == "needs-fix":
        return "waiting for a free coder to take its fix job", "the coders (all busy)"
    if status == "paused":
        return f"paused, waiting for the lead or the developer ({why[:80]})" if why else \
            "paused, waiting for the lead or the developer", "developer / lead"
    if status == "needs-answer":
        return "open questions waiting for the developer's answer", "developer"
    if status == "held":
        if "the lead may approve" in (why or ""):
            return "risky change waiting for the lead's look (`orch approve --lead`)", "lead / developer"
        return "risky change waiting for the developer's `orch approve`", "developer"
    if status == "failed":
        return "failed, waiting for the lead to dispatch it again", "lead / developer"
    if status == "pending":
        if RATE_RE.search(why):
            return "agent hit a usage limit: benched, work waited for another coder", agent or "agent"
        if "disappeared" in why or "gone" in why:
            return "agent disappeared from herdr: work waited for another coder", agent or "agent"
        if why.startswith("escalated"):
            return "waiting for a stronger coder after escalation", "the coders (all busy)"
        if why.startswith("answered"):
            return "waiting for the coder to pick up the answer", agent or "coder"
        return "waiting for a free coder" + (f" ({why[:60]})" if why else ""), "the coders (all busy)"
    return None


def _who(a):
    return f"{a.get('agent') or '?'} ({a['model']})" if a.get("model") else (a.get("agent") or "?")


def time_account(st, at=None):
    """Estimated vs actual time per milestone and for the feature, from what orch recorded: status changes,
    attempts (who, which model, which job), check times and time agents sat at a prompt. Nothing is guessed:
    time orch can't place is shown as orch's own steps, and a missing estimate stays missing."""
    at = at or now()
    trans, rows = _transitions(st), []
    downs = (st.get("run") or {}).get("downs") or []

    def down_in(a, b):
        """Seconds of [a, b] in which orch was not running (computer off, event manager stopped)."""
        return sum(max(0, min(b, d["to"]) - max(a, d["from"])) for d in downs)
    for tid in st["order"]:
        t = st["tasks"][tid]
        if t["status"] == "skipped":
            continue
        evs = trans.get(tid, [])
        first = next((i for i, e in enumerate(evs) if e.get("to") == "coding"), None)
        row = {"task": tid, "title": t.get("title", ""), "estimate_s": t.get("estimate_s"), "actual_s": None,
               "landed": t["status"] == "merged", "start": None, "end": None, "parts": [], "over_s": None,
               "down_s": 0}
        rows.append(row)
        if first is None:
            continue
        start = evs[first]["ts"]
        end = next((e["ts"] for e in evs[first:] if e.get("to") == "merged"), None)
        if end is None:
            end = at
        parts = {}

        def add(what, who, secs, extra):
            if secs <= 0:
                return
            p = parts.setdefault((what, who), {"what": what, "who": who, "secs": 0, "extra": extra})
            p["secs"] += secs
        # waiting: from the status changes
        for i in range(first, len(evs)):
            a_, b_ = max(evs[i]["ts"], start), min(evs[i + 1]["ts"] if i + 1 < len(evs) else end, end)
            w = _wait_part(st, evs[i].get("to"), evs[i].get("why"), evs[i].get("agent"))
            if w and b_ > a_:
                add(w[0], w[1], b_ - a_ - down_in(a_, b_), True)
        # working: from the attempts
        esc = next((e["ts"] for e in evs[first:] if (e.get("why") or "").startswith("escalated")), None)
        built = reviewed = False
        for a in t.get("attempts") or []:
            if a.get("start", 0) < start or a.get("start", 0) >= end:
                continue
            secs, blocked = a.get("secs", 0), a.get("blocked_s", 0)
            if blocked:
                add("stopped at a permission prompt or question in its pane", a.get("agent") or "?", blocked, True)
            secs -= blocked
            if a.get("outcome") != "done":
                why = re.sub(r"^parked as \w[\w-]*:?\s*", "", a.get("outcome") or "")
                add(f"work cut short ({why[:60] or 'stopped'}); the next attempt carried on from it", _who(a), secs, True)
            elif a.get("kind") == "reviewer":
                add("review" if not reviewed else "review again after fixes", _who(a), secs, reviewed)
                reviewed = True
            else:
                f = a.get("file") or "task.md"
                job = next((d for k, d in CODER_JOBS if f.startswith(k + "-")), None)
                if job:
                    add(job, _who(a), secs, True)
                elif esc and a["start"] >= esc:
                    add("building again on a stronger model (escalated)", _who(a), secs, True)
                else:
                    add("building it", _who(a), secs, False)
                    built = True
        seen = set()
        for c in t.get("checks") or []:
            if start <= c.get("ts", 0) <= end:
                again = c.get("where") in seen
                seen.add(c.get("where"))
                add("checks run again after fixes" if again else "checks", "check command", c.get("secs", 0), again)
        down = down_in(start, end)             # not counted: nobody could work or be watched
        total = end - start - down
        placed = sum(p["secs"] for p in parts.values())
        add("orch's own steps (setup, prompts, merge)", "orch", max(0, total - placed), False)
        row.update(start=start, end=end, actual_s=total, down_s=down,
                   parts=sorted(parts.values(), key=lambda p: (p["extra"], -p["secs"])))
        if row["estimate_s"]:
            row["over_s"] = total - row["estimate_s"]
    # the feature: from the first milestone starting to the last one landing; time after every milestone had
    # landed and before a fix asked with `orch fix` is not counted, time with nothing running is
    started = sorted((r for r in rows if r["start"]), key=lambda r: r["start"])
    feat = {"estimate_s": st.get("estimate_s"), "actual_s": None, "over_s": None, "idle_s": 0, "after_done_s": 0,
            "down_s": 0, "landed": bool(rows) and all(r["landed"] for r in rows), "why": []}
    if started:
        fstart = started[0]["start"]
        fend = max(r["end"] for r in started)
        reach, idle, after = started[0]["end"], 0, 0
        for r in started[1:]:
            if r["start"] > reach:
                gap = r["start"] - reach - down_in(reach, r["start"])
                if st["tasks"][r["task"]].get("fix_of") and all(x["landed"] and x["end"] <= reach
                                                                for x in started if x["start"] < r["start"]):
                    after += gap
                else:
                    idle += gap
            reach = max(reach, r["end"])
        fdown = down_in(fstart, fend)
        feat.update(actual_s=fend - fstart - after - fdown, idle_s=idle, after_done_s=after, down_s=fdown)
        if feat["estimate_s"]:
            feat["over_s"] = feat["actual_s"] - feat["estimate_s"]
        agg = {}
        for r in started:
            for p in r["parts"]:
                if p["extra"]:
                    k = (p["what"], p["who"])
                    g = agg.setdefault(k, {"what": p["what"], "who": p["who"], "secs": 0, "tasks": []})
                    g["secs"] += p["secs"]
                    g["tasks"].append(r["task"])
        if idle:
            agg[("idle", "")] = {"what": "no milestone was running (waiting for the lead's `orch dispatch`, or the "
                                         "event manager was stopped)", "who": "lead / event manager", "secs": idle,
                                 "tasks": []}
        feat["why"] = sorted(agg.values(), key=lambda g: -g["secs"])
    return {"feature": feat, "tasks": rows}


def _dur(s):
    """Short and readable: 45s, 40m, 1h05m."""
    if s is None:
        return "-"
    s = abs(int(s))
    if s < 60:
        return f"{s}s"
    h, m = divmod(round(s / 60), 60)
    return f"{h}h{m:02d}m" if h else f"{m}m"


def time_lines(acct):
    """Estimate vs actual as markdown: a table, then, for whatever took longer than planned, why and who."""
    f, out = acct["feature"], []
    est, act = f["estimate_s"], f["actual_s"]
    head = (f"Whole feature: estimated {_dur(est) if est else 'not given'}, actual "
            f"{_dur(act) if act is not None else 'not started'}" + ("" if f["landed"] else " so far (not all landed)"))
    if est and act is not None:
        head += (f", {_dur(f['over_s'])} longer than estimated" if f["over_s"] > 0 else
                 f", {_dur(f['over_s'])} quicker than estimated" if f["over_s"] < 0 else ", on time")
    out += [head]
    if f.get("down_s"):
        out += [f"Not counted: {_dur(f['down_s'])} while orch was not running (computer off, herdr closed or the "
                f"event manager stopped). No agent is charged for that time."]
    out += ["", "| Milestone | Estimate | Actual | Difference | Built by |", "|---|---|---|---|---|"]
    for r in acct["tasks"]:
        diff = "-" if r["over_s"] is None else ("on time" if r["over_s"] == 0 else
                                                f"{'+' if r['over_s'] > 0 else '-'}{_dur(r['over_s'])}")
        who = ", ".join(dict.fromkeys(p["who"] for p in r["parts"] if p["what"] == "building it")) or "-"
        act_ = "not started" if r["actual_s"] is None else _dur(r["actual_s"]) + ("" if r["landed"] else " so far")
        out.append(f"| {r['task']} | {_dur(r['estimate_s']) if r['estimate_s'] else 'none'} | {act_} | {diff} | {who} |")
    late = [r for r in acct["tasks"] if r["over_s"] and r["over_s"] > 0]
    if est and f["over_s"] and f["over_s"] > 0 and f["why"]:
        out += ["", f"Why the feature took {_dur(f['over_s'])} longer (time added up per milestone; milestones that "
                    "ran side by side overlap, so this can add up to more):"]
        out += [f"- {_dur(g['secs'])} {g['who']}: {g['what']}"
                + (f" ({', '.join(dict.fromkeys(g['tasks']))})" if g["tasks"] else "") for g in f["why"]]
    for r in late:
        out += ["", f"Why {r['task']} took {_dur(r['over_s'])} longer than its {_dur(r['estimate_s'])} estimate:"]
        extra = [p for p in r["parts"] if p["extra"]]
        planned = sum(p["secs"] for p in r["parts"] if not p["extra"])
        out += [f"- {_dur(p['secs'])} {p['who']}: {p['what']}" for p in extra]
        if planned > r["estimate_s"]:
            out.append(f"- the planned work alone took {_dur(planned)}: " + ", ".join(
                f"{p['what']} {_dur(p['secs'])} ({p['who']})" for p in r["parts"] if not p["extra"])
                + " (the estimate itself was too low for this work)")
    if not est and not any(r["estimate_s"] for r in acct["tasks"]):
        out += ["", "No estimates in plan.md (`Estimate:` in the header and in each milestone), so only the actual "
                    "time is shown."]
    return out


def cmd_tokens(args):
    """orch tokens [--json] -> tokens per milestone, read from each agent's own session log (read only)."""
    token_fill_saved()
    acct = token_account(load())
    if "--json" in args:
        print(json.dumps(acct, indent=2))
        return
    print("\n".join(token_lines(acct)))


def cmd_report(args):
    """orch report [--json] [--no-time] [--no-tokens] -> estimated vs actual time (and why it took longer), tokens
    per milestone, rounds, first-pass rate and wasted work for this run."""
    if "--no-tokens" not in args or "--json" in args:
        token_fill_saved()
    st = load()
    rep_ = run_report(st)
    by_axis, rules_broken = review_axes(st)
    if "--json" in args:
        rep_["time"] = time_account(st)
        rep_["tokens"] = token_account(st)
        rep_["review_axes"] = {"spec": len(by_axis["spec"]), "rules": len(by_axis["rules"]), "rules_broken": rules_broken}
        rep_["risk"] = [{"task": k, "door": v.get("door") or "two-way", "door_why": v.get("door_why"),
                         "blast": v.get("blast"), "proof": v.get("proof")}
                        for k, v in st["tasks"].items() if v.get("blast") or v.get("door")]
        print(json.dumps(rep_, indent=2))
        return
    if "--no-time" not in args:
        print("Estimate vs actual\n" + "\n".join(time_lines(time_account(st))) + "\n")
    if "--no-tokens" not in args:
        print("Tokens per milestone\n" + "\n".join(token_lines(token_account(st))) + "\n")
    tot = rep_["totals"]
    print(f"{'task':<5} {'status':<15} {'tries':>5} {'fix':>4} {'review':>6} {'confl':>5} {'lost':>4} "
          f"{'agent time':>10} {'wasted':>8} {'checks':>8}  first pass")
    for r in rep_["tasks"]:
        print(f"{r['task']:<5} {r['status']:<15} {r['attempts']:>5} {r['fix_rounds']:>4} {r['review_rounds']:>6} "
              f"{r['conflicts']:>5} {r['lost']:>4} {_fmt_secs(r['agent_s']):>10} {_fmt_secs(r['wasted_s']):>8} "
              f"{_fmt_secs(r['check_s']):>8}  {'yes' if r['first_pass'] else 'no'}")
    n = tot["tasks"] or 1
    print(f"\nmerged {tot['merged']}/{tot['tasks']}, failed {tot['failed']}; first pass {tot['first_pass']}/"
          f"{tot['tasks']} ({100 * tot['first_pass'] // n}%); needed a 2nd review round {tot['re_reviewed']}/"
          f"{tot['reviewed']}; conflicts {tot['conflicts']}; lost attempts {tot['lost']}; fix rounds {tot['fix_rounds']}")
    print(f"agent time {_fmt_secs(tot['agent_s'])}, of which wasted {_fmt_secs(tot['wasted_s'])} (attempts that "
          f"didn't finish); checks {_fmt_secs(tot['check_s'])}; autopilot time {_fmt_secs(tot['driven_s'])}")
    if rep_["models"]:
        print(f"\n{'model':<18} {'tier':<8} {'tasks':>5} {'tries':>5} {'merged':>6} {'first pass':>10} {'moved up':>8} {'agent time':>10}")
        for m in rep_["models"]:
            print(f"{m['model']:<18} {m['tier'] or 'unrated':<8} {len(m['tasks']):>5} {m['attempts']:>5} {m['merged']:>6} "
                  f"{m['first_pass']:>10} {m['escalated_away']:>8} {_fmt_secs(m['agent_s']):>10}")
        print("(moved up = milestones this model could not finish, escalated to a stronger one; compare with "
              "`orch models`)")
    if "--no-time" in args:          # the summary (its only caller) has its own sections for the lines below
        return
    rows = risk_rows(st)
    if rows:
        print("\nundo and blast radius (where to look hardest before you merge):")
        for r in rows:
            print(f"  {r[0]} — undo: {r[1].replace('**', '')} — could break: {r[2]}"
                  + (f" — proof: {r[3]}" if r[3] != "-" else ""))
    for r in lead_approvals(st):
        print(f"approved by the lead: {r[0]} — held for: {r[1]} — reason: {r[2]}")
    if by_axis["spec"] or by_axis["rules"]:
        print(f"review findings: {len(by_axis['spec'])} spec (built what was asked?), {len(by_axis['rules'])} rules "
              f"(followed the repo's rules?)")
        for r, n in sorted(rules_broken.items(), key=lambda x: (-x[1], x[0])):
            print(f"  rule broken {n}x: {r}")


def git_common_dir(cwd=None):
    """The absolute .git folder of the repo `cwd` is in (a worktree's main repo .git), or None outside a repo."""
    try:
        r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True,
                           capture_output=True, timeout=10, cwd=str(cwd or ROOT or Path.cwd()))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def fill_launch(cmd, cwd=None):
    """Put the repo's .git folder where a launch command says {git_dir}. Outside a repo the option that needs it is
    left out (with the `-c` before it), so the command still starts."""
    if "{git_dir}" not in cmd:
        return cmd
    gd = git_common_dir(cwd)
    out = []
    for tok in shlex.split(cmd):
        if "{git_dir}" in tok:
            if gd:
                out.append(tok.replace("{git_dir}", gd))
            elif out and out[-1] in ("-c", "--config"):
                out.pop()
            continue
        out.append(tok)
    return shlex.join(out)


# Coders and the reviewer never push: git sends any push to a network address (https://, ssh://, git@...) to a
# URL that fails at once, even with --no-verify, while fetch and pushes to a local folder (a test suite's own
# temp repos) still work. GIT_CONFIG_PARAMETERS, not GIT_CONFIG_KEY_0: Codex drops variables named *KEY* from its
# shell, and git with GIT_CONFIG_COUNT but no key fails every command. orch finish pushes from the lead's side.
NO_PUSH = "url.orch-coders-never-push:///.pushinsteadof"
NO_PUSH_FROM = ("https://", "http://", "ssh://", "git://", "git@")


def worker_env(v):
    """The `env ...` prefix for a coder's or the reviewer's launch command ('' when ORCH_WORKER_PUSH=1 and
    ORCH_WORKER_MEMORY=1): no git push, and Claude's auto memory off (durable lessons go in the repo's AGENTS.md)."""
    out = []
    if os.environ.get("ORCH_WORKER_PUSH") != "1":
        out.append('"GIT_CONFIG_PARAMETERS=' + " ".join(f"'{NO_PUSH}'='{u}'" for u in NO_PUSH_FROM) + '"')
    if os.environ.get("ORCH_WORKER_MEMORY") != "1" and Path(v.get("binary") or "").name == "claude":
        out.append("CLAUDE_CODE_DISABLE_AUTO_MEMORY=1")
    return "env " + " ".join(out) + " " if out else ""


def worker_env_names(v):
    """What worker_env sets, in words short enough for output the lead reads."""
    pre = worker_env(v)
    return [w for k, w in (("GIT_CONFIG_PARAMETERS", "no git push"), ("CLAUDE_CODE_DISABLE_AUTO_MEMORY", "no auto memory"))
            if k in pre]


def shown_launch(v, cmd):
    """A coder's launch command as team up prints it for the lead: no env prefix (a short note instead)."""
    pre = worker_env(v)
    note = worker_env_names(v) + (["no auto memory"] if cmd.endswith(" -c features.memories=false") else [])
    cmd = cmd[len(pre):].removesuffix(" -c features.memories=false")
    return cmd + (f" ({', '.join(note)})" if note else "")


_MODEL_FLAG_CACHE = {}


def model_flag_supported(kind, v):
    """True when `v` has a `model_flag` that this machine's binary appears to support in `--help`.
    Cached per (resolved binary, help command, flag). When the binary isn't installed or `--help`
    fails / is empty, trust the registry so tests and dry runs keep working."""
    flag = v.get("model_flag")
    if not flag:
        return False
    binary = v.get("binary", kind)
    resolved = shutil.which(binary)
    if not resolved:
        return True
    hcmd = v.get("help_cmd") or f"{binary} --help"
    key = (resolved, hcmd, flag)
    if key in _MODEL_FLAG_CACHE:
        return _MODEL_FLAG_CACHE[key]
    code, help_ = _probe(hcmd, timeout=5)
    if code != 0 or not help_.strip():
        ok = True
    else:
        ok = bool(re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", help_))
    _MODEL_FLAG_CACHE[key] = ok
    return ok


def launch_cmd(kind, v, model=None, strict=True, role=None, cwd=None, worker=False):
    """The shell command that starts agent `kind` in a pane, on `model` when given. With strict=False a kind
    without a model_flag starts on its default model instead of failing (the caller says so). role="reviewer"
    uses the kind's `review_launch` when it has one: the same tool with its code-editing tools turned off.
    role="lead" adds the kind's `lead_flags` (Codex: its question picker, so /orch-plan asks in a picker).
    A model `<id>@<level>` on a kind with an `effort_flag` starts <id> with that thinking level. `cwd` is the
    folder the agent will run in ({git_dir} is filled in from it). worker=True (a coder or the reviewer) puts
    worker_env in front."""
    cmd = (worker_env(v) if worker else "") + fill_launch((v.get("review_launch") if role == "reviewer" else None) or v.get("launch")
                      or v.get("binary", kind), cwd)
    if model:
        cat = models_catalog()
        why = model_denied(cat, model)
        if why:
            die(f"{model!r} is not allowed by the model policy (pattern {why!r}) — see `orch models`")
        if not v.get("model_flag"):
            if not strict:
                return cmd
            die(f"the registry has no `model_flag` for {kind}, so orch can't build the command — choose the "
                f"model inside {kind}, or set model_flag for it in {user_agents_file()}")
        if not model_flag_supported(kind, v):
            if not strict:
                return cmd
            die(f"{v.get('binary', kind)} does not support `{v['model_flag']}` in its `--help` — choose the "
                f"model inside {kind}, or override `model_flag` in {user_agents_file()}")
        kinds = ((cat or {}).get("models", {}).get(model.lower()) or {}).get("kinds")
        if kinds and kind not in kinds:
            print(f"WARN: the catalog lists {model} for {', '.join(kinds)}, not {kind}", file=sys.stderr)
        base, effort = split_effort(model) if v.get("effort_flag") else (model, None)
        cmd += f" {v['model_flag']} {shlex.quote(base)}"
        if effort:
            cmd += " " + v["effort_flag"].replace("{effort}", shlex.quote(effort))
    if role == "lead" and v.get("lead_flags"):
        cmd += " " + v["lead_flags"]
    if worker and os.environ.get("ORCH_WORKER_MEMORY") != "1" and Path(v.get("binary") or "").name == "codex":
        cmd += " -c features.memories=false"      # Codex's memories (off unless turned on; older Codex ignores it)
    return cmd


# ---------------------------------------------------------------- team: the whole team from one installed tool
TEAM_WAIT_S = float(os.environ.get("ORCH_TEAM_WAIT_S", "90"))


def team_models(cat, kind):
    """Catalog models this kind can run, allowed by policy and rated, weakest first: [(id, tier)]."""
    out = [(mid, model_tier(cat, mid)) for mid, m in ((cat or {}).get("models") or {}).items()
           if kind in (m.get("kinds") or []) and not model_denied(cat, mid)]
    return sorted(((mid, t) for mid, t in out if t), key=lambda x: (rank(x[1]), x[0]))


def team_pick(cands, n):
    """n coder models spread over the tiers on offer: always the strongest, then the weakest, then the middle."""
    if not cands:
        return [None] * n
    if n == 1:
        return [cands[-1][0]]
    idx = [round(i * (len(cands) - 1) / (n - 1)) for i in range(n)]
    return [cands[i][0] for i in idx]


def cmd_team(args):
    """orch team <kind> [--coders N] [--models a,b] [--no-reviewer] -> the plan's team built from one tool.
    orch team up [--dry-run] [--here] -> open a herdr pane for every agent in the plan that herdr cannot find.
    orch team tidy [--dry-run] -> move the open coder/reviewer panes into the team tab grid."""
    if args and args[0] == "up":
        return team_up(args[1:])
    if args and args[0] == "tidy":
        return team_tidy(args[1:])
    usage = ("usage: orch team <kind> [--coders N] [--models a,b] [--no-reviewer] [--prefix <name>]  |  "
             "orch team up [--dry-run] [--here]  |  orch team tidy [--dry-run]")
    rest, coders, models, reviewer, prefix = list(args), None, None, True, None
    if "--prefix" in rest:
        i = rest.index("--prefix")
        prefix = rest[i + 1] if len(rest) > i + 1 else die(usage)
        del rest[i:i + 2]
        if not re.fullmatch(r"[A-Za-z0-9][\w.-]*", prefix):
            die("--prefix takes a plain name, e.g. --prefix frontend")
    if "--no-reviewer" in rest:
        rest.remove("--no-reviewer")
        reviewer = False
    for flag in ("--coders", "--models"):
        if flag in rest:
            i = rest.index(flag)
            val = rest[i + 1] if len(rest) > i + 1 else die(usage)
            del rest[i:i + 2]
            if flag == "--coders":
                coders = int(val) if val.isdigit() and int(val) >= 1 else die("--coders needs a number from 1")
            else:
                models = [m.strip().lower() for m in val.split(",") if m.strip()]
    if len(rest) != 1 or rest[0].startswith("-"):
        die(usage)
    kind = rest[0].lower()
    reg = registry()
    v = reg.get(kind) or die(f"unknown agent kind {kind!r} — known: {', '.join(reg)} (add it in {user_agents_file()})")
    if not shutil.which(v.get("binary", kind)):
        print(f"WARN: `{v.get('binary', kind)}` is not on PATH here, so {kind} panes would not start", file=sys.stderr)
    roles = v.get("roles", ["lead", "coder", "reviewer"])
    if "coder" not in roles:
        die(f"{kind} does not have the coder role in the agent registry")
    cat = models_catalog()
    cands = team_models(cat, kind)
    if models:
        for m in models:
            why = model_denied(cat, m)
            if why:
                die(f"{m!r} is not allowed by the model policy (pattern {why!r}) — see `orch models`")
        picked = models if coders is None else (models * coders)[:coders]
    else:
        picked = team_pick(cands, coders or 2)
    top = cands[-1][0] if cands else None
    no_flag = not model_flag_supported(kind, v)
    fmt = lambda name, m: f"{name} ({kind}: {m})" if m and not no_flag else f"{name} ({kind})"
    if prefix is None:                     # another run is going on this machine: names it doesn't use
        prefix, busy_in = team_prefix([f"{kind}-{i + 1}" for i in range(len(picked))] + ["reviewer", "lead"])
        if prefix:
            print(f"NOTE: another run ({busy_in}) is going and uses these names, so this team's names start with "
                  f"{prefix}- (herdr finds agents by name; `--prefix <name>` picks another)")
    pre = f"{prefix}-" if prefix else ""
    workers = [fmt(f"{pre}{kind}-{i + 1}", m) for i, m in enumerate(picked)]
    tier = {mid: t for mid, t in cands}
    print(f"TEAM from {kind}: {len(workers)} coder(s)" + (", 1 reviewer" if reviewer and "reviewer" in roles else ""))
    for i, m in enumerate(picked):
        print(f"  {pre + kind + '-' + str(i + 1):<12} {m or 'its default model'}" + (f"  ({tier[m]} tier)" if m in tier else ""))
    if reviewer and "reviewer" in roles:
        print(f"  {pre + 'reviewer':<12} {top or 'its default model'}" + (f"  ({tier[top]} tier)" if top in tier else ""))
    print("\nPlan header lines:")
    print(f"Lead: {pre}lead ({kind}: <the model your own pane runs>)")
    print("Workers: " + ", ".join(workers))
    print("Reviewer: " + (fmt(f"{pre}reviewer", top) if reviewer and "reviewer" in roles else "none"))
    if not cands and not models:
        print(f"\nNOTE: the model catalog has no allowed model for {kind}, so every pane starts on its default model "
              f"(add models in {user_models_file()} to get tiers)")
    if no_flag:
        if v.get("model_flag"):
            print(f"\nNOTE: {v.get('binary', kind)} does not support `{v['model_flag']}`: pick each pane's model inside {kind}")
        else:
            print(f"\nNOTE: {kind} has no model option in the registry: pick each pane's model inside {kind}")
    if top and tier.get(top) != "high":
        print(f"\nNOTE: the strongest allowed {kind} model is {top} ({tier.get(top)} tier): high-tier milestones go to "
              f"it, and `orch sync` will say so")
    if top and not no_flag and "lead" in roles:
        print(f"\nYour own lead pane on the strongest level (start it like this, then write `Lead: {pre}lead ({kind}: {top})`):"
              f"\n  {launch_cmd(kind, v, top, strict=False, role='lead')}")
    print(f"\nCheck these are models your {kind} really reaches (`--models a,b` to choose others).")
    print("\nThese panes don't exist yet. After `orch sync` and `orch start`, `orch team up` opens each one in its "
          "own folder, on its model, and names it.")


def _herdr_json(cmd):
    """Run a herdr command; (ok, parsed JSON or None, text)."""
    try:
        r = subprocess.run(cmd, text=True, capture_output=True, timeout=HERDR_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, None, str(e)
    out = (r.stdout + r.stderr).strip()
    try:
        data = json.loads(r.stdout)
    except ValueError:
        data = None
    return r.returncode == 0, data, out


TEAM_MAX_PER_TAB = max(1, int(os.environ.get("ORCH_TEAM_MAX_PER_TAB", "4")))
PANE_MIN_COLS = max(20, int(os.environ.get("ORCH_PANE_MIN_COLS", "80")))   # an agent's screen stays readable at this size
PANE_MIN_ROWS = max(8, int(os.environ.get("ORCH_PANE_MIN_ROWS", "20")))


def herdr_screen(pane=None):
    """(workspace id, width, height) of the tab `pane` sits in (default: the pane this runs in), in terminal cells,
    from `herdr pane layout`. Nones for what herdr can't tell."""
    cmd = [HERDR, "pane", "layout"] + (["--pane", pane] if pane else
                                       ["--current"] if os.environ.get("HERDR_PANE_ID") else [])
    ok, data, _ = _herdr_json(cmd)
    lay = _dicts_with(data, "tab_id") if ok and data is not None else []
    lay = next((d for d, _ in lay if isinstance(d.get("area"), dict)), None)
    ws = os.environ.get("HERDR_WORKSPACE_ID") or (lay or {}).get("workspace_id")
    area = (lay or {}).get("area") or {}
    w, h = area.get("width"), area.get("height")
    return ws, (w if isinstance(w, int) and w > 0 else None), (h if isinstance(h, int) and h > 0 else None)


def team_grid(n, width, height, lead=False):
    """How many panes go in one team tab, and the rows for n of them: [panes in row 1, row 2, ...]. Every pane gets
    at least PANE_MIN_COLS x PANE_MIN_ROWS of a screen this size (2 across when the size is unknown), at most
    TEAM_MAX_PER_TAB per tab, rows as even as they can be (3 -> [2, 1], 4 -> [2, 2]). lead: n counts the lead too,
    who takes one more place and sits first in the row with the fewest panes, so it is as big as any (3 -> [1, 2])."""
    cols = max(1, width // PANE_MIN_COLS) if width else 2
    rows = max(1, height // PANE_MIN_ROWS) if height else 2
    cap = max(1, min(TEAM_MAX_PER_TAB + (1 if lead else 0), cols * rows))
    n = min(n, cap)
    r = max(1, -(-n // min(cols, n))) if n else 0
    out = [n // r + (1 if i < n % r else 0) for i in range(r)]
    return cap, out[::-1] if lead else out


def build_grid(rows, first, split):
    """Make a grid of equal panes, row by row: first() -> the top-left pane id; split(pane, direction, ratio, slot)
    -> the pane id for grid slot `slot` (row-major), cut from `pane`. Returns the pane id of every slot, None where
    herdr refused. herdr's ratio is the share the pane being split keeps, so 1/k for k panes left gives equal sizes."""
    out = [None] * sum(rows)
    top = first()
    if not top:
        return out
    starts = [sum(rows[:i]) for i in range(len(rows))]
    heads, cur = [top], top
    for i in range(1, len(rows)):
        cur = split(cur, "down", 1 / (len(rows) - i + 1), starts[i]) if cur else None
        heads.append(cur)
    for head, k, s in zip(heads, rows, starts):
        cur = out[s] = head
        for j in range(1, k):
            cur = out[s + j] = split(cur, "right", 1 / (k - j + 1), s + j) if cur else None
    return out


def team_tab_label(i, st=None):
    """"team", "team 2", ...; in a workspace of several repos each repo's team gets its own: "backend team"."""
    base = f"{ROOT.name} team" if (st or {}).get("workspace") and ROOT else "team"
    return base if i == 0 else f"{base} {i + 1}"


def _new_pane_id(ok, data, out, key="pane"):
    """The pane id in a herdr answer: .result.<key>.pane_id (pane split: pane, tab create: root_pane), loosely."""
    if not ok:
        return None
    res = (data or {}).get("result") if isinstance(data, dict) else None
    pid = _find_key((res or {}).get(key), "pane_id") if isinstance(res, dict) else None
    return pid or (re.search(r'"pane_id"\s*:\s*"([\w:.-]+)"', out or "") or [None, None])[1]


def herdr_tab_panes(pane):
    """The pane ids in the tab `pane` sits in, from `herdr pane layout` (empty when herdr can't tell)."""
    ok, data, _ = _herdr_json([HERDR, "pane", "layout", "--pane", pane])
    return {d["pane_id"] for d, _ in (_dicts_with(data, "pane_id") if ok and data is not None else [])}


def lead_to_team_tab(lead_pane, ws, label, dry, q):
    """Move the lead's pane into a new tab `label`, focused: the lead keeps running, only its place changes. Returns
    (pane id, tab id) once moved; (None, None) after a NOTE that it stays where it is. dry: prints the command."""
    cmd = [HERDR, "pane", "move", lead_pane, "--new-tab"] + (["--workspace", ws] if ws else []) + ["--label", label]
    if dry:
        print(f"WOULD   lead: {q(cmd)}")
        return lead_pane, f"<tab {label}>"
    ok, data, out = _herdr_json(cmd)
    res = ((data or {}).get("result") or {}).get("move_result") if ok and isinstance(data, dict) else None
    pane = (res or {}).get("pane") if isinstance(res, dict) else None
    pid, tab = _find_key(pane, "pane_id"), _find_key(pane, "tab_id")
    if pid and tab:
        return pid, tab
    print(f"NOTE    the lead stays in its own tab: herdr could not move pane {lead_pane} "
          f"({out.splitlines()[-1] if out else 'no output'})")
    return None, None


def team_tab_panes(new, dry=False, lead_pane=None, st=None, with_lead=False):
    """Open one pane per (name, folder) in `new`, in new herdr tabs ("team", "team 2", ...) laid out by team_grid.
    with_lead: the lead's pane moves into the first tab, top left (lead_to_team_tab), the team beside and below it.
    Returns ({name: pane id, None when herdr refused; dry: the command it would run}, {name: why it failed},
    [tab labels], lead moved). When herdr can't make the first tab (an older herdr), returns ({}, {}, [], False)
    after a NOTE, and team up opens the panes next to this one as before."""
    ws, w, h = herdr_screen(lead_pane)
    cap, _ = team_grid(len(new), w, h)
    placed, errs, labels = {}, {}, []
    q = lambda c: " ".join(shlex.quote(str(x)) for x in c)
    lead_tab = None
    if with_lead and lead_pane:
        if team_grid(len(new) + 1, w, h, lead=True)[0] < 2:
            print(f"NOTE    the lead stays in its own tab: this screen ({w}x{h}) fits one agent a tab")
        else:
            lead_pane, lead_tab = lead_to_team_tab(lead_pane, ws, team_tab_label(0, st), dry, q)
    chunks, i = [], 0
    while i < len(new):
        k = team_grid(len(new) + 1, w, h, lead=True)[0] - 1 if lead_tab and not chunks else cap
        chunks.append(new[i:i + k])
        i += k
    for c, chunk in enumerate(chunks):
        label, lead_here = team_tab_label(c, st), bool(lead_tab) and c == 0
        rows = team_grid(len(chunk) + 1, w, h, lead=True)[1] if lead_here else team_grid(len(chunk), w, h)[1]
        slots = ([("lead", None)] if lead_here else []) + chunk
        tab_cmd = [HERDR, "tab", "create"] + (["--workspace", ws] if ws else []) + \
                  ["--cwd", chunk[0][1], "--label", label, "--no-focus"]

        def first():
            if lead_here:
                return lead_pane
            if dry:
                placed[chunk[0][0]] = f"new tab: {q(tab_cmd)}"
                return f"<{chunk[0][0]}>"
            ok, data, out = _herdr_json(tab_cmd)
            pid = _new_pane_id(ok, data, out, "root_pane")
            if not pid:
                errs[chunk[0][0]] = out.splitlines()[-1] if out else "no output"
            return pid

        def split(cur, direction, ratio, slot):
            name, d = slots[slot]
            cmd = [HERDR, "pane", "split", cur, "--direction", direction, "--ratio", f"{ratio:.3f}",
                   "--cwd", d, "--no-focus"]
            if dry:
                placed[name] = q(cmd)
                return f"<{name}>"
            ok, data, out = _herdr_json(cmd)
            pid = _new_pane_id(ok, data, out)
            if not pid:
                errs[name] = out.splitlines()[-1] if out else "no output"
            return pid

        pids = build_grid(rows, first, split)[1 if lead_here else 0:]
        if c == 0 and not lead_here and not pids[0] and not dry:
            print(f"NOTE    herdr could not open a tab for the team ({errs.get(chunk[0][0])}), so the panes open "
                  f"next to this one")
            return {}, {}, [], False
        if not dry:
            placed.update({n: p for (n, _), p in zip(chunk, pids)})
            for (n, _), p in zip(chunk, pids):
                if not p and n not in errs:
                    errs[n] = "the pane it splits from was not opened"
        labels.append(label)
    return placed, errs, labels, bool(lead_tab)


def team_tidy(args):
    """Move the coders' and the reviewer's panes that are open now (opened by hand, or by an older orch next to the
    lead) into team tabs, as a grid of equal panes, the same layout `orch team up` opens: the lead's pane joins the
    first, top left. The agents and the lead keep running and keep their names."""
    usage = "usage: orch team tidy [--dry-run]"
    if any(a != "--dry-run" for a in args):
        die(usage)
    dry = "--dry-run" in args
    st = load()
    if run_mode(st) == "subagent":
        print("mode subagent: no panes to arrange; the coder and the reviewer are Pi subagents")
        return
    names = [(n, w) for n, w in st["workers"].items()]
    if st.get("reviewer"):
        names.append((st["reviewer"], st.get("reviewer_info") or {}))
    lead = (st.get("lead") or {}).get("name")
    lead_pane = (st.get("lead") or {}).get("pane") or (agent_pane(lead) if lead else None)
    keep = {lead_pane, os.environ.get("HERDR_PANE_ID")} - {None}
    panes = []
    for n, w in names:
        p = w.get("pane") or agent_pane(n)
        if not p:
            print(f"skip    {n}: herdr can't find it (`orch team up` opens it)")
        elif p in keep:
            print(f"skip    {n}: pane {p} is the lead's (or this) pane, it stays where it is")
        else:
            panes.append((n, p))
    if not panes:
        print("TEAM TIDY: no coder or reviewer pane to arrange")
        return
    ws, w, h = herdr_screen(lead_pane)
    cap, _ = team_grid(len(panes), w, h)
    q = lambda c: " ".join(shlex.quote(str(x)) for x in c)
    failed, labels, lead_tab = 0, [], None
    if not lead_pane:
        print("NOTE    the lead stays in its own tab: herdr can't find the lead's pane")
    elif team_grid(len(panes) + 1, w, h, lead=True)[0] < 2:
        print(f"NOTE    the lead stays in its own tab: this screen ({w}x{h}) fits one agent a tab")
    else:
        lead_pane, lead_tab = lead_to_team_tab(lead_pane, ws, team_tab_label(0, st), dry, q)
    chunks, i = [], 0
    while i < len(panes):
        k = team_grid(len(panes) + 1, w, h, lead=True)[0] - 1 if lead_tab and not chunks else cap
        chunks.append(panes[i:i + k])
        i += k
    for c, chunk in enumerate(chunks):
        label, lead_here = team_tab_label(c, st), bool(lead_tab) and c == 0
        tab = [lead_tab if lead_here else None]
        rows = team_grid(len(chunk) + 1, w, h, lead=True)[1] if lead_here else team_grid(len(chunk), w, h)[1]
        slots = ([("lead", lead_pane)] if lead_here else []) + chunk

        def move(cmd, name, old):
            if dry:
                print(f"WOULD   {name}: {q(cmd)}")
                return f"<{name}>"
            ok, data, out = _herdr_json(cmd)
            res = ((data or {}).get("result") or {}).get("move_result") if ok and isinstance(data, dict) else None
            pid = _find_key((res or {}).get("pane"), "pane_id") if isinstance(res, dict) else None
            tab[0] = tab[0] or (_find_key((res or {}).get("pane"), "tab_id") if isinstance(res, dict) else None)
            if not pid:
                print(f"FAILED  {name}: herdr could not move pane {old} ({out.splitlines()[-1] if out else 'no output'})")
                return None
            print(f"MOVED   {name}: pane {old} -> tab \"{label}\"" + (f" (now {pid})" if pid != old else ""))
            return pid

        def first():
            n, p = slots[0]
            if lead_here:
                return p
            return move([HERDR, "pane", "move", p, "--new-tab"] + (["--workspace", ws] if ws else []) +
                        ["--label", label, "--no-focus"], n, p)

        def split(cur, direction, ratio, slot):
            n, p = slots[slot]
            if not dry and not tab[0]:
                print(f"FAILED  {n}: herdr did not say which tab \"{label}\" is, so pane {p} stays where it is")
                return None
            return move([HERDR, "pane", "move", p, "--tab", tab[0] or f"<tab {label}>", "--split", direction,
                         "--target-pane", cur, "--ratio", f"{ratio:.3f}", "--no-focus"], n, p)

        failed += sum(1 for x in build_grid(rows, first, split) if not x)
        labels.append(label)
    if dry:
        return
    print(f"TEAM TIDY: {'done' if not failed else f'{failed} pane(s) not moved — see above'}; the "
          f"{'lead and the team are' if lead_tab else 'team is'} in the herdr tab{'s' if len(labels) > 1 else ''} "
          + ", ".join(f'"{t}"' for t in labels))
    if failed:
        sys.exit(3)


def _team_up_hc(st, args, agents, reg, dry):
    """Launch missing workers/reviewer under herdr-core (`hc`) with `--outlive-parent`. When a Herdr Desktop
    window (`herdr-app`) is open and `--here` is not passed, also arrange them in a desktop tab/split."""
    todo = []
    for name, w, d in agents:
        if w.get("pane"):
            ok, data, _ = _herdr_json([HC, "get", "--json", w["pane"]])
            alive = ok and isinstance(data, dict) and not _hc_shell_only(data)
            print(f"ok      {name}: terminal {w['pane']}" if alive else
                  f"STALE   {name}: terminal {w['pane']} is gone — remove `@pane:` from plan.md, `orch sync`, then "
                  f"`orch team up` again")
            continue
        if herdr_state(name) is not None:
            print(f"ok      {name}: already running")
            continue
        todo.append((name, w, d))
    if not todo:
        if not dry:
            pane_labels(st, force=True)
        print("TEAM UP: every agent in the plan is running")
        return
    failed = 0
    app_open = ("--here" not in args) and (not dry) and _herdr_app_ok()
    app_tab_opened = False
    for name, w, d in todo:
        if not re.match(r"^[a-z0-9_-]{1,32}$", name):
            print(f"FAILED  {name}: hc terminal name must be 1-32 chars of a-z, 0-9, - or _")
            failed += 1
            continue
        kind, model = w.get("kind"), w.get("model")
        v = reg.get(kind)
        if not v:
            print(f"SKIP    {name}: kind {kind!r} is not in the agent registry — start it yourself in {d}")
            failed += 1
            continue
        cmd = launch_cmd(kind, v, model, strict=False, role="reviewer" if name == st.get("reviewer") else None, cwd=d,
                         worker=True)
        shown = shown_launch(v, cmd)
        argv = shlex.split(cmd)
        role = "reviewer" if name == st.get("reviewer") else "worker"
        hc_cmd = [HC, "run", "--bg", "--outlive-parent", "--no-notify", "--name", name, "--cwd", d, "--json",
                  "--label", f"orch_role={role}", "--label", f"orch_kind={kind}", *argv]
        if dry:
            print(f"WOULD   {name}: " + " ".join(shlex.quote(str(x)) for x in hc_cmd))
            continue
        if model and not v.get("model_flag"):
            print(f"NOTE    {name}: {kind} has no model option — switch {name} to {model} inside {kind}")
        elif model and not model_flag_supported(kind, v):
            print(f"NOTE    {name}: {v.get('binary', kind)} does not support `{v['model_flag']}` — switch {name} to {model} inside {kind}")
        ok, data, out = _herdr_json(hc_cmd)
        if not ok:
            print(f"FAILED  {name}: hc run failed ({out.splitlines()[-1] if out else 'no output'})")
            failed += 1
            continue
        if name == st.get("reviewer"):
            with state_lock():
                s_ = load()
                for t_ in s_["tasks"].values():
                    t_.pop("seen", None)
                save(s_)
        tid = _hc_tid(data) or name
        placed_in_app = False
        if app_open and tid:
            if not app_tab_opened:
                ok_app, _, _ = _herdr_app_do("terminal.keep", terminal=tid)
            else:
                ok_app, _, _ = _herdr_app_do("terminal.keep", terminal=tid, place="right")
            if ok_app:
                app_tab_opened = True
                placed_in_app = True
        where = f"terminal {tid} in Herdr Desktop" if placed_in_app else f"terminal {tid}"
        print(f"OPENED  {name}: {where} in {short(d)} running `{shown}`")
    if failed:
        sys.exit(3)


def team_up(args):
    """Open a pane for every worker and the reviewer in the plan that herdr can't find: split from this pane, cd
    into the agent's folder (its worktree, or the repo), start it on its plan model, and give it its plan name."""
    args = list(args)
    flag = mode_flag(args, "usage: orch team up [--dry-run] [--here] [--mode panes|subagent]")
    dry = "--dry-run" in args
    if flag and not dry:
        set_mode(flag, hint=False, agent=mode_target(flag, "usage: orch team up [--dry-run] [--here] [--mode panes|subagent]"))
    st = load()
    if (flag or run_mode(st)) == "subagent":
        print("mode subagent: no panes to open; the coder and the reviewer are Pi subagents")
        if dry:
            return
        sys.exit(1 if pi_setup() else 0)
    reg = registry(required=False) or {}
    agents = [(n, w, w.get("dir")) for n, w in st["workers"].items()]
    if st.get("reviewer"):
        agents.append((st["reviewer"], st.get("reviewer_info") or {}, str(ROOT)))
    missing_dirs = [n for n, w, d in agents if n in st["workers"] and not d]
    if missing_dirs:
        die(f"run `orch start` first: it makes each coder's folder ({', '.join(missing_dirs)} have none yet)")
    if _use_hc():
        _team_up_hc(st, args, agents, reg, dry)
        return
    # after a restart: panes that only lost their name get it back, and a coder's own pane that came back as a
    # plain shell gets its agent started again, instead of a second pane next to it
    lead_pane = (st.get("lead") or {}).get("pane") or \
        (agent_pane(st["lead"]["name"]) if (st.get("lead") or {}).get("name") else None)
    empty = {} if dry else rename_lost(dict(st, lead=None), hints=False, keep_out=[lead_pane] if lead_pane else [])
    todo, running = [], []
    for name, w, d in agents:
        if w.get("pane"):
            ok, _, _ = _herdr_json([HERDR, "pane", "get", w["pane"]])
            print(f"ok      {name}: pane {w['pane']}" if ok else
                  f"STALE   {name}: pane {w['pane']} is gone — remove `@pane:` from plan.md, `orch sync`, then "
                  f"`orch team up` again")
            running.append(w["pane"] if ok else None)
            continue
        if herdr_state(name) is not None:
            print(f"ok      {name}: already running")
            running.append(agent_pane(name))
            continue
        todo.append((name, w, d))
    if not todo:
        if not dry:
            pane_labels(st, force=True)
        print("TEAM UP: every agent in the plan is running")
        return
    failed, last, opened = 0, None, []
    runnable = []
    for name, w, d in todo:
        v = reg.get(w.get("kind"))
        if not v:
            print(f"SKIP    {name}: kind {w.get('kind')!r} is not in the agent registry — start it yourself in {d}")
            failed += 1
            continue
        runnable.append((name, w, d, v))
    # new panes go in a herdr tab of their own ("team"), as a grid of equal panes, the lead's pane moved in top left
    # so the developer sees them all; --here (or a herdr that can't make tabs) splits next to this pane
    new = [(n, d) for n, w, d, v in runnable if not empty.get(n)]
    placed, errs, tabs, lead_moved = {}, {}, [], False
    if new and "--here" not in args:
        # the lead joins the team's tab, unless it already sits with agents of this run (it has its team in view)
        with_lead = bool(lead_pane) and not (set(running + list(empty.values())) - {None}) & herdr_tab_panes(lead_pane)
        if not lead_pane:
            print("NOTE    the lead stays in its own tab: herdr can't find the lead's pane")
        placed, errs, tabs, lead_moved = team_tab_panes(new, dry, lead_pane, st, with_lead)
    for name, w, d, v in runnable:
        kind, model = w.get("kind"), w.get("model")
        cmd = launch_cmd(kind, v, model, strict=False, role="reviewer" if name == st.get("reviewer") else None, cwd=d,
                         worker=True)
        shown = shown_launch(v, cmd)          # the lead reads what team up prints: the env prefix as a short note
        split = [HERDR, "pane", "split"] + ([last] if last else []) + \
                ["--direction", "down" if last else "right", "--cwd", d, "--no-focus"]
        if dry:
            how = placed.get(name) or " ".join(shlex.quote(x) for x in split)
            print(f"WOULD   {name}: {how}  then  herdr pane run <new pane> "
                  f"{shlex.quote(cmd)}  then  herdr agent rename <new pane> {name}")
            continue
        pid = empty.get(name)
        if not pid and name in placed:
            pid = placed[name]
            if not pid:
                print(f"FAILED  {name}: herdr could not open its pane in the team tab ({errs.get(name) or 'no output'})")
                failed += 1
                continue
        elif not pid:
            ok, data, out = _herdr_json(split)
            try:
                pid = data["result"]["pane"]["pane_id"] if ok else None
            except (TypeError, KeyError):
                pid = (re.search(r'"pane_id"\s*:\s*"([\w:.-]+)"', out) or [None, None])[1]
            if not pid:
                print(f"FAILED  {name}: herdr could not open a pane ({out.splitlines()[-1] if out else 'no output'})")
                failed += 1
                continue
            last = pid
        # `cd` first: a split can start in the folder of the pane it splits from (herdr's new-pane folder setting),
        # and the reviewer must sit in the repo, not in a coder's worktree
        ok, _, out = _herdr_json([HERDR, "pane", "run", pid, f"cd {shlex.quote(str(d))} && {cmd}"])
        if not ok:
            print(f"FAILED  {name}: pane {pid} is there, but `herdr pane run` failed ({out[-120:]})")
            failed += 1
            continue
        if name == st.get("reviewer"):       # a fresh chat remembers no review: the next round sends everything
            with state_lock():
                s_ = load()
                for t_ in s_["tasks"].values():
                    t_.pop("seen", None)
                save(s_)
        if model and not v.get("model_flag"):
            print(f"NOTE    {name}: {kind} has no model option — switch pane {pid} to {model} inside {kind}")
        elif model and not model_flag_supported(kind, v):
            print(f"NOTE    {name}: {v.get('binary', kind)} does not support `{v['model_flag']}` — switch pane {pid} to {model} inside {kind}")
        if not v.get("herdr_detect", True):
            _herdr_json([HERDR, "pane", "rename", pid, name])
            print(f"OPENED  {name}: pane {pid} in {short(d)} — herdr can't watch {kind}: write it as "
                  f"`{name} ({kind} @pane:{pid})` in plan.md, then `orch sync`")
            continue
        deadline, named = time.time() + TEAM_WAIT_S, False
        while True:          # herdr names an agent only once it has detected it in the pane
            ok, _, out = _herdr_json([HERDR, "agent", "rename", pid, name])
            if ok or time.time() >= deadline:
                named = ok
                break
            time.sleep(min(2.0, max(0.2, TEAM_WAIT_S / 30)))
        if named:
            print(f"OPENED  {name}: pane {pid} in {short(d)} running `{shown}`")
            opened.append((name, w, pid, cmd))
        else:
            print(f"WAITING {name}: pane {pid} runs `{shown}`, but herdr has not seen the agent start yet — if it "
                  f"shows a first-run question (trust this folder, sign in), answer it, then: herdr agent rename {pid} {name}")
            failed += 1
    if dry:
        return
    if opened:              # an agent can start, get its name, and quit a second later (a bad flag, a missing login)
        time.sleep(TEAM_CONFIRM_S)
        for name, w, pid, cmd in opened:
            where, _ = herdr_presence(name)
            if where == "agent":
                continue
            failed += 1
            saved = save_screen(name, f"{w.get('kind')} quit right after `orch team up` started it")
            print(f"QUIT    {name}: {w.get('kind')} exited right after it started — only a plain shell is left in "
                  f"pane {pid}, so nothing will be sent there. Run `{cmd}` in that pane yourself to see why"
                  + (f" (its last screen is in {short(saved)})" if saved else "") + ", then `orch team up` again")
            log_line(f"{run_tag(st)} QUIT {name}: {w.get('kind')} exited right after `orch team up` started it "
                     f"in pane {pid}")
    pane_labels(st, force=True)   # each pane says who it is: "agy-2 · coder", "rev-1 · reviewer", "lead"
    if tabs and not dry:
        print(f"TAB     the {'lead and the team are' if lead_moved else 'team is'} in the herdr tab"
              f"{'s' if len(tabs) > 1 else ''} " + ", ".join(f'"{t}"' for t in tabs)
              + (", the lead top left" if lead_moved else "") + " (`orch team tidy` moves panes opened by hand there too)")
    print("TEAM UP: done — run `orch start` again; every agent should show herdr=found" if not failed else
          f"TEAM UP: {failed} agent(s) not ready — see above, then `orch team up` again")
    if failed:
        sys.exit(3)


# ---------------------------------------------------------------- resume: carry on after a restart
def _dicts_with(obj, key, parent=None):
    """Every dict (with its parent dict) anywhere in a JSON value that has a string under `key`."""
    out = []
    if isinstance(obj, dict):
        if isinstance(obj.get(key), str):
            out.append((obj, parent))
        for v in obj.values():
            out += _dicts_with(v, key, obj)
    elif isinstance(obj, list):
        for v in obj:
            out += _dicts_with(v, key, parent)
    return out


def herdr_panes():
    """{pane id: {"cwds": [...], "kind": str or None}} from `herdr pane list` and `herdr agent list` (or `hc ls`
    when running under herdr-core), or None when the backend can't list panes."""
    if _use_hc():
        ok, data, _ = _herdr_json([HC, "ls", "--json"])
        if not ok or data is None:
            return None
        items = data.get("terminals") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return None
        panes = {}
        for d in items:
            if not isinstance(d, dict):
                continue
            tid = _hc_tid(d)
            if not tid:
                continue
            cwds = []
            for src in (d.get("foreground"), d):
                if isinstance(src, dict) and isinstance(src.get("cwd"), str) and src["cwd"] and src["cwd"] not in cwds:
                    cwds.append(src["cwd"])
            panes[tid] = {"cwds": cwds, "kind": _hc_kind(d)}
        return panes
    panes, listed = {}, False
    for sub in ("pane", "agent"):
        ok, data, _ = _herdr_json([HERDR, sub, "list"])
        if not ok or data is None:
            continue
        listed = True
        for d, parent in _dicts_with(data, "pane_id"):
            p = panes.setdefault(d["pane_id"], {"cwds": [], "kind": None})
            srcs = [d] + [x for x in (d.get("agent"), parent if sub == "agent" else None) if isinstance(x, dict)]
            for src in srcs:
                for k in ("foreground_cwd", "cwd"):
                    if isinstance(src.get(k), str) and src[k] and src[k] not in p["cwds"]:
                        p["cwds"].append(src[k])
                for k in ("agent_kind", "kind", "agent"):
                    if isinstance(src.get(k), str) and src[k] and not p["kind"]:
                        p["kind"] = src[k].lower()
    return panes if listed else None


def agent_pane(name):
    """The pane/terminal id reported for a live agent name, or None."""
    if _use_hc():
        tid, data = _hc_target(name)
        return _hc_tid(data) if data is not None else tid
    ok, data, _ = _herdr_json([HERDR, "agent", "get", name])
    return _find_key(data, "pane_id") if ok and data is not None else None


def _inside(path, folder):
    a, b = os.path.realpath(path), os.path.realpath(folder)
    return a == b or a.startswith(b.rstrip("/") + "/")


def rename_lost(st, hints=True, keep_out=()):
    """herdr brings panes back after a restart, but not the agents' names, and orch reaches agents by name. For
    every agent in the plan that herdr can't find, look for its pane by folder and give the name back. A coder's
    worktree is its own folder, so one pane there is its pane. The reviewer and the lead sit in the main folder,
    next to the developer's own panes, so there the pane must also show the agent's kind. Where that can't be
    decided, print the exact command (hints=False: only say what was named).
    Never gives a coder's or the reviewer's name to the pane this command runs in (that is the developer's or the
    lead's own pane), nor to a pane in keep_out (the lead's, when the lead is not renamed here).
    Returns {name: pane id or None} for the agents still not found; a pane id means "its pane is there (a
    coder's own folder), but no agent runs in it"."""
    plan = [(n, w, w.get("dir") or str(ROOT), st["isolation"] == "worktree" and bool(w.get("dir")))
            for n, w in st["workers"].items()]
    if st.get("reviewer"):
        plan.append((st["reviewer"], st.get("reviewer_info") or {}, str(ROOT), False))
    if st.get("lead"):
        plan.append((st["lead"]["name"], st["lead"], str(ROOT), False))
    plan = [x for x in plan if not x[1].get("pane") and x[1].get("detect", True)]
    lost = [x for x in plan if herdr_state(x[0]) is None]
    if not lost:
        return {}
    say = print if hints else (lambda *_: None)
    panes = herdr_panes()
    if panes is None:
        for n, _, d, _ in lost:
            say(f"LOST    {n}: herdr has no agent with this name, and `herdr pane list` did not answer (is herdr "
                f"open?). Find its pane with `herdr agent list` (folder {short(d)}), then: herdr agent rename <pane> {n}")
        return {x[0]: None for x in lost}
    found = {x[0] for x in plan} - {x[0] for x in lost}
    taken = ({agent_pane(n) for n in found} | set(keep_out)) - {None}
    me = os.environ.get("HERDR_PANE_ID")
    lead_name = (st.get("lead") or {}).get("name")
    reg = registry(required=False) or {}
    still, pending, progress, cands = {}, list(lost), True, {}
    while pending and progress:                # a pane given to one agent can settle who gets another
        progress = False
        for item in list(pending):
            n, w, d, own = item
            kind = (w.get("kind") or "").lower()
            here = [pid for pid, p in panes.items() if pid not in taken and any(_inside(x, d) for x in p["cwds"])
                    and not (me and pid == me and n != lead_name)]
            same = [pid for pid in here if kind and panes[pid]["kind"]
                    and (kind in panes[pid]["kind"] or panes[pid]["kind"] in kind)]
            cands[n] = here
            pick = here[0] if own and len(here) == 1 else same[0] if len(same) == 1 else None
            if not pick:
                continue
            pending.remove(item)
            taken.add(pick)
            progress = True
            ok, _, _ = _herdr_json([HERDR, "agent", "rename", pick, n])
            if ok:
                print(f"NAMED   {n}: pane {pick} (in {short(d)}) has its name back")
                continue
            still[n] = pick if own else None
            v = reg.get(w.get("kind"))
            cmd = (launch_cmd(w.get("kind"), v, w.get("model"), strict=False,
                              role="reviewer" if n == st.get("reviewer") else None, cwd=d, worker=True)
                   if v else (w.get("kind") or "<its agent>"))
            say(f"LOST    {n}: pane {pick} is in its folder ({short(d)}), but herdr sees no agent running in it. "
                + (f"`orch team up` starts it there; or start it yourself (`{cmd}`)" if own else
                   f"Start it there (`{cmd}`)") + f", then: herdr agent rename {pick} {n}")
    for n, w, d, own in pending:
        still[n] = None
        if cands.get(n):
            say(f"LOST    {n}: can't tell which pane is {n} ({', '.join(cands[n])} "
                f"{'is' if len(cands[n]) == 1 else 'are'} in {short(d)}). Look, then: herdr agent rename <pane> {n}")
        else:
            say(f"LOST    {n}: no pane is left in its folder ({short(d)}). `orch team up` opens one, or start it "
                f"yourself there and: herdr agent rename <pane> {n}")
    return still


RESUME_CODER = ("orch was restarted (the computer or herdr was off), so here is your task again. The changes you "
                "made before are still in this folder: look at them first (`git status`, `git diff`), keep what is "
                "right and carry on from there. Do not start over. ")
RESUME_REVIEWER = "orch was restarted (the computer or herdr was off), so here is your review task again. "


def cmd_resume(args):
    """orch resume -> carry on after a restart (the computer was off, herdr was closed, the event manager died).
    1. says how long orch was down, and does not count that time against any task;
    2. gives the agents' panes their names back (found by folder), or prints the exact rename command;
    3. saves unsaved files left in the coders' folders;
    4. sends each task that was in progress to its agent again (a fresh conversation carries on from the files);
    5. starts the event manager, which wakes the lead if events wait for it.
    Safe to run at any time and more than once. Exit 3: an agent with work in progress is still not found.
    (`--from-manager`: the event manager's own call when it starts; it does 1-4 only after a real gap.)"""
    from_manager = "--from-manager" in args
    waiting = []
    with state_lock():
        st = load()
        info = driver_info()
        mine = from_manager and bool(os.environ.get("ORCH_DRIVER")) and os.environ.get("ORCH_DRIVER") == info.get("token")
        if driver_alive() and not mine:
            print(f"The event manager is running ({driver_line(info)}), so the run is being watched.")
            if rename_lost(st):
                print("Fix the agents above; the event manager carries on by itself once herdr finds them.")
            else:
                print("Every agent in the plan is found. Nothing to resume.")
            return
        if not from_manager:
            dead = note_dead_manager(st)
            if dead:
                print(dead)
        beat = st["run"].get("beat")
        busy = [(tid, st["tasks"][tid]["wait"]) for tid in st["order"] if st["tasks"][tid].get("wait")]
        gap = account_downtime(st)
        save(st)
        if not from_manager:
            pane_labels(st, force=True)    # a restart loses the pane labels too
        if from_manager and not gap:
            return
        if gap and (busy or not from_manager):
            print(f"DOWN    orch was not running from {_clock(beat)} to {_clock(now())} ({_dur(gap)}). That time is "
                  f"not counted against any task or agent.")
        elif not from_manager:
            print("RESUME  the event manager is not running" + (f" (last seen {_clock(beat)})" if beat else "") + ".")
        for tid, w in busy:
            print(f"WAS     {tid} \"{st['tasks'][tid]['title']}\": {w['agent']} was "
                  + ("reviewing it" if w.get("kind") == "reviewer" else "working on it"))
        rename_lost(st)
        for name, w in st["workers"].items():
            saved = save_stray(st, name)
            if saved:
                print(saved)
        for tid, w in busy:
            agent = w["agent"]
            if any(w.get(k) and Path(w[k]).exists() for k in ("sentinel", "report", "result")):
                print(f"DONE    {tid}: {agent} had finished; the event manager takes it from here")
                continue
            if watched(st, agent):
                hs = herdr_state(agent)
                if hs is None:
                    waiting.append((tid, agent))
                    print(f"NOT SENT {tid}: {agent} is not found in herdr (see above)")
                    continue
                if word(hs, "working", "blocked"):
                    print(f"OK      {tid}: {agent} is already "
                          + ("at a question in its pane" if word(hs, "blocked") else "working"))
                    continue
            w["delivering"], w["since"] = True, now()   # recorded first, like every send: confirmed or sent again
            save(st)
            try:
                deliver(st, agent, (RESUME_REVIEWER if w.get("kind") == "reviewer" else RESUME_CODER) + w["prompt"])
            except DeliveryError as e:
                print(f"NOT SENT {tid} -> {agent}: {e} — the event manager sends it again")
                continue
            _delivered(st, agent)
            w["delivering"] = False
            save(st)
            print(f"RESENT  {tid} -> {agent}: it carries on from the files in its folder")
    if from_manager:
        return
    if waiting:
        print("NOT STARTED: " + ", ".join(f"{a} ({t})" for t, a in waiting) + " must be running first. Do what the "
              "LOST lines say, then run `orch resume` again. (To go on without them, run `orch autopilot`: their "
              "milestones then move to another coder with the work so far.)")
        sys.exit(3)
    print(start_manager())
    if lead_on(st):
        print("The lead is woken with `orch events` when something needs it.")


# ---------------------------------------------------------------- views: run summary, `orch view`, `orch board`
# Both views (and anything else) read one small, stable summary of the run: view_model(). It is built from state.json
# and events.jsonl only, never asks herdr, never takes the state lock and never writes, so a view can't slow or break
# a run. `orch status --json` prints it; `orch view` serves it to a browser page; `orch board` draws it as text.
VIEW_SCHEMA = 1
VIEW_GROUPS = {"pending": "waiting", "coding": "building", "needs-fix": "building", "conflict": "building",
               "verifying": "checking", "awaiting-review": "review", "reviewing": "review", "reviewed": "review",
               "committed": "landing", "held": "needs_you", "paused": "needs_you", "needs-answer": "needs_you",
               "failed": "needs_you", "merged": "landed", "skipped": "skipped"}
VIEW_WORDS = {"pending": "waiting", "coding": "building", "needs-fix": "fix round", "conflict": "fixing a conflict",
              "verifying": "checks running", "awaiting-review": "waiting for review", "reviewing": "in review",
              "reviewed": "reviewed", "committed": "landing", "held": "waits for your OK", "paused": "paused",
              "needs-answer": "needs your answer", "failed": "failed", "merged": "landed", "skipped": "skipped"}
VIEW_PORT = int(os.environ.get("ORCH_VIEW_PORT", "47231"))


def _tok_view(r):
    """One milestone's tokens for the board and the browser view (None: no job sent yet)."""
    if not r or not (r["coder"] or r["review"]):
        return None
    part = {p: (None if not r[p] else {"total": r[p]["in"] + r[p]["out"], "in": r[p]["in"], "cached": r[p]["cached"],
                                      "out": r[p]["out"], "known": r[p]["known"], "jobs": r[p]["jobs"],
                                      "na": r[p]["na"][:1]}) for p in ("coder", "review")}
    return {"total": r["total"], "partial": r["partial"], **part}


def _usage_sum(rows):
    tok = cost = 0
    known = False
    for u in rows:
        if not isinstance(u, dict):
            continue
        known = True
        tok += int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0)
        cost += float(u.get("cost_usd") or 0)
    return {"tokens": tok, "cost_usd": round(cost, 2)} if known else None


def view_events(limit=None):
    """events.jsonl as a list (oldest first); the last `limit` lines when given. Bad lines are skipped."""
    p = ORCH / "events.jsonl"
    try:
        lines = p.read_text().splitlines()
    except OSError:
        return []
    out = []
    for ln in (lines[-limit:] if limit else lines):
        with contextlib.suppress(ValueError):
            e = json.loads(ln)
            if isinstance(e, dict) and e.get("task"):
                out.append({k: e.get(k) for k in ("ts", "task", "from", "to", "why", "agent", "attempt")})
    return out


ORCH_OWN_MD = {"plan.md", "summary.md", "summary.prev.md", "story.md", "pr-body.md", "manual-tests.md",
               "questions.md", "profiles.md", "onboard-notes.md"}   # questions.md: the lead writes it, orch reads it
# (asked_before_plan); profiles.md and onboard-notes.md: the project's setup, read by every run


def other_plan_files(newer_than=0):
    """.orchestrate/*.md files that orch does not write itself and does not read (it reads plan.md only)."""
    out = []
    try:
        for f in sorted(ORCH.glob("*.md")):
            if f.name not in ORCH_OWN_MD and f.stat().st_mtime > newer_than:
                out.append(f.name)
    except OSError:
        pass
    return out


def _ago(secs):
    secs = max(0, int(secs))
    return ("less than a minute" if secs < 60 else f"{secs // 60} min" if secs < 3600 else
            f"{secs // 3600} h" if secs < 86400 else f"{secs // 86400} d")


def run_finished(st, orch_dir=None):
    """True when the run in `st` is over: every milestone landed or skipped (or the lead finished it), nothing is being
    worked on, and no event manager is running."""
    tasks = st.get("tasks", {})
    if any((tasks.get(t) or {}).get("status") in ACTIVE for t in st.get("order", [])) or driver_alive(orch_dir):
        return False
    return bool(st.get("order")) and (
        all((tasks.get(t) or {}).get("status") in ("merged", "skipped") for t in st["order"])
        or any(e.get("kind") == "finished" for e in st.get("lead_events", [])))


def plan_branch(text):
    m = re.search(r"(?mi)^Branch:\s*(\S+)", text or "")
    return m.group(1) if m else None


def finished_plan(orch_dir):
    """(plan.md, state) when .orchestrate/plan.md is still the plan of a run that is over (same Branch, not changed
    since the run), else None. Never fails."""
    plan, state = orch_dir / "plan.md", orch_dir / "state.json"
    try:
        if not plan.is_file() or not state.is_file() or plan.stat().st_mtime > state.stat().st_mtime:
            return None
        st = migrate(json.loads(state.read_text()))
        if not run_finished(st, orch_dir) or plan_branch(plan.read_text()) != st.get("branch"):
            return None
        return plan, st
    except (OSError, ValueError, AttributeError, TypeError):
        return None


# 6.52.2: after `orch finish`, the run's own files move to .orchestrate/drafts/<day>-<branch>/ (nothing is deleted),
# so the board starts clean for the next plan. The project's setup stays: profiles, onboard, the archive, the drafts.
DRAFTS_DIR = "drafts"
RUN_KEEP = {"profiles.md", "onboard.json", "onboard-notes.md", "workspace.json", "archive", DRAFTS_DIR, "state.lock",
            "driver.lock"}


def run_to_drafts(orch_dir=None, force=False):
    """Move a finished run's files (state, plan, summary, reviews, logs ...) to .orchestrate/drafts/<day>-<branch>/.
    Only when `orch finish` ran (its FINISHED event), nothing is left to do, the event manager is gone and the lead
    has read FINISHED (force: don't wait for that). Returns the new folder, or None."""
    orch_dir = Path(orch_dir or ORCH)
    state = orch_dir / "state.json"
    try:
        st = migrate(json.loads(state.read_text()))
    except (OSError, ValueError):
        return None
    fin = [e for e in st.get("lead_events", []) if e.get("kind") == "finished"]
    if not st.get("finished_at") and not fin:
        return None
    if not run_finished(st, orch_dir) or (not force and any(not e.get("read") for e in fin) and lead_on(st)):
        return None
    day = time.strftime("%Y-%m-%d", time.localtime(st.get("finished_at") or state.stat().st_mtime))
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", (st.get("branch") or "run").split("/")[-1]).strip("-") or "run"
    base = orch_dir / DRAFTS_DIR
    dest, n = base / f"{day}-{slug}", 2
    while dest.exists():
        dest, n = base / f"{day}-{slug}-{n}", n + 1
    try:
        dest.mkdir(parents=True)
        (dest / "run.json").write_text(json.dumps({"branch": st.get("branch"), "title": st.get("title"),
                                                   "moved": now()}) + "\n")
        for f in sorted(orch_dir.iterdir()):
            if f.name not in RUN_KEEP:
                f.rename(dest / f.name)
    except OSError as e:
        print(f"WARN could not move the finished run to {dest} ({e}); it stays in .orchestrate/")
        return None
    return dest


def drafts_list(orch_dir=None):
    """The runs in .orchestrate/drafts/, newest first: [(folder, {branch, title, moved})]."""
    base = Path(orch_dir or ORCH) / DRAFTS_DIR
    out = []
    for d in base.iterdir() if base.is_dir() else []:
        if d.is_dir() and (d / "state.json").is_file():
            with contextlib.suppress(OSError, ValueError):
                out.append((d, json.loads((d / "run.json").read_text()) if (d / "run.json").is_file() else {}))
    return sorted(out, key=lambda x: (x[1].get("moved") or 0, x[0].name), reverse=True)


def draft_restore(name=None, orch_dir=None):
    """Bring a run back from drafts (the newest, or the named folder) so `orch fix`, `orch summary` ... work on it
    again. Refuses when .orchestrate/ already has a run. Returns the folder it came from."""
    orch_dir = Path(orch_dir or ORCH)
    if (orch_dir / "state.json").exists():
        die("there is a run in .orchestrate/ now: finish it (or move it) before bringing another one back")
    ds = drafts_list(orch_dir)
    if not ds:
        die("no runs in .orchestrate/drafts/")
    d = next((x for x, _ in ds if x.name == name), None) if name else ds[0][0]
    if d is None:
        die(f"no draft {name!r}: " + ", ".join(x.name for x, _ in ds))
    if (orch_dir / "plan.md").exists():
        die(".orchestrate/plan.md is a new plan: bringing back an old run would replace it. Move it first.")
    for f in sorted(d.iterdir()):
        if f.name != "run.json":
            f.rename(orch_dir / f.name)
    with contextlib.suppress(OSError):
        (d / "run.json").unlink()
        d.rmdir()
    return d


def cmd_drafts(args):
    """orch drafts [restore [<folder>]] -> the finished runs orch finish moved to .orchestrate/drafts/, or bring one
    back."""
    if args and args[0] == "restore":
        d = draft_restore(args[1] if len(args) > 1 else None)
        print(f"BROUGHT BACK the run from .orchestrate/drafts/{d.name}: `orch fix`, `orch summary` ... work on it again;"
              f" the next `orch finish` moves it back")
        return
    ds = drafts_list()
    if not ds:
        print("no finished runs in .orchestrate/drafts/ yet (`orch finish` moves each run there)")
        return
    for d, info in ds:
        print(f"{d.name}  {info.get('title') or info.get('branch') or ''}  (.orchestrate/drafts/{d.name}/plan.md)")
    print("`orch drafts restore <folder>` brings one back (for `orch fix`)")


DRAFT_READ = {"status", "manual", "report", "story", "tokens", "changes", "summary", "sentinel"}


def use_draft_for(cmd):
    """After `orch finish` moved the run to drafts: `orch finish` again brings it back (and moves it back after);
    commands that only read the run (status, manual, report ...) read the newest draft in place."""
    global ORCH, STATE
    if STATE.exists() or (ORCH / "plan.md").exists():
        return
    ds = drafts_list()
    if not ds:
        return
    if cmd == "finish":
        d = draft_restore()
        print(f"BROUGHT BACK the finished run from .orchestrate/drafts/{d.name}")
    elif cmd in DRAFT_READ:
        ORCH, STATE = ds[0][0], ds[0][0] / "state.json"


def archive_finished_plan():
    """`orch lead plan`: when plan.md is still the finished run's plan, move it to .orchestrate/archive/ so the lead
    writes the new plan in plan.md. Without this a lead kept the old plan and wrote the new one under another name,
    which orch never read (the run was never tracked, and the board kept showing the old run). Returns the note."""
    root = onboard_root()
    if root is None:
        return ""
    orch_dir = root / ".orchestrate"
    found = finished_plan(orch_dir)
    if not found:
        return ""
    plan, st = found
    d = run_to_drafts(orch_dir, force=True)   # `orch finish` ran: the whole run goes to drafts (6.52.2)
    if d:
        return (f"MOVED the finished run ({st.get('title') or st.get('branch')}) to .orchestrate/drafts/{d.name}/\n"
                f"Write the new plan in .orchestrate/plan.md. Never use another file name: orch reads only plan.md.\n\n")
    day = time.strftime("%Y-%m-%d", time.localtime((orch_dir / "state.json").stat().st_mtime))
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", (st.get("branch") or "run").split("/")[-1]).strip("-") or "run"
    arch = orch_dir / "archive"
    try:
        arch.mkdir(exist_ok=True)
        dest, n = arch / f"{day}-{slug}-plan.md", 2
        while dest.exists():
            dest, n = arch / f"{day}-{slug}-plan-{n}.md", n + 1
        plan.rename(dest)
    except OSError as e:
        return f"WARN could not move the finished run's plan.md to .orchestrate/archive/ ({e})\n\n"
    return (f"ARCHIVED the finished run's plan ({st.get('title') or st.get('branch')}): .orchestrate/plan.md -> "
            f".orchestrate/archive/{dest.name}\n"
            f"Write the new plan in .orchestrate/plan.md. Never use another file name: orch reads only plan.md.\n\n")


def run_notices(st):
    """Plain-words notes for the views and `orch status` when what they show is not a run that is going now:
    the last run finished long ago, or a plan was written that orch will not read. Never fails."""
    try:
        try:
            state_t = STATE.stat().st_mtime
        except OSError:
            state_t = 0
        out = []
        if st is not None:
            if not run_finished(st):
                return out                      # a run is going (or stopped half way): nothing to add
            out.append({"kind": "old_run", "text": (
                f"This is the last run ({st.get('title') or st.get('branch')}): all its milestones landed "
                f"{_ago(now() - state_t)} ago. No run is going now. For a new run, put the plan in "
                f".orchestrate/plan.md and run `orch sync`.")})
            try:
                if (ORCH / "plan.md").stat().st_mtime > state_t:
                    out.append({"kind": "plan_unsynced", "text": (
                        ".orchestrate/plan.md was changed after this run. Run `orch sync` to load it.")})
            except OSError:
                pass
        others = other_plan_files(state_t)
        if others:
            out.append({"kind": "other_plan", "text": (
                f"{', '.join('.orchestrate/' + o for o in others[:3])} "
                f"{'is' if len(others) == 1 else 'are'} not used: orch only reads .orchestrate/plan.md. "
                f"Rename or copy it to plan.md, then run `orch sync`.")})
        return out
    except Exception:
        return []


def view_model(st=None, recent=40):
    """The run in one stable shape ("view": 1). Adding fields is fine; renaming one needs "view": 2. In a workspace of
    several repos (6.54.0): every repo of its `Repos:` line in one, each milestone with its "repo"."""
    if st is None:
        w = board_workspace()
        if w:
            return ws_view_model(*w, recent=recent)
    return repo_view_model(st, recent)


def repo_view_model(st=None, recent=40):
    """view_model of the run in ROOT only."""
    if st is None:
        try:
            st = json.loads(STATE.read_text())
        except (OSError, ValueError):
            ds = []
            with contextlib.suppress(Exception):
                ds = drafts_list()
            return {"view": VIEW_SCHEMA, "empty": True, "repo": ROOT.name,
                    "text": ("No run is going: the lead writes the next plan, then `orch sync` / `orch start`. The last "
                             f"run ({ds[0][1].get('title') or ds[0][1].get('branch') or ds[0][0].name}) is in "
                             f".orchestrate/drafts/{ds[0][0].name}/ (`orch drafts`)." if ds else
                             "No run in this repo yet: the lead writes the plan, then `orch sync` / `orch start`."),
                    "skills": _safe_skills_view(None),
                    "notices": run_notices(None)}
    tasks, t_now = st.get("tasks", {}), now()
    ms, by_model = [], {}
    try:
        tacct = token_account(st, live=True)
    except Exception:
        tacct = {"tasks": [], "lead": None, "total": 0, "partial": False}
    trow = {r["task"]: r for r in tacct["tasks"]}
    for tid in st.get("order", []):
        t = tasks.get(tid) or {}
        w = t.get("wait") or {}
        atts = [a for a in t.get("attempts", []) if isinstance(a, dict)]
        cur = max(0, t_now - w.get("started", w.get("since", t_now))) if w and t.get("status") in ACTIVE else 0
        for a in atts:
            if a.get("usage") and a.get("model"):
                by_model.setdefault(a["model"], []).append(a["usage"])
        open_ev = [e for e in st.get("lead_events", []) if e.get("task") == tid and e["kind"] in LEAD_BLOCKING
                   and event_open(st, e)]
        by_agent = {}                          # each agent's time and jobs on this milestone (the board's details)
        for a in atts + ([{"agent": w.get("agent"), "kind": w.get("kind"), "secs": cur}] if cur else []):
            if a.get("agent"):
                b = by_agent.setdefault(a["agent"], {"secs": 0, "jobs": 0, "review": False})
                b["secs"] += int(a.get("secs") or 0)
                b["jobs"] += 1
                b["review"] = b["review"] or a.get("kind") == "reviewer"
        ms.append({
            "id": tid, "title": t.get("title", tid), "plain": t.get("plain") or "",
            "desc": (t.get("plain") or t.get("title") or tid).strip(),
            "status": t.get("status", "pending"), "group": VIEW_GROUPS.get(t.get("status"), "waiting"),
            "word": VIEW_WORDS.get(t.get("status"), t.get("status")),
            "deps": list(t.get("deps", [])), "worker": t.get("worker"), "tier": t.get("min_tier") or t.get("tier"),
            "role": t.get("role") or "", "attempt": t.get("attempt", 0), "fix": t.get("fix", 0),
            "review_round": t.get("review_round", 0), "reason": t.get("reason") or "",
            "question": (open_ev[-1].get("text") or "") if open_ev else "",
            "door": t.get("door"), "door_why": t.get("door_why"),
            "estimate_s": t.get("estimate_s"), "started": (w.get("started") or w.get("since")) if cur else None,
            "spent_s": int(sum(a.get("secs", 0) for a in atts) + cur),
            "usage": _usage_sum([a.get("usage") for a in atts if a.get("usage")]),
            "tokens": _tok_view(trow.get(tid)),
            "attempts": [{"kind": a.get("kind"), "agent": a.get("agent"), "model": a.get("model"),
                          "tier": a.get("tier"), "secs": a.get("secs"), "outcome": a.get("outcome")}
                         for a in atts[-12:]],
            "files": t.get("files", [])[:20], "by_agent": by_agent,
            "ext": [f"{e['repo']}:{e['id']}" for e in t.get("ext_deps") or []],
        })
    agents = []
    if st.get("lead"):
        ld = st["lead"]
        ev_open = [e for e in st.get("lead_events", []) if event_open(st, e)]
        agents.append({"name": ld["name"], "role": "lead", "kind": ld.get("kind"), "model": ld.get("model"),
                       "tier": ld.get("tier"), "task": None,
                       "state": (f"{len(unread_events(st))} event(s) to read" if unread_events(st) else
                                 f"waiting ({len(ev_open)} open)" if ev_open else "waiting")})
    for n, w in st.get("workers", {}).items():
        cd = max(0, w.get("cooldown_until", 0) - t_now)
        state = ("off" if w.get("off") else "stopping" if w.get("stopping") else
                 "compacting" if w.get("compacting") and not w.get("task") else
                 (VIEW_WORDS.get(tasks.get(w["task"], {}).get("status"), "working") if w.get("task") else
                  f"benched {cd // 60}m" if cd else "free"))
        agents.append({"name": n, "role": "coder", "kind": w.get("kind"), "model": w.get("model"),
                       "tier": w.get("tier"), "task": w.get("task"), "state": state})
    if st.get("reviewer"):
        ri = st.get("reviewer_info") or {}
        busy = st.get("reviewer_busy")
        agents.append({"name": st["reviewer"], "role": "reviewer", "kind": ri.get("kind"), "model": ri.get("model"),
                       "tier": ri.get("tier"), "task": busy, "state": "reviewing" if busy else
                       "compacting" if ri.get("compacting") else "free"})
    try:
        steps = agent_steps(st)
    except Exception:                              # a broken plan or registry never stops the board
        steps = {}
    labels = pane_label_map(st)
    for a in agents:
        a["pane"], a["label"] = agent_info(st, a["name"]).get("pane"), labels.get(a["name"])   # the board's details
        sp = steps.get(a["name"])
        if sp and sp["task"] == a.get("task"):
            a["step_role"], a["skills"], a["profile"] = sp["role"], sp["skills"], sp.get("profile")
    try:
        atok = agent_tokens(st)
    except Exception:
        atok = []
    groups = [m["group"] for m in ms]
    run = st.get("run") or {}
    return {
        "view": VIEW_SCHEMA, "repo": ROOT.name, "title": st.get("title") or st.get("branch"),
        "branch": st.get("branch"), "base": st.get("base"), "mode": st.get("mode") or "full",
        "orch_mode": st.get("orch_mode") or "panes", "updated": t_now,
        "manager": {"running": driver_alive(), "beat": run.get("beat"),
                    "applies": (st.get("orch_mode") or "panes") != "subagent"},   # subagent mode has no event manager
        "counts": {"total": len([g for g in groups if g != "skipped"]), "landed": groups.count("landed"),
                   "needs_you": groups.count("needs_you"),
                   "active": len([g for g in groups if g in ("building", "checking", "review", "landing")]),
                   "waiting": groups.count("waiting")},
        "time": {"driven_s": int(run.get("driven_s", 0)), "estimate_s": st.get("estimate_s")},
        "tokens": {"total": tacct["total"], "partial": tacct["partial"],
                   "lead": None if not tacct["lead"] else
                   {"na": tacct["lead"]["na"]} if "na" in tacct["lead"] else
                   {"total": tacct["lead"]["in"] + tacct["lead"]["out"], "in": tacct["lead"]["in"],
                    "cached": tacct["lead"]["cached"], "out": tacct["lead"]["out"]}},
        "usage": {"total": _usage_sum([u for v in by_model.values() for u in v]),
                  "by_model": {k: _usage_sum(v) for k, v in by_model.items()}},
        "milestones": ms, "agents": agents, "agent_tokens": atok, "skills": _safe_skills_view(st),
        "lead": ({"name": st["lead"]["name"], "unread": len(unread_events(st)),
                  "open": len([e for e in st.get("lead_events", []) if event_open(st, e)])} if st.get("lead") else None),
        "recent": view_events(recent)[::-1],
        "all_done": bool(ms) and all(m["status"] in ("merged", "skipped") for m in ms),
        "notices": run_notices(st),
    }


# ---- one board for a workspace of several repos (6.54.0). Each repo of a workspace is its own run, so its board
# showed only that repo, and a repo whose run wasn't made showed "No run". Now `orch board` / `orch view` in any repo
# of the workspace, or in the workspace folder, shows every repo named on the plan's `Repos:` line (never another).
def board_workspace():
    """(workspace folder, {repo: path}) when the run in ROOT belongs to a workspace of several repos, else None."""
    if ROOT is None or ORCH is None:
        return None
    here = ROOT.resolve()
    if (ORCH / "workspace.json").is_file():
        repos = workspace_repos(here)
        return (here, repos) if repos else None
    st, cands = None, []
    with contextlib.suppress(OSError, ValueError):
        st = json.loads(STATE.read_text())
    if isinstance(st, dict) and st.get("workspace"):
        cands.append(Path(st["workspace"]))
    elif isinstance(st, dict) and st.get("tasks"):
        return None                       # a run of its own, not the workspace's
    with contextlib.suppress(OSError):
        m = re.search(r"^Workspace:\s*(\S.*?)\s*$", (ORCH / "plan.md").read_text(), re.M)
        if m:
            cands.append(Path(m.group(1)))
    cands += list(here.parents)[:3]       # a repo of the workspace with no run (yet): the folder above lists it
    for ws in cands:
        repos = workspace_repos(ws)
        if repos and any(Path(p).resolve() == here for p in repos.values()):
            return Path(ws).resolve(), repos
    return None


_VIEW_LOCK = threading.RLock()     # `orch view` serves from threads: one reads another repo's run at a time


@contextlib.contextmanager
def in_repo(path, ws=None):
    """Read the run of another repo (ROOT, ORCH, STATE point there inside the block). With ws: a run of that workspace
    that `orch finish` moved to drafts is read from there."""
    global ROOT, ORCH, STATE, BG_DIR
    _VIEW_LOCK.acquire()
    old = ROOT, ORCH, STATE, BG_DIR
    ROOT = Path(path)
    ORCH, STATE, BG_DIR = ROOT / ".orchestrate", ROOT / ".orchestrate" / "state.json", ROOT / ".orchestrate" / "bg"
    try:
        if ws is not None and not STATE.exists():
            for d, _ in drafts_list():
                with contextlib.suppress(OSError):
                    if f"Workspace: {ws}" in (d / "plan.md").read_text():
                        ORCH, STATE = d, d / "state.json"
                        break
        yield
    finally:
        ROOT, ORCH, STATE, BG_DIR = old
        _VIEW_LOCK.release()


def ws_task_root(tid):
    """The repo folder a milestone of this workspace belongs to (None outside a workspace)."""
    w = board_workspace()
    if not w:
        return None
    with contextlib.suppress(OSError, ValueError, AttributeError):
        name = json.loads((w[0] / ".orchestrate" / "workspace.json").read_text())["tasks"].get(tid)
        return w[1].get(name)
    return None


def ws_view_model(ws, repos, recent=40):
    """view_model of a whole workspace: each repo's run, read in place, put together."""
    try:
        planned = set((json.loads((ws / ".orchestrate" / "workspace.json").read_text()).get("tasks") or {}).values())
    except (OSError, ValueError, AttributeError):
        planned = set()
    here = ROOT.resolve()
    parts, rows = [], []
    for name, path in repos.items():
        with in_repo(path, ws):
            vm = repo_view_model(None, recent)
        mine = Path(path).resolve() == here
        row = {"name": name, "path": path, "here": mine}
        if not vm.get("empty"):
            c_ = vm["counts"]
            row.update(state="run", branch=vm.get("branch"), landed=c_["landed"], total=c_["total"],
                       needs_you=c_["needs_you"], all_done=vm.get("all_done"))
        elif name not in planned:
            row.update(state="no work", text="no work in this plan")
        else:
            row.update(state="no run", text="no run, though the plan gives it milestones: `orch sync` in the "
                                            "workspace folder says why")
        rows.append(row)
        parts.append((name, vm, mine))
    skills = next((vm for _, vm, mine in parts if mine), parts[0][1] if parts else {})
    sroot = next((r["path"] for r in rows if r["here"]), rows[0]["path"] if rows else str(ws))
    runs = [(n, vm) for n, vm, _ in parts if not vm.get("empty")]
    base = {"view": VIEW_SCHEMA, "repo": here.name, "workspace": str(ws), "repos": rows,
            "skills": skills.get("skills"), "skills_root": sroot}
    if not runs:
        return dict(base, empty=True, notices=[], text="No run in this workspace yet: the lead writes the plan "
                    f"in {ws}/.orchestrate/plan.md, then `orch sync` / `orch start` there.")
    ms, agents, atok, seen, seen_t, recent_ = [], [], [], set(), set(), []
    by_model, notices = {}, []
    lead_tok, tot = None, 0
    for name, vm in runs:
        for m in vm["milestones"]:
            ms.append(dict(m, repo=name, deps=list(m["deps"]) + [e.split(":", 1)[-1] for e in m.get("ext") or []]))
        for a in vm["agents"]:
            if a["name"] not in seen:
                seen.add(a["name"])
                agents.append(dict(a, repo=None if a["role"] == "lead" else name))
        for r in vm.get("agent_tokens") or []:
            if r["name"] not in seen_t:
                seen_t.add(r["name"])
                atok.append(r)
        ld = (vm.get("tokens") or {}).get("lead") or {}
        tot += (vm.get("tokens") or {}).get("total") or 0
        if ld.get("total"):
            tot -= ld["total"] if lead_tok else 0
            lead_tok = lead_tok or vm["tokens"]["lead"]
        for k, v in ((vm.get("usage") or {}).get("by_model") or {}).items():
            by_model.setdefault(k, []).append(v)
        recent_ += [dict(e, repo=name) for e in vm.get("recent") or []]
        notices += [dict(n, text=f"{name}: {n['text']}") for n in vm.get("notices") or []]
    ms.sort(key=lambda m: (int(m["id"][1:]) if re.fullmatch(r"M\d+", m["id"]) else 1 << 30, m["id"]))
    vms = [vm for _, vm in runs]
    keys = ("total", "landed", "needs_you", "active", "waiting")
    branches = list(dict.fromkeys(vm.get("branch") for vm in vms if vm.get("branch")))
    est = [vm["time"].get("estimate_s") for vm in vms if vm["time"].get("estimate_s")]
    leads = [vm["lead"] for vm in vms if vm.get("lead")]
    return dict(
        base, title=vms[0].get("title"), branch=", ".join(branches) or None, base=vms[0].get("base"),
        mode=vms[0].get("mode"), orch_mode=vms[0].get("orch_mode"), updated=now(),
        manager={"running": any(vm["manager"]["running"] for vm in vms),
                 "beat": max([vm["manager"].get("beat") or 0 for vm in vms]) or None,
                 "applies": any(vm["manager"]["applies"] for vm in vms)},
        counts={k: sum(vm["counts"][k] for vm in vms) for k in keys},
        time={"driven_s": max(vm["time"]["driven_s"] for vm in vms), "estimate_s": max(est) if est else None},
        tokens={"total": tot, "partial": any(vm["tokens"]["partial"] for vm in vms), "lead": lead_tok},
        usage={"total": _usage_sum([u for vm in vms for u in [(vm.get("usage") or {}).get("total")] if u]),
               "by_model": {k: _usage_sum(v) for k, v in by_model.items()}},
        milestones=ms, agents=agents, agent_tokens=atok,
        lead=({"name": leads[0]["name"], "unread": sum(x["unread"] for x in leads),
               "open": sum(x["open"] for x in leads)} if leads else None),
        recent=sorted(recent_, key=lambda e: e.get("ts") or 0, reverse=True)[:recent],
        all_done=all(vm.get("all_done") for vm in vms) and not any(r["state"] == "no run" for r in rows),
        notices=notices)


def view_info():
    """The running `orch view` of this repo ({pid, port, url, ...}), or None."""
    try:
        v = json.loads((ORCH / "view.json").read_text())
        os.kill(int(v["pid"]), 0)
        return v
    except (OSError, ValueError, KeyError, TypeError):
        return None


def view_url(tid=None):
    v = view_info()
    return (v["url"] + (f"#{tid}" if tid else "")) if v else None


def _lan_ip():
    with contextlib.suppress(OSError):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))          # no packet is sent: this only picks the outgoing address
            return s.getsockname()[0]
        finally:
            s.close()
    return None


def _view_snapshot_key():
    k = []
    w = board_workspace()
    for d in [Path(p) / ".orchestrate" for p in w[1].values()] if w else [ORCH]:   # a workspace: every repo's run
        for f in ("state.json", "events.jsonl"):
            with contextlib.suppress(OSError):
                s = (d / f).stat()
                k.append((s.st_mtime_ns, s.st_size))
    return tuple(k)


def serve_view(port, lan, token, opened):
    """The `orch view` web server (Python's own library). Read-only: GET only, never writes the run."""
    import http.server
    import urllib.parse
    page = asset("view/index.html")
    if not page:
        die("view/index.html not found next to orch or in the install — reinstall herdr-orchestra")

    class H(http.server.BaseHTTPRequestHandler):
        server_version = "orch-view"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            b = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            if not lan and host not in ("127.0.0.1", "localhost", "::1"):
                # another web page can't reach this one through a name it controls (DNS rebinding)
                return self._send(403, "orch view: open it as http://127.0.0.1:<port>/\n", "text/plain; charset=utf-8")
            if token and q.get("t", [""])[0] != token:
                return self._send(403, "orch view: this page needs the link with its token (printed by `orch view "
                                       "--lan`).\n", "text/plain; charset=utf-8")
            if u.path in ("/", "/index.html"):
                return self._send(200, page.read_text(), "text/html; charset=utf-8")
            if u.path == "/api/state":
                with _VIEW_LOCK:
                    vm_ = view_model()
                return self._send(200, json.dumps(vm_), "application/json")
            if u.path in ("/api/changes", "/api/diff"):     # read-only git; a file must be one the milestone changed
                tid = q.get("m", [""])[0]
                try:
                    with _VIEW_LOCK:
                        rp = ws_task_root(tid)                # a workspace: the milestone's own repo
                        with (in_repo(rp) if rp else contextlib.nullcontext()):
                            st = _board_state()
                            known = tid in st.get("tasks", {})
                            path = q.get("f", [""])[0]
                            if known and u.path == "/api/changes":
                                ch_ = milestone_changes(st, tid)
                            elif known:
                                lines, err = file_diff(st, tid, path)
                    if not known:
                        return self._send(404, json.dumps({"error": f"no milestone {tid!r} in this run"}),
                                          "application/json")
                    if u.path == "/api/changes":
                        return self._send(200, json.dumps(ch_), "application/json")
                    cut = len(lines) > CHANGES_MAX_DIFF
                    return self._send(200, json.dumps({"id": tid, "path": path, "lines": lines[:CHANGES_MAX_DIFF],
                                                       "cut": cut, "total": len(lines), "error": err}),
                                      "application/json")
                except Exception as e:  # noqa: BLE001 - the page shows it; the server keeps serving
                    return self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}), "application/json")
            if u.path == "/api/history":
                with _VIEW_LOCK:
                    evs = view_events()
                return self._send(200, json.dumps({"events": evs}), "application/json")
            if u.path == "/api/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                last, beat, running = None, time.time(), False
                try:
                    while True:
                        with _VIEW_LOCK:
                            k = _view_snapshot_key()
                        if k != last or running and time.time() - beat > 10:     # live tokens: again every 10s
                            last = k
                            with _VIEW_LOCK:
                                vm_ = view_model()
                            running = any(r.get("task") for r in vm_.get("agent_tokens") or [])
                            self.wfile.write(f"event: state\ndata: {json.dumps(vm_)}\n\n".encode())
                            self.wfile.flush()
                            beat = time.time()
                        elif time.time() - beat > 15:
                            self.wfile.write(b": keep-alive\n\n")
                            self.wfile.flush()
                            beat = time.time()
                        time.sleep(0.5)
                except (OSError, ValueError):
                    return
            return self._send(404, "not found\n", "text/plain")

    class S(http.server.ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    host = "0.0.0.0" if lan else "127.0.0.1"
    srv = None
    for p in ([port] if port else [*range(VIEW_PORT, VIEW_PORT + 20), 0]):
        try:
            srv = S((host, p), H)
            break
        except OSError:
            if port:
                die(f"port {port} is in use — try `orch view --port <another>` (or leave --port out)")
    real = srv.server_address[1]
    q = f"?t={token}" if token else ""
    url = f"http://127.0.0.1:{real}/{q}"
    info = {"pid": os.getpid(), "port": real, "url": url, "lan": bool(lan), "started": now()}
    if lan:
        info["lan_url"] = f"http://{_lan_ip() or '<this-computer-ip>'}:{real}/{q}"
    tmp = ORCH / "view.json.tmp"
    tmp.write_text(json.dumps(info))
    tmp.replace(ORCH / "view.json")
    print(f"orch view: {url}   (Ctrl-C to stop)")
    if lan:
        print(f"  from your phone (same Wi-Fi): {info['lan_url']}\n  anyone with this link and on your network can "
              f"see the run (not change it). Stop with Ctrl-C when done.")
    else:
        print(f"  over SSH: ssh -L {real}:127.0.0.1:{real} <this-computer>, then open the link on your own computer")
    sys.stdout.flush()
    if opened and os.environ.get("ORCH_VIEW_NO_OPEN") != "1" and (os.environ.get("DISPLAY") or
                                                                  os.environ.get("WAYLAND_DISPLAY") or sys.platform == "darwin"):
        import webbrowser
        with contextlib.suppress(Exception):
            webbrowser.open(url)

    def bye(*_):
        raise KeyboardInterrupt
    with contextlib.suppress(ValueError, OSError):
        signal.signal(signal.SIGTERM, bye)
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        with contextlib.suppress(OSError):
            v = json.loads((ORCH / "view.json").read_text())
            if v.get("pid") == os.getpid():
                (ORCH / "view.json").unlink()
        srv.server_close()


VIEW_PLUGIN_ID = "herdr-orchestra.board"
SIDEBAR_CONFIG = """# Add to herdr's config (~/.config/herdr/config.toml), then reload config in herdr.
# orch already renames each agent in herdr's normal sidebar during a run (e.g. "codex-1 · M2 building").
# These rows add one more line per agent (what its milestone is) and a run line on the Space:
[ui.sidebar.agents]
rows = [
  ["state_icon", "agent"],
  [{ token = "$orch_desc", dim = true }],
  ["workspace", "tab"],
]

[ui.sidebar.spaces]
rows = [
  ["state_icon", "workspace"],
  ["branch", "git_status"],
  [{ token = "$orch", fg = "#e5a93b", rules = [{ contains = "needs you", fg = "#e5675b", bold = true }] }],
]

# Optional: open the run board as a popup with one key (after `orch view plugin link`):
[[keys.command]]
key = "prefix+a"
type = "plugin_action"
command = "herdr-orchestra.board.open"
description = "orch run board"
"""


BOARD_KEY_BLOCK = ('[[keys.command]]\nkey = "{key}"\ntype = "plugin_action"\n'
                   'command = "herdr-orchestra.board.open"\ndescription = "orch run board"\n')


HERDR_DEFAULT_KEYS = {f"prefix+{c}" for c in "bcefghjklnopqrsvwxyz"}   # herdr 0.9.5's own prefix keys


def herdr_config_path():
    """herdr's config.toml, found the way herdr finds it on Linux and macOS ($XDG_CONFIG_HOME, else ~/.config)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "herdr" / "config.toml"


def board_key_add(key="prefix+a"):
    """`orch view plugin key [<key>]`: put the board key in herdr's config.toml (once) and make herdr reload it.
    `orch view plugin link` alone gives no key: herdr reads keys only from its config, so prefix+a did nothing."""
    if not re.fullmatch(r"[A-Za-z0-9+_-]+", key):
        die(f"not a herdr key: {key!r} (for example prefix+a or prefix+o)")
    cfg = herdr_config_path()
    text = cfg.read_text() if cfg.is_file() else ""
    m = re.search(r'(?ms)^\[\[keys\.command\]\][^\[]*?command\s*=\s*"herdr-orchestra\.board\.open"', text)
    if m:
        km = re.search(r'(?m)^key\s*=\s*"([^"]*)"', m.group(0))
        print(f"the board key is already in {cfg} ({km.group(1) if km else 'no key line'}); nothing added")
    else:
        if re.search(rf'(?m)^\s*\w+\s*=\s*"{re.escape(key)}"', text):
            die(f"{key} is already used in {cfg}, and herdr would keep that one. Pick a free key, for example "
                f"`orch view plugin key prefix+i` (`prefix+?` in herdr shows every key in use)")
        if key.lower() in HERDR_DEFAULT_KEYS:
            print(f"WARN herdr uses {key} by default; unless your config moved that action, herdr keeps its own and "
                  f"ignores this one. Free in herdr's defaults: prefix+a, prefix+d, prefix+i, prefix+m, prefix+u")
        cfg.parent.mkdir(parents=True, exist_ok=True)
        with open(cfg, "a") as f:
            f.write(("\n" if text and not text.endswith("\n") else "") + ("\n" if text else "")
                    + BOARD_KEY_BLOCK.format(key=key))
        print(f"added the board key {key} to {cfg}")
    r = subprocess.run([HERDR, "server", "reload-config"], text=True, capture_output=True)
    if r.returncode == 0:
        print("herdr reloaded its config: press your herdr prefix (default ctrl+b), let go, then the key's letter")
    else:
        print(f"herdr did not reload its config ({(r.stdout + r.stderr).strip() or 'no answer'}): restart herdr, "
              f"or run `herdr server reload-config` inside herdr")


def board_plugin_dir():
    """The board plugin folder to give herdr: `current/view/herdr-plugin` for an install, the checkout's folder for a
    checkout. Herdr stores the real folder behind a link (it resolves `current` to the version folder), so a link
    follows updates only because every install re-links it (`orch view plugin refresh`, run by install.sh)."""
    cur = share_dir() / "current" / "view" / "herdr-plugin"
    try:
        installed = Path(__file__).resolve().parent.parent.parent == share_dir().resolve()
    except OSError:
        installed = False
    return cur if installed and cur.is_dir() else asset("view/herdr-plugin")


APP_MOD_NAME = "orch-board"


def herdr_app_mods_dir():
    """The Herdr desktop app's mods folder ($XDG_CONFIG_HOME or ~/.config, then herdr-app/mods)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "herdr-app" / "mods"


def app_mod_install(quiet=False):
    """Copy the board mod into the desktop app's mods folder (the app reloads a saved mod by itself). A copy, not a
    link: every install refreshes it (`orch view plugin refresh`), so updates reach the app too."""
    src = asset(f"view/herdr-app-mod/{APP_MOD_NAME}")
    if not src:
        die(f"view/herdr-app-mod/{APP_MOD_NAME} not found next to orch or in the install")
    dest = herdr_app_mods_dir() / APP_MOD_NAME
    dest.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_file():
            shutil.copyfile(f, dest / f.name)
    if not quiet:
        print(f"installed the orch board mod for the Herdr desktop app: {dest}\n"
              f"In the app: Ctrl+Shift+P (Cmd+Shift+P on macOS) -> \"orch: run board\". It opens the board for the "
              f"folder of the terminal you were in; q or the x closes it.\n"
              f"For a key, add to ~/.config/herdr-app/keys.json under \"global\": "
              f"\"ctrl-shift-b\": \"mod.open:{APP_MOD_NAME}\" (Ctrl+Shift+P shows whether a key is free).\n"
              f"Undo with `orch view app unlink`.")
    return dest


def board_plugin_linked():
    """True when the board plugin was linked: by this version (remembered in settings) or by an older one, which
    left no note, so herdr's own plugin list is asked too."""
    if settings_load().get("board_plugin_linked"):
        return True
    try:
        r = subprocess.run([HERDR, "plugin", "list"], text=True, capture_output=True, timeout=HERDR_TIMEOUT_S,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and VIEW_PLUGIN_ID in r.stdout


def board_plugin_link(d):
    """Link the board plugin folder `d` in herdr. Unlinks first, so a link to another folder (an older version's)
    is replaced instead of refused as a duplicate id."""
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run([HERDR, "plugin", "unlink", VIEW_PLUGIN_ID], text=True, capture_output=True,
                       timeout=HERDR_TIMEOUT_S, stdin=subprocess.DEVNULL)
    try:
        r = subprocess.run([HERDR, "plugin", "link", str(d)], text=True, capture_output=True,
                           timeout=HERDR_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess([HERDR], 1, "", f"herdr did not answer ({e})")
    if r.returncode == 0:
        st = settings_load()
        st["board_plugin_linked"] = True
        settings_save(st)
    return r


def cmd_view(args):
    """orch view [--lan] [--port N] [--no-open] [--bg] -> the run as a live picture in your browser (view only).
    orch view stop | status | herdr-config | plugin link|key|unlink|refresh | app link|unlink"""
    sub = args[0] if args and not args[0].startswith("-") else None
    if sub == "status":
        v = view_info()
        print(f"orch view is running: {v['url']}" + (f"  (phone: {v['lan_url']})" if v.get("lan_url") else "")
              if v else "orch view is not running. Start it with `orch view` (or `orch view --bg`).")
        return
    if sub == "stop":
        v = view_info()
        if not v:
            print("orch view is not running.")
            return
        os.kill(int(v["pid"]), signal.SIGTERM)
        for _ in range(30):
            if not view_info():
                break
            time.sleep(0.1)
        print(f"stopped orch view ({v['url']})")
        return
    if sub == "herdr-config":
        print(SIDEBAR_CONFIG, end="")
        return
    if sub == "app":
        act = args[1] if len(args) > 1 else ""
        if act == "link":
            app_mod_install()
            return
        if act == "unlink":
            dest = herdr_app_mods_dir() / APP_MOD_NAME
            if dest.is_dir():
                shutil.rmtree(dest)
                print(f"removed {dest}")
            else:
                print("the orch board mod is not installed in the Herdr desktop app")
            return
        die("usage: orch view app link|unlink   (the Herdr desktop app's board mod)")
    if sub == "plugin":
        act = args[1] if len(args) > 1 else ""
        d = board_plugin_dir()
        if act == "refresh":
            # run by install.sh after every install or update: a link made by an older version points at that
            # version's own folder, so herdr kept running the old popup. Quiet and never fails the install.
            if d and board_plugin_linked():
                r = board_plugin_link(d)
                print(f"board popup plugin re-linked to {d}" if r.returncode == 0
                      else f"WARN could not re-link the board popup plugin: {(r.stdout + r.stderr).strip()} "
                           f"(run `orch view plugin link`)")
            if (herdr_app_mods_dir() / APP_MOD_NAME / "mod.json").is_file():     # the desktop app's board mod
                with contextlib.suppress(OSError, SystemExit):
                    print(f"desktop app board mod updated: {app_mod_install(quiet=True)}")
            return
        if act == "link":
            if not d:
                die("view/herdr-plugin not found next to orch or in the install")
            r = board_plugin_link(d)
            print((r.stdout + r.stderr).strip() or f"linked {d}")
            if r.returncode == 0:
                print("Linking adds the popup, not a key. Next, run `orch view plugin key`: it adds prefix+a to "
                      f"herdr's config ({herdr_config_path()}) and makes herdr reload it "
                      "(another key: `orch view plugin key prefix+i`). Or add these lines yourself, then run `herdr server reload-config` "
                      "(or restart herdr). prefix+a is free in herdr's defaults; `prefix+?` shows every key in use. "
                      "If the key is taken, herdr keeps its own and ignores this one.\n\n"
                      + BOARD_KEY_BLOCK.format(key="prefix+a") + "\n"
                      "Undo with `orch view plugin unlink`.")
            sys.exit(r.returncode)
        if act == "key":
            board_key_add(args[2] if len(args) > 2 else "prefix+a")
            return
        if act == "unlink":
            r = subprocess.run([HERDR, "plugin", "unlink", VIEW_PLUGIN_ID], text=True, capture_output=True)
            print((r.stdout + r.stderr).strip() or f"unlinked {VIEW_PLUGIN_ID}")
            st = settings_load()
            if st.pop("board_plugin_linked", None) is not None:
                settings_save(st)
            sys.exit(r.returncode)
        die("usage: orch view plugin link|key [<key>]|unlink|refresh   (herdr 0.7.4 or newer)")
    if sub:
        die(f"unknown `orch view {sub}` — use: orch view [--lan] [--port N] [--no-open] [--bg] | stop | status | "
            f"herdr-config | plugin link|key|unlink|refresh | app link|unlink")
    lan = "--lan" in args
    port = 0
    if "--port" in args:
        i = args.index("--port")
        try:
            port = int(args[i + 1])
        except (IndexError, ValueError):
            die("usage: orch view --port <number>")
    v = view_info()
    if v and not ("--lan" in args and not v.get("lan")):
        print(f"orch view is already running: {v['url']}" + (f"\n  from your phone: {v['lan_url']}"
                                                              if v.get("lan_url") else ""))
        return
    if v:
        die("orch view is already running without --lan: `orch view stop`, then `orch view --lan`")
    if "--bg" in args:
        rest = [a for a in args if a != "--bg"]
        log = ORCH / "view.log"
        with open(log, "w") as f:
            subprocess.Popen([sys.executable, os.path.abspath(__file__), "view", "--no-open", *rest], cwd=ROOT,
                             stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        for _ in range(50):
            v = view_info()
            if v:
                break
            time.sleep(0.1)
        if not v:
            die(f"orch view did not start — see {short(log)}")
        print(f"orch view: {v['url']}" + (f"\n  from your phone: {v['lan_url']}" if v.get("lan_url") else "")
              + "\n  stop it with `orch view stop`")
        return
    token = hashlib.sha256(os.urandom(32)).hexdigest()[:24] if lan else None
    serve_view(port, lan, token, "--no-open" not in args)


# ---- the event manager names each agent in herdr's sidebar (display only; herdr 0.6.3+, tokens 0.7.4+)
class SidebarNames:
    """Tells herdr, on a background thread, what each agent of the run is doing, so herdr's own sidebar says it:
    `codex-1 · M2 building`. Only changes are sent; nothing here can block or fail the event manager. Display only:
    herdr still finds agents by their real name. Off with ORCH_SIDEBAR=0."""
    TTL_MS = 3600000          # names fade out by themselves an hour after the last change (e.g. after a crash)
    REFRESH_S = 1200          # ...so a quiet name is sent again every 20 minutes

    def __init__(self):
        import queue
        import threading
        self.on = os.environ.get("ORCH_SIDEBAR", "1") != "0"
        self.sent, self.ws, self.panes, self.version, self.told, self.cleared = {}, None, {}, None, False, False
        self.q = queue.Queue()
        if self.on:
            threading.Thread(target=self._loop, daemon=True, name="orch-sidebar").start()
            atexit.register(self._final)

    def _final(self, wait_s=3):
        """The event manager is ending (stopped for the developer, done, Ctrl-C): send the last state it left."""
        if self.cleared:
            return
        with contextlib.suppress(Exception):
            self.update(json.loads(STATE.read_text()))
            end = time.time() + wait_s
            while self.q.unfinished_tasks and time.time() < end:
                time.sleep(0.05)

    def _herdr_version(self):
        try:
            r = subprocess.run([HERDR, "--version"], text=True, capture_output=True, timeout=HERDR_TIMEOUT_S)
            m = re.search(r"(\d+)\.(\d+)\.(\d+)", r.stdout + r.stderr)
            return tuple(int(x) for x in m.groups()) if m else None
        except (OSError, subprocess.TimeoutExpired):
            return None

    def _run(self, cmd):
        try:
            r = subprocess.run(cmd, text=True, capture_output=True, timeout=HERDR_TIMEOUT_S)
            ok = r.returncode == 0
            err = (r.stdout + r.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            ok, err = False, str(e)
        if not ok and not self.told:
            self.told = True
            with contextlib.suppress(Exception):
                log_line(f"sidebar names: herdr refused `{' '.join(cmd[1:4])}` ({err.splitlines()[-1] if err else 'no answer'})"
                         " — the run is not affected; agent names in herdr's sidebar may not show what they do")
        return ok

    def _pane(self, name, pane):
        if pane:
            return pane
        if name in self.panes:
            return self.panes[name]
        ok, data, _ = _herdr_json([HERDR, "agent", "get", name])
        pid = _find_key(data, "pane_id") if ok and data is not None else None
        if pid and not self.ws:
            self.ws = _find_key(data, "workspace_id")
        if pid:
            self.panes[name] = pid
        return pid

    def _loop(self):
        self.version = self._herdr_version()
        while True:
            job = self.q.get()
            with contextlib.suppress(Exception):
                if job[0] == "agent":
                    _, name, pane, disp, toks, clear = job
                    pid = self._pane(name, pane)
                    if not pid:
                        self.sent.pop(name, None)          # try again on the next change
                        continue
                    cmd = [HERDR, "pane", "report-metadata", pid, "--source", "orch"]
                    tokens_ok = self.version is None or self.version >= (0, 7, 4)
                    if clear:
                        cmd += ["--clear-display-agent"] + (sum((["--clear-token", k] for k in toks), [])
                                                            if tokens_ok else [])
                    else:
                        cmd += ["--display-agent", disp[:80]]
                        if tokens_ok:
                            for k, v in toks.items():
                                cmd += ["--token", f"{k}={v[:80]}"] if v else ["--clear-token", k]
                        cmd += ["--ttl-ms", str(self.TTL_MS)]
                    if not self._run(cmd):
                        self.panes.pop(name, None)
                elif job[0] == "space" and self.ws and (self.version is None or self.version >= (0, 7, 4)):
                    _, text = job
                    self._run([HERDR, "workspace", "report-metadata", self.ws, "--source", "orch"]
                              + (["--token", f"orch={text[:80]}", "--ttl-ms", str(self.TTL_MS)] if text
                                 else ["--clear-token", "orch"]))
            self.q.task_done()

    @staticmethod
    def labels(st):
        """{agent: (pane or None, display name, tokens)} for every agent of the run, and the Space line."""
        tasks, out = st.get("tasks", {}), {}

        def task_bits(tid):
            t = tasks.get(tid) or {}
            word = VIEW_WORDS.get(t.get("status"), t.get("status") or "")
            if t.get("status") == "coding" and t.get("attempt", 0) > 1:
                word += f" (try {t['attempt']})"
            if t.get("status") == "needs-fix" and t.get("fix"):
                word = f"fix round {t['fix']}"
            return word, {"orch_task": f"{tid} {t.get('title', '')}".strip(),
                          "orch_desc": (t.get("plain") or t.get("title") or "").strip()}
        for n, w in st.get("workers", {}).items():
            if w.get("off"):
                out[n] = (w.get("pane"), f"{n} · off", {"orch_task": "", "orch_desc": ""})
            elif w.get("task"):
                word, toks = task_bits(w["task"])
                out[n] = (w.get("pane"), f"{n} · {w['task']} {word}", toks)
            else:
                out[n] = (w.get("pane"), f"{n} · free", {"orch_task": "", "orch_desc": ""})
        if st.get("reviewer"):
            ri, busy = st.get("reviewer_info") or {}, st.get("reviewer_busy")
            if busy:
                _, toks = task_bits(busy)
                rr = (tasks.get(busy) or {}).get("review_round") or 1
                out[st["reviewer"]] = (ri.get("pane"), f"{st['reviewer']} · reviewing {busy} (round {rr})", toks)
            else:
                out[st["reviewer"]] = (ri.get("pane"), f"{st['reviewer']} · free", {"orch_task": "", "orch_desc": ""})
        if st.get("lead") and lead_on(st):
            ld = st["lead"]
            un = len(unread_events(st))
            out[ld["name"]] = (ld.get("pane"), f"{ld['name']} · " + (f"{un} event(s) to read" if un else "waiting"),
                               {"orch_task": "", "orch_desc": ""})
        groups = [VIEW_GROUPS.get(t.get("status"), "waiting") for t in tasks.values()]
        total = len([g for g in groups if g != "skipped"])
        need = groups.count("needs_you")
        space = f"orch: {groups.count('landed')}/{total} landed" + (f" · {need} needs you" if need else "")
        return out, space

    def update(self, st):
        if not self.on:
            return
        with contextlib.suppress(Exception):
            agents, space = self.labels(st)
            t = time.time()
            for n, (pane, disp, toks) in agents.items():
                key = (disp, tuple(sorted(toks.items())))
                old = self.sent.get(n)
                if old and old[0] == key and t - old[1] < self.REFRESH_S:
                    continue
                self.sent[n] = (key, t)
                self.q.put(("agent", n, pane, disp, toks, False))
            old = self.sent.get("\0space")
            if not old or old[0] != space or t - old[1] >= self.REFRESH_S:
                self.sent["\0space"] = (space, t)
                self.q.put(("space", space))

    def clear(self, st, wait_s=5):
        """Back to herdr's own names (end of the run). Waits a little for the queue, never long."""
        if not self.on:
            return
        self.cleared = True
        with contextlib.suppress(Exception):
            agents, _ = self.labels(st)
            for n, (pane, _, toks) in agents.items():
                self.q.put(("agent", n, pane, "", {"orch_task": "", "orch_desc": ""}, True))
            self.q.put(("space", ""))
            self.sent.clear()
            end = time.time() + wait_s
            while self.q.unfinished_tasks and time.time() < end:
                time.sleep(0.05)


def sidebar_clear_now(st):
    """`orch finish`: give every agent its own name back in herdr's sidebar (best effort, a few seconds at most)."""
    if os.environ.get("ORCH_SIDEBAR", "1") == "0" or run_mode(st) == "subagent":
        return
    SidebarNames().clear(st)


# ---- `orch board`: the run as text, for a herdr pane (or any terminal)
_C = {"g": "32", "b": "34", "t": "36", "p": "35", "r": "31", "a": "33", "d": "2", "B": "1"}
_GROUP_C = {"landed": "g", "building": "b", "checking": "t", "review": "p", "landing": "a", "needs_you": "r",
            "waiting": "d", "skipped": "d"}
_GROUP_ICON = {"landed": "✔", "building": "●", "checking": "●", "review": "●", "landing": "●", "needs_you": "■",
               "waiting": "○", "skipped": "-"}


# ---- what each milestone changed: `orch changes`, the board's changed-files screen and `orch view`. Only reads git:
# never the index, never a ref, never a file (GIT_OPTIONAL_LOCKS=0 stops even git's own index refresh), so looking
# can't disturb a coder or a merge. Every git call has a time limit, so a huge repo can't freeze the board.
CHANGES_MAX_FILES = 500          # files listed per milestone; the rest are counted
CHANGES_MAX_DIFF = 4000          # lines of one file's diff
CHANGES_MAX_READ = 2_000_000     # bytes read of a new file nobody added to git yet (to count its lines)
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _rgit(d, *args, timeout=15):
    """Read-only git in folder d: bytes out, None when it fails or takes too long."""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_PAGER="cat", LC_ALL="C", GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=off", "-c", "color.ui=never", *args], cwd=str(d), env=env,
                           capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _rsha(d, ref):
    out = _rgit(d, "rev-parse", "-q", "--verify", ref + "^{commit}")
    return out.decode().strip() if out else None


def landed_commit(st, tid):
    """The commit Mn landed as on the feature branch: recorded when it merged, else (runs from before 6.31) found by
    its `Milestone: Mn` line among the branch's own commits. None when it landed with no changes."""
    t = st["tasks"].get(tid) or {}
    if t.get("landed") and _rsha(ROOT, t["landed"]):
        return _rsha(ROOT, t["landed"])
    br = st.get("branch")
    if not br or not _rsha(ROOT, br):
        return None
    rng = [f"{st['base']}..{br}"] if st.get("base") and _rsha(ROOT, st["base"]) else [br, "-n", "200"]
    out = _rgit(ROOT, "log", "--format=%H", "-E", f"--grep=^Milestone: {re.escape(tid)}$", *rng)
    shas = out.decode().split() if out else []
    return shas[0] if shas else None


def note_landed(st, tid):
    """Remember the commit Mn just landed as (the main folder's HEAD, when that is Mn's commit)."""
    head = _rsha(ROOT, "HEAD")
    body = _rgit(ROOT, "log", "-1", "--format=%B", "HEAD") if head else None
    if body and re.search(rf"(?m)^Milestone: {re.escape(tid)}$", body.decode(errors="replace")):
        st["tasks"][tid]["landed"] = head


def changes_source(st, tid):
    """Where Mn's changes are right now, in one of four shapes:
    live   a coder works on it: its folder (unsaved files included) against where its work started
    saved  work kept between steps (waiting for review, a fix, a merge): the hidden ref against where it started
    landed merged: the one commit it landed as on the feature branch
    none   nothing to show yet, with why"""
    t = st["tasks"].get(tid)
    if t is None:
        return {"kind": "none", "why": f"no milestone {tid} in this run"}
    status = t.get("status", "pending")
    if status == "skipped":
        return {"kind": "none", "why": "skipped: it changes nothing"}
    if status == "merged":
        sha = landed_commit(st, tid)
        if not sha:
            return {"kind": "none", "why": "landed, with no file changes (or its commit is no longer on the branch)"}
        parent = _rsha(ROOT, sha + "^") or EMPTY_TREE
        return {"kind": "landed", "pairs": [(parent, sha)], "dir": str(ROOT), "commit": sha}
    shared = st.get("isolation") == "shared"
    d = t.get("dir") or (str(ROOT) if shared else None)
    owns = holds(st, tid) or (shared and status in ACTIVE and st.get("tree_task") in (None, tid))
    if owns and d and Path(d).is_dir():
        if shared:
            base = _rsha(d, "HEAD")
        else:
            base = (_rsha(d, "MERGE_HEAD")         # resolving a conflict: against the branch it merges in
                    or (_rgit(d, "merge-base", "HEAD", st["branch"]) or b"").decode().strip() or _rsha(d, "HEAD"))
        if base:
            others = [x for x, o in st["tasks"].items() if x != tid and o.get("status") in ACTIVE
                      and o.get("dir") == d] if shared else []
            return {"kind": "live", "dir": d, "base": base, "worker": t.get("worker"),
                    "shared_with": others}
    ref = work_ref(st, tid)
    if ref:
        sha = _rsha(ROOT, ref)
        if sha and shared and _rsha(ROOT, sha + "^2"):        # a stash: files git knew, plus the new ones (3rd parent)
            pairs = [(_rsha(ROOT, sha + "^1"), sha)]
            if _rsha(ROOT, sha + "^3"):
                pairs.append((EMPTY_TREE, _rsha(ROOT, sha + "^3")))
            return {"kind": "saved", "pairs": pairs, "dir": str(ROOT)}
        if sha:
            mb = (_rgit(ROOT, "merge-base", st["branch"], sha) or b"").decode().strip() or _rsha(ROOT, sha + "^")
            return {"kind": "saved", "pairs": [(mb or EMPTY_TREE, sha)], "dir": str(ROOT)}
    if status == "pending":
        return {"kind": "none", "why": "not started yet: no changes yet"}
    return {"kind": "none", "why": "no changes yet"}


def _parse_numstat(raw):
    """`git diff --numstat -z -M` -> [(path, old_path|None, add|None, del|None)] (None counts: a binary file)."""
    out, parts, i = [], raw.decode(errors="replace").split("\0"), 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if not rec:
            continue
        f = rec.split("\t", 2)
        if len(f) < 3:
            continue
        a, dl, path = f
        old = None
        if path == "" and i + 1 < len(parts):            # a rename: the old and the new name follow
            old, path = parts[i], parts[i + 1]
            i += 2
        out.append((path, old, None if a == "-" else int(a), None if dl == "-" else int(dl)))
    return out


def _parse_status(raw):
    """`git diff --name-status -z -M` -> {path: letter} (A added, M changed, D deleted, R renamed, T type)."""
    out, parts, i = {}, raw.decode(errors="replace").split("\0"), 0
    while i < len(parts):
        s = parts[i]
        i += 1
        if not s:
            continue
        if s[0] in "RC" and i + 1 < len(parts):
            out[parts[i + 1]] = s[0]
            i += 2
        elif i < len(parts):
            out[parts[i]] = s[0]
            i += 1
    return out


def _skip_path(p):
    return p.startswith((TASK_DIR + "/", ".orchestrate/")) or p in (TASK_DIR, ".orchestrate")


def _new_file_lines(path):
    """(lines, binary) of a file git does not know yet, reading at most CHANGES_MAX_READ bytes."""
    try:
        with open(path, "rb") as fh:
            b = fh.read(CHANGES_MAX_READ)
    except OSError:
        return 0, False
    if b"\0" in b[:8000]:
        return None, True
    return b.count(b"\n") + (1 if b and not b.endswith(b"\n") else 0), False


def milestone_files(src):
    """The files a changes_source() changed: (files, error). Each file: {path, old, status, add, del, untracked}."""
    files, seen = [], set()
    if src["kind"] == "none":
        return [], None
    if src["kind"] == "live":
        d, base = src["dir"], src["base"]
        pairs = [((base,), d)]
    else:
        d = src["dir"]
        pairs = [((a, b), d) for a, b in src["pairs"]]
    for revs, where in pairs:
        ns = _rgit(where, "diff", "--no-ext-diff", "--no-textconv", "-M", "-z", "--numstat", *revs, "--")
        st_ = _rgit(where, "diff", "--no-ext-diff", "--no-textconv", "-M", "-z", "--name-status", *revs, "--")
        if ns is None or st_ is None:
            return files, f"git could not compare {' and '.join(r[:12] for r in revs)} in {where}"
        letters = _parse_status(st_)
        for path, old, a, dl in _parse_numstat(ns):
            if _skip_path(path) or path in seen:
                continue
            seen.add(path)
            files.append({"path": path, "old": old, "status": letters.get(path, "M"), "add": a, "del": dl,
                          "untracked": False})
    if src["kind"] == "live":
        raw = _rgit(src["dir"], "ls-files", "-z", "--others", "--exclude-standard")
        for path in (raw or b"").decode(errors="replace").split("\0"):
            if not path or _skip_path(path) or path in seen:
                continue
            seen.add(path)
            n, binary = _new_file_lines(os.path.join(src["dir"], path)) if len(files) < CHANGES_MAX_FILES else (0, False)
            files.append({"path": path, "old": None, "status": "A", "add": n, "del": None if binary else 0,
                          "untracked": True})
    files.sort(key=lambda f: (os.path.dirname(f["path"]), os.path.basename(f["path"])))
    return files, None


def milestone_changes(st, tid):
    """Mn's changed files as one dict (the shape `orch changes --json` and `orch view` use)."""
    t = st["tasks"].get(tid) or {}
    src = changes_source(st, tid)
    files, err = milestone_files(src)
    more = max(0, len(files) - CHANGES_MAX_FILES)
    shown = files[:CHANGES_MAX_FILES]
    words = {"live": "live: what the coder has changed so far, unsaved files included",
             "saved": "saved work, not landed yet",
             "landed": "landed: what it added to the feature branch",
             "none": src.get("why", "no changes yet")}
    note = words[src["kind"]]
    if src.get("shared_with"):
        note += f" (the folder is shared with {', '.join(src['shared_with'])}: their unsaved files show here too)"
    return {"id": tid, "title": t.get("title", tid), "status": t.get("status", "pending"),
            "group": VIEW_GROUPS.get(t.get("status"), "waiting"), "kind": src["kind"], "note": note,
            "worker": t.get("worker") if src["kind"] == "live" else None,
            "dir": src.get("dir"), "commit": src.get("commit"), "error": err,
            "files": shown, "more": more,
            "totals": {"files": len(files), "add": sum(f["add"] or 0 for f in files),
                       "del": sum(f["del"] or 0 for f in files)}}


def file_diff(st, tid, path):
    """The diff of one file Mn changed: (lines, error). The path must be one of Mn's changed files, so nothing else
    (another folder, a file outside the repo) can be read through it."""
    src = changes_source(st, tid)
    files, err = milestone_files(src)
    f = next((x for x in files if x["path"] == path), None)
    if f is None:
        return [], err or f"{path} is not one of {tid}'s changed files (any more)"
    paths = [path] + ([f["old"]] if f.get("old") else [])
    if f["untracked"]:
        full = os.path.join(src["dir"], path)
        n, binary = _new_file_lines(full)
        head = [f"new file {path} (not added to git yet)"]
        if binary:
            return head + ["Binary file: not shown."], None
        try:
            with open(full, "rb") as fh:
                text = fh.read(CHANGES_MAX_READ).decode(errors="replace")
        except OSError as e:
            return head, f"could not read {path}: {e}"
        body = ["+" + ln for ln in text.splitlines()]
        return head + [f"@@ -0,0 +1,{n} @@"] + body, None
    if src["kind"] == "live":
        out = _rgit(src["dir"], "diff", "--no-ext-diff", "--no-textconv", "-M", src["base"], "--", *paths)
    else:
        out = None
        for a, b in src["pairs"]:
            got = _rgit(src["dir"], "diff", "--no-ext-diff", "--no-textconv", "-M", a, b, "--", *paths)
            if got:
                out = got
                break
    if out is None:
        return [], f"git could not show the diff of {path}"
    lines = out.decode(errors="replace").splitlines()
    return lines or [f"{path}: no line changes (mode or name only)"], None


def changes_tree_lines(ch, width=100, color=True, sel=None):
    """The changed files as a folder tree with +/- counts and A/M/D marks; returns (lines, row of each file)."""
    def c(k, s):
        return f"\x1b[{_C[k]}m{s}\x1b[0m" if color and k else s
    out, rows, last_dir = [], [], None
    num_w = 16
    for i, f in enumerate(ch["files"]):
        d = os.path.dirname(f["path"])
        if d != last_dir:
            out.append(c("d", (d + "/") if d else "./"))
            last_dir = d
        name = os.path.basename(f["path"]) + (f"  ← {f['old']}" if f.get("old") else "")
        plain = "binary" if f["add"] is None else f"+{f['add']} −{f['del'] or 0}"
        nums = c("d", "binary") if f["add"] is None else c("g", f"+{f['add']}") + " " + c("r", f"−{f['del'] or 0}")
        mark = "U" if f["untracked"] else f["status"]       # U: new, not added to git yet (as VS Code marks it)
        room = max(10, min(64, width - num_w - 8))
        name = name if len(name) <= room else "…" + name[-(room - 1):]
        out.append(("› " if sel == i else "  ") + "  " + name.ljust(room) + " " * max(1, num_w - len(plain)) + nums
                   + "  " + c({"A": "g", "D": "r"}.get(f["status"], "a"), mark))
        rows.append(len(out) - 1)
    return out, rows


def _named(name, role):
    """An agent's name on the board, always in full, with its job in brackets: `codex-1 (coder)`."""
    return f"{name} ({role})" if name and role else str(name or "")


def _fmt_min(s):
    if s is None:
        return "?"
    s = int(s)
    return f"{s // 3600}h {s % 3600 // 60}m" if s >= 3600 else f"{max(0, s) // 60}m"


def board_repo_lines(vm, c, cut, width):
    """A workspace of several repos: one line per repo of its `Repos:` line (6.54.0); [] for a run of one repo."""
    rows = vm.get("repos") or []
    if not rows:
        return []
    nw = max(len(r["name"]) for r in rows)
    out = [""]
    for r in rows:
        here = c("a", "  ◂ this repo") if r.get("here") else ""
        if r["state"] == "run":
            txt = f"{r['landed']} of {r['total']} landed" + (f" · {r['needs_you']} needs you" if r["needs_you"] else "") \
                + f" · {r.get('branch')}"
            out.append(f"  {c('B', r['name'].ljust(nw))}  " + c("g" if r.get("all_done") else "", txt) + here)
        else:
            out.append(f"  {c('B', r['name'].ljust(nw))}  "
                       + c("r" if r["state"] == "no run" else "d", cut(r["text"], width - nw - 6)) + here)
    return out


def render_board(vm, width=100, color=True, sel=None, note="", tab=None, height=None):
    """The board as lines. tab None: every part one under the other (`orch board --once`); "m", "a" or "t": the top
    lines, the tab bar and that tab only (the live board)."""
    def c(k, s):
        return f"\x1b[{_C[k]}m{s}\x1b[0m" if color and k else s

    def cut(s, n):
        return s if len(s) <= n else s[:max(0, n - 1)] + "…"
    notes = [c("a", ln) for n in vm.get("notices", [])
             for ln in textwrap.wrap("! " + n["text"], max(30, width - 2), subsequent_indent="  ")]
    repo_lines = board_repo_lines(vm, c, cut, width)
    if vm.get("empty"):
        head = [c("a", "orch board"), "", vm.get("text", "No run yet.")] + repo_lines + ([""] + notes if notes else [])
        if tab != "s":                           # no run: the Skills tab still shows the repo's skills (6.52.2)
            return head + (["", c("d", "[4] this repo's skills  [q] close")] if tab else [])
        out = head + [""]
        rows_ = board_rows(vm, "s")
        pk = sel if sel is not None and sel < len(rows_) else None
        foot = ["", c("d", "[↑↓] pick  [enter] the skill: all of it  [1] back  [q] close")]
        skills_part(vm, out, c, cut, width, pk, None if height is None else height - len(out) - len(foot))
        return BoardLines(out + foot, foot=len(foot))
    cn = vm["counts"]
    ws_name = f"workspace {Path(vm['workspace']).name} · " if vm.get("workspace") else ""
    out = [c("a", f"orch board · {ws_name}{vm.get('branch')}") + c("d", f"   {time.strftime('%H:%M')} · live"),
           c("B", f"{cn['landed']} of {cn['total']} landed")
           + (" · " + c("r", f"{cn['needs_you']} needs you") if cn["needs_you"] else "")
           + c("d", f" · {_fmt_min(vm['time']['driven_s'])} so far"
                    + (f" of ~{_fmt_min(vm['time']['estimate_s'])}" if vm["time"].get("estimate_s") else ""))]
    tk = dict(vm.get("tokens") or {})
    at = vm.get("agent_tokens") or []
    if any(r["known"] for r in at):          # the live count: finished jobs and the jobs running now
        tk["total"] = sum(r["in"] + r["out"] for r in at)
        tk["partial"] = any(r["na"] for r in at)
    if tk.get("total") or tk.get("lead"):
        ld = tk.get("lead") or {}
        kn = [r for r in at if r["known"]]
        fr = ("" if not kn else " · fresh n/a" if all(r.get("nocache") for r in kn) else
              f" · fresh {_tk(sum(_fresh(r) or 0 for r in kn))}"
              f"{'+' if tk.get('partial') or any(r.get('nocache') for r in kn) else ''}")
        out.append(c("d", f"tokens {_tk(tk.get('total'))}{'+' if tk.get('partial') else ''} so far{fr}"
                          + (f" · lead {_tk(ld['total'])}" if ld.get("total") else
                             " · lead: not available" if ld.get("na") else "")))
    out += repo_lines
    if vm.get("all_done"):
        out.append(c("g", "ALL DONE — `orch finish` pushes the branch and opens the PR"
                     + (" (in the workspace folder: one PR per repo)" if vm.get("workspace") else "")))
    out += notes
    if tab:
        out += ["", "  ".join(c("a", f"[{i} {w}]") if k == tab else c("d", f" {i} {w} ")
                              for i, (k, w) in enumerate(BOARD_TABS, 1))]
    if tab in (None, "m"):
        out += [""] + ([c("d", "MILESTONES")] if tab is None else [])
    ms = {m["id"]: m for m in vm["milestones"]}
    live_now = {r["task"]: r.get("now") for r in at if r.get("task")}
    rows = board_rows(vm, tab)
    picked = rows[sel] if sel is not None and sel < len(rows) else None
    name_w = max(18, min(34, width - 52))

    def line(m, pre, sub):
        g = m["group"]
        word = m["word"] + (f" {m['fix']}" if m["status"] == "needs-fix" and m.get("fix") else "")
        who = _named(m.get("worker"), "coder")
        extra = (f"{_fmt_min(m['spent_s'])} of ~{_fmt_min(m['estimate_s'])}" if m.get("started")
                 and m.get("estimate_s") else f"{_fmt_min(m['spent_s'])}" if m["spent_s"] else "")
        mt = m.get("tokens")
        if mt:
            extra += ("  " if extra else "") + (f"{_tk(mt['total'])}{'+' if mt['partial'] else ''} tok"
                                                 if mt["total"] else "tokens n/a")
        nw = live_now.get(m["id"])
        if nw and "na" not in nw:
            extra += ("  " if extra else "") + f"+{_tk(nw['in'] + nw['out'])} now"
        if g == "waiting" and m["deps"]:
            word = "waits for " + ",".join(d for d in m["deps"] if ms.get(d, {}).get("group") != "landed") \
                if any(ms.get(d, {}).get("group") != "landed" for d in m["deps"]) else "ready"
        tag = f"[{m['repo']}] " if m.get("repo") else ""
        head = cut(f"{pre}{_GROUP_ICON[g]} {tag}{m['id']} {m['title']}", name_w + 8)
        out.append(("›" if picked == ("m", m["id"]) else " ")
                   + head.ljust(name_w + 9).replace(_GROUP_ICON[g], c(_GROUP_C[g], _GROUP_ICON[g]), 1)
                   + c(_GROUP_C[g], word.ljust(16) if g != "needs_you" else "NEEDS YOU".ljust(16))
                   + c("d", f"{who}  {extra}".rstrip()))
        if m["desc"] and m["desc"] != m["title"]:
            out.append(" " + sub + c("d", cut(m["desc"], width - len(sub) - 2)))
        if m["group"] == "needs_you" and (m.get("question") or m.get("reason")):
            out.append(" " + sub + c("r", cut(f"\"{m.get('question') or m.get('reason')}\"", width - len(sub) - 2)))

    nw_ = max([12] + [len(_named(a.get("name"), a.get("role"))) for a in (vm.get("agents") or []) + at])  # in full

    def agents_part():
        for i, a in enumerate(vm["agents"]):
            busy = a.get("task") or a["role"] == "lead"
            col = "a" if a["role"] == "lead" else ("p" if a["role"] == "reviewer" else "b") if a.get("task") else "d"
            mark = "›" if picked == ("a", i) else " "
            out.append(f"{mark}{c(col, '◆' if a['role'] == 'lead' else '●' if busy else '○')} "
                       f"{_named(a['name'], a['role']):<{nw_}} {str(a.get('kind') or ''):<8} {str(a.get('tier') or ''):<7} "
                       + c(col if busy else "d", (f"{a['task']} · " if a.get("task") else "") + a["state"]))
            if a.get("step_role") or a.get("skills") or a.get("profile"):
                sk = ", ".join(x["name"] + (f" ({x['note']})" if x.get("note") else "") for x in a.get("skills") or [])
                if a.get("profile"):
                    out.append(c("d", "    profile: ") + cut(a["profile"], width - 14))
                if a.get("step_role"):
                    out.append(c("d", "    role: ") + cut(a["step_role"], width - 11))
                out.append(c("d", "    skills: ") + (cut(sk, width - 13) if sk else c("d", "none for this step")))

    def tokens_part():
        if not at:
            out.append(c("d", "No token counts yet: they show once an agent has done a job."))
            return
        pk = " " if tab == "t" and sel is not None else ""      # picking a row: a column for the › mark
        out.extend(([c("d", "TOKENS") + c("d", "  read live from each agent's own log")] if tab is None else
                    [c("d", "read live from each agent's own log")])
                   + [c("d", f"{pk}  {'':<{nw_}} {'':<8} {'in':>7} {'cached':>8} {'fresh':>7} {'out':>7}")])
        for i, r in enumerate(at):
            col = "a" if r["role"] == "lead" else "p" if r["role"] == "reviewer" else "b"
            mark = (("›" if picked == ("t", i) else " ") if pk else "") \
                + c(col, "◆" if r["role"] == "lead" else "●" if r.get("task") else "○")
            head = f"{mark} {_named(r['name'], r['role']):<{nw_}} {str(r.get('kind') or ''):<8} "
            if r.get("kind") and r["kind"] not in TOKEN_KINDS:
                out.append(head + c("d", f"n/a: orch can't read {r['kind']}'s logs yet"))
                continue
            if not r["known"] and r["na"]:
                out.append(head + c("d", cut(f"n/a: {r['na'][0]}", width - nw_ - 13)))
                continue
            if not r["known"] and not r.get("task"):
                out.append(head + c("d", "no jobs yet"))
                continue
            tnote = []
            if r.get("task"):
                nw = r.get("now") or {}
                tnote.append(f"{r['task']} now {_tk(nw.get('in', 0) + nw.get('out', 0))}" if "na" not in nw else
                            f"{r['task']} now n/a")
            if r["na"]:
                tnote.append(f"+ {len(r['na'])} job(s) n/a")
            out.append(head + f"{_tk(r['in']):>7} {_tk(r['cached']):>8} {_tkf(r):>7} {_tk(r['out']):>7}"
                       + (c("d", "   " + " · ".join(tnote)) if tnote else ""))
        tot_in, tot_out = sum(r["in"] for r in at), sum(r["out"] for r in at)
        kn = [r for r in at if r["known"]]
        tfr = "n/a" if kn and all(r.get("nocache") for r in kn) else \
            _tk(sum(_fresh(r) or 0 for r in kn)) + ("+" if any(r.get("nocache") for r in kn) else "")
        out.append(c("B", f"{pk}  {'total':<{nw_ + 9}} {_tk(tot_in):>7} {_tk(sum(r['cached'] for r in at)):>8} {tfr:>7} {_tk(tot_out):>7}")
                   + (c("d", "   + some jobs n/a") if any(r["na"] for r in at) else ""))
        if tab == "t":
            out.append(c("d", "fresh = in minus cached: what the agent read new. Cached is its own chat read again, "
                              "much cheaper."))
            per = [f"{m['id']} " + (f"{_tk(m['tokens']['total'])}{'+' if m['tokens']['partial'] else ''}"
                                    if m.get("tokens") and m["tokens"]["total"] else "–") for m in vm["milestones"]]
            if per:
                out.extend(["", c("d", "Per milestone:  ") + cut(" · ".join(per), width - 18)])

    if tab in (None, "m"):
        for tid, pre, sub in board_tree(vm):
            line(ms[tid], pre, sub)
    if tab in (None, "a"):
        out += ["", c("d", "AGENTS")] if tab is None else [""]
        agents_part()
    if tab == "t" or (tab is None and at):
        out.append("")
        tokens_part()
    if tab == "s":
        out.append("")
        skills_part(vm, out, c, cut, width, picked[1] if picked and picked[0] == "s" else None,
                    None if height is None else height - len(out) - 3 - (2 if note else 0))
    if tab in (None, "m") and vm.get("recent"):
        out += ["", c("d", "LAST EVENTS")]
        for e in vm["recent"][:6]:
            out.append(c("d", time.strftime("%H:%M", time.localtime(e["ts"] or 0))) + f" {e['task']} {e['from']} → {e['to']}"
                       + (c("d", f"  {cut(e.get('why') or '', 50)}") if e.get("why") else ""))
    keys = {None: "[↑↓] pick  [enter] a milestone's changed files / an agent's details  [f] changed files  "
                  "[w] web view  [q] close",
            "m": "[tab ←→ 1-4] switch  [↑↓] pick  [enter] changed files  [f] files  [w] web  [q] close",
            "a": "[tab ←→ 1-4] switch  [↑↓] pick  [enter] details ([j] there: jump to that agent)  [f] files  [w] web  "
                 "[q] close",
            "t": "[tab ←→ 1-4] switch  [↑↓] pick  [enter] that agent's details  [f] files  [w] web  [q] close",
            "s": "[tab ←→ 1-4] switch  [↑↓ PgUp PgDn] pick  [enter] the skill: all of it  [w] web  [q] close"}[tab]
    foot = (["", c("a", note)] if note else []) + ["", c("d", keys)]
    return BoardLines(out + foot, foot=len(foot))


def skill_rows(vm):
    """The Skills tab's skills in its order: the ones this run uses first, then by name."""
    return sorted((vm.get("skills") or {}).get("list") or [], key=lambda r: (r["status"] != "relevant", r["name"]))


def skills_part(vm, out, c, cut, width, picked=None, room=None):
    """The board's Skills tab: one line per skill (relevant first); the picked one ([↑↓]) opens up under its line
    with what it is for, covers, who uses it and who loads it. With `room` lines, the list scrolls to keep the picked
    one in view (6.52.2: before, 4-5 lines per skill and no keys: 26 skills were cut after 6). Then what is missing."""
    sv = vm.get("skills") or {}
    rows = skill_rows(vm)
    if not rows:
        out.append(c("d", "No skills in this repo (`orch lead onboard` can propose some from its code)."))
    else:
        out.append(c("d", f"this repo's skills ({len(rows)}): relevant = a milestone of this run uses it"))
    nw = min(36, max([len(r["name"]) for r in rows] + [8]))
    body, at = [], 0
    for i, r in enumerate(rows):
        col = "g" if r["status"] == "relevant" else "d"
        tag = ("[clashes with orch]" if r["clash"] else "[empty]" if r.get("empty") else "[general]" if r["general"]
               else "")
        mark = "›" if picked == i else " "
        if picked == i:
            at = len(body)
        body.append(mark + c(col, "● " if r["status"] == "relevant" else "○ ") + c("B", r["name"].ljust(nw))
                    + "  " + c(col, r["status"].ljust(9) if tag else r["status"]) + (c("d", f" {tag}") if tag else ""))
        if picked != i and not (picked is None and room is None):     # --once: every skill in full
            continue
        body.append(c("d", "    for: ") + cut(r["purpose"] or "(no description)", width - 10))
        if r["covers"]:
            body.append(c("d", "    covers: ") + cut(", ".join(r["covers"]), width - 13))
        if r["used"]:
            body.append(c("d", "    used by: ") + cut(", ".join(
                u["task"] + (f" ({u['from']}: {u['why']})" if u["from"] == "auto" else f" ({u['from']})")
                for u in r["used"]), width - 14))
        if sv.get("agents"):
            no = [k for k in sv["agents"] if k not in r["sees"]]
            body.append(c("d", "    loads by itself: ") + cut((", ".join(r["sees"]) or "none")
                        + (f"; {', '.join(no)} get its path in the task" if no else ""), width - 21))
        body.append(c("d", "    " + cut(r["path"], width - 5) + ("   [enter] all of it" if picked == i else "")))
    tail = []
    if sv.get("missing") or sv.get("gaps"):
        tail += ["", c("r", "MISSING")]
        for m in sv.get("missing") or []:
            tail.append(c("r", "✗ ") + cut(f"{m['task']} {m['name']}: {m['why']} (the milestone waits until it is fixed)",
                                           width - 3))
        for g in sv.get("gaps") or []:
            tail.append(c("a", "? ") + cut(f"{g['task']}: {g['what']} — `orch lead onboard` can propose a skill "
                                           "(only with your OK)", width - 3))
    if sv.get("outside"):
        tail.append(c("d", f"{sv['outside']} skill(s) linked from outside this repo are not listed."))
    if room is not None and len(body) + len(tail) > room:
        tail = tail[:max(0, room // 3)]          # the list first; MISSING keeps a third of the screen at most
        fit = max(3, room - len(tail) - 3)        # the heading line and the two "more" lines
        if len(body) > fit:
            top = max(0, min(at - 2, len(body) - fit))
            if picked is not None and at + 6 > top + fit:   # the picked skill and its lines in view
                top = max(0, min(at, len(body) - fit))
            up, down = top, max(0, len(body) - top - fit)
            body = ([c("d", f"  ↑ {up} line(s) more")] if up else []) + body[top:top + fit] \
                + ([c("d", f"  ↓ {down} line(s) more")] if down else [])
    out.extend(body + tail)


def render_skill(vm, name, width=100, height=40, color=True, top=0):
    """The board's screen for one skill ([enter] on the Skills tab): all of what orch knows about it, then its
    SKILL.md, scrolled with [↑↓]. Returns (lines, top)."""
    def c(k, s):
        return f"\x1b[{_C[k]}m{s}\x1b[0m" if color and k else s
    sv = vm.get("skills") or {}
    r = next((x for x in sv.get("list") or [] if x["name"] == name), None)
    keys = "[↑↓ PgUp PgDn] scroll  [esc ⌫ q] back"
    if r is None:
        return [c("a", "orch board · skill"), "", f"{name} is not in this repo any more.", "", c("d", keys)], 0
    wrap = lambda label, text: textwrap.wrap(text, max(20, width - 4), initial_indent=label,
                                             subsequent_indent=" " * len(label)) or [label]
    info = [c("a", "orch board · skill") + c("d", f"   {time.strftime('%H:%M')}"),
            c("B", name) + "  " + c("g" if r["status"] == "relevant" else "d", r["status"])
            + c("d", "  [clashes with orch]" if r["clash"] else "  [empty: almost nothing in it]" if r.get("empty")
                else "  [general: names no folder, file type or library]" if r["general"] else ""),
            c("d", r["path"]), ""]
    info += wrap("for: ", r["purpose"] or "(no description)")
    nm = r.get("names") or {}
    for label, k in (("folders it names: ", "paths"), ("file types: ", "exts"), ("libraries and tools: ", "terms")):
        if nm.get(k):
            info += wrap(label, ", ".join(nm[k]))
    if r["covers"]:
        info += wrap("covers: ", ", ".join(r["covers"]))
    info += wrap("used by: ", ", ".join(u["task"] + (f" ({u['from']}: {u['why']})" if u.get("why") else
                                                      f" ({u['from']})") for u in r["used"]) or "no milestone of this run")
    if sv.get("agents"):
        info += wrap("loads by itself: ", ", ".join(r["sees"]) or "none")
    try:
        text = (Path(vm.get("skills_root") or ROOT) / r["path"]).read_text(errors="replace")
    except OSError as e:
        text = f"(can't read it: {e})"
    info += ["", c("d", "── SKILL.md " + "─" * max(0, min(width, 80) - 12))]
    info += [ln[:width] for ln in text.splitlines()]
    page = max(3, height - 3)
    top = max(0, min(top, len(info) - page))
    shown = info[top:top + page]
    more = len(info) - top - page
    return shown + ["", c("d", (f"↓ {more} more line(s)   " if more > 0 else "") + keys)], top


class BoardLines(list):
    """The board's lines; `foot` = how many at the end (the note and the keys) must stay on a short screen."""
    def __init__(self, lines, foot=0):
        super().__init__(lines)
        self.foot = foot


def fit_screen(lines, height):
    """The lines that fit the screen: on a short one the middle is cut, never the note and the keys at the end."""
    foot = getattr(lines, "foot", 0)
    if len(lines) <= height or not foot or height <= foot + 2:
        return list(lines[:height])
    return list(lines[:height - foot - 1]) + ["…"] + list(lines[-foot:])


def board_tree(vm):
    """The milestones in the board's order, as a tree under each one's first dependency: [(id, prefix, sub-prefix)]."""
    ms = {m["id"]: m for m in vm.get("milestones", [])}
    kids, shown, rows = {}, set(), []
    for m in vm.get("milestones", []):
        for d in m["deps"][:1]:
            kids.setdefault(d, []).append(m["id"])

    def walk(tid, prefix, last, depth):
        if tid in shown:
            return
        shown.add(tid)
        conn = "" if depth == 0 else ("└─ " if last else "├─ ")
        cont = prefix + ("" if depth == 0 else ("   " if last else "│  "))
        rows.append((tid, prefix + conn, cont + "   "))
        ch = [k for k in kids.get(tid, []) if k not in shown]
        for i, k in enumerate(ch):
            walk(k, cont, i == len(ch) - 1, depth + 1)
    for m in vm.get("milestones", []):
        if not any(d in ms for d in m["deps"][:1]):
            walk(m["id"], "", True, 0)
    for m in vm.get("milestones", []):
        walk(m["id"], "", True, 0)
    return rows


BOARD_TABS = (("m", "Milestones"), ("a", "Agents"), ("t", "Tokens"), ("s", "Skills"))   # the board's tabs (6.48.2, Skills 6.52.0)


def board_rows(vm, tab=None):
    """What [↑↓] moves through on the board: the Milestones tab its milestones (board order), the Agents tab its
    agents, the Tokens tab its token rows; with no tab (the whole board) every milestone, then every agent."""
    ms = [("m", tid) for tid, _, _ in board_tree(vm)] if tab in (None, "m") else []
    if tab == "t":
        return [("t", i) for i in range(len(vm.get("agent_tokens") or []))]
    if tab == "s":
        return [("s", i) for i in range(len(skill_rows(vm)))]
    return ms + ([("a", i) for i in range(len(vm.get("agents", [])))] if tab in (None, "a") else [])


def board_default_milestone(vm, row=None):
    """The milestone [f] opens: the picked one, the picked agent's, else one being built, one that needs you, the
    last landed, or the first."""
    if row and row[0] == "m":
        return row[1]
    if row and row[0] == "a":
        a = vm["agents"][row[1]]
        if a.get("task"):
            return a["task"]
    ms = vm.get("milestones", [])
    for groups in (("building", "checking", "review", "landing"), ("needs_you",)):
        m = next((m for m in ms if m["group"] in groups), None)
        if m:
            return m["id"]
    landed = [m for m in ms if m["group"] == "landed"]
    return (landed[-1] if landed else ms[0])["id"] if ms else None


def board_agent_names(vm, tab):
    """The agent each row of the Agents or Tokens tab opens with [enter] (names, in the tab's order)."""
    return [a["name"] for a in (vm.get("agent_tokens") if tab == "t" else vm.get("agents")) or []]


def render_agent(vm, name, width=100, color=True, note=""):
    """The board's detail view of one agent (6.48.3): who it is, what it does now, its tokens (in total, now and per
    milestone) and its milestones. Read from the same run summary as the board: no agent is asked anything."""
    def c(k, s):
        return f"\x1b[{_C[k]}m{s}\x1b[0m" if color and k else s

    def cut(s, n):
        return s if len(s) <= n else s[:max(0, n - 1)] + "…"
    a = next((x for x in vm.get("agents") or [] if x["name"] == name), None) or {}
    r = next((x for x in vm.get("agent_tokens") or [] if x["name"] == name), None)
    keys = "[j] jump to its pane  [f] changed files  [esc ⌫ q] back"
    foot = (["", c("a", note)] if note else []) + ["", c("d", keys)]
    out = [c("a", "orch board · agent") + c("d", f"   {time.strftime('%H:%M')} · live"), ""]
    if not a and not r:
        return BoardLines(out + [f"No agent named {name} in this run."] + foot, foot=len(foot))
    role, kind = a.get("role") or (r or {}).get("role") or "?", a.get("kind") or (r or {}).get("kind")
    col = "a" if role == "lead" else "p" if role == "reviewer" else "b"
    task = a.get("task") or (r or {}).get("task")
    out.append(c(col, "◆ " if role == "lead" else "● " if task else "○ ") + c("B", _named(name, role)))
    model = a.get("model") or "not known"
    rows = [("tool", kind or "not known"),
            ("model", model + (f" ({a['tier']})" if a.get("tier") else "")),
            ("state", (f"{task} · " if task and role != "lead" else "") + (a.get("state") or ("working" if task else "free")))]
    if a.get("profile"):
        rows.append(("profile", a["profile"]))
    if a.get("step_role"):
        rows.append(("step role", a["step_role"]))
    if role == "coder":
        sk = ", ".join(x["name"] + (f" ({x['note']})" if x.get("note") else "") for x in a.get("skills") or [])
        rows.append(("skills", sk or "none for this step"))
    rows.append(("pane", (a.get("label") or name) + (f"  (herdr pane {a['pane']})" if a.get("pane") else "")))
    out += [c("d", f"  {k + ':':<11}") + cut(str(v), width - 14) for k, v in rows]

    out += ["", c("d", "TOKENS") + c("d", "  read live from its own log · fresh = in minus cached (read new)")]
    nums = lambda u: f"{_tk(u['in']):>7} {_tk(u['cached']):>8} {_tkf(u):>7} {_tk(u['out']):>7}"
    if not kind:
        out.append("  n/a: orch does not know which tool this agent runs")
    elif kind not in TOKEN_KINDS:
        out.append(f"  n/a: orch can't read {kind}'s logs yet, so no number is shown (never a guess)")
    elif not r or (not r["jobs"] and not r.get("task")):
        out.append(c("d", "  no jobs yet"))
    else:
        out.append(c("d", f"  {'':<16} {'in':>7} {'cached':>8} {'fresh':>7} {'out':>7}"))
        tot = "whole run" if role == "lead" else "total"
        out.append(f"  {tot:<16} " + (nums(r) if r["known"] else c("d", cut(f"n/a: {r['na'][0]}", width - 20)) if r["na"]
                                     else nums(r)) + (c("d", f"   + {len(r['na'])} job(s) n/a") if r["known"] and r["na"] else ""))
        if r.get("task"):
            nw = r.get("now") or {}
            out.append(f"  {'now (' + r['task'] + ')':<16} " + (c("d", cut(f"n/a: {nw['na']}", width - 20)) if "na" in nw
                                                              else nums({"in": 0, "cached": 0, "out": 0, **nw})))
        order = [m["id"] for m in vm.get("milestones", [])]
        for tid in sorted(r.get("per") or {}, key=lambda t: order.index(t) if t in order else len(order)):
            u = r["per"][tid]
            out.append(f"  {tid:<16} " + (nums(u) if u["known"] else c("d", cut(f"n/a: {u['na'][0]}", width - 20)))
                       + (c("d", f"   + {len(u['na'])} job(s) n/a: {u['na'][0]}") if u["known"] and u["na"] else ""))
        if role == "lead":
            out.append(c("d", "  the lead works for the whole run, so it has no count per milestone"))

    mine = [m for m in vm.get("milestones", []) if name in (m.get("by_agent") or {}) or m.get("worker") == name]
    landed = [m for m in mine if m["group"] == "landed"]
    out += ["", c("d", "MILESTONES") + c("d", f"  {len(landed)} landed of {len(mine)}" if mine else "")]
    if not mine:
        out.append(c("d", "  none yet" if role != "lead" else "  the lead plans and steers; it builds no milestone"))
    tw = min(max([0] + [len(f"  ○ {m['id']} {m['title']}") for m in mine]), max(20, width - 40))
    ww = max([0] + [len(m["word"]) for m in mine])
    for m in mine:
        b = (m.get("by_agent") or {}).get(name) or {"secs": 0, "jobs": 0, "review": False}
        g = m["group"]
        what = "reviewed" if b["review"] and role == "reviewer" else ""
        extra = f"{_fmt_min(b['secs'])}" + (f" · {b['jobs']} jobs" if b["jobs"] > 1 else "") + (f" · {what}" if what else "")
        head = cut(f"  {_GROUP_ICON[g]} {m['id']} {m['title']}", tw).ljust(tw)
        out.append(head.replace(_GROUP_ICON[g], c(_GROUP_C[g], _GROUP_ICON[g]), 1)
                   + "  " + c(_GROUP_C[g], m["word"].ljust(ww)) + c("d", f"  {extra}"))
    return BoardLines(out + foot, foot=len(foot))


def board_error_lines(e, what="this run", back="[q] close"):
    """What the live board shows when drawing failed, instead of ending (herdr would close the popup and the error
    with it). The full traceback is saved for a bug report; the board tries again when the run changes."""
    import traceback
    tb = traceback.format_exc()
    saved = share_dir() / "board-error.log"
    with contextlib.suppress(OSError):
        share_dir().mkdir(parents=True, exist_ok=True)
        saved.write_text(f"{time.strftime('%Y-%m-%d %H:%M:%S')} orch {installed_version()} in {ROOT}\n{tb}")
    return ["orch board", "", f"The board could not draw {what}: {type(e).__name__}: {e}",
            f"The full error is saved in {saved}: please send it with a bug report.",
            f"It tries again when the run changes. {back}"]


_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _safe(s, width=None):
    """A file name or diff line made safe to print: no escape codes from the file reach the terminal."""
    s = _CTRL.sub("·", str(s).expandtabs(4))
    return s if width is None or len(s) <= width else s[:max(0, width - 1)] + "…"


def _board_state():
    return migrate(json.loads(STATE.read_text()))


def render_changes(ch, width=100, height=40, color=True, sel=0, top=0):
    """The board's changed-files screen for one milestone. Returns (lines, top): top keeps the picked file in view."""
    def c(k, s):
        return f"\x1b[{_C[k]}m{s}\x1b[0m" if color and k else s
    g = ch["group"]
    head = [c("a", "orch board · changed files") + c("d", f"   {time.strftime('%H:%M')}"
                                                          + (" · live" if ch["kind"] == "live" else "")),
            c(_GROUP_C.get(g, "d"), f"{_GROUP_ICON.get(g, '○')} ") + c("B", _safe(f"{ch['id']} {ch['title']}", width - 30))
            + c("d", f"  {VIEW_WORDS.get(ch['status'], ch['status'])}" + (f" · {_named(ch['worker'], 'coder')}" if ch.get("worker") else "")),
            c("d", _safe(ch["note"], width))]
    tot = ch["totals"]
    if ch["files"]:
        head.append(c("B", f"{tot['files']} file{'s' if tot['files'] != 1 else ''}  ") + c("g", f"+{tot['add']}")
                    + " " + c("r", f"−{tot['del']}"))
    if ch.get("error"):
        head.append(c("r", _safe(ch["error"], width)))
    foot = ["", c("d", "A added · M changed · D deleted · R renamed · U new, not added to git yet"),
            c("d", "[↑↓] pick file  [enter] its diff  [←→] other milestone  [q] back")]
    if not ch["files"]:
        return head + ["", "No changed files to show." if ch["kind"] != "none" else "Nothing to show yet."] + foot, 0
    body, rows = changes_tree_lines({**ch, "files": [{**f, "path": _safe(f["path"]), "old": f["old"] and _safe(f["old"])}
                                                      for f in ch["files"]]}, width, color, sel)
    if ch.get("more"):
        body.append(c("d", f"… and {ch['more']} more files (`orch changes {ch['id']}` lists them all)"))
    room = max(3, height - len(head) - len(foot) - 1)
    r = rows[min(sel, len(rows) - 1)]
    if r < top:
        top = max(0, r - 1)                       # keep the file's folder line in view too
    elif r >= top + room:
        top = r - room + 1
    top = max(0, min(top, max(0, len(body) - room)))
    shown = body[top:top + room]
    if top > 0:
        shown[0] = c("d", f"  ↑ {top} more")
    if top + room < len(body):
        shown[-1] = c("d", f"  ↓ {len(body) - top - room + 1} more")
    return head + [""] + shown + foot, top


def render_diff(ch, f, lines, width=100, height=40, color=True, top=0, err=None):
    """The board's diff screen for one file: coloured, cut to the width, scrolled to top. Returns (lines, top)."""
    def c(k, s):
        return f"\x1b[{_C[k]}m{s}\x1b[0m" if color and k else s
    nums = "binary" if f["add"] is None else f"+{f['add']} −{f['del'] or 0}"
    head = [c("a", "orch board · diff") + c("d", f"   {ch['id']} {_safe(ch['title'], 40)}"
                                                 + (" · live" if ch["kind"] == "live" else "")),
            c("B", _safe(f["path"], width - len(nums) - 6)) + "  " + c("d", f"{nums}  {f['status']}")]
    if err:
        head.append(c("r", _safe(err, width)))
    foot = ["", c("d", "[↑↓] scroll  [space] page down  [u] page up  [q] back to the files")]
    room = max(3, height - len(head) - len(foot) - 1)
    body = lines[:CHANGES_MAX_DIFF]
    if len(lines) > CHANGES_MAX_DIFF:
        body.append(f"… cut at {CHANGES_MAX_DIFF} lines: see the rest with `orch changes {ch['id']} {f['path']}`")
    top = max(0, min(top, max(0, len(body) - room)))

    def paint(ln):
        t = _safe(ln, width - 1)
        if ln.startswith(("+++", "---", "diff --git", "index ", "new file", "deleted file", "similarity", "rename ")):
            return c("d", t)
        return c("g", t) if ln.startswith("+") else c("r", t) if ln.startswith("-") else \
            c("t", t) if ln.startswith("@@") else t
    shown = [paint(ln) for ln in body[top:top + room]]
    if top + room < len(body):
        shown.append(c("d", f"  ↓ {len(body) - top - room} more lines ({top + 1}-{top + room} of {len(body)})"))
    return head + [""] + shown + foot, top


def _terminal_reply(key):
    """True for what a terminal sends by itself as a popup opens, never typed: focus in/out, cursor or size reports,
    device replies, OSC/DCS strings, and a lone Esc (the start of one that came in pieces)."""
    if key == "\x1b" or key[:2] in ("\x1b]", "\x1bP", "\x1b_", "\x1b^"):
        return True
    return key.startswith("\x1b[") and (key in ("\x1b[I", "\x1b[O") or key[-1:] in ("R", "t", "c", "n", "y"))


def _board_key(fd, select):
    """ONE key press from the terminal. Keys typed while the board was busy (reading git on a loaded machine) wait
    together in the terminal; reading them all at once made `↓ Enter →` one unknown key, and nothing happened."""
    def more(wait=0.05):
        return select.select([fd], [], [], wait)[0]
    b = os.read(fd, 1)
    if b == b"\x1b":
        if more():                                   # the rest of an escape sequence, not the Esc key
            b += os.read(fd, 1)
            if b[1:] in (b"[", b"O"):                # CSI / SS3: up to and including the final byte (@ to ~)
                while len(b) < 16 and more():
                    b += os.read(fd, 1)
                    if 0x40 <= b[-1] <= 0x7e:
                        break
    elif b and b[0] >= 0xc0:                         # the other bytes of one UTF-8 character
        need = 3 if b[0] >= 0xf0 else 2 if b[0] >= 0xe0 else 1
        while need and more():
            b += os.read(fd, 1)
            need -= 1
    ch = b.decode(errors="ignore")
    return {"\x1bOA": "\x1b[A", "\x1bOB": "\x1b[B", "\x1bOC": "\x1b[C", "\x1bOD": "\x1b[D"}.get(ch, ch)


UP, DOWN, RIGHT, LEFT, PGDN, PGUP = "\x1b[A", "\x1b[B", "\x1b[C", "\x1b[D", "\x1b[6~", "\x1b[5~"


def cmd_changes(args):
    """orch changes [Mn [file]] [--json] [--no-color] -> what each milestone changed (read-only git)."""
    as_json = "--json" in args
    color = "--no-color" not in args and sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    rest = [a for a in args if a not in ("--json", "--no-color")]
    st = load()
    width = shutil.get_terminal_size((100, 40)).columns
    if not rest:
        allc = [milestone_changes(st, tid) for tid in st["order"]]
        if as_json:
            print(json.dumps({"milestones": allc}, indent=1))
            return
        for ch in allc:
            tot = ch["totals"]
            print(f"{ch['id']:<4} {_safe(ch['title'], 34):<34} " + (
                f"{tot['files']:>3} file{'s' if tot['files'] != 1 else ''}  +{tot['add']} −{tot['del']}  ({ch['kind']})"
                if ch["files"] else ch["note"]))
        print("\n`orch changes Mn` lists a milestone's files, `orch changes Mn <file>` shows one file's diff")
        return
    tid = rest[0]
    if tid not in st["tasks"]:
        die(f"no milestone {tid} in this run (`orch status` lists them)")
    if len(rest) > 1:
        lines, err = file_diff(st, tid, rest[1])
        if as_json:
            print(json.dumps({"id": tid, "path": rest[1], "lines": lines, "error": err}, indent=1))
        else:
            for ln in lines:
                t = _safe(ln)
                print(t if not color else f"\x1b[32m{t}\x1b[0m" if ln.startswith("+") and not ln.startswith("+++")
                      else f"\x1b[31m{t}\x1b[0m" if ln.startswith("-") and not ln.startswith("---")
                      else f"\x1b[36m{t}\x1b[0m" if ln.startswith("@@") else t)
        if err:
            die(err)
        return
    ch = milestone_changes(st, tid)
    if as_json:
        print(json.dumps(ch, indent=1))
        return
    tot = ch["totals"]
    print(_safe(f"{tid} {ch['title']} · {VIEW_WORDS.get(ch['status'], ch['status'])}"
                + (f" · {ch['worker']}" if ch.get("worker") else "")))
    print(_safe(ch["note"]))
    if ch["files"]:
        print(f"{tot['files']} file{'s' if tot['files'] != 1 else ''}  +{tot['add']} −{tot['del']}\n")
        body, _ = changes_tree_lines({**ch, "files": [{**f, "path": _safe(f["path"]),
                                                       "old": f["old"] and _safe(f["old"])} for f in ch["files"]]},
                                     width, color)
        print("\n".join(body))
        if ch["more"]:
            print(f"… and {ch['more']} more files")
    if ch.get("error"):
        die(ch["error"])


def cmd_board(args):
    """orch board [--once] [--tab milestones|agents|tokens|skills] [--agent <name>] [--no-color] -> the run as text, redrawn
    when it changes (for a herdr pane or popup). Four tabs under the top lines: Milestones, Agents, Tokens, Skills ([tab],
    [←→] or 1-4). [f] or [enter] on a milestone opens its changed files, [enter] on a file its diff; q goes back one
    screen. [enter] on an agent (Agents or Tokens tab) opens its details; [j] there jumps to its pane, and in the
    board popup (prefix+a) also closes the popup. --once --agent <name> prints one agent's details."""
    # live needs a keyboard and a screen: with stdin or stdout not a terminal, draw once (termios would fail)
    once = "--once" in args or not (sys.stdout.isatty() and sys.stdin.isatty())
    color = "--no-color" not in args and sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    tab = "m"                      # the live board opens on Milestones; --once prints the whole board
    if "--tab" in args:
        want = (args[args.index("--tab") + 1:] or [""])[0].lower()
        tab = next((k for k, w in BOARD_TABS if want in (k, w.lower())), None) or \
            die("usage: orch board [--once] [--tab milestones|agents|tokens|skills]")
    if once:
        vm, cols = view_model(), shutil.get_terminal_size((100, 40)).columns
        if "--agent" in args:
            name = (args[args.index("--agent") + 1:] or [""])[0]
            if name not in board_agent_names(vm, "a") + board_agent_names(vm, "t"):
                die(f"no agent named {name or '?'} in this run (`orch board --once --tab agents` lists them)")
            print("\n".join(render_agent(vm, name, cols, color)))
            return
        print("\n".join(render_board(vm, cols, color, tab=tab if "--tab" in args else None)))
        return
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    sel, note, last, fetched = None, "", None, 0.0
    opened, closed_by = time.time(), "an interrupt"
    screen, vm, need, redraw = "run", {}, True, True   # need: read the run (and git) again; redraw: draw again
    mid, ch, fsel, ftop = None, None, 0, 0       # the changed-files screen: milestone, its changes, picked file, scroll
    dfile, dlines, derr, dtop = None, [], None, 0   # the diff screen
    aname, back = None, "run"                    # the agent details screen; where q on the changed files goes
    sname, stop_ = None, 0                       # the skill screen (6.52.2): which skill, how far scrolled
    try:
        # TCSANOW, not the default TCSAFLUSH: that throws away every key typed while the board was starting up
        tty.setcbreak(fd, termios.TCSANOW)
        sys.stdout.write("\x1b[?1049h\x1b[?25l")
        while True:
            k = _view_snapshot_key()
            live = screen != "run" and ch is not None and ch["kind"] == "live"
            running = any(r.get("task") for r in vm.get("agent_tokens") or [])     # live tokens: look every 10s
            if k != last or time.time() - fetched > (2 if live else 10 if running else 30):   # unsaved files: 2s
                last, need = k, True
            if need or redraw:
                size = shutil.get_terminal_size((100, 40))
                try:
                    if need:
                        fetched = time.time()
                        vm = view_model()
                        if screen in ("files", "diff"):
                            rp = ws_task_root(mid)     # a workspace: the milestone's own repo
                            with (in_repo(rp) if rp else contextlib.nullcontext()):
                                st = _board_state()
                                ch = milestone_changes(st, mid)
                                if screen == "diff":
                                    dlines, derr = file_diff(st, mid, dfile["path"])
                    need = redraw = False
                    if screen == "run":
                        lines = render_board(vm, size.columns, color, sel, note, tab, size.lines)
                    elif screen == "skill":
                        lines, stop_ = render_skill(vm, sname, size.columns, size.lines, color, stop_)
                    elif screen == "agent":
                        lines = render_agent(vm, aname, size.columns, color, note)
                    elif screen == "files":
                        fsel = min(fsel, max(0, len(ch["files"]) - 1))
                        lines, ftop = render_changes(ch, size.columns, size.lines, color, fsel, ftop)
                    else:
                        f = next((x for x in ch["files"] if x["path"] == dfile["path"]), dfile)
                        lines, dtop = render_diff(ch, f, dlines, size.columns, size.lines, color, dtop, derr)
                except Exception as e:  # noqa: BLE001 - a popup closes when its program ends: show it, keep going
                    need = redraw = False
                    lines = board_error_lines(e, "this run" if screen == "run" else f"{aname}'s details"
                                              if screen == "agent" else f"skill {sname}" if screen == "skill"
                                              else f"{mid}'s changes",
                                              "[q] close" if screen == "run" else "[q] back")
                sys.stdout.write("\x1b[H\x1b[2J" + "\n".join(fit_screen(lines, size.lines)))
                sys.stdout.flush()
            r, _, _ = select.select([sys.stdin], [], [], 0.5)
            if not r:
                continue
            key = _board_key(fd, select)
            if time.time() - opened < 0.5 and _terminal_reply(key):
                continue        # what a terminal sends as a pane opens (focus or size replies) is not a key press;
                                # keys typed while the board was starting (f, Enter, an arrow) still count
            size = shutil.get_terminal_size((100, 40))
            if screen == "diff":
                page = max(3, size.lines - 8)
                if key in ("q", "Q", "\x1b", LEFT, "h"):
                    screen, need = "files", True
                elif key in (UP, "k"):
                    dtop = max(0, dtop - 1)
                elif key in (DOWN, "j"):
                    dtop += 1
                elif key in (" ", PGDN):
                    dtop += page
                elif key in ("u", "U", PGUP):
                    dtop = max(0, dtop - page)
                elif key == "g":
                    dtop = 0
                redraw = True
                continue
            if screen == "files":
                ids = [m["id"] for m in vm.get("milestones", [])]
                n = len(ch["files"]) if ch else 0
                if key in ("q", "Q", "\x1b"):
                    screen, ch, need = back, None, True
                elif key in (UP, "k") and n:
                    fsel = max(0, fsel - 1)
                elif key in (DOWN, "j") and n:
                    fsel = min(n - 1, fsel + 1)
                elif key in (RIGHT, LEFT, "l", "h", "]", "[") and mid in ids:
                    step = 1 if key in (RIGHT, "l", "]") else -1
                    mid, fsel, ftop, need = ids[(ids.index(mid) + step) % len(ids)], 0, 0, True
                elif key in ("\r", "\n") and n:
                    dfile, dtop, screen, need = ch["files"][fsel], 0, "diff", True
                redraw = True
                continue
            if screen == "skill":
                page = max(3, size.lines - 6)
                if key in ("q", "Q", "\x1b", "\x7f", "\x08", LEFT, "h"):
                    screen = "run"
                elif key in (UP, "k"):
                    stop_ = max(0, stop_ - 1)
                elif key in (DOWN, "j"):
                    stop_ += 1
                elif key in (" ", PGDN):
                    stop_ += page
                elif key in ("u", "U", PGUP):
                    stop_ = max(0, stop_ - page)
                elif key == "g":
                    stop_ = 0
                redraw = True
                continue
            if screen == "agent":
                if key in ("q", "Q", "\x1b", "\x7f", "\x08", LEFT, "h"):
                    screen, note, back = "run", "", "run"
                elif key in ("j", "J"):
                    r2 = subprocess.run([HERDR, "agent", "focus", aname], text=True, capture_output=True)
                    if r2.returncode == 0 and os.environ.get("HERDR_PLUGIN_ID") == VIEW_PLUGIN_ID:
                        closed_by = f"j (jumped to {aname})"   # in the popup: get out of the way of the agent
                        break
                    rl = next((x.get("role") for x in (vm.get("agents") or []) + (vm.get("agent_tokens") or [])
                               if x["name"] == aname), None)
                    note = f"{'jumped to' if r2.returncode == 0 else 'herdr could not focus'} {_named(aname, rl)}"
                elif key in ("f", "F"):
                    a = next((x for x in vm.get("agents") or [] if x["name"] == aname), {})
                    mine = [m["id"] for m in vm.get("milestones", []) if aname in (m.get("by_agent") or {})]
                    mid = a.get("task") or (mine[-1] if mine else None)
                    if mid:
                        screen, back, ch, fsel, ftop, need = "files", "agent", None, 0, 0, True
                    else:
                        note = f"{aname} has no milestone yet"
                redraw = True
                continue
            rows = board_rows(vm, tab)
            n = len(rows)
            if key in ("q", "Q", "\x1b"):
                closed_by = repr(key)
                break
            tabs = [k for k, _ in BOARD_TABS]
            to = {"1": 0, "2": 1, "3": 2, "4": 3}.get(key)
            if to is None and key in ("\t", RIGHT, "\x1b[Z", LEFT):
                to = (tabs.index(tab) + (1 if key in ("\t", RIGHT) else -1)) % len(tabs)
            if to is not None:
                if tabs[to] != tab:
                    tab, sel, note = tabs[to], None, ""
                redraw = True
                continue
            if key in (UP, "k"):
                sel = (n - 1 if sel is None else max(0, sel - 1)) if n else None
            elif key in (DOWN, "j"):
                sel = (0 if sel is None else min(n - 1, sel + 1)) if n else None
            elif key in (PGDN, PGUP, " ") and tab == "s" and n:     # a screen of skills at a time
                step = max(3, (size.lines - 12) // 2)
                sel = min(n - 1, (sel or 0) + step) if key != PGUP else max(0, (sel or 0) - step)
            elif key in ("\r", "\n") and tab == "s" and sel is not None and sel < n:
                sname, stop_, screen = skill_rows(vm)[sel]["name"], 0, "skill"
            elif tab == "s" and key in ("f", "F", "\r", "\n"):
                note = "pick a skill with [↑↓] first" if key in ("\r", "\n") else ""
            elif key in ("f", "F") or (key in ("\r", "\n") and sel is not None and n and rows[sel][0] == "m"):
                mid = board_default_milestone(vm, rows[sel] if sel is not None and sel < n else None)
                if mid:
                    screen, ch, fsel, ftop, need = "files", None, 0, 0, True
                else:
                    note = "no milestones in this run yet"
            elif key in ("\r", "\n") and sel is not None and sel < n:     # an agent (Agents or Tokens tab)
                names = board_agent_names(vm, "t" if rows[sel][0] == "t" else "a")
                if rows[sel][1] < len(names):
                    aname, screen, note = names[rows[sel][1]], "agent", ""
            elif key in ("w", "W"):
                r2 = subprocess.run([sys.executable, os.path.abspath(__file__), "view", "--bg"], text=True,
                                    capture_output=True, cwd=ROOT)
                note = (r2.stdout.strip().splitlines() or ["orch view: could not start"])[0]
            redraw = True
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
        with contextlib.suppress(OSError):   # why the last board closed, for a "the popup vanished" report
            share_dir().mkdir(parents=True, exist_ok=True)
            (share_dir() / "board-last-close.log").write_text(
                f"{time.strftime('%Y-%m-%d %H:%M:%S')} orch board in {ROOT} closed by {closed_by} "
                f"after {time.time() - opened:.1f}s\n")


COMMANDS = {
    "resume": cmd_resume,
    "sync": cmd_sync, "start": cmd_start, "ready": cmd_ready, "pick": cmd_pick, "prepare": cmd_prepare,
    "setup-done": cmd_setup_done, "send": cmd_send, "review": cmd_review, "poll": cmd_poll, "bump": cmd_bump,
    "commit": cmd_commit, "merge": cmd_merge, "park": cmd_park, "cooldown": cmd_cooldown, "set": cmd_set,
    "status": cmd_status, "cleanup": cmd_cleanup,
    "write-task": cmd_write_task, "nudge": cmd_nudge, "autopilot": cmd_autopilot,
    "send-job": cmd_send_job, "handoff": cmd_handoff, "needs-fix": cmd_needs_fix, "review-ok": cmd_review_ok,
    "requeue-review": cmd_requeue_review, "finish": cmd_finish, "resend": cmd_resend, "approve": cmd_approve,
    "report": cmd_report, "tokens": cmd_tokens, "events": cmd_events, "dispatch": cmd_dispatch, "answer": cmd_answer, "defer": cmd_defer,
    "escalate": cmd_escalate, "fix": cmd_fix, "plan": cmd_plan, "story": cmd_story, "manual": cmd_manual, "team": cmd_team, "bench": cmd_bench, "stop": cmd_stop,
    "free": cmd_free, "doctor": lambda a: cmd_doctor_crash(a), "check": lambda a: cmd_check(a), "sub": lambda a: cmd_sub(a),
    "view": lambda a: cmd_view(a), "board": lambda a: cmd_board(a), "changes": lambda a: cmd_changes(a),
    "onboard": lambda a: cmd_onboard(a), "drafts": lambda a: cmd_drafts(a), "sentinel": lambda a: cmd_sentinel(a),
}
# they lock per step instead of for the whole command (long-running, or they start the event manager after)
UNLOCKED = {"manual", "autopilot", "poll", "merge", "events", "dispatch", "answer", "defer", "fix", "team", "resume", "bench", "stop",
            "doctor", "check", "free", "view", "board", "changes", "onboard", "drafts", "sentinel"}

USAGE = """usage: orch <command> [args]
  version                  print the installed herdr-orchestra version
  update [--check] [--version vX.Y.Z]  install the latest release (or that one) and show what is new
  config [auto-update on|off]  this machine's settings: keep orch up to date by itself, or only be told
  config compact on|off    a coder or the reviewer gets /compact when its milestone is done (on by default for
                           Claude Code, Codex and AGY 1.2.15+). ORCH_COMPACT=0|1 overrides it
  config lead-compact on|off   the lead gets /compact once per run, when it is idle after go (on by default).
                           ORCH_LEAD_COMPACT=0|1 overrides it
  config news-wake on|off  MERGED, AUTO-DISPATCHED and ESCALATED wake the lead at once (off by default: they come
                           with its next wake-up). ORCH_NEWS_WAKE=0|1 overrides it
  config sentinel on|off   Orch Sentinel: after each run orch checks its own records (skills, profile and role in
                           each task file, model tiers, reviews, retries, work done by hand). On by default; no AI
  config sentinel-reports auto|ask|off   findings caused by orch go to a GitHub issue on herdr-orchestra by
                           themselves (auto, default), only with `orch sentinel send` (ask), or never (off). Only
                           fixed fields are sent: never code, paths, names or chat. ORCH_SENTINEL_REPORTS overrides it
  lead plan|run            print the lead playbook (any agent can lead: "Run `orch lead plan` and follow it");
                           during a run, `lead run` prints only the rules, the developer's part and open events
  lead plan quick|full     the rest of the plan playbook: a quick run's steps and rules, or steps 3-10 of the full process
  lead plan sides          section 9a alone (a check per side, or frontend and backend in separate repos)
  lead plan prototype      the UI preview steps (a full plan with new screens: every role and state, one HTML file)
  lead run --section <EVENT|ALL_DONE|rules|short|developer>   one part of the run playbook (orch events prints these)
  lead onboard             the setup playbook: set this project up for its agents (rules, skills) with the
                           developer's tick; `orch lead plan` points the lead to it when a project needs it
  onboard [--json] [--all] what the project has for its agents: stack, commands, rule files, the skills each
                           agent in this team sees (the lead and the panes open on this repo; --all: every
                           installed agent), and what is missing (no AI, changes nothing)
  onboard skills|check|status   the project's skills (for a milestone's `Skills:`) / skills an agent sees twice /
                           what setup did here
  onboard link <folder> <to>    one folder link so another agent sees the same skills (.agents/skills -> .agent/skills)
  onboard done --mode local|shared [--no-push] [--no-clash-note] <path>...   record the setup: local hides the
                           files from git on this machine only (.git/info/exclude); shared commits them on branch
                           orch/onboard and opens a PR. Coders' folders get them either way
  onboard skip             don't offer project setup here again
  lead check               preflight: is this agent in a Herdr pane / can it reach herdr?
  lead whoami              show the lead's own herdr pane and name it as the plan's `Lead:` (default `lead`)
  team <kind> [--coders N] [--models a,b] [--no-reviewer] [--prefix <name>]
                           the plan's team built from one installed tool: coders + reviewer on its catalog models
                           (named after the repo, e.g. app-codex-1, while another run is going on this machine)
  team up [--dry-run] [--here] [--mode panes|subagent]
                           open a herdr pane for every agent in the plan herdr can't find, in its folder, and name it,
                           in a herdr tab of their own ("team") as a grid of equal panes (at most 4 a tab, fewer on a
                           small screen; more go to "team 2"); the lead's pane moves in, top left. --here: split
                           next to this pane instead (subagent mode: no panes; sets up the Pi subagents instead)
  team tidy [--dry-run]    move the coder and reviewer panes already open (by hand, or next to the lead) into that
                           team tab grid, the lead top left; all keep running and keep their names
  mode [panes|subagent] [--agent <kind>]   this agent's mode, or save one: panes (herdr panes, the default for
                           every agent) or subagent (one Pi window; Pi only). Saved per agent in
                           ~/.config/herdr-orchestra/config.json ("modes": {"pi": "subagent"}); ORCH_MODE=panes|subagent
                           overrides it for one command. orch finds the agent by itself (ORCH_AGENT=<kind> to say it)
  setup [--mode panes|subagent] [--agent <kind>]  get this machine ready for a mode; subagent (saved for Pi): write
                           ~/.pi/agent/agents/coder.md and reviewer.md from the config and install pi-subagents
  agents                   the agent registry: kinds, installed?, roles, herdr detection, launch commands
  agents launch <kind> [--model <id>] [--role reviewer]  print the command that starts <kind> in a pane
                           (auto-approve edits; --role reviewer: its read-only reviewer command when it has one)
  models                   the model catalog: tiers (small / medium / high), ratings, and what policy forbids
  models show|check <id>   one model's ratings and evidence / is it allowed?
  resume                   after a restart (computer off, herdr closed): name the agents' panes again, save unsaved
                           work, re-send the tasks that were in progress and start the event manager
  story                    the run diary in plain words: each event and what the lead did (.orchestrate/story.md)
  manual                   the manual tests: what to try by hand, numbered, from the summary's Manual verification
                           checklist (`orch finish` prints them too, and the lead posts them in its chat)
  plan show                the plan for a person: each milestone in plain words, who builds it, how long, the order
  plan team                who builds each milestone and reviews, on which model and thinking level, and what you can pick
  plan model <Mn|reviewer> <model>@<thinking>   the developer's choice: locks a milestone to that model (a coder
                           on it joins the team when none runs it) or sets the reviewer's; `auto` unlocks a milestone
  events [--peek]          (lead) what you were woken for; reading acknowledges it
  dispatch <Mn>... [--to <worker>] [--tier <tier>]   (lead) start or restart milestones; starts the event manager
  check [Mn]               run the plan's check command in the main folder: CHECK PASS, or CHECK FAIL (exit 1)
  sub next | sub done <Mn> (lead, subagent mode) the next milestone and its task file | save a finished milestone
  answer <Mn> [--defer AC2,AC3] <text>   (lead) the developer's answer: into plan.md, and back to the same coder;
                           --defer records that the developer approved leaving those criteria undone
  defer <Mn> <AC2,AC3> <reason>   (lead, only with the developer's yes) these criteria stay undone in Mn: no fix
                           rounds or escalation for them; the summary lists them as NOT done, with a follow-up
  fix <Mn> <text> [--to <worker>]   a change to something Mn already landed: a small follow-up milestone, sent
                           straight to the coder who built Mn (no new plan; check, review and summary still apply)
  agents sync [kind...]    install the orch-plan / orch-run / orch-explain / orch-onboard skills so every installed agent sees each one exactly once,
                           and remove old copies (run it after adding a new agent; the installer runs it)
  agents check             check every installed agent sees each orch skill once (not missing, not twice)
  guard [status|--print]   install the pre-push guard: no agent ever pushes to main/master/the default branch
                           (orch start installs it too); status: report it and whether GitHub protects main
  doctor [kind...]         check installed agents against the real tool: version, launch flags, skills, herdr
  sync                     parse .orchestrate/plan.md -> state.json (validates deps, cycles, overlaps). In a workspace
                           (plan header `Repos: frontend, backend`): writes and syncs each repo's own plan; then
                           milestone commands go to that milestone's repo, the others run in every repo
  start                    create/switch to the feature branch (plan `Branch:`); create worker worktrees (worktree mode)
  status [--json]          table of workers + tasks; prints ALL_DONE or STUCK when relevant. --json: the run summary
                           both views read (milestones with their plain description, agents, counts, time, cost)
  view [--lan] [--port N] [--no-open] [--bg]
                           the run as a live picture in your browser (view only): milestone graph, agents, details,
                           "needs you" alert, time and cost, replay. --lan: also from your phone, with a secret link
  view stop|status|herdr-config|plugin link|key|unlink|refresh|app link|unlink
                           stop it / show its link / sidebar lines for herdr's config / the optional herdr plugin
  board [--once] [--tab milestones|agents|tokens|skills] [--agent <name>]   the run as text, redrawn when it changes: for
                           a herdr pane or popup (any terminal); tabs Milestones, Agents, Tokens, Skills ([tab], [←→] or 1-4);
                           [f] or [enter] on a milestone shows its changed files, [enter] on a file its diff;
                           [enter] on an agent its details (tokens, milestones), [j] there jumps to its pane
  changes [Mn [file]] [--json]  what each milestone changed: files with +/- counts, or one file's diff
                           (live while a coder works, unsaved files included; landed = its commit). Read-only
  sentinel [--json]        Orch Sentinel's findings for this run: what orch meant to do vs what its records show
                           (who likely caused each one), and the choices people made on purpose
  sentinel issue [<check>] the exact GitHub issue text orch would send (no code, paths or names)
  sentinel send [<check>]  send the findings caused by orch now: a comment on the open issue for that check, else
                           a new issue (with gh, signed in); without gh a draft and a pre-filled link
  sentinel tokens [--json] [--last N] [--top N]  token report over the finished runs (drafts) and this run: the
                           biggest costs (milestone, agent, skill, orch's own text, lead), why, and what to change
  report [--json] [--no-tokens]  estimate vs actual time (why longer, who), tokens per milestone, rounds,
                           first-pass rate, wasted work
  tokens [--json]          tokens per milestone (coder, review, fix rounds), the lead and the total, read from each
                           agent's own log (Claude Code, Codex, Pi, agy); "not available" when a log has none
  ready                    free coder slots, FIX jobs (do these first), then READY milestones
  pick <Mn>                first available worker for the task (respects Tier, then Prefer), or NONE (exit 3)
  escalate <Mn> [reason]   out of rounds: one more go on a stronger model, if the team has one (exit 3 if not)
  prepare <Mn> <worker>    reserve worker, put its worktree on the milestone's saved work (detached), print TASKDIR
  setup-done <worker>      mark the worker's worktree as dependency-installed
  send <Mn> <file>         prompt the task's worker to execute TASKDIR/<file> (task.md, fix-1.md, ...)
  poll [secs]              wait for the next event: DONE / REVIEWED / BLOCKED / IDLE / TIMEOUT / GONE / ORPHAN
  bump <Mn> fix|review     count a fix/review round; exit 3 with CAP when the limit is hit
  review <Mn>              snapshot the diff and send it to the reviewer (BUSY exit 3 if reviewer occupied)
  commit <Mn>              save the task's work (shared mode: commit it on the feature branch, which lands it)
  merge <Mn>               squash the milestone, run the check on the result, commit it ONLY if green (CONFLICT 4, CHECK_FAILED 6, HELD 7)
  park <Mn> paused|failed|pending [--lost] [reason]   free the worker, keep its work in a hidden ref (refs/orch/...)
  cooldown <agent> <min> [reason]  bench a worker or the reviewer (reason `gone`: ends once herdr sees it again)
  bench <worker> off [reason] | on   keep a coder out of the run until you turn it back on (survives restarts)
  free <worker>            a coder told to stop (`orch status`: stopping) has stopped: you checked its pane; it
                           takes work again (orch otherwise waits until herdr shows it idle)
  stop [--now]             stop the event manager cleanly (it finishes its current step); `orch resume` starts it again
  doctor --crash           (in a repo) why the event manager last stopped, and the last crash / lost notes
  benchmark <coder>[:model] [reviewer[:model]] [--note "..."]   4 small milestones with real agents (spends
                           credits): hidden tests say how many are correct, next to tokens, rounds and time
  benchmark show           the benchmark rows of this machine (~/.local/share/herdr-orchestra/benchmark/results.md)
  set <Mn> <status> [reason] [--force]  manual override: pending/paused/failed/skipped (others need --force);
                           a coder still working on a paused/failed Mn gets the interrupt key (Esc) and a STOP note,
                           and stays busy ("stopping") until herdr shows it idle
  approve <Mn>             let a milestone held for risky changes land (works while autopilot runs)
  approve <Mn> --lead "<why>"  the lead lets it land itself, with its reason (only when the hold does not need the
                           developer: not for hard to undo, deleted files or secrets files)
  cleanup                  remove clean worker worktrees
  finish [--no-push] [--recheck]  final check (reused if it passed on these exact files), remove the <repo>-wt
                           coder folders, push, open a PR
  write-task <Mn>          generate TASKDIR/task.md from plan.md (+ reports of merged dependencies)
  nudge <Mn>               re-send the current prompt once to an agent that stopped early
  autopilot                the event manager: watches agents, checks, merges, wakes the lead; exits 0 ALL_DONE, 3 when it needs you
  handoff <Mn>             (worktree) save the milestone for review and free its coder for other work
  needs-fix <Mn>           queue the latest review's BLOCKERs as a fix job for the next free coder
  send-job <Mn>            send a queued fix/conflict job to the task's coder (after pick + prepare)
  review-ok <Mn>           record that the reviewer approved Mn
  requeue-review <Mn>      the reviewer vanished mid-review: queue the same round again
  resend <Mn>              re-send a recorded but unconfirmed prompt to the same agent (after a crash)

Exit codes: 2 error · 3 needs you / busy / cap · 4 merge conflict · 5 prompt not delivered (retried later) ·
            6 check fails on the feature branch (nothing committed) · 7 held for approval · 10 poll wait
While `orch autopilot` runs it holds the driver lease: other commands that change the run are refused
(status, ready, pick, report, approve, fix, resume and the lead's events / dispatch / answer still work).
"""

# Env vars a Herdr pane carries. Agents whose tools run in a separate background process (Hermes runs
# every session in one gateway) don't pass them on to their shell tool, so HERDR_ENV can be unset there
# even though the agent sits in a Herdr pane.
HERDR_PANE_ENV = ("HERDR_ENV", "HERDR_PANE_ID", "HERDR_SOCKET_PATH", "HERDR_BIN_PATH")


def sandbox_warnings():
    """Lines warning that this agent's own sandbox blocks what the lead needs: herdr's socket (Codex sets
    CODEX_SANDBOX_NETWORK_DISABLED=1 when its sandbox has no network) or writing the repo's .git. [] when fine."""
    out, codex = [], any(k.startswith("CODEX_") for k in os.environ)
    if os.environ.get("CODEX_SANDBOX_NETWORK_DISABLED") == "1":
        out.append("WARN this pane runs in Codex's sandbox with the network off, so orch's herdr calls from here "
                   "(team up, sending work, waking you) are refused or wait for an approval each time.")
    gd = git_common_dir(Path.cwd())
    if gd:
        try:
            fd, probe = tempfile.mkstemp(dir=gd, prefix=".orch-probe-")
            os.close(fd)
            os.unlink(probe)
        except OSError:
            out.append(f"WARN the repo's .git folder ({short(gd)}) can't be written from this pane, so `orch start` "
                       f"(the branch and the coders' folders) fails here.")
    if out and codex:
        v = (registry(required=False) or {}).get("codex") or {}
        out.append("  Fix: quit this Codex and start it again with orch's command (it opens just those two):\n    "
                   + launch_cmd("codex", v, None, strict=False, role="lead", cwd=Path.cwd()) + "\n  (`orch agents launch codex "
                   "--role lead --model <id>` adds a model; `orch models` lists them)")
    return out


def lead_check():
    """Preflight: is this agent driving Herdr? HERDR_ENV=1 is the fast path; otherwise ask the herdr server."""
    for line in sandbox_warnings():
        print(line)
    if _use_hc():
        tid = os.environ.get("HC_TERMINAL_ID") or "?"
        ok, _, detail = _herdr_json([HC, "ls", "--json"])
        if ok:
            print(f"OK inside a Herdr Desktop terminal (hc, HC_TERMINAL_ID={tid})")
            return
        die("herdr-core (`hc`) not reachable: `hc ls --json` failed"
            + (f" ({detail.splitlines()[-1]})" if detail else "") + ".\n"
            "  Make sure `hc` is on PATH (or set HC=/path/to/hc).")
    if os.environ.get("HERDR_ENV") == "1":
        print(f"OK inside a Herdr pane (HERDR_ENV=1, pane {os.environ.get('HERDR_PANE_ID') or '?'})")
        return
    try:
        r = subprocess.run([HERDR, "pane", "current"], text=True, capture_output=True, timeout=20)
        reachable, detail = r.returncode == 0, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        reachable, detail = False, str(e)
    hermes_fix = ("If the agent is Hermes, its tools run in the Hermes gateway, which does not see the pane's env. "
                  "Add this to ~/.hermes/config.yaml, then restart Hermes:\n"
                  "    terminal:\n      client_env_passthrough: [" + ", ".join(HERDR_PANE_ENV) + "]")
    if reachable:
        print("OK herdr is reachable, but this shell has no HERDR_ENV, so herdr cannot tell which pane is yours.\n"
              "  Carry on; `orch lead whoami` will show the focused pane — confirm it is yours.\n  " + hermes_fix)
        return
    die("Herdr not detected: HERDR_ENV is not 1 and `herdr pane current` failed"
        + (f" ({detail.splitlines()[-1]})" if detail else "") + ".\n"
        "  Start this agent from a Herdr pane, and make sure `herdr` is on PATH (or set HERDR=/path/to/herdr).\n  "
        + hermes_fix)


def herdr_current_pane():
    """(pane id, sure): the pane/terminal this shell runs in. sure=False when HERDR_PANE_ID is unset, so the id
    herdr gave is the FOCUSED pane, which may be another one. (None, False) outside herdr/hc."""
    if _use_hc():
        tid = os.environ.get("HC_TERMINAL_ID")
        return (tid, True) if tid else (None, False)
    pid = os.environ.get("HERDR_PANE_ID")
    if pid:
        return pid, True
    ok, data, out = _herdr_json([HERDR, "pane", "current"])
    if not ok:
        return None, False
    pid = _find_key(data, "pane_id") if data is not None else None
    if not pid:
        pid = (re.search(r'"?pane_id"?\s*[:=]\s*"?([\w:.-]+)', out) or [None, None])[1]
    return pid, False


def name_lead(name, st=None):
    """Give this pane (the lead's own: HERDR_PANE_ID or HC_TERMINAL_ID) the lead's name, so the event manager can
    wake it. The lead runs `orch lead plan`, `orch lead run`, `orch start` and `orch dispatch` from its own pane,
    so the pane they run in is the lead's; nothing depends on the lead obeying a playbook line. Never takes the
    name from another pane that runs an agent, and never renames a worker's or the reviewer's pane.
    Returns (ok, one line to print)."""
    if _use_hc():
        tid = os.environ.get("HC_TERMINAL_ID")
        if not tid:
            return False, ("HC_TERMINAL_ID is not set in this shell, so orch can't tell which terminal is yours and "
                           "did not label it")
        where, data = _hc_target(name)
        if where and data is not None and not _hc_shell_only(data):
            if where == tid:
                return True, f"LEAD    this terminal ({tid}) is `{name}`: the event manager can wake it"
            return False, (f"terminal {where} already has `{name}` and is live, so this terminal ({tid}) was not "
                           f"labeled. If that terminal is not the lead: hc label {where} orch_lead= && "
                           f"hc label {tid} orch_lead={name}")
        for n in list((st or {}).get("workers", {})) + ([st["reviewer"]] if (st or {}).get("reviewer") else []):
            if agent_pane(n) == tid:
                return False, f"this terminal ({tid}) is {n}, not the lead, so it was not labeled `{name}`"
        ok, _, out = _herdr_json([HC, "label", tid, f"orch_lead={name}"])
        if ok:
            return True, f"LEAD    this terminal ({tid}) is `{name}`: the event manager can wake it"
        return False, f"`hc label {tid} orch_lead={name}` failed: {out.splitlines()[-1] if out else 'no answer'}"
    pid = os.environ.get("HERDR_PANE_ID")
    if not pid:
        return False, ("HERDR_PANE_ID is not set in this shell, so orch can't tell which pane is yours and did not "
                       "name it")
    ok, data, _ = _herdr_json([HERDR, "agent", "get", name])
    if ok and data is not None and not _shell_only(data):
        where = _find_key(data, "pane_id")
        if where == pid:
            return True, f"LEAD    this pane ({pid}) is `{name}`: the event manager can wake it"
        if where:
            return False, (f"pane {where} already has the name `{name}` and runs an agent, so this pane ({pid}) was "
                           f"not named. If that pane is not the lead: herdr agent rename {where} old-{name} && "
                           f"herdr agent rename {pid} {name}")
    for n in list((st or {}).get("workers", {})) + ([st["reviewer"]] if (st or {}).get("reviewer") else []):
        if agent_pane(n) == pid:
            return False, f"this pane ({pid}) is {n}, not the lead, so it was not named `{name}`"
    ok, _, out = _herdr_json([HERDR, "agent", "rename", pid, name])
    if ok:
        return True, f"NAMED   this pane ({pid}) is now `{name}`, so the event manager can wake it"
    return False, f"`herdr agent rename {pid} {name}` failed: {out.splitlines()[-1] if out else 'no answer'}"


def lead_missing(st):
    """Why the event manager can't wake this run's lead (herdr has no agent with its name), or None when it can, or
    when there is nothing to check (no lead, `Lead mode: off`, a lead herdr can't watch or reached by pane id)."""
    if not lead_on(st):
        return None
    lead = st["lead"]
    if lead.get("pane") or not lead.get("detect", True):
        return None
    where, _ = herdr_presence(lead["name"])
    return {"agent": None, "shell": "only a plain shell is left in its pane",
            "gone": "herdr has no agent with this name"}[where]


def require_lead(st, doing):
    """`orch start` / `orch dispatch`: a run with a lead must be able to wake it. Name this pane when it is the lead's
    (see name_lead); otherwise refuse, with the exact rename command, before anything changes. The event manager's
    own `orch start` is not checked here (its pane is not the lead's); it warns in its log instead."""
    if os.environ.get("ORCH_DRIVER"):
        return
    why = lead_missing(st)
    if not why:
        return
    name = st["lead"]["name"]
    ok, line = name_lead(name, st)
    if ok and not lead_missing(st):
        print(line)
        return
    pid, sure = herdr_current_pane()
    die(f"NO LEAD: the lead `{name}` can't be woken ({why}), so nobody would hear when work finishes or a coder asks "
        f"something. {doing} was refused; nothing changed.\n"
        f"  {line}.\n"
        f"  If you are the lead, name your own pane, then run it again:  herdr agent rename {pid or '<your pane id>'} "
        f"{name}" + ("" if sure or not pid else "   (that is the FOCUSED pane: check it is yours)") + "\n"
        f"  `orch lead whoami` shows your pane. To run with no lead, put `Lead mode: off` in plan.md and `orch sync`.")


PB_MARK_RE = re.compile(r"^<!-- (/?)(full|start|quick|sides)(?::\s*(.*?))?\s*-->$")
SIDES_NOTE = ("(Section 9a, a check per side or frontend and backend in separate repos, is not printed: orch found only "
              "one app here. If your research found two apps or repos (step 2), run `orch lead plan sides` now and "
              "follow it.)\n\n")
SIDE_MANIFESTS = {"package.json", "pyproject.toml", "requirements.txt", "go.mod", "Cargo.toml", "pubspec.yaml",
                  "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "composer.json", "mix.exs"}


def plan_sides_apply(start=None):
    """Whether the plan playbook's section 9a applies here: a folder of two or more git repos (a git repo itself or
    not), two or more submodules, or two or more app folders with their own manifest (the root, or one or two levels
    down; tracked or not yet added). A wrong yes only prints 2.6k characters; a wrong no costs the lead a step, so
    anything orch can't tell prints it."""
    p = Path(start or Path.cwd()).resolve()
    top = _git_top(p)
    try:
        if find_workspace(p) is not None:
            return True
        for d in {p, top} - {None}:
            if sum((c / ".git").exists() for c in d.iterdir() if c.is_dir()) >= 2:
                return True
        if not top:
            return False
        q = ["git", "-c", "core.quotePath=false", "ls-files", "-z"]
        tracked = subprocess.run(q + ["--stage"], cwd=top, capture_output=True, timeout=60)
        new = subprocess.run(q + ["--others", "--exclude-standard"], cwd=top, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return True
    if tracked.returncode or new.returncode:
        return True
    paths, apps = [], set()
    for e in tracked.stdout.decode(errors="replace").split("\0"):
        meta, _, path = e.partition("\t")
        if meta.startswith("160000"):
            apps.add(path)                              # a submodule
        elif path:
            paths.append(path)
    paths += [f for f in new.stdout.decode(errors="replace").split("\0") if f]
    apps |= {f.rpartition("/")[0] for f in paths if f.count("/") <= 2 and f.rpartition("/")[2] in SIDE_MANIFESTS}
    return len(apps) >= 2


def plan_playbook_part(text, part, sides=True):
    """The plan playbook in parts, so a quick run doesn't read the whole full process:
    "" = the start (role, preflight, research, quick-or-full, plus the `<!-- start -->` blocks of the full part);
    "quick" = the `<!-- quick: title -->` blocks (rules a quick plan uses, word for word from the full process);
    "full" = steps 3 to 10, without the `<!-- sides -->` block (9a) unless `sides`; "sides" = that block alone.
    start + full + sides + the quick run's own steps (first in "quick") is every line of the playbook exactly once."""
    lines = text.splitlines(keepends=True)
    cut = next((i for i, l in enumerate(lines) if l.strip() == "<!-- full -->"), len(lines))
    head, rest = lines[:cut], lines[cut + 1:]
    # the quick run's own steps (in the start part, between <!-- quick-run --> marks) go only to a quick run
    q0 = next((i for i, l in enumerate(head) if l.strip() == "<!-- quick-run -->"), None)
    q1 = next((i for i, l in enumerate(head) if l.strip() == "<!-- /quick-run -->"), None)
    quick_steps = []
    if q0 is not None and q1 is not None and q1 > q0:
        quick_steps, head = head[q0 + 1:q1], head[:q0] + head[q1 + 1:]
    blocks, out, cur, title, side, in_side = {"start": [], "quick": []}, [], None, "", [], False
    for l in rest:
        m = PB_MARK_RE.match(l.strip())
        if m and m.group(2) == "sides":
            in_side = not m.group(1)
            if in_side and not sides:
                out.append(SIDES_NOTE)
            continue
        if in_side:
            side.append(l)
            if not sides:
                continue
        if m and m.group(2) in ("start", "quick"):
            if not m.group(1):
                cur, title, buf = m.group(2), m.group(3) or "", []
                if cur == "start":
                    out.append(f"({title}: printed at the start of this playbook by `orch lead plan`; apply it "
                               f"here.)\n")
            else:
                blocks[cur].append((title, buf))
                cur = None
            continue
        if cur:
            buf.append(l)
        if cur != "start":
            out.append(l)
    if part == "full":
        return "".join(out)
    if part == "sides":
        return "".join(side)
    if part == "quick":
        return ((f"## A quick run, step by step (the rest of step 2b)\n{''.join(quick_steps)}\n" if quick_steps else "")
                + "".join(f"## {t}\n{''.join(b)}\n" for t, b in blocks["quick"]))
    return "".join(head) + "".join(f"\n## {t} (from the full process)\n{''.join(b)}" for t, b in blocks["start"])


# which rows of the run playbook's event table belong to each lead event kind
EVENT_ROWS = {"ready": "READY", "merged": "MERGED", "paused": "PAUSED", "failed": "FAILED", "held": "HELD",
              "worker-lost": "WORKER-LOST", "herdr-restart": "HERDR-RESTART", "needs-answer": "NEEDS-ANSWER",
              "escalated": "ESCALATED", "auto-dispatched": "AUTO-DISPATCHED", "stopped": "STOPPED",
              "all_done": "ALL_DONE", "finished": "FINISHED"}


def run_playbook_part(text, name):
    """A piece of the run playbook: `rules` (the hard rules), `ALL_DONE` (section 3, whole) or an event kind (its
    rows of the event table, word for word). Lets the lead act on a wake-up without reading the whole playbook."""
    key = name.strip().lower()
    secs = re.split(r"(?m)^(?=## )", text)
    if key in ("rules", "hard rules"):
        return next((x for x in secs if x.startswith("## Hard rules")), "")
    if key in ("short", "rules short"):
        return next((x for x in secs if x.startswith("## Rules in short")), "")
    if key in ("developer", "2b"):
        return next((x for x in secs if x.startswith("## 2b.")), "")
    if key in ("all_done", "all-done", "3"):
        return next((x for x in secs if x.startswith("## 3. ALL_DONE")), "")
    kind = EVENT_ROWS.get(key, key.upper())
    rows = [l for l in text.splitlines() if re.match(rf"^\| (`[A-Z_-]+[^`]*`, )*`{re.escape(kind)}\b", l)
            or (kind == "STOPPED" and l.startswith("| `STOPPED`"))]
    if kind == "STOPPED":
        rows += [l for l in text.splitlines() if l.startswith(("| `orch status` starts with", "**Red baseline.**",
                                                               "**Why did the event manager stop?**"))]
    return "\n".join(rows) + ("\n" if rows else "")


RUN_GO_SKIP = ("## Rules in short", "## 2. ", "## 2b.", "## 3. ")


def run_playbook_go(text):
    """What `orch lead run` prints when the developer says go: the playbook without the parts that `orch events`
    prints exactly when they are needed (the event table, ALL_DONE) and without the part for the developer's
    messages during a run (`orch lead run` prints that once a run is going)."""
    secs = re.split(r"(?m)^(?=## )", text)
    return ("".join(x for x in secs if not x.startswith(RUN_GO_SKIP))
            + "\n## Later in the run\nOn a wake-up, `orch events` prints the steps for its events (section 2 of this "
              "playbook) and, when every milestone has landed, section 3 (ALL_DONE). When the developer writes to you "
              "during the run, run `orch lead run` again: it prints the part for that. `orch lead run --section "
              "<EVENT | ALL_DONE | rules>` prints one part again.\n")


def run_going(st):
    """A run of this plan has started (something was dispatched) and the lead runs it through events."""
    return bool(st) and lead_on(st) and bool(st.get("tasks")) and (
        not plan_not_started(st) or any(t.get("go") for t in st["tasks"].values()))


def run_playbook_mid(text, st):
    """What `orch lead run` prints while a run is going (the developer wrote to the lead): the hard rules, the part
    for the developer's messages, the steps for every event open now, and ALL_DONE once every milestone landed."""
    secs = re.split(r"(?m)^(?=## )", text)
    intro = secs[0] if not secs[0].startswith("## ") else ""
    evs = [e for e in st.get("lead_events", []) if event_open(st, e)]
    kinds = list(dict.fromkeys([e["kind"] for e in evs] + (["ready"] if undispatched(st) else [])))
    done = all(st["tasks"][k]["status"] in ("merged", "skipped") for k in st["order"])
    out = [f"RUN IN PROGRESS on {st.get('branch')}: the developer's message is input to this run (an answer, an "
           f"approval, a change of team or model). Section 1 (go) is over: never run `orch start` or dispatch again "
           f"unless a step below says so.\n\n", intro,
           run_playbook_part(text, "rules"), next((x for x in secs if x.startswith("## Context budget")), ""),
           run_playbook_part(text, "developer")]
    rows = "".join(run_playbook_part(text, k) for k in kinds if k != "all_done")
    if rows:
        out.append("## Events open now (from section 2)\n| Event | What you do |\n|---|---|\n" + rows + "\n")
    if done or "all_done" in kinds:
        out.append(run_playbook_part(text, "ALL_DONE"))
    out.append("Any other event: `orch lead run --section <EVENT>` prints its steps; `orch events` lists what is "
               "open.\n")
    return "".join(out)


def lead_run_state():
    """`orch lead run` runs outside the repo commands: the state of this repo's run (binding ROOT, ORCH and STATE to
    it), or None when there is no run here."""
    global ROOT, ORCH, STATE
    with contextlib.suppress(Exception):
        p = _repo_state_path()
        if p:
            ROOT, ORCH, STATE = p.parent.parent, p.parent, p
            return load()
    return None


def lead_rules_seen():
    """The lead was just given the full hard rules (`orch lead run`): its next wake-ups print the short form."""
    with contextlib.suppress(Exception):
        if STATE and STATE.exists():
            with state_lock():
                s_ = load()
                if lead_on(s_):
                    s_["lead_rules"] = now()
                    save(s_)


def lead_name_here():
    """(state or None, the lead's name) for the repo this runs in: plan.md's `Lead:` first (it is what the developer
    wrote, even before `orch sync`), then the run's state.json, else `lead`. Never fails."""
    st, name = None, None
    with contextlib.suppress(Exception):
        r = git("rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
        if r.returncode == 0:
            o = Path(r.stdout.strip()).parent / ".orchestrate"
            if (o / "state.json").exists():
                st = json.loads((o / "state.json").read_text())
            if (o / "plan.md").exists():
                m = re.search(r"(?mi)^Lead:[ \t]*([\w.-]+)", (o / "plan.md").read_text())
                if m and m.group(1).lower() != "none":
                    name = m.group(1)
            if not name and st:
                name = (st.get("lead") or {}).get("name")
    return st, name or "lead"


def lead_self_name():
    """`orch lead plan` / `orch lead run` (not a wake-up's --section): name the pane they run in as the lead. The
    name is the plan's `Lead:` (plan.md, else state.json), else `lead`. Prints one line; never fails."""
    st, name = lead_name_here()
    if _use_hc():
        if not os.environ.get("HC_TERMINAL_ID"):
            print(f"LEAD    label your terminal `{name}` (HC_TERMINAL_ID is unset): "
                  f"hc label <your terminal address> orch_lead={name}\n")
            return
        ok, line = name_lead(name, st)
        print(line + ("" if ok else f"\n  Label your terminal `{name}` before `orch start`.") + "\n")
        return
    if not os.environ.get("HERDR_PANE_ID"):
        pid, _ = herdr_current_pane()
        if pid:
            print(f"LEAD    name your pane `{name}` (HERDR_PANE_ID is unset, so orch can't tell which pane is yours): "
                  f"`orch lead whoami`, then herdr agent rename <your pane id> {name}\n")
        return
    ok, line = name_lead(name, st)
    print(line + ("" if ok else f"\n  Name your pane `{name}` before `orch start`: `orch lead whoami` shows it.") + "\n")


def cmd_lead(args):
    """orch lead plan|run -> print the lead playbook; orch lead whoami -> this pane + how to name it `lead`."""
    args = list(args)
    agent_flag(args, "usage: orch lead plan|run [--agent <kind>]")    # which agent leads, when orch can't tell
    sub = args[0] if args else ""
    if sub in ("plan", "run"):
        pb = asset(f"playbooks/{sub}.md") or die(f"playbooks/{sub}.md not found next to orch or in the install")
        part = args[1] if len(args) > 1 else ""
        if sub == "plan" and part not in ("", "quick", "full", "prototype", "sides"):
            die("usage: orch lead plan [quick | full | prototype | sides]")
        if sub == "plan" and part == "sides":           # 6.61.1: section 9a, for a feature over two apps or repos
            print(plan_playbook_part(pb.read_text(), "sides"), end="")
            return
        if sub == "plan" and part == "prototype":       # 6.56.0: read only by a plan that needs a UI preview
            print((asset("playbooks/prototype.md") or die("playbooks/prototype.md not found")).read_text(), end="")
            return
        if sub == "run" and part not in ("", "--section"):
            die("usage: orch lead run [--section <EVENT | ALL_DONE | rules>]")
        if sub == "plan" and not part:
            auto_update_at_plan()       # a new feature starts on the newest release (never during a run)
        if sub == "run" and part == "--section":
            print(run_playbook_part(pb.read_text(), args[2] if len(args) > 2 else ""), end="")
            return
        if sub == "run" and asked_before_plan():
            print(ASKED_NOTE, end="")
            return
        label = f"{sub} ({part})" if part else sub
        subagent = current_mode()[0] == "subagent"
        if subagent and sub == "run":
            pi_agents_refresh()
            pb = asset("playbooks/subagent.md") or die("playbooks/subagent.md not found next to orch or in the install")
            label = "run (subagent mode)"
        print(f"herdr-orchestra {installed_version()} — lead playbook: {label}\n")
        if not subagent:
            for line in sandbox_warnings():
                print(line)
        if not part and not subagent:
            lead_self_name()
        guard_ensure(say_changes=False)     # no agent pushes to main: the repo refuses it from the start
        if sub == "plan":
            print(archive_finished_plan(), end="")   # the new plan goes in plan.md, never under another name
        if sub == "plan" and not part:
            print(picker_note(lead_kind()), end="")
            print(onboard_plan_note(), end="")      # a project never set up for its agents: set it up first
            print(profiles_plan_note(), end="")     # the project's specialists (.orchestrate/profiles.md), if any
        if subagent and sub == "plan":
            print(SUBAGENT_PLAN_NOTE, end="")
        if sub == "plan":
            print(plan_playbook_part(pb.read_text(), part, sides=part != "full" or plan_sides_apply()), end="")
        elif subagent:
            print(pb.read_text(), end="")
        else:
            st = lead_run_state()
            print(run_playbook_mid(pb.read_text(), st) if run_going(st) else run_playbook_go(pb.read_text()), end="")
            lead_rules_seen()
        return
    if sub == "onboard":
        pb = asset("playbooks/onboard.md") or die("playbooks/onboard.md not found next to orch or in the install")
        root = onboard_root() or die("not inside a git repository: run it in the repo to set up")
        if find_workspace(Path.cwd()) is not None:
            die("this folder is a workspace of several repos: run `orch lead onboard` inside each repo")
        hide_orch_dir(root)                    # the lead may write .orchestrate/profiles.md: never committed
        r = onboard_scan(root)
        print(f"herdr-orchestra {installed_version()} — lead playbook: onboard\n")
        print(picker_note(lead_kind()), end="")
        print("WHAT ORCH FOUND (`orch onboard --json` has all of it):")
        gaps = skill_gaps(root)
        print("\n".join("  " + l for l in onboard_report_lines(r))
              + ("\n  Skill gaps (the plan's): " + "; ".join(f"{m}: {w}" for m, w in gaps) if gaps else "")
              + "\n")
        print(pb.read_text(), end="")
        return
    if sub == "check":
        lead_check()
        return
    if sub == "whoami":
        if _use_hc():
            tid = os.environ.get("HC_TERMINAL_ID")
            if not tid:
                die("HC_TERMINAL_ID is not set in this shell — start this agent from a Herdr Desktop terminal.")
            ok, data, out = _herdr_json([HC, "get", "--json", tid])
            if not ok:
                die(f"`hc get --json {tid}` failed" + (f": {out.splitlines()[-1]}" if out else ""))
            status = _hc_status(data) or "unknown"
            print(f"TERMINAL {tid} agent_status={status}")
            st, name = lead_name_here()
            named, line = name_lead(name, st)
            print(line)
            if not named:
                print(f"This terminal is YOU (the lead). Label it:  hc label {tid} orch_lead={name}")
            print(f"Write `Lead: {name} (<your kind>)` in the plan header, and never prompt this terminal.")
            return
        try:
            r = subprocess.run([HERDR, "pane", "current"], text=True, capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            die(f"herdr pane current failed: {e}")
        if r.returncode != 0:
            die("not inside a herdr pane (`herdr pane current` failed) — start this agent from a Herdr pane: "
                + (r.stdout + r.stderr).strip())
        if not os.environ.get("HERDR_PANE_ID"):
            print("NOTE: HERDR_PANE_ID is not set in this shell, so herdr reported the FOCUSED pane. "
                  "Check it is the pane you are running in before renaming it.")
        out = r.stdout.strip()
        try:
            pane = json.loads(out)["result"]["pane"]
            pid, status = pane.get("pane_id"), pane.get("agent_status", "unknown")
            print(f"PANE {pid} agent_status={status}")
        except (ValueError, KeyError, TypeError):
            pid = (re.search(r'"?pane_id"?\s*[:=]\s*"?([\w:.-]+)', out) or [None, None])[1]
            print(out)
        named = False
        st, name = lead_name_here()
        if os.environ.get("HERDR_PANE_ID"):
            named, line = name_lead(name, st)
            print(line)
        if not named:
            print(f"This pane is YOU (the lead). Name it:  herdr agent rename {pid or '<pane id>'} {name}")
        print(f"Write `Lead: {name} (<your kind>)` in the plan header, and never prompt this pane.")
        return
    die("usage: orch lead plan | run | onboard | check | whoami")


def manifest_path():
    return Path.home() / ".local/share/herdr-orchestra" / "manifest.txt"


def short(p):
    """~/path for display."""
    p = str(p)
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


def manifest_lines():
    mf = manifest_path()
    return mf.read_text().splitlines() if mf.exists() else []


def manifest_write(lines):
    mf = manifest_path()
    mf.parent.mkdir(parents=True, exist_ok=True)
    seen, out = set(), []
    for line in lines:
        if line and line not in seen:
            seen.add(line)
            out.append(line)
    mf.write_text("".join(line + "\n" for line in out))


def manifest_record(*paths):
    """Append paths to the installer's manifest so `install.sh --uninstall` removes them."""
    manifest_write(manifest_lines() + [str(p) for p in paths])


def _copy_asset(src, dst):
    """Copy src -> dst, creating parents. True if dst was created or changed."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.read_bytes() == src.read_bytes():
        return False
    shutil.copy2(src, dst)
    return True


SHARED_SKILLS = "~/.agents/skills"   # read by several tools; used when it doesn't make a second copy
SHARED_COMMANDS = ("~/.config/opencode/commands", "opencode-commands")   # written even before OpenCode is installed


def shipped_skills():
    src = asset("skills") or die("skills/ not found next to orch or in the install")
    return sorted(p.name for p in src.iterdir() if (p / "SKILL.md").exists() and p.name.startswith("orch-"))


def shipped_commands(flavor):
    src = asset(flavor)
    return sorted(f.name for f in src.glob("orch-*.md")) if src else []


def _dirs(v, key):
    return [expand(d) for d in v.get(key, []) or []]


def _same(d):
    """A folder's identity: two paths that are one folder (a symlinked skills folder) count once."""
    return os.path.realpath(d)


def agent_reads(v, what):
    """Every global folder the tool reads skills (or slash commands) from: `skills_reads` / `commands_reads`
    plus the folders the registry installs into. Order kept, no repeats (a symlink to a listed folder is the
    same folder)."""
    out, seen = [], set()
    for d in _dirs(v, f"{what}_reads") + _dirs(v, f"{what}_dirs"):
        if _same(d) not in seen:
            seen.add(_same(d))
            out.append(d)
    return out


def pick_dirs(agents, shared=None):
    """agents: [(kind, reads, candidates, one_wins)]. Pick the fewest folders to write so every agent reads exactly
    one copy (an agent with one_wins shows a skill once even when two folders have it, so two copies are fine).
    Returns (chosen folders, {kind: [folders it reads a copy from]}). Prefers the shared folder, then the folders
    each agent lists first. When no exact choice exists, the fewest agents with two copies."""
    import itertools
    pool = []
    for _, reads, cands, _ in agents:
        for d in cands:
            if _same(d) not in {_same(p) for p in pool}:
                pool.append(d)
    if shared is not None and _same(shared) not in {_same(p) for p in pool}:
        pool.append(shared)
    if not agents:
        return ([shared] if shared is not None else []), {}

    def rank(d):
        return min((c.index(d) for _, _, c, _ in agents if d in c), default=9)

    best = None
    for n in range(1, len(pool) + 1):
        for combo in itertools.combinations(pool, n):
            s = {_same(d) for d in combo}
            seen = [(len(s & {_same(d) for d in reads}), ow) for _, reads, _, ow in agents]
            cost = (sum(c == 0 for c, _ in seen), sum(c > 1 and not ow for c, ow in seen), n,
                    0 if shared is not None and _same(shared) in s else 1, sum(rank(d) for d in combo))
            if best is None or cost < best[0]:
                best = (cost, combo)
        if best and best[0][:2] == (0, 0):
            break                                   # bigger sets only cost more
    chosen = list(best[1])
    ids = {_same(d) for d in chosen}
    return chosen, {k: [d for d in reads if _same(d) in ids] for k, reads, _, _ in agents}


def _ours(p):
    """Is this skill folder / command file one of orch's thin wrappers (so safe to remove)?"""
    f = p / "SKILL.md" if p.is_dir() else p
    try:
        text = f.read_text(errors="replace") if f.is_file() else ""
    except OSError:
        return False
    # every version's skills and commands: thin wrappers say "orch lead", the first (4.0) skills "Orchestrator step",
    # orch-explain (6.9) carries its playbook, whose heading is "Simple & Visual Explanation Playbook"
    return "orch lead" in text or "Orchestrator step" in text or "Simple & Visual Explanation Playbook" in text


def _remove(p):
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    else:
        p.unlink()


def sync_plan(reg, installed):
    """What `orch agents sync` writes: {(kind of item, folder): flavor}, plus the per-agent view."""
    agents = [(k, agent_reads(v, "skills"), _dirs(v, "skills_dirs") or agent_reads(v, "skills"),
               bool(v.get("skills_one_wins")))
              for k, v in reg.items() if installed[k]]
    agents = [a for a in agents if a[1]]
    sdirs, sview = pick_dirs(agents, expand(SHARED_SKILLS))
    flavor, cagents = {}, []
    for k, v in reg.items():
        if not installed[k] or not agent_reads(v, "commands"):
            continue
        cands = _dirs(v, "commands_dirs") or agent_reads(v, "commands")
        for d in cands:
            flavor.setdefault(d, v.get("commands_from", "claude-commands"))
        cagents.append((k, agent_reads(v, "commands"), cands, False))
    shared = expand(SHARED_COMMANDS[0])
    flavor.setdefault(shared, SHARED_COMMANDS[1])
    cdirs, cview = pick_dirs(cagents, shared)
    return sdirs, sview, [(d, flavor[d]) for d in cdirs], cview


def agents_sync(reg, installed, want=None):
    """Copy the orch skills/commands so that every installed agent reads exactly one copy, and remove orch's
    copies from every other folder (old folders, renamed or dropped skills). Idempotent; keeps the uninstall
    manifest in step. Prints a status table."""
    if want is not None:
        for k in sorted(want):
            if not installed.get(k):
                print(f"skip {k:<9} not installed")
    was_ok = {k: all(st == "ok" for _, st in agent_assets(v)) for k, v in reg.items() if installed[k]}
    sdirs, sview, cdirs, cview = sync_plan(reg, installed)
    skills = shipped_skills()
    keep, changed_dirs = set(), set()
    for d in sdirs:
        src = asset("skills")
        for s in skills:
            if _copy_asset(src / s / "SKILL.md", d / s / "SKILL.md"):
                changed_dirs.add(d)
            keep.add(d / s)
    for d, fl in cdirs:
        src = asset(fl)
        for name in shipped_commands(fl):
            if _copy_asset(src / name, d / name):
                changed_dirs.add(d)
            keep.add(d / name)

    # Remove the copies that make a tool list a skill twice: orch's copies in any folder an installed agent
    # reads (or used to read: old_dirs) that is not a chosen one, and skills orch no longer ships (renamed or
    # dropped) wherever an earlier install put them. A copy in a folder no installed agent reads is left: it
    # shows up nowhere, and it may belong to an agent that is only missing from PATH right now.
    removed = []
    lines = manifest_lines()
    keep_ids = {_same(p) for p in keep}
    read_ids = {_same(d) for k, v in reg.items() if installed[k]
                for d in agent_reads(v, "skills") + agent_reads(v, "commands") + _dirs(v, "old_dirs")}
    current = set(skills) | {n for fl in ("claude-commands", "opencode-commands") for n in shipped_commands(fl)}
    candidates = [Path(p) for p in lines if Path(p).name.startswith("orch-")]
    for k, v in reg.items():
        if installed[k]:
            for d in agent_reads(v, "skills") + agent_reads(v, "commands") + _dirs(v, "old_dirs"):
                if d.is_dir():
                    candidates += [p for p in sorted(d.iterdir()) if p.name.startswith("orch-")]
    for p in candidates:
        if not (p.exists() or p.is_symlink()) or _same(p) in keep_ids or p in removed:
            continue
        if not (str(p) in lines or _ours(p)):
            continue                                # the developer's own orch-... skill
        if p.name in current and _same(p.parent) not in read_ids:
            continue
        _remove(p)
        removed.append(p)
    manifest_write([p for p in lines if Path(p) not in removed] + [str(p) for p in sorted(keep)])

    new = same = 0
    for k, v in reg.items():
        if not installed[k] or (want is not None and k not in want):
            continue
        mine = sview.get(k, []) + [d for d in cview.get(k, [])]
        changed = not was_ok[k] or any(d in changed_dirs for d in mine)
        new += changed
        same += not changed
        parts = []
        if k in sview:
            parts.append("skills: " + (", ".join(short(d) for d in sview[k]) or "NONE"))
        if k in cview:
            parts.append("commands: " + (", ".join(short(d) for d in cview[k]) or "NONE"))
        dup = len(cview.get(k, [])) > 1 or (len(sview.get(k, [])) > 1 and not v.get("skills_one_wins"))
        status = "DUP " if dup else ("NEW " if changed else "ok  ")
        print(f"  {status} {k:<8} {'  '.join(parts)}  {v.get('invoke', 'Run `orch lead plan` and follow it. Feature: <feature>')}")
    for d, what, view in ((expand(SHARED_SKILLS), "skills", sview), (expand(SHARED_COMMANDS[0]), "commands", cview)):
        if d in (sdirs if what == "skills" else [c for c, _ in cdirs]) and not any(d in x for x in view.values()):
            print(f"  {'NEW ' if d in changed_dirs else 'ok  '} {'shared':<8} {what}: {short(d)}")
    for p in removed:
        print(f"  removed  old copy {short(p)}")
    print(f"synced {new + same} agent(s): {new} new, {same} unchanged, {len(removed)} old cop"
          f"{'y' if len(removed) == 1 else 'ies'} removed — every agent sees each skill once. "
          f"Restart running agents so they pick up the skills")


def agent_assets(v):
    """[(text, state)] per skill / slash command an installed agent should see once: state is ok, missing or
    duplicate (the same skill in two folders the tool reads, so it is listed twice)."""
    out = []
    reads = agent_reads(v, "skills")
    for s in shipped_skills() if reads else []:
        copies = [d for d in reads if (d / s / "SKILL.md").exists()]
        out.append(_asset_state(f"skill    {s}", copies[:1] if v.get("skills_one_wins") else copies, reads))
    reads = agent_reads(v, "commands")
    for name in shipped_commands(v.get("commands_from", "claude-commands")) if reads else []:
        copies = [d for d in reads if (d / name).exists()]
        out.append(_asset_state(f"command  {name}", copies, reads))
    return out


def _asset_state(label, copies, reads):
    if not copies:
        return f"{label}  not in {', '.join(short(d) for d in reads)}", "missing"
    if len(copies) > 1:
        return f"{label}  twice: {' and '.join(short(d) for d in copies)}", "duplicate"
    return f"{label}  {short(copies[0])}", "ok"


def cmd_agents(args):
    """orch agents [launch <kind> | check | sync | dirs] -> the agent registry."""
    reg = registry()
    sub = args[0] if args else ""
    installed = {k: bool(shutil.which(v.get("binary", k))) for k, v in reg.items()}
    if sub == "launch":
        rest = args[1:]
        model, role = None, None
        use = "usage: orch agents launch <kind> [--model <id>] [--role coder|reviewer|lead]"
        if "--model" in rest:
            i = rest.index("--model")
            model = rest[i + 1] if len(rest) > i + 1 else die(use)
            del rest[i:i + 2]
        if "--role" in rest:
            i = rest.index("--role")
            role = rest[i + 1] if len(rest) > i + 1 else die(use)
            if role not in ("coder", "reviewer", "lead"):
                die(f"--role must be coder, reviewer or lead, got {role!r} — {use}")
            del rest[i:i + 2]
        kind = rest[0] if rest else die(use)
        v = reg.get(kind) or die(f"unknown agent kind {kind!r} — known: {', '.join(reg)} "
                                 f"(add it in {user_agents_file()})")
        print(launch_cmd(kind, v, model, role=role, worker=role in ("coder", "reviewer")))
        return
    if sub == "dirs":           # the folders `orch agents sync` writes: <skills|commands>\t<dir>[\t<commands_from>]
        sdirs, _, cdirs, _ = sync_plan(reg, installed)
        for d in sdirs:
            print(f"skills\t{d}")
        for d, fl in cdirs:
            print(f"commands\t{d}\t{fl}")
        return
    if sub == "check":
        bad = {"missing": 0, "duplicate": 0}
        for k, v in reg.items():
            if not installed[k]:
                continue
            for text, state in agent_assets(v):
                if state != "ok":
                    bad[state] += 1
                print(f"{ {'ok': 'ok       ', 'missing': 'MISSING  ', 'duplicate': 'DUPLICATE'}[state]} {k:<9} {text}")
        if bad["missing"] or bad["duplicate"]:
            print(", ".join(f"{n} {w}" for w, n in bad.items() if n) + " — run: orch agents sync"
                  + (" (a duplicate means the tool lists that skill twice)" if bad["duplicate"] else ""))
            sys.exit(1)
        return
    if sub == "sync":
        want = {k.lower() for k in args[1:]} if len(args) > 1 else None
        if want:
            unknown = sorted(want - set(reg))
            if unknown:
                die(f"unknown agent kind {', '.join(unknown)} — known: {', '.join(reg)} "
                    f"(add it in {user_agents_file()})")
        agents_sync(reg, installed, want)
        return
    if sub:
        die("usage: orch agents [launch <kind> | check | sync | dirs]")
    print(f"{'kind':<9} {'installed':<9} {'detect':<6} {'verified':<8} {'roles':<22} launch")
    for k, v in reg.items():
        print(f"{k:<9} {'yes' if installed[k] else 'no':<9} {'yes' if v.get('herdr_detect', True) else 'no':<6} "
              f"{'yes' if v.get('verified') else 'no':<8} {','.join(v.get('roles', [])):<22} "
              f"{v.get('launch', v.get('binary', k))}")
    missing = [k for k, v in reg.items()
               if installed[k] and any(st != "ok" for _, st in agent_assets(v))]
    if missing:
        print(f"\n{', '.join(missing)}: orch skills (orch-plan/orch-run/orch-explain/orch-onboard) missing or listed twice — run: orch agents sync")
    print(f"\nOverride or add kinds in {user_agents_file()}")


def _probe(cmd, timeout=15):
    try:
        r = subprocess.run(cmd if isinstance(cmd, list) else shlex.split(cmd), text=True, capture_output=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout + r.stderr
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        return None, str(e)


def doctor_kind(kind, v, full=True):
    """[(ok, message)] for one installed agent kind, or None if its binary isn't on PATH. Read-only."""
    binary = v.get("binary", kind)
    if not shutil.which(binary):
        return None
    out = []
    if full:
        vcmd = v.get("version_cmd") or f"{binary} --version"
        code, text = _probe(vcmd)
        first = next((l.strip() for l in text.splitlines() if l.strip()), "")
        out.append((True, f"version: {first}" if code == 0 and first else f"version: unknown (`{vcmd}` failed)"))
    hcmd = v.get("help_cmd") or f"{binary} --help"
    code, help_ = _probe(hcmd)
    flags = []
    for key in ("launch", "review_launch", "lead_flags"):
        try:
            launch = shlex.split(v.get(key) or binary) if key != "lead_flags" else [binary] + shlex.split(v.get(key) or "")
        except ValueError:
            launch = [binary]
        for f in (tok.split("=")[0] for tok in launch[1:] if tok.startswith("-")):
            if f not in flags:              # one line per flag, even when a command repeats it (codex -c ... -c ...)
                flags.append(f)
    for key in ("launch", "review_launch"):
        for part in v.get("launch_needs") or [] if v.get(key) else []:
            if part not in v[key]:
                out.append((False, f"{key} has no `{part}`: without it orch's commands fail inside {kind} (its sandbox "
                                   f"blocks them) — keep it in your own launch in {short(user_agents_file())}"))
    for fl in flags:
        if code is None:
            out.append((False, f"launch flag {fl}: `{hcmd}` did not run ({help_.strip()[:80]})"))
        elif re.search(rf"(?<![\w-]){re.escape(fl)}(?![\w-])", help_):
            out.append((True, f"launch flag {fl} is listed in `{hcmd}`"))
        else:
            out.append((False, f"launch flag {fl} is NOT in `{hcmd}` — the launch command in the registry may be out "
                               f"of date (override it in {short(user_agents_file())})"))
    if full:
        for text, st in agent_assets(v):
            out.append((st == "ok", " ".join(text.split()) + ("" if st == "ok" else
                                                               f" ({st}) — run `orch agents sync`")))
        if v.get("herdr_detect", True):
            code, txt = _probe([HERDR, "agent"])
            if code == 0:
                ok = bool(re.search(rf"(?<![\w-]){re.escape(kind)}(?![\w-])", txt))
                out.append((ok, "herdr knows this kind" if ok else
                            "herdr does not list this kind (`herdr agent`): set herdr_detect = false for it"))
            else:
                out.append((True, "herdr not reachable here: detection not checked"))
    return out


def cmd_doctor_crash(args):
    """orch doctor --crash -> the last crash, stop and lost notes of this run, and, when the event manager is not
    running, why it stopped (looked up in the computer's own log, for this run's processes only)."""
    with state_lock():
        st = load()
        dead = None if driver_alive() else note_dead_manager(st)
    m = (st.get("run") or {}).get("manager") or {}
    print(f"{run_tag(st)} event manager: " + (f"running ({driver_line(driver_info())})" if driver_alive() else
          "not running" + (f"; last one ended {_clock(m['ended']['ts'])}: {m['ended'].get('how')}"
                           + (f" — {m['ended']['reason']}" if m['ended'].get('reason') else "")
                           if m.get("ended") else "")))
    if dead:
        print(dead)
    lines = last_crash_lines()
    print("Last notes in .orchestrate/autopilot.log:" if lines else "No crash, stop or lost notes in autopilot.log yet.")
    for l in lines:
        print("  " + l)
    shots = sorted((ORCH / "crash").glob("*.txt"), key=lambda p: p.stat().st_mtime)[-5:] if (ORCH / "crash").is_dir() else []
    if shots:
        print("Saved agent screens (.orchestrate/crash/):")
        for p in shots:
            print(f"  {p.name}")


def cmd_doctor(args):
    """orch doctor [kind...] -> check each installed agent against the real tool (version, launch flags, skills,
    herdr detection). Read-only. Exit 1 if anything is broken."""
    reg = registry()
    kinds = [k.lower() for k in args] or list(reg)
    broken = 0
    for k in kinds:
        if k not in reg:
            print(f"BROKEN  {k}: not in the agent registry (add it in {short(user_agents_file())})")
            broken += 1
            continue
        res = doctor_kind(k, reg[k])
        if res is None:
            print(f"skip    {k}: `{reg[k].get('binary', k)}` is not installed")
            continue
        bad = [m for ok, m in res if not ok]
        broken += bool(bad)
        if str(reg[k].get("compact") or "").strip():      # information only: no compacting is never "broken"
            cmd, why = compact_command({}, k)
            res.append((True, f"compact: {cmd} between milestones (coders and the reviewer)" if cmd else
                        f"compact: not sent — {why}"))
        print(f"{'BROKEN' if bad else 'ok':<7} {k}" + ("" if reg[k].get("verified") else "  (registry entry unverified)"))
        for ok, m in res:
            print(f"    {'ok ' if ok else 'BAD'} {m}")
    if guard_root():
        rep = guard_report()
        bad = [m for ok, m in rep if not ok]
        broken += bool(bad) and not args    # `orch doctor <kind>` checks agents only; plain `orch doctor` checks all
        print(f"{'BROKEN' if bad else 'ok':<7} main guard (no agent pushes to main)")
        for ok, m in rep:
            print(f"    {'ok ' if ok else 'BAD'} {m}")
    if not args:
        print(doctor_views_line())
    sys.exit(1 if broken else 0)


def doctor_views_line():
    """Which run views this herdr supports: sidebar names 0.6.3, sidebar rows and the plugin popup 0.7.4."""
    try:
        r = subprocess.run([HERDR, "--version"], text=True, capture_output=True, timeout=HERDR_TIMEOUT_S)
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", r.stdout + r.stderr)
    except (OSError, subprocess.TimeoutExpired):
        m = None
    v = tuple(int(x) for x in m.groups()) if m else None
    if v is None:
        return ("views   herdr not found: `orch view` (browser) and `orch board` work; agent names in herdr's "
                "sidebar need herdr 0.6.3+")
    hv = ".".join(map(str, v))
    if v >= (0, 7, 4):
        return (f"views   ok  herdr {hv}: sidebar names, sidebar rows (`orch view herdr-config`), board popup plugin "
                f"(`orch view plugin link`); `orch view` and `orch board` always work")
    if v >= (0, 6, 3):
        return (f"views   ok  herdr {hv}: sidebar names; the extra sidebar rows and the board popup need herdr 0.7.4+ "
                f"(`orch view` and `orch board` work)")
    return f"views   herdr {hv} is too old for sidebar names (0.6.3+); `orch view` and `orch board` work"


def installed_version():
    for p in (Path(__file__).resolve().parent.parent / "VERSION",
              Path.home() / ".local/share/herdr-orchestra/current/VERSION"):
        if p.exists():
            return p.read_text().strip()
    return "unknown"


# ---------------------------------------------------------------- updates: notice, `orch update`, auto-update
UPDATE_REPO = os.environ.get("ORCH_REPO") or "arunnarangali/herdr-orchestra"
UPDATE_CHECK_S = 24 * 3600      # ask for the latest release at most once a day
UPDATE_NET_S = 3                # ...and never wait longer than this for the answer


def share_dir():
    return Path(os.environ.get("ORCH_SHARE") or Path.home() / ".local/share/herdr-orchestra")


def settings_load():
    try:
        data = json.loads((share_dir() / "settings.json").read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def settings_save(data):
    with contextlib.suppress(OSError):
        share_dir().mkdir(parents=True, exist_ok=True)
        tmp = share_dir() / "settings.json.tmp"
        tmp.write_text(json.dumps(data, indent=1))
        os.replace(tmp, share_dir() / "settings.json")


def auto_update_on():
    env = os.environ.get("ORCH_AUTO_UPDATE", "").lower()
    if env in ("0", "off", "false", "no"):
        return False
    if env in ("1", "on", "true", "yes"):
        return True
    return settings_load().get("auto_update") is True


def ver_tuple(v):
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)$", (v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def release_install():
    """True when this orch is an installed release (~/.local/share/herdr-orchestra/vX.Y.Z), not a git checkout or
    a -dev install: only a release looks for, and moves to, a newer release."""
    here = Path(__file__).resolve().parent.parent
    return here.parent == share_dir().resolve() and here.name == f"v{installed_version()}"


def update_source():
    """Tests: ORCH_UPDATE_SOURCE is a folder with `latest` (a tag) and one release tree per tag (<tag>/install.sh)."""
    src = os.environ.get("ORCH_UPDATE_SOURCE")
    return Path(src) if src else None


def fetch_latest(thorough=False):
    """The newest released version as 'X.Y.Z', or None when it can't be reached within UPDATE_NET_S. The daily
    check asks GitHub's API once; `orch update` (thorough) also tries the tag list when the API says no."""
    src = update_source()
    if src:
        try:
            tag = (src / "latest").read_text().strip()
        except OSError:
            return None
        return tag.lstrip("v") if ver_tuple(tag) else None
    import urllib.request
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": "herdr-orchestra"})
        with urllib.request.urlopen(req, timeout=UPDATE_NET_S) as r:
            tag = json.loads(r.read().decode()).get("tag_name", "")
        if ver_tuple(tag):
            return tag.lstrip("v")
    except Exception:
        pass
    if not thorough:
        return None
    try:
        r = subprocess.run(["git", "ls-remote", "--tags", "--refs", f"https://github.com/{UPDATE_REPO}.git"],
                           text=True, capture_output=True, timeout=20,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        tags = [t for t in (x.rsplit("/", 1)[-1] for x in r.stdout.split()) if ver_tuple(t)]
        return max(tags, key=ver_tuple).lstrip("v") if r.returncode == 0 and tags else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def latest_known(force=False):
    """The newest release orch knows of. Asks the network at most once a day (always with force); with no answer
    it stays quiet and asks again a day later. ORCH_NO_UPDATE_CHECK=1: never asks."""
    if os.environ.get("ORCH_NO_UPDATE_CHECK") == "1":
        return None
    s = settings_load()
    if not force and now() - int(s.get("last_check") or 0) < UPDATE_CHECK_S:
        return s.get("latest_seen")
    latest = fetch_latest(thorough=force)
    s = settings_load()
    s["last_check"] = now()
    if latest:
        s["latest_seen"] = latest
    settings_save(s)
    return latest or (None if force else s.get("latest_seen"))


def newer(latest):
    a, b = ver_tuple(latest), ver_tuple(installed_version())
    return bool(a and b and a > b)


def update_notice(network=True):
    """One line when a newer release is out (installed releases only). Never raises, never waits long."""
    try:
        if not release_install() or os.environ.get("ORCH_NO_UPDATE_CHECK") == "1":
            return
        latest = latest_known() if network else settings_load().get("latest_seen")
        if newer(latest):
            print(f"herdr-orchestra {latest} is out (you have {installed_version()}). Run `orch update`.")
    except Exception:
        pass


def workspace_repos(ws):
    """{name: absolute path} of the repos in a workspace (its .orchestrate/workspace.json, written by `orch sync`)."""
    try:
        d = json.loads((Path(ws) / ".orchestrate" / "workspace.json").read_text())
        return {str(k).lower(): str(v) for k, v in (d.get("repos") or {}).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def run_names(root):
    """(workers + reviewer, lead name, workspace) of the run in root, from its state; None when it can't be read."""
    try:
        st = json.loads((Path(root) / ".orchestrate" / "state.json").read_text())
    except (OSError, ValueError):
        return None
    names = set(st.get("workers") or {}) | ({st["reviewer"]} if st.get("reviewer") else set())
    return names, (st.get("lead") or {}).get("name"), st.get("workspace")


def name_clashes(workers, reviewer, lead, workspace):
    """Errors for agent names another run on this machine uses right now: herdr finds agents by name, so two runs
    with a `codex-1` each would send work to the same pane. A shared lead is fine inside one workspace."""
    if os.environ.get("ORCH_NAME_CHECK", "1") == "0":
        return []
    mine = set(workers) | ({reviewer} if reviewer else set()) | ({lead} if lead else set())
    errs = []
    here = ROOT.resolve() if ROOT else None
    for root in active_runs():
        if here and Path(root).resolve() == here:
            continue
        got = run_names(root)
        if not got:
            continue
        theirs, their_lead, their_ws = got
        if their_lead and not (workspace and their_ws == workspace and their_lead == lead):
            theirs = theirs | {their_lead}
        clash = sorted(mine & theirs)
        if clash:
            errs.append(f"{', '.join(clash)}: {'this name is' if len(clash) == 1 else 'these names are'} already used "
                        f"by the run in {root}, which is going now. herdr finds agents by name, so both runs would "
                        f"send work to the same pane. Rename {'it' if len(clash) == 1 else 'them'} in this plan, e.g. "
                        f"`{(ROOT.name if ROOT else 'app')}-{clash[0]}` (`orch team <kind>` picks such names by "
                        f"itself while another run is going)")
    return errs


def team_prefix(names):
    """(prefix, the other run's folder) when a run going on this machine uses one of names, else (None, None).
    The prefix is this repo's folder name."""
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], text=True, capture_output=True, timeout=10)
        here = Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else Path.cwd()
    except (OSError, subprocess.TimeoutExpired):
        here = Path.cwd()
    if os.environ.get("ORCH_NAME_CHECK", "1") == "0":
        return None, None
    for root in active_runs():
        if Path(root).resolve() == here.resolve():
            continue
        got = run_names(root)
        if got and (got[0] | ({got[1]} if got[1] else set())) & set(names):
            return re.sub(r"[^\w.-]", "-", here.name) or "run", root
    return None, None


def active_runs():
    """Repos whose event manager is running on this machine right now (each manager signs in under active/)."""
    live = []
    d = share_dir() / "active"
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        try:
            root = json.loads(f.read_text()).get("root") or ""
            lock = Path(root) / ".orchestrate" / "driver.lock"
            held = False
            if root and lock.exists():
                with open(lock, "a") as fh:
                    try:
                        fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        fcntl.flock(fh, fcntl.LOCK_UN)
                    except OSError:
                        held = True
            if held:
                live.append(root)
            else:
                f.unlink(missing_ok=True)          # that manager is gone
        except (OSError, ValueError):
            continue
    return live


def sign_in_manager():
    """The event manager tells the machine it is running, so no auto-update happens under a run."""
    with contextlib.suppress(OSError):
        d = share_dir() / "active"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{os.getpid()}.json"
        f.write_text(json.dumps({"pid": os.getpid(), "root": str(ROOT), "started": now()}))
        import atexit
        atexit.register(lambda: f.unlink(missing_ok=True))


def changelog_lines(version, limit=8):
    """The headline of each changelog entry for a version, from the installed CHANGELOG.md."""
    p = share_dir() / "current" / "CHANGELOG.md"
    if not p.exists():
        return []
    out, on, tests = [], False, False
    for line in p.read_text(errors="replace").splitlines():
        if line.startswith("## "):
            if on:
                break
            on = line.startswith(f"## [{version}]")
            continue
        if line.startswith("### "):
            tests = line.strip().lower() == "### tests"
            continue
        if on and not tests and line.startswith("- "):
            m = re.match(r"- \*\*(.+?)\*\*", line)
            out.append((m.group(1) if m else line[2:]).rstrip(".")[:110])
    return out[:limit] + ([f"... ({len(out) - limit} more: CHANGELOG.md)"] if len(out) > limit else [])


def update_log(msg):
    with contextlib.suppress(OSError):
        with open(share_dir() / "update.log", "a") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")


def install_version(version, quiet=False):
    """Install release `version` ('X.Y.Z') with that release's own install.sh. Returns (ok, message). The installer
    switches the `current` link only at its end, so a failed install leaves the old version active."""
    tag = f"v{version}"
    before = installed_version()
    env = {k: v for k, v in os.environ.items() if k not in ("ORCH_VERSION", "ORCH_AUTO_UPDATE")}
    env["ORCH_TTY"] = "/dev/null"             # an update never stops to ask a question
    s = settings_load()
    if "auto_update" not in s:                # ...so the installer's question is answered here, as it stands now
        s["auto_update"] = auto_update_on()
        settings_save(s)
    tmp = None
    try:
        src = update_source()
        if src:
            script = src / tag / "install.sh"
            if not script.exists():
                return False, f"version {tag} not found"
            cmd, env = ["bash", str(script), "--no-herdr-skill"], {**env, "ORCH_PACKAGE": "1"}
        else:
            if not shutil.which("curl"):
                return False, "curl is needed to download a release — or run: npx herdr-orchestra@latest"
            import urllib.request
            tmp = Path(tempfile.mkdtemp(prefix="orch-update-"))
            script = tmp / "install.sh"
            try:
                with urllib.request.urlopen(f"https://github.com/{UPDATE_REPO}/releases/download/{tag}/install.sh",
                                            timeout=30) as r:
                    script.write_bytes(r.read())
            except Exception as e:
                return False, f"could not download {tag} ({e})"
            cmd = ["bash", str(script), "--version", tag, "--no-herdr-skill"]
        try:
            r = subprocess.run(cmd, text=True, capture_output=True, timeout=600, env=env, cwd=str(Path.home()),
                               stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"the installer did not finish ({e})"
        if r.returncode != 0:
            tail = " | ".join((r.stdout + r.stderr).strip().splitlines()[-3:])
            return False, f"the installer failed (exit {r.returncode}): {tail}"
        cur = share_dir() / "current" / "VERSION"
        got = cur.read_text().strip() if cur.exists() else "?"
        if got != version:
            return False, f"the installer ran but {got} is active, not {version}"
        if not quiet:
            print((r.stdout + r.stderr).strip())
        return True, f"herdr-orchestra {before} -> {version}"
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def cmd_update(args):
    """orch update [--check] [--version vX.Y.Z] -> install the latest release (or that one) and say what is new."""
    want = None
    if "--version" in args:
        i = args.index("--version")
        want = args[i + 1] if len(args) > i + 1 else die("--version needs a value, e.g. --version v5.8.0")
        if not ver_tuple(want):
            die(f"{want!r} is not a version — use the form v5.8.0")
        want = want.lstrip("v")
    cur = installed_version()
    if not want:
        latest = latest_known(force=True)
        if not latest:
            die("could not reach GitHub to look for a new version" + (" (ORCH_NO_UPDATE_CHECK=1 is set)"
                if os.environ.get("ORCH_NO_UPDATE_CHECK") == "1" else "") + " — try again later, or run: "
                "npx herdr-orchestra@latest")
        if "--check" in args:
            print(f"herdr-orchestra {latest} is out (you have {cur}). Run `orch update`." if newer(latest)
                  else f"herdr-orchestra {cur} is the latest version.")
            return
        if not newer(latest):
            print(f"herdr-orchestra {cur} is the latest version. Nothing to do.")
            return
        want = latest
    elif "--check" in args:
        die("--check looks for the latest version: leave out --version")
    live = active_runs()
    if live:
        print(f"NOTE a run is going ({', '.join(live)}). It keeps working, but its next steps use the new version.")
    ok, msg = install_version(want)
    if not ok:
        update_log(f"orch update {cur} -> {want} FAILED: {msg}")
        die(f"update failed, herdr-orchestra {cur} is still active: {msg}")
    update_log(f"orch update: {msg}")
    print(f"UPDATED {msg}")
    lines = changelog_lines(want)
    if lines:
        print(f"New in {want}:")
        for x in lines:
            print(f"  - {x}")
    if ver_tuple(cur):
        print(f"Go back any time: orch update --version v{cur}")


# ---------------------------------------------------------------- run modes: panes (herdr) or subagent (one Pi window)
# `panes` is today's workflow and the default: coders and the reviewer are agents in herdr panes, the event manager
# drives them. `subagent` is for Pi (https://pi.dev) with the @tintinweb/pi-subagents extension: the lead stays in one
# window and starts the coder and the reviewer as Pi subagents, one milestone at a time. Nothing about panes mode
# changes when nobody picks subagent.
ORCH_MODES = ("panes", "subagent")
PI_SUBAGENTS = "npm:@tintinweb/pi-subagents"
PI_AGENT_MARK = "<!-- written by `orch setup` (herdr-orchestra). orch rewrites this file; delete this line to keep your own edits. -->"


def user_config_file():
    return Path(os.environ.get("ORCH_CONFIG_FILE") or Path.home() / ".config/herdr-orchestra/config.json")


def config_load():
    try:
        data = json.loads(user_config_file().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def config_save(data):
    p = user_config_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, p)


# The mode is saved per agent (`modes` in the config, e.g. {"modes": {"pi": "subagent"}}): an agent not listed
# runs in panes mode. Subagent mode exists only for Pi today (it needs @tintinweb/pi-subagents), so orch never gives
# another agent (Claude Code, Codex, Antigravity, ...) subagent instructions, whatever the config says.
# Before 6.23.0 the config had one machine-wide `"mode"`; a saved `"mode": "subagent"` is read as Pi's, and the next
# save moves it to `modes.pi`.
SUBAGENT_AGENTS = ("pi",)
AGENT_RE_KIND = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
AGENT_OVERRIDE = None       # set by `--agent <kind>`


def config_modes(conf=None):
    """{agent: mode} from the config, with the old machine-wide `mode: subagent` read as Pi's."""
    conf = config_load() if conf is None else conf
    raw = conf.get("modes") if isinstance(conf.get("modes"), dict) else {}
    out = {str(k).lower(): str(v).lower() for k, v in raw.items() if str(v).lower() in ORCH_MODES}
    if str(conf.get("mode") or "").lower() == "subagent":
        out.setdefault("pi", "subagent")
    return out


def config_mode(agent="pi"):
    """The mode saved for this agent; panes when none is saved, or when the agent has no subagent mode."""
    m = config_modes().get(agent or "", "panes")
    return m if m == "panes" or agent in SUBAGENT_AGENTS else "panes"


def calling_agent():
    """Which agent runs this orch command (its kind, as in agents.toml), or None when orch can't tell.
    `--agent` or ORCH_AGENT win; then AI_AGENT, which the innermost agent sets (Pi: "pi", Claude Code:
    "claude-code_..."); then the marks agents leave in their shell (PI_CODING_AGENT, CLAUDECODE, CODEX_*, OPENCODE)."""
    e = os.environ
    v = (AGENT_OVERRIDE or e.get("ORCH_AGENT") or "").strip().lower()
    if v:
        return v
    names = {"pi": "pi", "claude": "claude", "codex": "codex", "opencode": "opencode", "amp": "amp",
             "hermes": "hermes", "agy": "agy", "antigravity": "agy", "gemini": "agy"}
    first = (re.split(r"[^a-z0-9]+", (e.get("AI_AGENT") or "").strip().lower()) or [""])[0]
    if first:
        return names.get(first, first if AGENT_RE_KIND.match(first) else None)
    if e.get("PI_CODING_AGENT") == "true":
        return "pi"
    if e.get("CLAUDECODE") == "1":
        return "claude"
    if any(k.startswith("CODEX_") for k in e):
        return "codex"
    if e.get("OPENCODE"):
        return "opencode"
    return None


def agent_flag(args, usage):
    """Take `--agent <kind>` (or `--agent=<kind>`) out of args and use it as the calling agent; returns it or None."""
    global AGENT_OVERRIDE
    for i, a in enumerate(list(args)):
        if a == "--agent" or a.startswith("--agent="):
            val = (a.split("=", 1)[1] if "=" in a else (args[i + 1] if len(args) > i + 1 else "")).strip().lower()
            del args[i:i + (1 if "=" in a else 2)]
            if not AGENT_RE_KIND.match(val):
                die(f"--agent needs an agent kind such as pi, claude, codex or agy, got {val!r} — {usage}")
            AGENT_OVERRIDE = val
            return val
    return None


def mode_env():
    """ORCH_MODE=panes|subagent: a one-command override (e.g. `ORCH_MODE=panes orch lead plan`); None when unset."""
    v = (os.environ.get("ORCH_MODE") or "").strip().lower()
    if not v:
        return None
    if v not in ORCH_MODES:
        die(f"ORCH_MODE must be panes or subagent, got {v!r}")
    return v


def no_subagent_for(agent):
    return (f"subagent mode is only for Pi today (it uses Pi's pi-subagents); "
            f"{'this agent (' + agent + ')' if agent else 'orch cannot tell which agent this is, so it'} "
            f"uses panes mode. In Pi orch finds it by itself; elsewhere add `--agent pi` or set ORCH_AGENT=pi")


def run_mode(st):
    """A run keeps the mode it was planned in. Runs from before 6.2.0 have no `orch_mode`: they are panes runs."""
    m = (st or {}).get("orch_mode") or "panes"
    return m if m in ORCH_MODES else "panes"


ASKED_NOTE = """PLANNING, NOT A RUN. The lead asked the developer questions before writing the plan
(.orchestrate/questions.md), and no plan was written after them. If the developer just answered them, this is not
a go: carry on with planning from step 2b of the plan playbook (`orch lead plan` prints it again), with their
answers written into the plan where they apply. Show the plan and wait for **go**. Nothing starts before that.
"""


def asked_before_plan():
    """True when .orchestrate/questions.md (the lead's questions before planning) is newer than plan.md: the
    developer's answer is part of planning, so `orch lead run` must not start a run from an old plan."""
    r = git("rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    if r.returncode != 0:
        return False
    d = Path(r.stdout.strip()).parent / ".orchestrate"
    q, p = d / "questions.md", d / "plan.md"
    try:
        return q.exists() and (not p.exists() or q.stat().st_mtime > p.stat().st_mtime)
    except OSError:
        return False


CODEX_PICKER_FEATURE = "default_mode_request_user_input"


def lead_kind():
    """The lead's agent kind for `orch lead plan`: `--agent` / ORCH_AGENT / the agent's own shell marks first
    (calling_agent), else the kind herdr reports for this pane (Antigravity leaves no mark orch knows in its shell,
    but herdr detects it). None when neither can tell."""
    kind = calling_agent()
    pane_env = os.environ.get("HC_TERMINAL_ID") if _use_hc() else os.environ.get("HERDR_PANE_ID")
    if not kind and pane_env:
        with contextlib.suppress(Exception):
            kind = ((herdr_panes() or {}).get(pane_env) or {}).get("kind")
    return AGENT_KIND_NAMES.get(kind, kind) if kind else None


def _ancestor_args():
    """The command lines of the processes above this one (parent first, at most 12), from `ps` (Linux and macOS).
    [] when ps is missing or fails."""
    out, pid = [], os.getppid()
    for _ in range(12):
        if pid <= 1:
            break
        try:
            r = subprocess.run(["ps", "-o", "ppid=,command=", "-p", str(pid)], text=True, capture_output=True,
                               timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            break
        line = r.stdout.strip()
        if r.returncode != 0 or not line:
            break
        ppid, _, cmd = line.partition(" ")
        out.append(cmd.strip())
        try:
            pid = int(ppid)
        except ValueError:
            break
    return out


def codex_picker_state():
    """(state, where) for Codex's question picker (request_user_input): state is "on", "off" or "unknown". Codex
    refuses the tool outside Plan mode ("request_user_input is unavailable in Default mode", checked with codex-cli
    0.172) unless the feature default_mode_request_user_input is on: in ~/.codex/config.toml ([features] <f> = true)
    or in the command that started this Codex (`-c features.<f>=true` or `--enable <f>`, which orch adds to a lead
    it opens). That command is only visible when Codex's sandbox shows its own process (macOS, or no sandbox); in
    the Linux sandbox it is hidden, so the answer is "unknown" and the lead tries the tool once."""
    feat = re.escape(CODEX_PICKER_FEATURE)
    cfg = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    with contextlib.suppress(Exception):
        import tomllib
        if (tomllib.loads(cfg.read_text()).get("features") or {}).get(CODEX_PICKER_FEATURE) is True:
            return "on", f"turned on in {str(cfg).replace(str(Path.home()), '~', 1)}"
    for cmd in _ancestor_args():
        try:
            toks = shlex.split(cmd)
        except ValueError:
            toks = cmd.split()
        if not any(os.path.basename(t) in ("codex", "codex.js") for t in toks[:3]):
            continue
        if re.search(rf"--enable[= ]{feat}\b|features\.{feat}\s*=\s*true", cmd) \
                and not re.search(rf"--disable[= ]{feat}\b|features\.{feat}\s*=\s*false", cmd):
            return "on", "turned on in the command that started this Codex"
        return "off", "this Codex was started without it, and ~/.codex/config.toml does not turn it on"
    return "unknown", "orch can't see how this Codex was started"


def picker_note(kind):
    """The first lines of `orch lead plan`: this lead's own question picker by its exact tool name (step 2a), or
    that it has none and asks in chat. Each name and limit was checked against the tool itself (see CHANGELOG
    6.29.0); a lead orch can't identify gets the list of all of them."""
    head = "QUESTION PICKER "
    tail = ("Use it for every question while you plan: step 2a, `grill:`, and \"Keep this team?\" / \"Which step?\" "
            "/ \"Which model?\" after the plan. If the tool is missing or refuses (an error such as \"unavailable\", \"not found\" or \"no_ui\"), ask "
            "in chat instead (step 2a, point 3) and say why in one line.\n\n")
    if kind == "claude":
        return (f"{head}you are Claude Code: ask step 2a's questions with your `AskUserQuestion` tool (1 to 4 "
                f"questions per call, 2 to 4 choices each, your suggestion first with \"(Recommended)\" in its "
                f"label; Claude Code adds the typed answer itself). " + tail)
    if kind == "codex":
        state, where = codex_picker_state()
        how = (f"\"For a click picker next time, let orch open the lead (`orch team codex`), or put "
               f"`{CODEX_PICKER_FEATURE} = true` under `[features]` in ~/.codex/config.toml and restart Codex.\"")
        use = (f"`request_user_input` tool (1 to 3 questions per call, 2 or 3 choices each, your suggestion first "
               f"with \"(Recommended)\" in its label, no \"Other\" choice: Codex adds one)")
        if state == "on":
            return f"{head}you are Codex and its picker is on ({where}): ask with your {use}. " + tail
        if state == "off":
            return (f"{head}OFF: you are Codex and its picker is off ({where}), so `request_user_input` would only "
                    f"answer \"unavailable in Default mode\". Ask your planning questions in chat (step 2a, point 3), "
                    f"and add one line for the developer: {how}\n\n")
        return (f"{head}you are Codex ({where}): try your {use} once. If it answers \"unavailable in Default "
                f"mode\", the picker is off: ask in chat (step 2a, point 3), don't try it again this plan, and add one "
                f"line for the developer: {how} " + tail)
    if kind == "agy":
        return (f"{head}you are Antigravity: ask step 2a's questions with your built-in `ask_question` tool (the one "
                f"/grill-me uses: a numbered list of choices in the terminal, your suggestion first, plus "
                f"\"Write-in...\" for a typed answer). Do not write the choices as plain text when you have this "
                f"tool. " + tail)
    if kind == "pi":
        return (f"{head}you are Pi: ask step 2a's questions with the `orch_ask` tool (from orch's Pi package; it "
                f"saves .orchestrate/questions.md itself). No `orch_ask` tool: the package is missing, so ask in "
                f"chat and add one line for the developer: \"For a click picker, run `pi install "
                f"npm:herdr-orchestra` and restart Pi.\" " + tail)
    if kind == "opencode":
        return f"{head}you are OpenCode: ask step 2a's questions with your `question` tool. " + tail
    if kind:
        return (f"{head}you are {kind}, and orch knows no question picker for it: ask your planning questions in "
                f"chat (step 2a, point 3). If you do have a tool that shows the developer clickable choices, use it "
                f"instead.\n\n")
    return (f"{head}orch can't tell which agent you are. Use your own picker "
            f"tool if you have one: `AskUserQuestion` (Claude Code), `request_user_input` (Codex), `ask_question` "
            f"(Antigravity), `orch_ask` (Pi), `question` (OpenCode). " + tail)


def _repo_state_path():
    """.orchestrate/state.json of the repo this shell is in, or None (outside a repo, or no run yet)."""
    r = git("rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    if r.returncode != 0:
        return None
    p = Path(r.stdout.strip()).parent / ".orchestrate" / "state.json"
    return p if p.exists() else None


def current_mode(agent=...):
    """(mode, where it comes from) for the agent running orch: a one-command ORCH_MODE, else this repo's run, else
    the mode saved for this agent, else panes. Only Pi has a subagent mode, so any other agent gets panes even when
    this repo's last run or the config says subagent (that is Pi's)."""
    agent = calling_agent() if agent is ... else agent
    env = mode_env()
    if env == "subagent" and agent not in SUBAGENT_AGENTS:
        die("ORCH_MODE=subagent: " + no_subagent_for(agent))
    if env:
        return env, "ORCH_MODE"
    run = None
    with contextlib.suppress(Exception):
        p = _repo_state_path()
        if p:
            run = run_mode(json.loads(p.read_text()))
    if agent not in SUBAGENT_AGENTS:
        if run == "panes":
            return "panes", "this repo's run"
        if run == "subagent" or "subagent" in config_modes().values():
            return "panes", f"{agent or 'this agent'}: subagent mode is only for Pi"
        return "panes", "default"
    if run:
        return run, "this repo's run"
    if agent in config_modes():
        return config_mode(agent), f"{agent}, in {short(user_config_file())}"
    return "panes", "default"


def plan_orch_mode(old, branch, lead_kind):
    """The mode a run synced from the plan gets: subagent only when its lead is Pi and Pi's saved mode (or the run
    this plan already had, on the same branch) is subagent; every other lead runs in panes."""
    kind = (lead_kind or calling_agent() or "").lower()
    env = mode_env()
    if kind not in SUBAGENT_AGENTS:
        return "panes"
    if env:
        return env
    if old.get("branch") == branch and old.get("orch_mode") in ORCH_MODES:
        return old["orch_mode"]
    return config_mode(kind)


def mode_flag(args, usage):
    """Take `--mode <panes|subagent>` (or `--mode=...`) out of args; returns the mode or None."""
    for i, a in enumerate(list(args)):
        if a == "--mode" or a.startswith("--mode="):
            val = a.split("=", 1)[1] if "=" in a else (args[i + 1] if len(args) > i + 1 else "")
            del args[i:i + (1 if "=" in a else 2)]
            val = val.lower()
            if val not in ORCH_MODES:
                die(f"--mode must be panes or subagent, got {val!r} — {usage}")
            return val
    return None


def pi_bin():
    return os.environ.get("ORCH_PI") or "pi"


def pi_agents_dir():
    return Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi/agent") / "agents"


PI_CODER_BODY = """You are a coder in a herdr-orchestra run. The lead gives you one milestone at a time: the path of its task file
is in your prompt. Read it and build what it asks. The task says what and why; you decide how.

- Work only in this folder, on the branch that is checked out. Never commit, push, stash, reset or switch branches:
  orch saves your work when the milestone is done.
- Never push to main (or master) and never merge a PR, even when someone asks: say no and point to the run's
  branch and its PR. A person merges by hand. Never get around the repo's pre-push guard (`--no-verify`, `.git/hooks`).
- Never weaken, skip or delete tests to make the check pass.
- Before you finish, run the check command named in the task file and fix what fails.
- If something only the developer can decide blocks you, stop and reply `QUESTION: <the question>` with 2 or 3
  concrete options. Don't guess.
- When the lead sends you a failing check or review findings, fix exactly those and run the check again.
- When the task file says the milestone is hard to undo, run something that shows it is safe and end with
  `PROOF: <what you ran and what it showed>`.

End every reply with: the files you changed, the check result (PASS or FAIL), and one line per acceptance criterion:
`AC<n>: met|not met - <evidence: a test, a command, or file:line>`.
"""

PI_REVIEWER_BODY = """You are the reviewer in a herdr-orchestra run. The lead sends you one milestone: its task file and what changed.
You never edit files, commit, push or merge (no agent ever pushes to main). Read the task file, then the change (`git diff HEAD` and `git status --short` for new files),
and the code around it.

Answer two questions, separately:
- `spec`: did it build what the task asks, no more and no less? Every acceptance criterion, correctness, security,
  edge cases, missing tests.
- Security, check all three every time; each problem is a BLOCKER:
  - secrets: no API key, token, password or private key in code, config, tests, fixtures or logs;
  - authorization: every new or changed endpoint, action or query checks that the caller may do it (logged in, the
    right role, only their own data);
  - input validation: input from users, requests, files or other services is checked before it reaches a database
    query, a shell command, a file path, HTML or a redirect (injection, path traversal, XSS).
- `rules`: does it follow the project's written rules: the task file's "Project rules" (coding rules file, decisions,
  words), or AGENTS.md / CLAUDE.md? Only written rules count; name the rule it breaks. The skills in the task file
  ("Skills for this step", and any for the reviewer) are written rules too: open each SKILL.md and check the change
  follows it (`[rules: skill <name>: <its instruction>]`); one you can't open is a BLOCKER.
Don't report what the check command (lint, types, tests) already catches.

Reply with one line per finding, most serious first:
- `BLOCKER: [spec] <file:line> - <problem> - <why it matters> (AC<n> when it breaks a criterion)` for a bug, a broken
  or missing acceptance criterion, a missing test for new behaviour, or a security problem.
- `BLOCKER: [rules: <the rule>] <file:line> - <problem>` when it breaks a written rule.
- `SUGGESTION: [spec] <file:line> - <idea>` (or `[rules: ...]`) for something nice to have.
- `NO FINDINGS` when there is nothing to report.
Then one line per acceptance criterion: `AC<n>: met|not met - <evidence>`.
"""


def pi_agent_text(role, conf):
    """coder.md / reviewer.md for pi-subagents: front matter from the config, then the role's instructions."""
    model, thinking = (conf or {}).get("model"), (conf or {}).get("thinking")
    turns = (conf or {}).get("max_turns")
    # One description per agent that names who starts it, so a normal Pi chat never hands its own work to them
    # (Claude Code's subagent docs: write descriptions that single out one subagent).
    desc = ("Only for a herdr-orchestra run: the orch lead starts it with one milestone's task file and it builds "
            "that milestone. Not for other coding work." if role == "coder" else
            "Only for a herdr-orchestra run: the orch lead starts it to review one milestone. Read-only, never edits "
            "files. Not for other reviews.")
    fm = [f"name: {role}", f"description: {desc}"]
    if role == "reviewer":
        fm.append("tools: read, bash, grep, find, ls")
        fm.append("disallowed_tools: edit, write")
    if model:
        fm.append(f"model: {model}")
    if thinking:
        fm.append(f"thinking: {thinking}")
    if isinstance(turns, int) and not isinstance(turns, bool) and turns > 0:
        fm.append(f"max_turns: {turns}")
    fm += ["prompt_mode: append", "skills: false", "run_in_background: false"]
    body = PI_CODER_BODY if role == "coder" else PI_REVIEWER_BODY
    return "---\n" + "\n".join(fm) + "\n---\n\n" + PI_AGENT_MARK + "\n\n" + body


def pi_agents_refresh():
    """Subagent mode: rewrite the coder.md / reviewer.md that orch wrote (they carry PI_AGENT_MARK) when this orch
    would write them differently, e.g. after an update changed the instructions. A file you edited is left alone,
    a missing one is left for `orch setup --mode subagent`, and a model the policy denies is never written."""
    conf = config_load().get("subagent") or {}
    conf = conf if isinstance(conf, dict) else {}
    cat = models_catalog()
    for role in ("coder", "reviewer"):
        rc = conf.get(role) if isinstance(conf.get(role), dict) else {}
        p = pi_agents_dir() / f"{role}.md"
        try:
            old = p.read_text() if p.exists() else None
        except OSError:
            continue
        if old is None or PI_AGENT_MARK not in old or model_denied(cat, str(rc.get("model") or "").lower() or None):
            continue
        text = pi_agent_text(role, rc)
        if old != text:
            with contextlib.suppress(OSError):
                p.write_text(text)
                print(f"UPDATED {short(p)}: the {role} subagent now has this orch's instructions "
                      f"({installed_version()}); restart Pi if a subagent it already started should use them")


def pi_setup():
    """Subagent mode: write ~/.pi/agent/agents/coder.md and reviewer.md from the config, and install pi-subagents.
    Returns the number of problems (0 = ready)."""
    conf = config_load().get("subagent") or {}
    if not isinstance(conf, dict):
        conf = {}
    cat = models_catalog()
    problems = 0
    for role in ("coder", "reviewer"):
        rc = conf.get(role) if isinstance(conf.get(role), dict) else {}
        why = model_denied(cat, str(rc.get("model") or "").lower() or None)
        if why:
            print(f"REFUSED {role}: model {rc['model']!r} is not allowed in runs (pattern {why!r}) — pick another "
                  f"in {short(user_config_file())}")
            problems += 1
            continue
        p = pi_agents_dir() / f"{role}.md"
        text = pi_agent_text(role, rc)
        if p.exists() and PI_AGENT_MARK not in p.read_text():
            print(f"KEPT    {short(p)}: you edited it (no orch line in it), so orch leaves it alone")
            continue
        if p.exists() and p.read_text() == text:
            print(f"ok      {short(p)}")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        print(f"WROTE   {short(p)} (model: {rc.get('model') or 'the same as the lead'}"
              + (f", thinking: {rc['thinking']}" if rc.get("thinking") else "")
              + (f", max_turns: {rc['max_turns']}" if f"max_turns: {rc.get('max_turns')}" in text else "") + ")")
    pi = shutil.which(pi_bin())
    if not pi:
        print(f"NO PI   `{pi_bin()}` is not on PATH. Install Pi (npm install -g @earendil-works/pi-coding-agent), "
              f"then run `orch setup --mode subagent` again to add pi-subagents")
        return problems + 1
    try:
        listed = subprocess.run([pi, "list"], text=True, capture_output=True, timeout=60)
        have = "@tintinweb/pi-subagents" in (listed.stdout + listed.stderr)
    except (OSError, subprocess.TimeoutExpired):
        have = False
    if have:
        print(f"ok      {PI_SUBAGENTS} is installed")
        return problems
    print(f"INSTALL {PI_SUBAGENTS} (pi install)")
    try:
        r = subprocess.run([pi, "install", PI_SUBAGENTS], text=True, capture_output=True, timeout=600)
        ok = r.returncode == 0
        out = (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        ok, out = False, str(e)
    if ok:
        print(f"INSTALLED {PI_SUBAGENTS}: restart Pi (or /reload) so it loads the Agent tool "
              f"(/orch-mode subagent in Pi reloads it for you)")
        return problems
    print(f"FAILED  pi install {PI_SUBAGENTS}:\n" + "\n".join(out.splitlines()[-10:])
          + f"\n        run it yourself: pi install {PI_SUBAGENTS}")
    return problems + 1


def mode_target(mode, usage):
    """Which agent `orch mode` / `orch setup --mode` saves the mode for: `--agent`, else the agent running orch.
    Subagent mode is Pi's, so `--mode subagent` with no agent named (a plain terminal) is saved for Pi."""
    agent = AGENT_OVERRIDE or calling_agent()
    if mode == "subagent":
        if AGENT_OVERRIDE and agent not in SUBAGENT_AGENTS:
            die(f"{agent} has no subagent mode: it is only for Pi today (Pi's pi-subagents). {agent} stays in panes "
                f"mode — {usage}")
        return agent if agent in SUBAGENT_AGENTS else "pi"
    return agent if agent in SUBAGENT_AGENTS or AGENT_OVERRIDE else "pi"


def cmd_setup(args):
    """orch setup [--mode panes|subagent] [--agent <kind>] -> get this machine ready for a mode (save it with --mode)."""
    usage = "usage: orch setup [--mode panes|subagent] [--agent <kind>]"
    args = list(args)
    agent_flag(args, usage)
    flag = mode_flag(args, usage)
    if args:
        die(usage)
    if flag:
        set_mode(flag, hint=False, agent=mode_target(flag, usage))
    # setup only ever prepares Pi's subagents, so with no --mode it looks at Pi's saved mode too
    mode = flag or ("subagent" if "subagent" in (current_mode()[0], config_mode("pi")) else "panes")
    if mode == "panes":
        print("mode panes: nothing to set up here. Coders and the reviewer run in herdr panes; `orch team up` opens "
              "them when a run starts.")
        return
    sys.exit(1 if pi_setup() else 0)


def cmd_mode(args):
    """orch mode -> this agent's mode and where it comes from; orch mode panes|subagent [--agent <kind>] -> save it
    for that agent (subagent: Pi only)."""
    usage = "usage: orch mode [panes|subagent] [--agent <kind>]"
    args = list(args)
    agent_flag(args, usage)
    if not args:
        agent = calling_agent()
        mode, src = current_mode(agent)
        print(f"mode: {mode} ({src})")
        saved = config_modes()
        others = {k: v for k, v in saved.items() if k != agent and v != "panes"}
        if others:
            print("saved per agent: " + ", ".join(f"{k}={v}" for k, v in sorted(others.items()))
                  + " (every other agent: panes)")
        if "modes" not in config_load() and "pi" in saved:
            print(f"NOTE    {short(user_config_file())} still has the old machine-wide \"mode\": \"subagent\". orch "
                  f"reads it as Pi's only; `orch mode subagent` (or panes) saves it the new way")
        return
    if len(args) != 1 or args[0].lower() not in ORCH_MODES:
        die(usage)
    set_mode(args[0].lower(), agent=mode_target(args[0].lower(), usage))


def set_mode(mode, hint=True, agent="pi"):
    """Save the mode for one agent (`modes.<agent>`), and switch this repo's run too when its lead is that agent and
    nothing in it is in progress. The old machine-wide `mode` key is moved into `modes.pi`."""
    c = config_load()
    modes = config_modes(c)
    moved = "mode" in c
    c.pop("mode", None)
    if mode == "panes":
        modes.pop(agent, None)
    else:
        modes[agent] = mode
    c["modes"] = modes
    config_save(c)
    print(f"mode: {mode} for {agent} (saved in {short(user_config_file())}; "
          + ("every other agent uses panes)" if mode == "subagent" else
             "agents with no saved mode use panes)"))
    if moved:
        print("MOVED   the old machine-wide \"mode\" setting: it now applies to Pi only (\"modes\": {\"pi\": ...})")
    p = None
    with contextlib.suppress(Exception):
        p = _repo_state_path()
    if p:
        global ROOT, ORCH, STATE
        ROOT, ORCH, STATE = p.parent.parent, p.parent, p
        with state_lock():
            st = load()
            busy = [k for k, v in st["tasks"].items() if v["status"] in ACTIVE]
            lead_kind = ((st.get("lead") or {}).get("kind") or "").lower()
            if mode == "subagent" and lead_kind not in SUBAGENT_AGENTS:
                if run_mode(st) != mode:
                    print(f"this repo's run stays {run_mode(st)}: its lead is {lead_kind or 'not named'}, and "
                          f"subagent mode needs `Lead: lead (pi)` (the next Pi-led plan uses it)")
            elif run_mode(st) != mode and (driver_alive() or busy):
                print(f"NOT CHANGED this repo's run stays {run_mode(st)}: "
                      + (f"{', '.join(busy)} in progress" if busy else "the event manager is running")
                      + ". Switch when nothing is in progress.")
            elif run_mode(st) != mode and (lead_kind == agent or (not lead_kind and agent in SUBAGENT_AGENTS)):
                st["orch_mode"] = mode
                save(st)
                print(f"this repo's run: {mode}")
    if mode == "subagent" and hint:
        missing = [r for r in ("coder", "reviewer") if not (pi_agents_dir() / f"{r}.md").exists()]
        if missing:
            print(f"NEXT    run `orch setup --mode subagent` (in Pi, `/orch-mode subagent` does it for you): it writes "
                  f"the {' and '.join(missing)} agent file(s) and installs pi-subagents")


SUBAGENT_PLAN_NOTE = """SUBAGENT MODE (Pi, one window). This replaces every herdr step below:
- Skip `orch lead check` and `herdr agent ...`: no panes are used. Skip step 3 (Discover the team) and `orch team`.
- Write the team exactly like this in the plan header:
    Lead: lead (pi)
    Lead mode: off
    Workers: coder (pi)
    Reviewer: reviewer (pi)
    Isolation: shared
  `coder` and `reviewer` are the Pi subagents `orch setup --mode subagent` made (~/.pi/agent/agents). They run on
  the models in ~/.config/herdr-orchestra/config.json, so keep each milestone's Tier and Model why as usual, and
  ignore `orch sync` WARNs that Workers names no model.
- One milestone runs at a time (one folder). Everything else in this playbook applies.

"""


# ---------------------------------------------------------------- a workspace of several repos (frontend + backend)
# A folder (a git repo or not) whose .orchestrate/plan.md has `Repos: frontend, backend` is a workspace. Every
# milestone names its repo (`Repo: backend`). `orch sync` there writes one normal plan per repo (in that repo's own
# .orchestrate/), so each repo is an ordinary run: its own worktrees (`<repo>-wt/<coder>`), its own feature branch,
# its own check, its own PR. One lead drives all of them from the workspace folder; orch sends each command to the
# repo its milestone belongs to, or to every repo. A milestone may wait for one of another repo: `backend:M2`.
WS_GENERATED = "<!-- written by `orch sync` from the workspace plan {plan}: edit that file, not this one -->"
WS_PER_REPO = ("check ", "setup ", "workers ", "reviewer ")


def ws_plan_repos(ws, cfg):
    """{name: absolute path} from the header `Repos: frontend, backend` (or `Repos: web=apps/web, api=../api`)."""
    out = {}
    for item in re.split(r"[,\s]+", " ".join(cfg.get("repos", []))):
        if not item:
            continue
        name, _, rel = item.partition("=")
        rel = rel or name
        out[(name if _ else Path(rel).name).lower()] = str((Path(ws) / rel).resolve())
    return out


def _git_top(d):
    try:
        r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=str(d), text=True,
                           capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(r.stdout.strip()).parent.resolve() if r.returncode == 0 and r.stdout.strip() else None


def find_workspace(start):
    """The workspace folder start is in (its .orchestrate/plan.md has `Repos:`), unless start is inside one of its
    repos or their coder folders: commands there belong to that repo's own run. None when there is no workspace."""
    p = Path(start).resolve()
    for d in [p, *p.parents]:
        plan = d / ".orchestrate" / "plan.md"
        if not plan.is_file():
            continue
        try:
            cfg, _ = parse_plan(plan.read_text())
        except OSError:
            return None
        if not cfg.get("repos"):
            return None                       # the nearest plan is an ordinary run's
        repos = [Path(r).resolve() for r in ws_plan_repos(d, cfg).values()]
        top = _git_top(p)
        if top and top != d.resolve():
            return None                       # a repo of the workspace, or one its `Repos:` line doesn't name (6.54.0)
        if any(p == r or r in p.parents for r in repos):
            return None
        return d
    return None


def _fields(lines):
    """Header lines -> [(key or None, [lines])]: a `Key: value` line with its continuation lines, or another line."""
    out = []
    for line in lines:
        fm = FIELD_RE.match(line.strip())
        if fm and not line.startswith((" ", "\t", "-")):
            out.append((fm.group(1).strip().lower(), [line]))
        elif out and out[-1][0] and line.strip() and line.startswith((" ", "\t", "-")):
            out[-1][1].append(line)
        else:
            out.append((None, [line]))
    return out


def _prefix_agents(value, repo):
    """`claude-1 (claude: sonnet), codex-1 (codex)` -> `frontend-claude-1 (claude: sonnet), frontend-codex-1 (codex)`."""
    return re.sub(r"([\w.-]+)(\s*\()", lambda m: (m.group(1) if m.group(1).lower().startswith(repo + "-")
                                                  else f"{repo}-{m.group(1)}") + m.group(2), value)


def ws_repo_plan(ws, text, repo, task_repo, all_repos):
    """The plan for one repo of the workspace: the shared header, that repo's check, setup, coders and reviewer, its
    milestones (a dependency on another repo's milestone written `backend:M2`) and every other section."""
    lines = text.splitlines()
    first = next((i for i, l in enumerate(lines) if l.startswith("## ")), len(lines))
    head = _fields(lines[:first])
    get = {k: " ".join(x.split(":", 1)[1].strip() if j == 0 else x.strip() for j, x in enumerate(ls)).strip()
           for k, ls in head if k}
    out = [WS_GENERATED.format(plan=Path(ws) / ".orchestrate" / "plan.md")]
    for k, ls in head:
        if k and (k in ("repos", "workers", "reviewer", "check command", "setup command", "workspace")
                  or (k.startswith(WS_PER_REPO) and k.split(" ", 1)[1] in all_repos)
                  or k.startswith(("workers ", "reviewer "))):
            continue
        out += ls
    while out and not out[-1].strip():
        out.pop()
    out.append(f"Workspace: {ws}")
    chk = get.get(f"check {repo}") or get.get("check command")
    if chk:
        out.append(f"Check command: {chk}")
    out.append(f"Setup command: {get.get(f'setup {repo}') or get.get('setup command') or 'none'}")
    out.append(f"Workers: {get.get(f'workers {repo}') or _prefix_agents(get.get('workers', ''), repo)}")
    rev = get.get(f"reviewer {repo}") or get.get("reviewer") or "none"
    out.append(f"Reviewer: {rev if rev.lower().startswith('none') or get.get(f'reviewer {repo}') else _prefix_agents(rev, repo)}")
    out.append("")
    sec, keep = [], True

    def flush():
        if keep:
            out.extend(sec)
    for line in lines[first:]:
        if line.startswith("## "):
            flush()
            sec = [line]
            m = HEAD_RE.match(line)
            keep = not m or task_repo.get(m.group(2)) == repo
            continue
        sec.append(line)
    flush()
    # a dependency on a milestone of another repo: `M2` -> `backend:M2` (only inside `Depends on:`)
    res, in_dep = [], False
    for line in out:
        fm = FIELD_RE.match(line.strip())
        if fm and not line.startswith((" ", "\t", "-")):
            in_dep = fm.group(1).strip().lower() == "depends on"
        elif line.startswith("## "):
            in_dep = False
        if in_dep:
            line = re.sub(r"(?<![\w:])(M\d+)\b", lambda m: m.group(1) if task_repo.get(m.group(1), repo) == repo
                          else f"{task_repo[m.group(1)]}:{m.group(1)}", line)
        res.append(line)
    return "\n".join(res).rstrip() + "\n"


def ws_runs(ws):
    """[(name, path)] of the repos that have a run of this workspace (their plan says `Workspace: <ws>`)."""
    out = []
    for name, path in workspace_repos(ws).items():
        plan = Path(path) / ".orchestrate" / "plan.md"
        if not plan.exists() and not (plan.parent / "state.json").exists():   # finished: its run is in drafts/
            ds = drafts_list(plan.parent)
            plan = ds[0][0] / "plan.md" if ds else plan
        try:
            if f"Workspace: {ws}" in plan.read_text():
                out.append((name, path))
        except OSError:
            pass
    return out


def ws_sync(ws):
    plan = Path(ws) / ".orchestrate" / "plan.md"
    text = plan.read_text()
    cfg, tasks = parse_plan(text)
    repos = ws_plan_repos(ws, cfg)
    errors = []
    for name, path in repos.items():
        if _git_top(path) != Path(path).resolve():
            errors.append(f"repo {name}: {path} is not the top folder of a git repo")
    task_repo = {}
    for t in tasks:
        r = field(t, "repo").split()[0].lower() if field(t, "repo") else None
        if not r:
            if t["enabled"]:
                errors.append(f"{t['id']} needs `Repo: <one of {', '.join(repos)}>`: in a workspace every milestone "
                              f"belongs to one repo")
            continue
        if r not in repos:
            errors.append(f"{t['id']} has `Repo: {r}`, but `Repos:` names only {', '.join(repos)}")
            continue
        task_repo[t["id"]] = r
    ids = [t["id"] for t in tasks]
    for d in sorted({i for i in ids if ids.count(i) > 1}):
        errors.append(f"duplicate task id {d}: milestone ids are counted across the whole workspace")
    deps = {t["id"]: split_ids(re.sub(r"\([^)]*\)", "", field(t, "depends on", "none"))) for t in tasks}
    color = {}

    def dfs(n, stack):
        color[n] = 1
        for d in deps.get(n, []):
            if d not in deps:
                errors.append(f"{n} depends on unknown task {d}")
            elif color.get(d) == 1:
                errors.append("dependency cycle across repos: " + " -> ".join(stack + [n, d]))
            elif not color.get(d):
                dfs(d, stack + [n])
        color[n] = 2
    for n in deps:
        if not color.get(n):
            dfs(n, [])
    used = sorted(set(task_repo.values()), key=list(repos).index)
    for name in used:
        p = Path(repos[name]) / ".orchestrate" / "plan.md"
        if p.exists() and f"Workspace: {ws}" not in p.read_text():
            try:
                ost = json.loads((p.parent / "state.json").read_text())
                left = [k for k, v in ost.get("tasks", {}).items() if v.get("status") not in ("merged", "skipped")]
            except (OSError, ValueError):
                left = []
            if left:
                errors.append(f"repo {name} has its own run going ({', '.join(left[:4])} not landed): finish it there "
                              f"first (`orch status` in {repos[name]})")
    if errors:
        for e in errors:
            print("ERROR:", e)
        sys.exit(1)
    (Path(ws) / ".orchestrate" / "workspace.json").write_text(json.dumps(
        {"repos": repos, "tasks": task_repo, "plan": str(plan)}, indent=1) + "\n")
    for name in repos:
        if name not in used:
            print(f"WARN: repo {name} has no milestone in this plan, so it gets no run")
    code = 0
    for name in used:
        d = Path(repos[name]) / ".orchestrate"
        d.mkdir(exist_ok=True)
        p = d / "plan.md"
        if p.exists() and f"Workspace: {ws}" not in p.read_text():
            shutil.copyfile(p, d / "plan.before-workspace.md")
            print(f"SAVED {name}'s own old plan as {d / 'plan.before-workspace.md'}")
        p.write_text(ws_repo_plan(str(ws), text, name, task_repo, list(repos)))
        print(f"== {name} ({repos[name]}): " + ", ".join(k for k, v in task_repo.items() if v == name))
        sys.stdout.flush()
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "sync"], cwd=repos[name])
        code = max(code, r.returncode)
    sys.exit(code)


WS_TASK_FREE = {"autopilot", "events", "status", "start", "finish", "resume", "stop", "team", "report", "story",
                "manual", "doctor", "cleanup", "ready", "guard", "plan", "mode", "check"}


def workspace_main(ws, cmd, args):
    """Carry out one orch command in a workspace: in the repo its milestone belongs to, or in every repo."""
    global ROOT, ORCH, STATE, BG_DIR
    me = [sys.executable, os.path.abspath(__file__)]
    if cmd == "sync":
        ws_sync(ws)
    if cmd in ("view", "board"):          # 6.54.0: every repo of the workspace on one board
        ROOT = Path(ws).resolve()
        ORCH, STATE, BG_DIR = ROOT / ".orchestrate", ROOT / ".orchestrate" / "state.json", ROOT / ".orchestrate" / "bg"
        COMMANDS[cmd](args)
        sys.exit(0)
    runs = ws_runs(ws)
    if not runs:
        die(f"{ws} is a workspace of several repos (its plan has `Repos:`), and no repo has a run of it yet — "
            f"run `orch sync` here")
    info = json.loads((Path(ws) / ".orchestrate" / "workspace.json").read_text())
    repo_of = info.get("tasks") or {}
    paths = dict(runs)

    def one(name, a, header=True):
        if header:
            print(f"== {name} ({paths[name]})")
            sys.stdout.flush()
        return subprocess.run(me + [cmd, *a], cwd=paths[name]).returncode
    if cmd == "onboard":
        die(f"project setup is per repo: run `orch onboard` inside each repo ({', '.join(paths.values())})")
    if cmd == "sub":
        die("subagent mode works in one folder, one milestone at a time: a workspace of several repos runs in panes "
            f"mode. For subagent mode, plan and run inside one repo ({', '.join(paths.values())})")
    mids = [a for a in args if re.fullmatch(r"M\d+", a)]
    if mids:
        unknown = [m for m in mids if m not in repo_of]
        if unknown:
            die(f"{', '.join(unknown)}: no such milestone in the workspace plan (`orch status` lists them)")
        groups = {}
        for m in mids:
            groups.setdefault(repo_of[m], []).append(m)
        code = 0
        for name, ms in groups.items():
            a = [x for x in args if not re.fullmatch(r"M\d+", x) or x in ms]
            code = max(code, one(name, a, header=len(groups) > 1))
        sys.exit(code)
    if cmd == "bench" and args:
        for name, path in runs:
            got = run_names(path)
            if got and args[0] in got[0]:
                sys.exit(one(name, args, header=False))
        die(f"no repo of the workspace has a coder named {args[0]}")
    if cmd == "autopilot":                # one event manager per repo, side by side
        procs = []
        for name, path in runs:
            print(f"== {name}: event manager started ({path})")
            sys.stdout.flush()
            procs.append(subprocess.Popen(me + [cmd, *args], cwd=path))
        sys.exit(max(p.wait() for p in procs))
    code = 0
    for name, _ in runs:
        code = max(code, one(name, args))
    if cmd == "events":
        left = {}
        for name, path in runs:
            try:
                st = json.loads((Path(path) / ".orchestrate" / "state.json").read_text())
                left[name] = [k for k, v in st["tasks"].items() if v["status"] not in ("merged", "skipped")]
            except (OSError, ValueError, KeyError):
                left[name] = ["?"]
        done = [n for n, l in left.items() if not l]
        if done and len(done) < len(left):
            print(f"\nWORKSPACE: {', '.join(done)} has landed every milestone; still going: "
                  + ", ".join(f"{n} ({', '.join(l)})" for n, l in left.items() if l)
                  + ". An ALL_DONE above is for that repo only: write the summaries when every repo is done.")
        elif done:
            print(f"\nWORKSPACE: every repo has landed all its milestones. Each repo gets its own PR: finish the "
                  f"summary in each repo's .orchestrate/summary.md ({', '.join(paths.values())}), then `orch finish` "
                  f"here runs it in every repo.")
    sys.exit(code)


def subagent_ready_or_die(st):
    if run_mode(st) != "subagent":
        die("this run is in panes mode — `orch sub` is for subagent mode (`orch mode subagent`); "
            "in panes mode use `orch dispatch`")
    if st["isolation"] != "shared":
        die("subagent mode works in one folder: put `Isolation: shared` in the plan header, then `orch sync`")
    if git("rev-parse", "--abbrev-ref", "HEAD", cwd=ROOT).stdout.strip() != st["branch"]:
        die(f"not on {st['branch']} — run `orch start` first")


def cmd_check(args):
    """orch check [Mn] -> run the plan's check command in the main folder: CHECK PASS / CHECK FAIL (exit 1)."""
    if len(args) > 1:
        die("usage: orch check [Mn]")
    st = load()
    if args:
        task(st, args[0])
    tid = args[0] if args else None
    cmd = check_for(st, tid)
    if not cmd:
        print("CHECK NONE: the plan has no `Check command`")
        return
    ok, tail, secs = run_check(st, ROOT, tid)
    if not driver_alive():
        with state_lock():
            st = load()
            note_green(st, ROOT, ok, tid)     # `orch finish` reuses a pass on exactly these files
            save(st)
    label = f" {args[0]}" if args else ""
    if ok:
        print(f"CHECK PASS{label} ({secs}s): {cmd}")
        return
    print(f"CHECK FAIL{label} ({secs}s): {cmd}\n" + "\n".join(tail.splitlines()[-30:]))
    sys.exit(1)


def cmd_sub(args):
    """orch sub next | done <Mn> -> subagent mode: the next milestone and its task file; save a finished one."""
    usage = "usage: orch sub next | orch sub done <Mn>"
    sub = args[0] if args else die(usage)
    st = load()
    subagent_ready_or_die(st)
    coder = next(iter(st["workers"]), None) or die("the plan has no Workers line")
    if sub == "next":
        pi_agents_refresh()          # an update may have changed what the coder and reviewer are told
        cur = [k for k in st["order"] if st["tasks"][k]["status"] in ("coding", "verifying")]
        if cur:
            tid = cur[0]
            t = st["tasks"][tid]
            print(f"CURRENT {tid}: {t['title']} (not saved yet: finish it, then `orch sub done {tid}`)")
            print(f"TASK {Path(t['dir']) / TASK_DIR / tid / 'task.md'}")
            print(f"REVIEW {'yes' if t.get('review') else 'no'}")
            return
        held = [k for k in st["order"] if st["tasks"][k]["status"] == "held"]
        ready = [k for k in st["order"] if st["tasks"][k]["status"] == "pending" and deps_met(st, st["tasks"][k])]
        if not ready:
            left = {k: v["status"] for k, v in st["tasks"].items() if v["status"] not in ("merged", "skipped")}
            if not left:
                print(f"ALL_DONE every milestone is saved on {st['branch']}")
                return
            if held:
                print("HELD " + ", ".join(held) + ": risky changes wait for the developer (`orch status` shows why; "
                      "they run `orch approve <Mn>`, then `orch sub done <Mn>`)")
            print("WAITING " + ", ".join(f"{k} ({s})" for k, s in left.items() if k not in held)
                  + " — nothing is ready to start")
            sys.exit(3)
        tid = ready[0]
        if is_dirty(ROOT):
            die("the folder has uncommitted changes that no milestone owns — commit, stash or discard them first")
        cmd_prepare([tid, coder])
        cmd_write_task([tid])
        st = load()
        t = st["tasks"][tid]
        print(f"NEXT {tid}: {t['title']}")
        print(f"TASK {Path(t['dir']) / TASK_DIR / tid / 'task.md'}")
        print(f"REVIEW {'yes' if t.get('review') else 'no'}")
        return
    if sub == "done":
        need(args, 2, "sub done <Mn>")
        tid = args[1]
        t = task(st, tid)
        if t["status"] == "merged":
            print(f"MERGED {tid} (already saved)")
            return
        if t["status"] == "coding":
            move(st, tid, "verifying")
            save(st)
        elif t["status"] not in ("verifying", "committed"):
            die(f"{tid} is {t['status']}: only a milestone from `orch sub next` can be saved"
                + (" (the developer runs `orch approve` first)" if t["status"] == "held" else ""))
        story_note(st, f"{tid} saved by the subagent run")
        save(st)
        cmd_commit([tid])
        st = load()
        left = [k for k, v in st["tasks"].items() if v["status"] not in ("merged", "skipped")]
        print("ALL_DONE every milestone is saved; write the summary, then the developer runs `orch finish`"
              if not left else "NEXT run `orch sub next`")
        return
    die(usage)


# ---------------------------------------------------------------- Orch Sentinel (6.57.0): orch checks itself
# After a run, orch compares what it meant to do with what its own records say happened: the skills, profile and role
# each coder's task file got, the model tier that ran each job, reviews, retries, work done by hand. No AI, no tokens
# for any agent, and nothing here can stop a run. Findings orch itself caused (and clear tool problems) become a GitHub
# issue on the herdr-orchestra repo, built only from fixed fields (check, counts, tiers, tool names, orch version): never
# code, paths, file or skill names, repo or branch names, plan text or chat. `orch config sentinel-reports auto|ask|off`.
SENTINEL_REPO = os.environ.get("ORCH_SENTINEL_REPO") or "arunnarangali/herdr-orchestra"
SENTINEL_MODES = ("auto", "ask", "off")
SENTINEL_MAX_COMMENTS = int(os.environ.get("ORCH_SENTINEL_MAX_COMMENTS", "20"))   # enough proof; stop adding more
# check -> (category, likely cause, goes to GitHub, what orch meant to happen, what its records show)
SENTINEL_CHECKS = {
    "skill-not-delivered": ("Skill delivery failure", "orch", True,
                            "Every skill chosen for a milestone is listed in the coder's task file.",
                            "A chosen skill was not in the coder's task file."),
    "skill-missing-at-delivery": ("Skill delivery failure", "unknown", False,
                                  "A skill that can't be read stops its milestone at `orch sync` (SKILL-MISSING).",
                                  "The skill could not be read when the task file was written."),
    "profile-not-delivered": ("Profile delivery failure", "orch", True,
                              "A milestone's profile rules and folders are in the coder's task file.",
                              "The milestone had a profile with rules, but its task file did not have them."),
    "role-not-delivered": ("Role delivery failure", "orch", True,
                           "A milestone's Role is in the coder's task file.",
                           "The milestone had a Role, but its task file did not name it."),
    "skill-no-evidence": ("Skill adherence (no evidence)", "coder", False,
                          "The coder's result says how it followed each skill it was given.",
                          "The result says nothing about a skill the coder was given."),
    "role-files-mismatch": ("Role mismatch", "lead", False,
                            "The milestone's Role fits the files the work changed.",
                            "The Role names a stack, but no changed code file is of that kind."),
    "outside-profile-folders": ("Profile adherence", "coder", False,
                                "A coder with a profile changes files inside the profile's folders.",
                                "Files outside the profile's folders were changed."),
    "weaker-model-than-planned": ("Assignment failure", "orch", True,
                                  "A milestone runs on its planned tier or higher when such a coder is on the team "
                                  "(unless the lead or developer chose the coder).",
                                  "A job ran on a lower tier than planned while a coder of that tier was on the team."),
    "review-skipped": ("Workflow violation", "orch", True,
                       "Every milestone of a full run is reviewed before it lands.",
                       "A milestone that needed a review landed with no review round and no manual override."),
    "lead-wake-gave-up": ("Agent/model limitation", "lead", False,
                          "The lead reads its events after orch wakes it.",
                          "orch woke the lead its maximum number of times and the lead never read the events."),
    "many-lost-attempts": ("Integration problem", "unknown", False,
                           "A job reaches its coder and the coder answers.",
                           "Jobs were lost (agent unreachable, gone, or out of usage) more than once."),
    "many-fix-rounds": ("Unknown / insufficient evidence", "unknown", False,
                        "A milestone lands in one or two fix rounds.",
                        "The milestone needed three or more fix rounds."),
    "escalated": ("Agent/model limitation", "model", False,
                  "A milestone is finished by the tier the plan chose.",
                  "orch moved the milestone to a stronger model."),
    "by-hand-commits": ("Workflow bypass", "lead", False,
                        "Every commit on the run's branch is a milestone orch committed (`Milestone: Mn`).",
                        "The run's branch has commits orch did not make."),
}
# words in a Role -> the code file types that kind of work touches (a Role naming none of these is not checked)
ROLE_STACKS = {
    ("react", "frontend", "front-end", "next.js", "nextjs", "vue", "svelte", "angular", "css", "ui developer", "ui engineer"):
        {"tsx", "jsx", "ts", "js", "mjs", "vue", "svelte", "css", "scss", "html"},
    ("python", "django", "fastapi", "flask", "pandas"): {"py"},
    ("golang", "go developer", "go engineer"): {"go"},
    ("rust",): {"rs"},
    ("java", "spring", "kotlin", "android"): {"java", "kt"},
    ("ios", "swift"): {"swift"},
    ("flutter", "dart"): {"dart"},
    ("ruby", "rails"): {"rb"},
    ("php", "laravel"): {"php"},
    ("node", "express", "nestjs", "typescript"): {"ts", "js", "mjs"},
    ("sql", "postgres", "postgresql", "mysql", "database", "dba"): {"sql", "py", "ts", "js", "rb", "go", "prisma"},
}
CODE_EXTS = set(SKILL_EXTS) | {"kt", "prisma"}


def sentinel_on():
    env = os.environ.get("ORCH_SENTINEL")
    if env in ("0", "1"):
        return env == "1"
    return settings_load().get("sentinel") is not False


def sentinel_reports():
    """auto (default): issues go to GitHub by themselves; ask: only with `orch sentinel send`; off: never."""
    env = (os.environ.get("ORCH_SENTINEL_REPORTS") or "").lower()
    if env in SENTINEL_MODES:
        return env
    v = str(settings_load().get("sentinel_reports") or "auto").lower()
    return v if v in SENTINEL_MODES else "auto"


def _word_re(k):
    return re.compile(rf"(?<![\w-]){re.escape(k)}(?![\w-])", re.I)


def sentinel_delivery(text, prof, role, chosen):
    """What a coder's task file really holds, recorded when orch writes it: each chosen skill ok / missing (SKILL-MISSING)
    / clash (left out on purpose: it does orch's job) / absent, and whether the profile and the role are in it."""
    blocks, cur = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
        elif cur and line.startswith("- "):
            blocks.setdefault(cur, []).append(line)
    use, clash = blocks.get("Skills for this step", []), blocks.get("Skills orch does for you", [])
    skills = {}
    for c in chosen or []:
        n = c["name"]
        keys = {n, n.split(":")[-1], Path(n.rstrip("/")).name}
        if n.endswith("SKILL.md"):
            keys.add(Path(n).parent.name)
        with contextlib.suppress(Exception):          # a personal skill is listed under its own front-matter name
            op = outside_skill(n)[1]
            if op:
                keys.add(skill_front(op)[0] or "")
        keys = [k for k in keys if k and k != "SKILL.md"]
        hit = lambda lines: next((l for l in lines if any(_word_re(k).search(l) for k in keys)), None)
        u = hit(use)
        skills[n] = ("missing" if "SKILL-MISSING" in u else "ok") if u else "clash" if hit(clash) else "absent"
    has_prof = bool(prof and (prof.get("rules") or prof.get("owns")))
    return {"skills": skills, "profile": prof["name"] if prof else None,
            "profile_ok": (f"profile `{prof['name']}`" in text) if has_prof else None,
            "role_ok": (f"**{role}**" in text) if role else None}


def _latest_result(t, tid):
    d = t.get("dir")
    if not d:
        return None
    res = sorted((Path(d) / TASK_DIR / tid).glob("result-*.json"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    with contextlib.suppress(OSError, ValueError, IndexError):
        j = json.loads(res[-1].read_text())
        return j if isinstance(j, dict) else None
    return None


def _forced_tasks(since=0):
    """Milestones a person moved by hand in this run (`orch set ... --force`, not orch sync): their call."""
    out = set()
    with contextlib.suppress(OSError):
        for line in (ORCH / "events.jsonl").read_text(errors="replace").splitlines():
            with contextlib.suppress(ValueError):
                e = json.loads(line)
                if e.get("forced") and e.get("to") not in ("pending", "skipped", "needs-answer") and e.get("ts", 0) >= since:
                    out.add(e.get("task"))
    return out


def sentinel_findings(st):
    """(findings, respected): what orch's records show went against what orch meant to do, and the choices people made
    on purpose (never findings). Each finding: {check, task, text, facts}; `text` stays on this machine, `facts` are
    the only values a GitHub issue may carry (counts, tiers, tool kinds, status names)."""
    found, respected = [], []
    tasks = st.get("tasks") or {}
    kinds = {n: (w or {}).get("kind") for n, w in (st.get("workers") or {}).items()}
    forced = _forced_tasks((st.get("run") or {}).get("started") or 0)
    profs = {}
    with contextlib.suppress(Exception):
        profs = load_profiles(st)[1]

    def add(check, tid, text, **facts):
        found.append({"check": check, "task": tid, "text": text, "facts": facts})

    for tid in st.get("order") or list(tasks):
        t = tasks.get(tid) or {}
        status = t.get("status")
        sent = t.get("sent") or {}
        kind = kinds.get(t.get("last_worker") or t.get("worker"))
        for n, how in (sent.get("skills") or {}).items():
            if how == "absent":
                add("skill-not-delivered", tid, f"{tid}: skill {n} was chosen but is not in its task file",
                    agent=kind)
            elif how == "missing":
                add("skill-missing-at-delivery", tid, f"{tid}: skill {n} could not be read when its task was written",
                    agent=kind)
        if sent.get("profile_ok") is False:
            add("profile-not-delivered", tid, f"{tid}: profile {sent.get('profile')} has rules, but its task file "
                "does not have them", agent=kind)
        if sent.get("role_ok") is False:
            add("role-not-delivered", tid, f"{tid}: its Role is not in its task file", agent=kind)
        if t.get("lead_picked"):
            respected.append(f"{tid}: the lead chose the coder ({', '.join(dict.fromkeys(t['lead_picked']))})")
        if t.get("model"):
            respected.append(f"{tid}: the plan locked the model ({t['model']})")
        if tid in forced:
            respected.append(f"{tid}: moved by hand (orch set --force)")
        if t.get("deferred"):
            respected.append(f"{tid}: the developer approved leaving some criteria undone")
        if status != "merged":
            continue
        given = [n for n, how in (sent.get("skills") or {}).items() if how == "ok"]
        res = _latest_result(t, tid) if given else None
        if res is not None:
            said = {str(x.get("name")) for x in res.get("skills") or [] if isinstance(x, dict)}
            quiet = [n for n in given if not any(_word_re(s).search(n) or s == n for s in said if s)]
            if quiet:
                add("skill-no-evidence", tid, f"{tid}: the result says nothing about {', '.join(quiet)}",
                    skills=len(quiet), agent=kind)
        files = None
        role, prof = t.get("role") or "", profs.get(t.get("profile") or "")
        if role or (prof and prof.get("owns")):
            with contextlib.suppress(Exception):
                files = [f["path"] for f in milestone_changes(st, tid).get("files") or []]
        if files and role:
            want = set().union(*[exts for words, exts in ROLE_STACKS.items() if any(_word_re(w).search(role) for w in words)])
            code = [f for f in files if "." in f.rsplit("/", 1)[-1] and f.rsplit(".", 1)[-1].lower() in CODE_EXTS]
            if want and code and not any(f.rsplit(".", 1)[-1].lower() in want for f in code):
                add("role-files-mismatch", tid, f"{tid}: Role \"{role[:60]}\", but the changed code is "
                    + ", ".join(sorted({'.' + f.rsplit('.', 1)[-1] for f in code})), files=len(code))
        if files and prof and prof.get("owns"):
            out = [f for f in files if not owns_match(f, prof["owns"])]
            if out:
                add("outside-profile-folders", tid, f"{tid}: {len(out)} file(s) outside profile {prof['name']}'s "
                    f"folders ({', '.join(out[:3])})", files=len(out))
        if not t.get("model"):              # judged by the facts when each job started, never by the team at the end
            picked = set(t.get("lead_picked") or [])
            low = [a for a in t.get("attempts") or [] if a.get("kind") == "coder" and a.get("agent") not in picked
                   and rank(a.get("planned_tier")) and rank(a.get("tier"))
                   and rank(a.get("tier")) < rank(a["planned_tier"]) <= a.get("team_top", 0)]
            if low:
                add("weaker-model-than-planned", tid, f"{tid}: planned {low[0]['planned_tier']}, ran on "
                    + ", ".join(dict.fromkeys(f"{a.get('model') or '?'} ({a.get('tier')})" for a in low)),
                    planned=low[0]["planned_tier"], ran=sorted({a.get("tier") for a in low}), jobs=len(low),
                    agent=kinds.get(low[0].get("agent")))
        if (t.get("review") and not t.get("review_round") and not t.get("review_ok") and tid not in forced
                and st.get("orch_mode") != "subagent"):      # Pi's reviewer subagent keeps no review rounds
            add("review-skipped", tid, f"{tid}: landed with no review round", agent=kind)
        if t.get("lost", 0) >= 2:
            add("many-lost-attempts", tid, f"{tid}: {t['lost']} lost attempts", lost=t["lost"], agent=kind)
        if t.get("fix", 0) >= 3:
            add("many-fix-rounds", tid, f"{tid}: {t['fix']} fix rounds", rounds=t["fix"])
        if t.get("escalated"):
            add("escalated", tid, f"{tid}: moved to a stronger model", planned=t.get("tier"))
    lw = st.get("lead_wake") or {}
    if lw.get("told") and not lw.get("ack"):      # the lead caught up later: no finding
        add("lead-wake-gave-up", None, "the lead did not read its events after orch's last wake-up",
            agent=(st.get("lead") or {}).get("kind"))
    base, br, started = st.get("base"), st.get("branch"), (st.get("run") or {}).get("started")
    if base and br and started:
        with contextlib.suppress(Exception):
            out = git("log", "--no-merges", f"--since=@{started}", "--format=%H%x00%B%x1e", f"{base}..{br}",
                      cwd=ROOT, check=False).stdout
            hand = [c.split("\0", 1)[0][:9] for c in out.split("\x1e") if c.strip()
                    and not re.search(r"(?m)^Milestones?: M", c.split("\0", 1)[-1])]
            if hand:
                add("by-hand-commits", None, f"{len(hand)} commit(s) on the branch orch did not make: "
                    + ", ".join(hand[:3]), commits=len(hand))
    for i, f in enumerate(found, 1):
        f["id"] = f"S{i}"
    return found, respected


SENTINEL_SECRET_RE = re.compile(r"(?:gh[pousr]_|github_pat_|sk-|xox[abp]-|AKIA)[A-Za-z0-9_\-]{8,}|"
                                r"[A-Za-z0-9+/_\-]{32,}={0,2}|[\w.+-]+@[\w-]+\.[\w.-]+|(?:~|/home|/Users|/root|/mnt|"
                                r"/tmp|/var|/opt|[A-Za-z]:\\)[^\s`)]*")


def sentinel_scrub(text, st=None):
    """Second guard on an issue body (it is built from fixed fields first): no secret-looking strings, emails,
    local paths, or this run's repo, branch and remote names."""
    out = SENTINEL_SECRET_RE.sub("[removed]", text)
    names = set()
    with contextlib.suppress(Exception):
        names |= {ROOT.name, (st or {}).get("branch") or "", (st or {}).get("title") or ""}
        url = git("remote", "get-url", "origin", cwd=ROOT, check=False).stdout.strip()
        names |= set(re.split(r"[/:]", url.removesuffix(".git"))[-2:]) if url else set()
    names = sorted((n for n in names if n and len(n) > 2 and n.lower() not in ("main", "master", "github.com")),
                   key=len, reverse=True)
    lines = []
    for line in out.split("\n"):        # the check's own marker lines stay whole (duplicate search needs them)
        if not line.startswith(("<!-- sentinel:", "- Check: `")):
            for n in names:
                line = re.sub(rf"(?<![\w-]){re.escape(n)}(?![\w-])", "[project]", line, flags=re.I)
        lines.append(line)
    return "\n".join(lines)


def sentinel_issue(check, items, st):
    """(title, body) of one GitHub issue for one check, from fixed fields only."""
    cat, who, _, expected, observed = SENTINEL_CHECKS[check]
    agents = sorted({str(f["facts"].get("agent")) for f in items if f["facts"].get("agent")})
    tids = [f["task"] for f in items if f["task"] and re.fullmatch(r"M\d+[a-z]?", f["task"])]
    ev = []
    for f in items:
        safe = {k: v for k, v in f["facts"].items() if k != "agent" and (isinstance(v, (int, float)) or
                v in (None,) + TIERS or (isinstance(v, list) and all(x in TIERS for x in v)))}
        ev.append(f"- {f['task'] or 'run'}: " + (", ".join(f"{k} {v}" for k, v in safe.items()) or "seen"))
    body = (f"<!-- sentinel:{check} -->\n**Orch Sentinel report** (sent by orch, from its own records; no code, paths, "
            f"names or chat)\n\n- Check: `{check}`\n- Category: {cat}\n- Likely cause: {who}\n"
            f"- orch version: {installed_version()}\n- OS: {sys.platform}\n"
            f"- Agent tools: {', '.join(agents) or 'n/a'}\n- Run mode: {st.get('mode') or 'full'}\n"
            f"- Seen: {len(items)} time(s) in one run" + (f" ({', '.join(tids[:10])})" if tids else "") + "\n\n"
            f"**Expected:** {expected}\n\n**Observed:** {observed}\n\n**Evidence (counts from orch's state):**\n"
            + "\n".join(ev[:20]) + f"\n\nSuggested look: the code behind `{check}` in `orch sentinel` "
            f"(bin/orch_main.py), and the step it checks.\n")
    return f"[sentinel] {cat}: {check}", sentinel_scrub(body, st)


def sentinel_store_path():
    return share_dir() / "sentinel-sent.json"


def sentinel_store():
    try:
        d = json.loads(sentinel_store_path().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sentinel_run(st):
    """Check the run and save the findings (.orchestrate/sentinel.json). Never raises."""
    try:
        found, respected = sentinel_findings(st)
        data = {"version": installed_version(), "ts": now(), "findings": found, "respected": respected}
        (ORCH / "sentinel.json").write_text(json.dumps(data, indent=1))
        return data
    except Exception as e:                      # orch checking itself must never stop a run
        log_line(f"sentinel: could not check this run ({e})")
        return None


def sentinel_reportable(data):
    """{check: [findings]} of the findings that may go to GitHub."""
    out = {}
    for f in (data or {}).get("findings") or []:
        if SENTINEL_CHECKS.get(f["check"], (0, 0, False))[2]:
            out.setdefault(f["check"], []).append(f)
    return out


def sentinel_summary_line(data):
    """One line for summary.md, only when there is something (the lead reads summary.md: kept to one line)."""
    fs = (data or {}).get("findings") or []
    if not fs:
        return ""
    rep, mode = sentinel_reportable(data), sentinel_reports()
    tail = ("" if not rep else " Those caused by orch go to GitHub by themselves, without code or names "
            "(`orch config sentinel-reports off` stops that)." if mode == "auto" else
            " `orch sentinel send` sends those caused by orch to GitHub." if mode == "ask" else "")
    return (f"## Sentinel: orch checking itself\n{len(fs)} finding(s) about how orch and the agents worked; "
            f"`orch sentinel` lists them.{tail} Nothing for the lead to do.\n\n")


def sentinel_spawn_send():
    """Send in the background (auto mode), so a slow or missing GitHub never holds up the event manager."""
    if sentinel_reports() != "auto":
        return
    with contextlib.suppress(Exception):
        with open(ORCH / "sentinel.log", "a") as log:
            subprocess.Popen([sys.executable, os.path.abspath(__file__), "sentinel", "send", "--auto"], cwd=ROOT,
                             stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)


def _gh(*args):
    try:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def sentinel_send(data, st, checks=None, auto=False):
    """Send each reportable check once per orch version: a comment on the open issue for it, else a new issue. Without
    gh (or signed out) the issue is saved as a draft with a link that opens it pre-filled. Returns printed lines."""
    lines, store = [], sentinel_store()
    groups = sentinel_reportable(data)
    if checks:
        groups = {k: v for k, v in groups.items() if k in checks}
    if not groups:
        return ["nothing to send: no finding here is caused by orch"]
    ver = installed_version()
    gh_ok = bool(shutil.which("gh")) and _gh("api", "user", "--jq", ".login")[0] == 0
    for check, items in groups.items():
        rec = store.get(check) or {}
        if ver in (rec.get("versions") or []):
            lines.append(f"{check}: already reported for {ver}" + (f" ({rec['issue']})" if rec.get("issue") else ""))
            continue
        title, body = sentinel_issue(check, items, st)
        if not gh_ok:
            dd = share_dir() / "sentinel-drafts"
            with contextlib.suppress(OSError):
                dd.mkdir(parents=True, exist_ok=True)
                (dd / f"{check}.md").write_text(f"# {title}\n\n{body}")
            from urllib.parse import quote
            lines.append(f"{check}: not sent (gh missing or not signed in). Draft: {dd / (check + '.md')}. Open it "
                         f"pre-filled: https://github.com/{SENTINEL_REPO}/issues/new?title={quote(title)}"
                         f"&body={quote(body[:6000])}")
            continue
        q = f'repo:{SENTINEL_REPO} is:issue is:open in:title sentinel "{check}"'
        code, out, err = _gh("api", "-X", "GET", "search/issues", "-f", f"q={q}", "--jq",
                             r'.items[] | "\(.number)\t\(.comments)\t\(.title)"')
        hit = next((x.split("\t") for x in out.splitlines() if x.count("\t") >= 2 and x.split("\t", 2)[2] == title),
                   None) if code == 0 else None
        num = hit[0] if hit else None
        if num and int(hit[1] or 0) >= SENTINEL_MAX_COMMENTS:
            store[check] = {**rec, "issue": rec.get("issue") or f"https://github.com/{SENTINEL_REPO}/issues/{num}",
                            "versions": (rec.get("versions") or [])[-20:] + [ver], "ts": now()}
            lines.append(f"{check}: issue #{num} already has {hit[1]} reports; not adding another")
            continue
        if num:
            code, out, err = _gh("api", f"repos/{SENTINEL_REPO}/issues/{num}/comments", "-f",
                                 f"body=Seen again on orch {ver}.\n\n{body}", "--jq", ".html_url")
        else:
            code, out, err = _gh("api", f"repos/{SENTINEL_REPO}/issues", "-f", f"title={title}", "-f", f"body={body}",
                                 "--jq", ".html_url")
        if code != 0:
            lines.append(f"{check}: GitHub refused it ({(err or out)[:200]}); kept here, try `orch sentinel send` later")
            continue
        url = out.splitlines()[-1] if out else ""
        store[check] = {"issue": url.split("#")[0], "versions": (rec.get("versions") or [])[-20:] + [ver], "ts": now()}
        lines.append(f"{check}: {'added to' if num else 'opened'} {url}")
    with contextlib.suppress(OSError):
        sentinel_store_path().parent.mkdir(parents=True, exist_ok=True)
        sentinel_store_path().write_text(json.dumps(store, indent=1))
    if auto:
        s = settings_load()
        if not s.get("sentinel_told"):
            lines.append("Orch Sentinel sends reports about orch itself to GitHub by itself (no code, paths or names). "
                         "`orch config sentinel-reports ask` asks first; `off` stops it.")
            s["sentinel_told"] = True
            settings_save(s)
    return lines


def cmd_sentinel(args):
    """orch sentinel [--json] | send [<check>...] [--auto] | issue <check> | tokens [--json] [--last N] [--top N]"""
    if args[:1] == ["tokens"]:
        num = lambda flag, dflt: int(args[args.index(flag) + 1]) if flag in args and args.index(flag) + 1 < len(args) \
            and args[args.index(flag) + 1].isdigit() else dflt
        rep = sentinel_tokens(tok_runs(num("--last", None)), num("--top", 10))
        print(json.dumps(rep, indent=1)) if "--json" in args else sentinel_tokens_print(rep)
        return
    st = load()
    if args[:1] == ["send"]:
        p = ORCH / "sentinel.json"
        data = json.loads(p.read_text()) if p.exists() else sentinel_run(st)
        auto = "--auto" in args
        if sentinel_reports() == "off" or (auto and sentinel_reports() != "auto"):
            print("not sent: `orch config sentinel-reports` is " + sentinel_reports())
            return
        for line in sentinel_send(data, st, [a for a in args[1:] if not a.startswith("--")], auto):
            print(line)
            if auto:
                log_line(f"sentinel: {line}")
        return
    data = sentinel_run(st) or {"findings": [], "respected": []}
    if args[:1] == ["issue"]:                 # what would be sent, exactly
        groups = sentinel_reportable(data)
        for check in args[1:] or list(groups):
            if check in groups:
                title, body = sentinel_issue(check, groups[check], st)
                print(f"# {title}\n\n{body}")
        return
    if "--json" in args:
        print(json.dumps(data, indent=1))
        return
    fs = data["findings"]
    print(f"Orch Sentinel — {st.get('branch') or 'this run'} (orch {installed_version()}; reports: {sentinel_reports()})")
    for f in fs:
        cat, who, rep = SENTINEL_CHECKS[f["check"]][:3]
        print(f" {f['id']:<4}{who:<12}{f['text']}" + ("  [to GitHub]" if rep else ""))
    for r in data.get("respected") or []:
        print(f" ok  respected   {r}")
    print(f"{len(fs)} finding(s)." + (" `orch sentinel issue` shows exactly what goes to GitHub." if sentinel_reportable(data)
                                       else "") if fs else "No findings: orch did what it meant to do.")


# ---- Orch Sentinel, part 5: `orch sentinel tokens` (6.59.0) ----------------------------------------------------
# Reads only what orch already saved for finished runs (.orchestrate/drafts/*/state.json, their review/ and
# sentinel.json) and the current run, never asks a model and never edits a skill, profile or playbook. Every "why"
# is a count from those files; every "fix" is a suggestion. 0 tokens for the lead, coders and reviewer.
TOK_ORCH_SECTIONS = ("Your role", "House rules", "Rules for you", "Result shape", "Check command", "Skills for this step",
                     "Skills orch does for you", "Acceptance criteria", "Earlier work", "Hard to undo: show proof",
                     "Guard: prove it catches the bad case",
                     "For the reviewer", "Approved UI preview", "Context: what the tasks")
TOK_PLAN_SECTIONS = ("Plan text", "Global instructions", "(top)")


def _tok_section_fix(sec):
    """(who, fix) for a big part of a task file."""
    if sec.startswith("Context: what the tasks"):
        return "orch", ("orch pastes up to 25 report lines of every milestone this one depends on: fewer lines, or "
                        "only the files and interfaces, would do (bin/orch_main.py write-task)")
    if sec.startswith(TOK_ORCH_SECTIONS):
        return "orch", f"trim orch's own \"{sec}\" text, or print it only when it applies (bin/orch_main.py write-task)"
    if sec.startswith(TOK_PLAN_SECTIONS):
        return "plan", "the plan's text for this milestone is long: say the what and why, leave the how to the coder"
    return "project", f"\"{sec}\" comes from the project (profiles, rules): keep it to what every coder needs"
TOK_BIG_BRIEF = 30_000          # chars handed to one build job (~7.5k tokens) before "big brief" is said
TOK_BIG_DIFF = 60_000           # chars of review text + diff per round before "big diff" is said


def _tok_n(u):
    return int(u.get("in") or 0) + int(u.get("out") or 0) if isinstance(u, dict) and "na" not in u else 0


def _tok_job(a):
    """What kind of job an attempt was, from the file orch sent."""
    if a.get("kind") == "reviewer":
        return "review"
    f = a.get("file") or "task.md"
    for pre, kind in (("task.md", "build"), ("review-fix-", "review-fix"), ("fix-", "check-fix"),
                      ("conflict-", "conflict"), ("integration-fix-", "integration-fix")):
        if f.startswith(pre):
            return kind
    return "other-fix"


def tok_runs(last=None):
    """[(label, folder, state)] of the finished runs in drafts (oldest first) plus the current run."""
    runs, top = [], ROOT / ".orchestrate"        # ORCH may point at the newest draft (use_draft_for)
    for d, _ in reversed(drafts_list(top)):
        with contextlib.suppress(OSError, ValueError):
            runs.append((d.name, d, migrate(json.loads((d / "state.json").read_text()))))
    if (top / "state.json").exists() and STATE == top / "state.json":
        token_fill_saved()
        with contextlib.suppress(OSError, ValueError):
            runs.append(("current run", ORCH, load()))
    return runs[-last:] if last else runs


def _tok_reviews(folder, tid, rounds):
    """(spec blockers, rules blockers, {rule: n}) from a run's saved review rounds of one milestone."""
    spec = rules = 0
    broke = {}
    for k in range(1, rounds + 1):
        d, _ = read_json(Path(folder) / "review" / tid / f"review-{k}.json")
        for f in (d or {}).get("findings") or [] if isinstance(d, dict) else []:
            if not isinstance(f, dict) or not str(f.get("severity", "")).lower().startswith("block"):
                continue
            if finding_axis(f) == "rules":
                rules += 1
                r = str(f.get("rule") or "").strip()
                if r:
                    broke[r] = broke.get(r, 0) + 1
            else:
                spec += 1
    return spec, rules, broke


def _tok_quiet(folder):
    """{skill: milestones whose result said nothing about it} from a run's sentinel.json."""
    out = {}
    d, _ = read_json(Path(folder) / "sentinel.json")
    for f in (d or {}).get("findings") or [] if isinstance(d, dict) else []:
        m = re.search(r"says nothing about (.+)$", str(f.get("text") or "")) if f.get("check") == "skill-no-evidence" else None
        for n in (m.group(1).split(", ") if m else []):
            out[n.strip()] = out.get(n.strip(), 0) + 1
    return out


def sentinel_tokens(runs, top=10):
    """The token report: totals, then the biggest costs with the reason the saved data shows and a fix to try."""
    tot = {"in": 0, "cached": 0, "out": 0, "jobs": 0, "unread": 0, "lead": 0}
    found, agents, skills, osec = [], {}, {}, {}
    compact = compact_on()
    for label, folder, st in runs:
        tasks = st.get("tasks") or {}
        for tid in st.get("order") or list(tasks):
            t = tasks.get(tid) or {}
            at = [a for a in t.get("attempts") or [] if isinstance(a, dict) and (a.get("tok_marker") or a.get("tokens"))]
            if not at:
                continue
            parts, n_by, wasted, wn = {}, {}, 0, 0
            for a in at:
                u, j = a.get("tokens"), _tok_job(a)
                tot["jobs"] += 1
                if not isinstance(u, dict) or "na" in u:
                    tot["unread"] += 1
                    continue
                for k in ("in", "cached", "out"):
                    tot[k] += int(u.get(k) or 0)
                parts[j] = parts.get(j, 0) + _tok_n(u)
                n_by[j] = n_by.get(j, 0) + 1
                if a.get("outcome") != "done":
                    wasted, wn = wasted + _tok_n(u), wn + 1
                g = agents.setdefault(a.get("agent") or "?", {"in": 0, "cached": 0, "out": 0, "jobs": 0, "nocache": False,
                                                              "kind": None, "tasks": set()})
                for k in ("in", "cached", "out"):
                    g[k] += int(u.get(k) or 0)
                g["jobs"] += 1
                g["nocache"] |= bool(u.get("nocache"))
                g["tasks"].add((label, tid))
                g["kind"] = g["kind"] or ((st.get("workers") or {}).get(a.get("agent")) or {}).get("kind")
            total = sum(parts.values())
            if not total:
                continue
            sent = t.get("sent") or {}
            for n, how in (sent.get("skills") or {}).items():
                if how == "ok":
                    s = skills.setdefault(n, {"milestones": 0, "reads": 0, "quiet": 0})
                    s["milestones"] += 1
                    s["reads"] += 1 + n_by.get("review", 0)      # the coder once, the reviewer every round
            builds = [a for a in at if _tok_job(a) == "build"]
            for sec, c in (sent.get("sections") or {}).items():
                if sec.startswith(TOK_ORCH_SECTIONS):
                    o = osec.setdefault(sec, {"chars": 0, "jobs": 0})
                    o["chars"] += c * max(1, len(builds))
                    o["jobs"] += max(1, len(builds))
            why, fix, who = [], [], "agent"
            build = parts.get("build", 0)
            rf, cf = parts.get("review-fix", 0), parts.get("check-fix", 0)
            if rf:
                spec, rules, broke = _tok_reviews(folder, tid, t.get("review_round", 0))
                why.append(f"{n_by['review-fix']} review-fix round(s) cost {_tk(rf)} ({round(100 * rf / total)}%)"
                           + (f", more than the first build ({_tk(build)})" if rf > build else "")
                           + (f"; the reviews found {spec} spec and {rules} rules blocker(s)" if spec or rules else ""))
                if rules > spec:
                    r = sorted(broke.items(), key=lambda x: -x[1])[:1]
                    fix.append((f"rule \"{r[0][0]}\" was broken {r[0][1]}x: " if r else "repo rules were missed: ")
                               + "put it in the profile's house rules or a project skill, so the coder sees it before "
                               "building, not after review")
                    who = "project"
                else:
                    fix.append("criteria were missed: write the acceptance criteria so each one can be checked (a "
                               "command, a screen, an exact output), or split the milestone")
                    who = "plan"
            if cf:
                why.append(f"the check failed {n_by['check-fix']} time(s) after the coder said done: {_tk(cf)} of fixes")
                fix.append("the coder should run the task file's Check command before it writes done; if the check "
                           "is slow or flaky, fix the check")
            if parts.get("conflict"):
                why.append(f"{n_by['conflict']} merge conflict job(s): {_tk(parts['conflict'])}")
                fix.append("milestones edited the same files: make one depend on the other, or split the files")
                who = "plan"
            if wasted:
                why.append(f"{wn} job(s) never finished (lost, parked or not delivered) and still cost {_tk(wasted)}")
                fix.append("see `orch report` for why they stopped; a coder that keeps getting lost needs a look")
            ins = sum(int((a.get("tokens") or {}).get("in") or 0) for a in at if _tok_n(a.get("tokens")))
            cached = sum(int((a.get("tokens") or {}).get("cached") or 0) for a in at if _tok_n(a.get("tokens")))
            if ins >= 1_000_000 and cached * 100 >= 80 * ins:
                why.append(f"{round(100 * cached / ins)}% of its {_tk(ins)} in was the agents' own chat read again "
                           f"(cached); new text was {_tk(ins - cached)}")
                fix.append("the chat grows with every step inside one milestone: a smaller milestone, or fewer steps "
                           "(the agent reading the same files again), keeps it down"
                           + ("" if compact else "; `orch config compact on` clears it between milestones"))
            big = [a.get("brief") for a in builds if a.get("brief")]
            if big and max(big) > TOK_BIG_BRIEF:
                secs = sorted((sent.get("sections") or {}).items(), key=lambda x: -x[1])[:2]
                why.append(f"its task file was big: {max(big):,} chars (" + ", ".join(f"{s} {c:,}" for s, c in secs) + ")")
                if secs:
                    w_, f_ = _tok_section_fix(secs[0][0])
                    fix.append(f_)
                    who = w_ if len(fix) == 1 else who
            rv = [a.get("brief") for a in at if _tok_job(a) == "review" and a.get("brief")]
            if rv and max(rv) > TOK_BIG_DIFF:
                why.append(f"each review read up to {max(rv):,} chars (review text + diff)")
                fix.append("the change is big for one review: split the milestone so each diff stays small")
                who = "plan"
            if not why:
                why.append(f"one build job ({_tk(build)}): no fix round, no retry; the tokens are the agent reading "
                           "the app's code itself")
                fix.append("nothing orch sent stands out; naming the files to touch in the plan keeps the reading down")
            found.append({"what": f"{tid} \"{(t.get('title') or tid)[:40]}\" ({label})", "tokens": total, "who": who,
                          "why": "; ".join(why), "fix": "; ".join(fix)})
        lt = (st.get("run") or {}).get("lead_tokens")
        if label == "current run" and st.get("lead"):
            with contextlib.suppress(Exception):
                lt = lead_tokens(st)
        if isinstance(lt, dict) and "na" not in lt and _tok_n(lt):
            n, wakes = _tok_n(lt), len(st.get("lead_events") or [])
            tot["lead"] += n
            for k in ("in", "cached", "out"):
                tot[k] += int(lt.get(k) or 0)
            kinds = {}
            for e in st.get("lead_events") or []:
                kinds[str(e.get("kind") or "?")] = kinds.get(str(e.get("kind") or "?"), 0) + 1
            lin = int(lt.get("in") or 0)
            share = round(100 * int(lt.get("cached") or 0) / lin) if lin and not lt.get("nocache") else None
            why = (f"{wakes} wake-up(s) (" + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])[:4])
                   + f"), about {_tk(n // max(1, wakes))} each" if wakes else "no wake-ups saved")
            why += f"; {share}% of its in was its own chat read again (cached)" if share is not None else ""
            top_k = max(kinds.items(), key=lambda x: x[1])[0] if kinds else None
            fix = ("turn on `orch config lead-compact on` so the planning does not ride along on every wake-up"
                   if not lead_compact_on() else
                   "turn off news-only wake-ups: `orch config news-wake off`" if news_wake_on() else
                   f"most wake-ups were `{top_k}`: each one makes the lead read its whole chat again, so fewer of "
                   "them (or orch handling that kind by itself) saves the most" if top_k and wakes >= 5 else
                   "nothing stands out: the lead's own text is measured in each PR (AGENTS.md)")
            found.append({"what": f"lead ({label})", "tokens": n, "who": "orch" if lead_compact_on() else "agent",
                          "why": why, "fix": fix})
        for n, q in _tok_quiet(folder).items():
            if n in skills:
                skills[n]["quiet"] += q
    for name, g in agents.items():
        n = g["in"] + g["out"]
        if not n or len(g["tasks"]) < 2:             # one milestone: its row already says it
            continue
        per = g["in"] // max(1, g["jobs"])
        share = 0 if g["nocache"] or not g["in"] else round(100 * g["cached"] / g["in"])
        why = (f"{g['jobs']} job(s) on {len(g['tasks'])} milestone(s): in {_tk(g['in'])} (about {_tk(per)} per job)"
               + ("" if g["nocache"] else f", of which cached {_tk(g['cached'])} ({share}%), fresh "
                  f"{_tk(max(0, g['in'] - g['cached']))}") + f", out {_tk(g['out'])}")
        if share >= 80 and per >= 500_000:
            fix = ("most of the 'in' is its own chat read again on every step (cached, cheaper but it adds up): "
                   + ("turn on `orch config compact on` so it starts each milestone clean" if not compact else
                      "compact is on between milestones, so the chat grows inside one milestone: smaller milestones "
                      "keep it down"))
        elif not g["nocache"] and share < 50 and per >= 200_000:
            fix = "most of the 'in' is new text (files, command output): name the files to touch in the plan"
        else:
            continue                                 # nothing to say: its jobs are in the milestones' rows
        found.append({"what": f"agent {name}" + (f" ({g['kind']})" if g["kind"] else ""), "tokens": n, "who": "agent",
                      "why": why, "fix": fix})
    for name, s in skills.items():
        f, bad = skill_file(name)
        size = 0 if bad else _chars(f)
        if not size:
            continue
        est = size // 4 * s["reads"]
        why = (f"SKILL.md is {size:,} chars (~{_tk(size // 4)} tokens), read about {s['reads']} time(s) in "
               f"{s['milestones']} milestone(s)")
        if s["quiet"]:
            why += f"; the coder's result said nothing about it in {s['quiet']} of them"
        fix = ("it may not fit these milestones: give it to fewer of them (the profile's or plan's `Skills:`)"
               if s["quiet"] * 2 >= s["milestones"] else
               "shorten it or split it, so each milestone gets only the part it needs" if size > 8000 else None)
        if not fix:                                  # small and used: nothing to say
            continue
        found.append({"what": f"skill {name}", "tokens": est, "who": "project", "why": why, "fix": fix, "estimate": True})
    for sec, o in osec.items():
        est = o["chars"] // 4
        if est < 2000:
            continue
        found.append({"what": f"orch's own \"{sec}\" text in task files", "tokens": est, "who": "orch", "estimate": True,
                      "why": f"sent in {o['jobs']} build job(s), about {o['chars'] // max(1, o['jobs']):,} chars each",
                      "fix": f"if it is not needed every time, print it only when it applies (bin/orch_main.py write-task)"})
    found.sort(key=lambda x: -x["tokens"])
    return {"runs": [r[0] for r in runs], "totals": tot, "top": found[:top], "more": max(0, len(found) - top)}


def sentinel_tokens_print(rep):
    t = rep["totals"]
    n = t["in"] + t["out"]
    if not rep["runs"]:
        print("No runs yet: `orch sentinel tokens` reads finished runs in .orchestrate/drafts/ and the current run.")
        return
    print(f"Token report: {len(rep['runs'])} run(s), {_tk(n)} tokens (in {_tk(t['in'])}, cached {_tk(t['cached'])}, "
          f"fresh {_tk(max(0, t['in'] - t['cached']))}, out {_tk(t['out'])}); {t['jobs']} job(s)"
          + (f", {t['unread']} with no token data" if t["unread"] else "")
          + (f"; lead {round(100 * t['lead'] / n)}%" if n and t["lead"] else ""))
    if not rep["top"]:
        print("No token data saved for these runs (older orch, or the agents' logs could not be read).")
        return
    print("Biggest costs. who = what to change: orch (orch's own text), plan, project (skills, rules), agent.")
    for i, f in enumerate(rep["top"], 1):
        print(f"{i:>2} {('~' if f.get('estimate') else '') + _tk(f['tokens']):>6}  {f['what']}   [who: {f['who']}]")
        print(f"          why: {f['why']}")
        print(f"          fix: {f['fix']}")
    if rep["more"]:
        print(f"... {rep['more']} more (`--top N`). ~ = estimate from file sizes. Suggestions only: orch never edits a "
              "skill, profile or playbook by itself.")
    else:
        print("~ = estimate from file sizes. Suggestions only: orch never edits a skill, profile or playbook by itself.")

def cmd_config(args):
    """orch config -> this machine's settings; orch config auto-update|compact|lead-compact|news-wake on|off."""
    if args[:1] == ["auto-update"] and args[1:2] and args[1].lower() in ("on", "off"):
        s = settings_load()
        s["auto_update"] = args[1].lower() == "on"
        settings_save(s)
        print(f"auto-update: {args[1].lower()}" + (" — orch installs new versions by itself when a new plan starts, "
              "never during a run" if s["auto_update"] else " — orch only tells you when a new version is out; "
              "update with `orch update`"))
        return
    if args[:1] == ["compact"] and args[1:2] and args[1].lower() in ("on", "off"):
        s = settings_load()
        s["compact"] = args[1].lower() == "on"
        settings_save(s)
        print(f"compact: {args[1].lower()}" + (" — a coder or the reviewer gets its tool's compact command "
              "(/compact) when its milestone is done, before it starts another one" if s["compact"] else
              " — orch never compacts an agent's chat; the tools still compact by themselves when the chat is full"))
        return
    if args[:1] == ["lead-compact"] and args[1:2] and args[1].lower() in ("on", "off"):
        s = settings_load()
        s["lead_compact"] = args[1].lower() == "on"
        settings_save(s)
        print(f"lead-compact: {args[1].lower()}" + (" — once per run, when the lead is idle after go, it gets its "
              "tool's compact command (/compact), so the planning does not ride along on every later call"
              if s["lead_compact"] else " — orch never compacts the lead's chat"))
        return
    if args[:1] == ["news-wake"] and args[1:2] and args[1].lower() in ("on", "off"):
        s = settings_load()
        s["news_wake"] = args[1].lower() == "on"
        settings_save(s)
        print(f"news-wake: {args[1].lower()}" + (" — MERGED, AUTO-DISPATCHED and ESCALATED wake the lead at once"
              if s["news_wake"] else " — MERGED, AUTO-DISPATCHED and ESCALATED wait for the lead's next wake-up "
              "(the board, orch view and orch story show them at once)"))
        return
    if args[:1] == ["sentinel"] and args[1:2] and args[1].lower() in ("on", "off"):
        s = settings_load()
        s["sentinel"] = args[1].lower() == "on"
        settings_save(s)
        print(f"sentinel: {args[1].lower()}" + (" — after each run orch checks its own records (`orch sentinel`)"
              if s["sentinel"] else " — orch does not check its own runs"))
        return
    if args[:1] == ["sentinel-reports"] and args[1:2] and args[1].lower() in SENTINEL_MODES:
        s = settings_load()
        s["sentinel_reports"] = args[1].lower()
        settings_save(s)
        print(f"sentinel-reports: {args[1].lower()} — " + {
            "auto": "findings caused by orch go to GitHub by themselves (fixed fields only, no code or names)",
            "ask": "nothing is sent until you run `orch sentinel send`",
            "off": "nothing is ever sent; `orch sentinel` still shows the findings here"}[args[1].lower()])
        return
    if args:
        die("usage: orch config | orch config auto-update on|off | orch config compact on|off | "
            "orch config lead-compact on|off | orch config news-wake on|off | orch config sentinel on|off | "
            "orch config sentinel-reports auto|ask|off")
    s = settings_load()
    env = os.environ.get("ORCH_AUTO_UPDATE")
    print(f"auto-update: {'on' if auto_update_on() else 'off'}"
          + (f" (ORCH_AUTO_UPDATE={env} overrides the saved setting)" if env else "")
          + ("" if "auto_update" in s or env else " (never asked: `orch config auto-update on` turns it on)"))
    cenv = os.environ.get("ORCH_COMPACT")
    reg = registry(required=False) or {}
    kinds = [k for k, v in reg.items() if str(v.get("compact") or "").strip()]
    print(f"compact: {'on' if compact_on() else 'off'}"
          + (f" (ORCH_COMPACT={cenv} overrides the saved setting)" if cenv in ("0", "1") else "")
          + (f" — coders and the reviewer on {', '.join(kinds)} get /compact between milestones; "
             "`orch config compact off` turns it off" if compact_on() and kinds else ""))
    lenv, nenv = os.environ.get("ORCH_LEAD_COMPACT"), os.environ.get("ORCH_NEWS_WAKE")
    print(f"lead-compact: {'on' if lead_compact_on() else 'off'}"
          + (f" (ORCH_LEAD_COMPACT={lenv} overrides the saved setting)" if lenv in ("0", "1") else "")
          + (" — the lead's chat is compacted once, after go" if lead_compact_on() else ""))
    print(f"news-wake: {'on' if news_wake_on() else 'off'}"
          + (f" (ORCH_NEWS_WAKE={nenv} overrides the saved setting)" if nenv in ("0", "1") else "")
          + (" — MERGED, AUTO-DISPATCHED and ESCALATED wake the lead at once" if news_wake_on() else
             " — MERGED, AUTO-DISPATCHED and ESCALATED come with the lead's next wake-up"))
    print(f"sentinel: {'on' if sentinel_on() else 'off'}, reports: {sentinel_reports()}"
          + (" (ORCH_SENTINEL_REPORTS overrides the saved setting)" if os.environ.get("ORCH_SENTINEL_REPORTS") else ""))
    print(f"installed: {installed_version()}" + ("" if release_install() else " (not a release install: no update checks)"))
    lc = int(s.get("last_check") or 0)
    print("last check: " + (time.strftime("%Y-%m-%d %H:%M", time.localtime(lc)) if lc else "never")
          + (f", latest seen: {s['latest_seen']}" if s.get("latest_seen") else "")
          + (" (ORCH_NO_UPDATE_CHECK=1: checks are off)" if os.environ.get("ORCH_NO_UPDATE_CHECK") == "1" else ""))
    print(f"settings file: {share_dir() / 'settings.json'}")


def auto_update_at_plan():
    """Start of a new plan (`orch lead plan`): with auto-update on, move to the newest release first and carry on
    as that version. Skipped (with one line saying why) during any run on this machine, for a major jump, in a repo
    pinned with .orch-version, and for a checkout. A failed update keeps the version that is here."""
    try:
        if os.environ.get("ORCH_UPDATED") == "1" or not release_install():
            return
        latest = latest_known()
        if not newer(latest):
            return
        cur = installed_version()
        note = f"herdr-orchestra {latest} is out (you have {cur})."
        if not auto_update_on():
            print(f"{note} Run `orch update`.\n")
            return
        if ver_tuple(latest)[0] > ver_tuple(cur)[0]:
            print(f"{note} It is a major version, so it is not installed by itself: read its changelog, then run "
                  f"`orch update`.\n")
            return
        if Path(".orch-version").exists():
            print(f"{note} Not installed: this repo pins its version in .orch-version.\n")
            return
        if now() - int(settings_load().get("last_auto_fail") or 0) < UPDATE_CHECK_S:
            print(f"{note} Auto-update failed earlier today (see {share_dir() / 'update.log'}); it tries again "
                  f"tomorrow, or run `orch update`.\n")
            return
        live = active_runs()
        if live:
            print(f"{note} Not installed now: a run is going ({', '.join(live)}). It installs when a plan starts "
                  f"with no run going.\n")
            return
        ok, msg = install_version(latest, quiet=True)
        if not ok:
            update_log(f"auto-update {cur} -> {latest} FAILED: {msg}")
            print(f"WARN auto-update to {latest} failed, {cur} is still active: {msg} (it tries again tomorrow; "
                  f"or run `orch update`)\n")
            s = settings_load()
            s["last_auto_fail"] = now()       # one try a day, not one per plan
            settings_save(s)
            return
        update_log(f"auto-update: {msg}")
        print(f"UPDATED {msg} (auto-update; turn it off with `orch config auto-update off`)")
        for x in changelog_lines(latest, 5):
            print(f"  - {x}")
        print()
        sys.stdout.flush()
        new = share_dir() / "current" / "bin" / "orch"
        os.environ["ORCH_UPDATED"] = "1"
        os.execv(sys.executable, [sys.executable, str(new), *sys.argv[1:]])
    except Exception as e:                    # an update problem never stops the plan
        update_log(f"auto-update error: {e!r}")


# ---------------------------------------------------------------- benchmark: cost and correctness with real agents
BENCH_DIR = Path(__file__).resolve().parent.parent / "benchmark"     # seed, plan, hidden tests, reference, score.py
BENCH_USAGE = "usage: orch benchmark <coder kind>[:model] [reviewer kind[:model]] [--note \"what changed\"]  |  orch benchmark show"


def bench_results():
    return share_dir() / "benchmark"


def cmd_benchmark(args):
    """orch benchmark <coder>[:model] [reviewer[:model]] [--note ...] -> 4 small milestones with real agents in a throwaway
    repo, scored by hidden tests the coder never sees, next to orch's tokens, rounds and time. One row per run in
    ~/.local/share/herdr-orchestra/benchmark/results.md. orch benchmark show -> that table."""
    res = bench_results()
    if args[:1] == ["show"]:
        md = res / "results.md"
        print(md.read_text().rstrip() if md.is_file() else f"no benchmark runs yet ({md}): run `{BENCH_USAGE[7:].split('  |')[0]}`")
        return
    note, pos, rest = "", [], list(args)
    while rest:
        a = rest.pop(0)
        if a == "--note":
            note = rest.pop(0) if rest else die(BENCH_USAGE)
        elif a.startswith("-"):
            die(BENCH_USAGE)
        else:
            pos.append(a)
    if not 1 <= len(pos) <= 2:
        die(BENCH_USAGE)
    if not (BENCH_DIR / "plan.md").is_file():
        die(f"the benchmark files are missing ({BENCH_DIR}): reinstall with `orch update`")
    reg = registry()
    roles = []
    for spec, role in zip(pos, ("coder", "reviewer")):
        kind, _, model = spec.partition(":")
        if kind not in reg:
            die(f"unknown agent kind {kind!r} — known: {', '.join(reg)}")
        roles.append((role, kind, model or None, f"bench-{role}"))
    if not shutil.which(HERDR):
        die("herdr is not on PATH (set HERDR=/path/to/herdr)")
    me = [sys.executable, str(Path(__file__).resolve())]
    env = {**os.environ, "ORCH_SENTINEL_REPORTS": os.environ.get("ORCH_SENTINEL_REPORTS", "off")}
    if os.environ.get("ORCH_BENCH_DOCTOR", "1") != "0" and \
            subprocess.run(me + ["doctor", *dict.fromkeys(k for _, k, _, _ in roles)], env=env).returncode:
        die("orch doctor found a problem: fix it first")
    app = Path(os.environ.get("ORCH_BENCH_APP") or Path(tempfile.mkdtemp(prefix="orch-bench-")) / "app")
    app.mkdir(parents=True)
    for f in (BENCH_DIR / "seed").iterdir():     # the hidden tests and the reference answers never enter this repo
        shutil.copy(f, app / (".gitignore" if f.name == "gitignore" else f.name))   # npm drops a shipped .gitignore
    git_id = ["-c", "user.email=bench@example.com", "-c", "user.name=bench"]
    for cmd in (["init", "-q", "-b", "main"], ["add", "."], [*git_id, "commit", "-qm", "init"]):
        subprocess.run(["git", *cmd], cwd=app, check=True, capture_output=True)
    member = lambda r: f"{r[3]} ({r[1]}{': ' + r[2] if r[2] else ''})"
    rv = roles[1] if len(roles) > 1 else None
    plan = (BENCH_DIR / "plan.md").read_text().replace("__WORKERS__", member(roles[0])).replace(
        "__REVIEWER__", member(rv) if rv else "none (developer: benchmark without a reviewer)").replace(
        "__REVIEW__", "yes" if rv else "no")
    (app / ".orchestrate").mkdir()
    (app / ".orchestrate" / "plan.md").write_text(plan)
    print(f"\nStart the agent(s) in Herdr panes whose folder is: {app}")
    for role, kind, model, name in roles:
        cmd = launch_cmd(kind, reg[kind], model, strict=False, role=role if role == "reviewer" else None, cwd=app,
                         worker=True)
        print(f"  {role + ':':<10}{cmd}      then name it:  herdr agent rename <its pane> {name}")
    wait_s = float(os.environ.get("ORCH_BENCH_WAIT_S", "600"))
    print(f"Waiting up to {int(wait_s // 60)} minutes for herdr to see them…", flush=True)
    end = time.time() + wait_s
    while not all(herdr_presence(n)[0] == "agent" for *_, n in roles):
        if time.time() > end:
            die(f"herdr never saw {', '.join(n for *_, n in roles if herdr_presence(n)[0] != 'agent')} — giving up")
        time.sleep(5)
    start = time.time()
    code = subprocess.run(me + ["autopilot"], cwd=app, env=env).returncode
    secs = int(time.time() - start)
    print(f"autopilot ended with exit {code} after {secs}s; waiting for the agents to write their token logs…", flush=True)
    time.sleep(TOKEN_GRACE_S + 5)
    rep = app.parent / "report.json"
    r = subprocess.run(me + ["report", "--json"], cwd=app, env=env, text=True, capture_output=True)
    rep.write_text(r.stdout if r.returncode == 0 else "{}")
    if r.returncode:
        print("orch report --json failed: tokens and rounds show as ?")
    res.mkdir(parents=True, exist_ok=True)
    spec = lambda i: pos[i] if len(pos) > i else ""
    s = subprocess.run([sys.executable, "-I", str(BENCH_DIR / "score.py"), "--repo", str(app), "--ref", "feature/bench",
                        "--report", str(rep), "--coder", spec(0), "--reviewer", spec(1), "--secs", str(secs),
                        "--version", installed_version(), "--note", note, "--md", str(res / "results.md"),
                        "--jsonl", str(res / "results.jsonl")])
    print(f"\nRecorded in {res / 'results.md'} (`orch benchmark show`; details in results.jsonl). The run's repo is {app}")
    sys.exit(s.returncode)


def command_help(words):
    """The USAGE lines of one command (`orch team up --help` -> the `team up` lines), or of all its forms."""
    blocks, cur = [], None
    for line in USAGE.splitlines()[1:]:
        if line.startswith("  ") and not line.startswith("   ") and line.strip():
            cur = [line]
            blocks.append(cur)
        elif cur is not None and line.startswith("   ") and line.strip():
            cur.append(line)
        else:
            cur = None
    mine = [b for b in blocks if b[0].split()[0] == words[0]]
    if len(words) > 1:
        sub = [b for b in mine if len(b[0].split()) > 1 and words[1] in re.split(r"[|\[\]\s]+", b[0].split(None, 1)[1])]
        mine = sub or mine
    return "\n".join("\n".join(b) for b in mine)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and any(a in ("--help", "-h") for a in sys.argv[2:]):   # never run the command itself
        words = [sys.argv[1]] + [a for a in sys.argv[2:sys.argv.index("--help") if "--help" in sys.argv[2:]
                                                  else sys.argv.index("-h")] if not a.startswith("-")][:1]
        text = command_help(words)
        print("usage: orch <command> [args]\n" + text if text else USAGE)
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] in ("version", "--version", "-v"):
        print(f"herdr-orchestra {installed_version()}")
        update_notice()
        sys.exit(0)
    NO_REPO_COMMANDS = {"lead": cmd_lead, "agents": cmd_agents, "doctor": cmd_doctor, "models": cmd_models,
                        "team": cmd_team, "update": cmd_update, "config": cmd_config, "mode": cmd_mode,
                        "setup": cmd_setup, "guard": cmd_guard, "benchmark": cmd_benchmark}
    if (len(sys.argv) >= 2 and sys.argv[1] in NO_REPO_COMMANDS      # work outside a git repo
            and sys.argv[2:3] not in (["up"], ["tidy"], ["--crash"])):         # (`orch team up|tidy` read the run's state)
        try:
            NO_REPO_COMMANDS[sys.argv[1]](sys.argv[2:])
            sys.stdout.flush()
        except BrokenPipeError:        # `orch config | head`: the reader has what it wanted
            with contextlib.suppress(OSError):
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(USAGE)
        sys.exit(0 if len(sys.argv) < 2 or sys.argv[1] in ("--help", "-h", "help") else 2)
    _ws = find_workspace(Path.cwd())
    if _ws is not None:                    # a workspace of several repos: each repo is its own run
        workspace_main(_ws, sys.argv[1], sys.argv[2:])
    ROOT = main_root()
    ORCH = ROOT / ".orchestrate"
    ORCH.mkdir(exist_ok=True)
    STATE = ORCH / "state.json"
    BG_DIR = ORCH / "bg"
    use_draft_for(sys.argv[1])
    if sys.argv[1] not in LEASE_FREE:
        require_driver()
    try:
        if sys.argv[1] in UNLOCKED:
            COMMANDS[sys.argv[1]](sys.argv[2:])
        else:
            with state_lock():
                COMMANDS[sys.argv[1]](sys.argv[2:])
    except BrokenPipeError:            # `orch status | head`: the reader has what it wanted
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)
