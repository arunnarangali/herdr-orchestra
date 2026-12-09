#!/usr/bin/env python3
"""Score one benchmark run: the hidden tests (correct output) next to orch's own numbers (tokens, rounds, time).

    python3 score.py --repo <app> --ref feature/bench --report report.json --coder claude:sonnet \
        [--reviewer codex] [--secs 900] [--version 6.62.0] [--note "..."] [--md results.md] [--jsonl results.jsonl]

The hidden tests (hidden/test_hidden_<Mn>.py) are never in the run's repo: they are copied next to a fresh export of
<ref> here, so a coder can't see them or change them. A milestone counts as correct only when every one of its hidden
tests passes. Nothing is guessed: a number orch did not record shows as "?".
"""
import argparse
import datetime
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = ("import json, os, sys, unittest; sys.path.insert(0, os.getcwd()); "
          "s = unittest.defaultTestLoader.loadTestsFromName(sys.argv[1]); "
          "r = unittest.TextTestRunner(stream=open(os.devnull, 'w')).run(s); "
          "bad = {getattr(t, 'test_case', t).id() for t, _ in r.failures + r.errors}; "
          "print(json.dumps({'ran': r.testsRun, 'bad': len(bad)}))")   # a test with failing subtests counts once
MD_INTRO = ("# orch benchmark results\n\nOne row per `orch benchmark` run on this machine. Hidden tests: milestones whose hidden "
            "tests all pass (the coder never sees them). Tokens from `orch tokens`; \u2265 means a log could not be "
            "read.\n\n")
MD_HEAD = ("| Date | orch | Coder | Reviewer | Hidden tests | Merged | First pass | Fix rounds | Review rounds | Tokens | "
           "Time | Note |\n|---|---|---|---|---|---|---|---|---|---|---|---|\n")


def export(repo, ref, dest):
    """The files of <ref> in <repo>, written to dest (no .git, so nothing in it can point back)."""
    tar = subprocess.run(["git", "-C", str(repo), "archive", ref], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        try:
            t.extractall(dest, filter="data")
        except TypeError:                     # Python before 3.12 (and before the backports): no filter argument
            t.extractall(dest)


def hidden(repo, ref, hidden_dir):
    """{Mn: {"ran", "bad", "ok"}} for every hidden test file."""
    out = {}
    if subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"],
                      capture_output=True).returncode:
        print(f"no {ref} in {repo}: the run made no commit, so every hidden test counts as failed", file=sys.stderr)
        return {f.stem.removeprefix("test_hidden_"): {"ran": 0, "bad": 0, "ok": False}
                for f in sorted(Path(hidden_dir).glob("test_hidden_*.py"))}
    for f in sorted(Path(hidden_dir).glob("test_hidden_*.py")):
        tid = f.stem.removeprefix("test_hidden_")
        with tempfile.TemporaryDirectory() as d:
            export(repo, ref, d)
            shutil.copy(f, d)
            try:
                r = subprocess.run([sys.executable, "-I", "-c", RUNNER, f.stem], cwd=d, text=True,
                                   capture_output=True, timeout=60)
                res = json.loads(r.stdout.strip().splitlines()[-1])
            except (subprocess.TimeoutExpired, ValueError, IndexError):
                res = {"ran": 0, "bad": 1}
        res["ok"] = res["ran"] > 0 and res["bad"] == 0
        out[tid] = res
    return out


def tok(n):
    n = int(n or 0)
    return f"{n / 1e6:.2f}M" if n >= 1_000_000 else f"{round(n / 1000)}k" if n >= 1000 else str(n)


