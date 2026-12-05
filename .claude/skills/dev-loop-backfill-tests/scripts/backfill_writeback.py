#!/usr/bin/env python3
"""backfill_writeback: what a backfill run leaves in the shared brain. No model.

Two things, both already settled by someone other than a model:
  * every claim a person marked known-bug, as an `active` lesson of kind `codebase`: what the
    route does today, what the person said it should do, and where. The next loop that touches
    that code starts knowing the bug is known and has a todo test waiting.
  * loop-health metrics from the ledger: routes tested and blocked, rounds a tested route took,
    and the share of in-scope mutants killed.
No claim a model wrote and nobody marked reaches the brain, and `intended` claims do not either:
they live in the repo as tests, which is the better record.

DRY RUN BY DEFAULT: prints the plan (every kb call, argv and all) and changes nothing. --apply
runs the calls through the qa-kb CLI. It refuses a ledger that fails `backfill_gate.py check`.

Usage: backfill_writeback.py --app <app-root> --project P [--loop-id L] [--run-id R] [--out F] [--apply] [--kb PATH]
Exit 0 planned or all applied · 1 a kb call failed or the ledger does not check · 2 bad usage.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", "..", "..", ".."))
DEFAULT_KB = os.path.join(ROOT, ".claude", "skills", "qa-kb", "scripts", "kb.py")
GATE = os.path.join(HERE, "backfill_gate.py")
SOURCE = "dev-loop-backfill-tests"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--loop-id", default=SOURCE)
    ap.add_argument("--run-id", default="")
    ap.add_argument("--out")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--kb", default=os.environ.get("KB_BIN") or DEFAULT_KB)
    a = ap.parse_args()
    app = os.path.realpath(a.app)
    try:
        cfg = json.load(open(os.path.join(app, "backfill.config.json")))
        state = os.path.join(app, cfg.get("state_dir", "tests/backfill"))
        ledger = json.load(open(os.path.join(state, "ledger.json")))
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": "ledger unreadable: %s" % e}))
        return 2
    chk = subprocess.run([sys.executable, GATE, "check", "--app", app], capture_output=True, text=True)
    if chk.returncode != 0:
        print(json.dumps({"ok": False, "error": "the ledger does not check; nothing is written from it", "check": chk.stdout.strip()[-600:]}))
        return 1
    tags = ["--project", a.project, "--loop-id", a.loop_id] + (["--run-id", a.run_id] if a.run_id else [])
    calls = []
    for r in ledger["routes"]:
        lp = os.path.join(state, "locks", r["id"] + ".lock.json")
        if not os.path.exists(lp):
            continue
        lock = json.load(open(lp))
        for c in lock["claims"]:
            if c["mark"] != "known-bug":
                continue
            where = ", ".join("%s:%d-%d" % (x["path"], x["line_start"], x["line_end"]) for x in c["cites"])
            text = "Known bug in %s %s: %s Expected: %s (%s; todo test %s/%s/%s.todo.test.js)" % (
                r["method"], r["path"], c["statement"], c["expected"], where, cfg.get("tests_root", "tests/routes"), r["id"], c["id"])
            meta = {"route": r["id"], "claim_id": c["id"], "marked_by": lock.get("by"), "cites": c["cites"], "commit": lock.get("base_commit", "")}
            calls.append({"store": "lessons", "route": r["id"], "claim_id": c["id"],
                          "argv": ["write", "lessons", "--kind", "codebase", "--area", r["id"], "--text", text, "--status", "active",
                                   "--source", SOURCE, "--metadata", json.dumps(meta, sort_keys=True)] + tags})
    routes = ledger["routes"]
    tested = [r for r in routes if r["status"] == "TESTED"]
    metrics = [("backfill_routes_tested", float(len(tested)), "routes"),
               ("backfill_routes_blocked", float(sum(r["status"] == "BLOCKED" for r in routes)), "routes")]
    killed = total = 0
    for r in tested:
        g = (r.get("evidence") or {}).get("gate") or {}
        mu = g.get("mutation") or {}
        killed += mu.get("killed", 0) + mu.get("timeout", 0)
        total += mu.get("total", 0) - mu.get("no_coverage", 0)  # the mutants a test ran
        if g.get("round"):
            calls.append({"store": "metrics", "name": "backfill_rounds_to_tested", "route": r["id"],
                          "argv": ["metric", "--name", "backfill_rounds_to_tested", "--value", str(float(g["round"])), "--unit", "rounds",
                                   "--source", SOURCE, "--metadata", json.dumps({"route": r["id"]})] + tags})
    if total:
        metrics.append(("backfill_mutants_killed_ratio", round(killed / total, 4), "ratio"))
    for name, val, unit in metrics:
        calls.append({"store": "metrics", "name": name,
                      "argv": ["metric", "--name", name, "--value", repr(val), "--unit", unit, "--source", SOURCE] + tags})
    plan = {"ok": True, "mode": "apply" if a.apply else "dry-run", "project": a.project,
            "lessons": sum(c["store"] == "lessons" for c in calls), "metrics": sum(c["store"] == "metrics" for c in calls), "calls": calls}
    failed = 0
    if a.apply:
        for call in calls:
            r = subprocess.run([sys.executable, a.kb] + call["argv"], capture_output=True, text=True)
            call["exit"] = r.returncode
            call["result"] = (r.stdout or r.stderr).strip()[-400:]
            failed += r.returncode != 0
        plan["failed"] = failed
    text = json.dumps(plan, indent=2)
    if a.out:
        with open(a.out, "w") as fh:
            fh.write(text + "\n")
    print(text)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