def score(a):
    rep = json.loads(Path(a.report).read_text()) if a.report and Path(a.report).is_file() else {}
    hid = hidden(a.repo, a.ref, a.hidden)
    rows = {r["task"]: r for r in rep.get("tasks") or []}
    toks = {r["task"]: r for r in (rep.get("tokens") or {}).get("tasks") or []}
    tot = rep.get("totals") or {}
    tasks = []
    for tid in sorted(set(hid) | set(rows)):
        r, t = rows.get(tid, {}), toks.get(tid, {})
        tasks.append({"task": tid, "hidden": hid.get(tid), "status": r.get("status"),
                      "first_pass": r.get("first_pass"), "fix_rounds": r.get("fix_rounds"),
                      "review_rounds": r.get("review_rounds"), "tokens": t.get("total"),
                      "coder_tokens": t.get("coder"), "review_tokens": t.get("review")})
    tk = rep.get("tokens") or {}
    rec = {"date": datetime.date.today().isoformat(), "orch": a.version, "coder": a.coder,
           "reviewer": a.reviewer or "none", "secs": a.secs, "note": a.note,
           "hidden_ok": sum(1 for v in hid.values() if v["ok"]), "hidden_total": len(hid),
           "merged": tot.get("merged"), "tasks_total": tot.get("tasks"), "first_pass": tot.get("first_pass"),
           "fix_rounds": tot.get("fix_rounds"),
           "review_rounds": sum(r.get("review_rounds") or 0 for r in rows.values()) if rows else None,
           "tokens": tk.get("total"), "tokens_partial": tk.get("partial"), "tasks": tasks}
    return rec


def md_row(rec):
    q = lambda v: "?" if v is None else str(v)
    wrong = [t["task"] for t in rec["tasks"] if t["hidden"] and not t["hidden"]["ok"]]
    hidden_ = f"{rec['hidden_ok']}/{rec['hidden_total']}" + (f" (wrong: {', '.join(wrong)})" if wrong else "")
    tokens = "?" if rec["tokens"] is None else ("≥" if rec["tokens_partial"] else "") + tok(rec["tokens"])
    secs = "?" if rec["secs"] is None else f"{int(rec['secs']) // 60}m{int(rec['secs']) % 60:02d}s"
    merged = f"{q(rec['merged'])}/{q(rec['tasks_total'])}"
    cells = [rec["date"], q(rec["orch"]), rec["coder"], rec["reviewer"], hidden_, merged, q(rec["first_pass"]),
             q(rec["fix_rounds"]), q(rec["review_rounds"]), tokens, secs, rec["note"] or ""]
    return "| " + " | ".join(c.replace("|", "/") for c in cells) + " |\n"


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--repo", required=True)
    p.add_argument("--ref", default="feature/bench")
    p.add_argument("--report")
    p.add_argument("--hidden", default=str(HERE / "hidden"))
    p.add_argument("--coder", required=True)
    p.add_argument("--reviewer", default="")
    p.add_argument("--secs", type=int)
    p.add_argument("--version")
    p.add_argument("--note", default="")
    p.add_argument("--md")
    p.add_argument("--jsonl")
    a = p.parse_args()
    rec = score(a)
    row = md_row(rec)
    if a.md:
        md = Path(a.md)
        text = md.read_text() if md.is_file() else ""
        if MD_HEAD.splitlines()[0] not in text:
            text += ("\n" if text and not text.endswith("\n") else "") + (MD_INTRO if not text else "") + MD_HEAD
        md.write_text(text + row)
    if a.jsonl:
        with open(a.jsonl, "a") as f:
            f.write(json.dumps(rec) + "\n")
    for t in rec["tasks"]:
        h = t["hidden"]
        print(f"{t['task']:<4} hidden {'ok  ' if h and h['ok'] else 'WRONG' if h else '-    '}"
              f"{'' if not h else ' (' + str(h['ran'] - h['bad']) + '/' + str(h['ran']) + ' tests)'}"
              f"  status {t['status'] or '?'}  fix rounds {t['fix_rounds'] if t['fix_rounds'] is not None else '?'}"
              f"  tokens {tok(t['tokens']) if t['tokens'] is not None else '?'}")
    print(row.rstrip())
    return 0 if rec["hidden_ok"] == rec["hidden_total"] else 1


if __name__ == "__main__":
    sys.exit(main())
