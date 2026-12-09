#!/usr/bin/env python3
"""e2e_router.py: the e2e suite loop's deterministic next step, read from the run directory.

    e2e_router.py next      --run-dir <evid>/<run_key>     # what to do now (one JSON action)
    e2e_router.py preflight [--kb-off]                     # brain reachable, not paused, suite lists, app up
    e2e_router.py new-key                                  # a fresh run key, E2E-YYYYMMDD-HHMM

The recipe never decides order or caps in prose; it asks `next`, does that one thing, and asks
again. Actions, in the order they can appear:

  run          no suite-run.json yet                                     → suite_run.py run
  stop         the run is blocked (environment / empty)                   → writeback, report, escalate
  prep         red, and the triage brief is missing or older than a re-run → triage_prep.py
  rerun        re-run-safe reds with no pre-class and no re-run yet        → suite_run.py --only … --repeat N
  triage       brief ready, triage.json missing or failing check_triage    → the triager (qa-suite-triage)
  heal         a healable test under the caps, with its attempt number     → qa-suite-heal
  writeback    nothing left to heal, writeback.json missing                → writeback.py --apply
  report       writeback done, FINAL-REPORT.md missing                     → render_report.py
  done

Caps come from loop-limits `e2e_suite_loop` (heal_max_tests, heal_max_attempts, flake_reruns). A
test stops being healed after `healed` or `proposed`, or when its attempts reach the cap; a
`rejected` or `failed` attempt allows one more with a different diff (heal.py enforces it).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

KIT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(KIT / ".claude/skills/qa-suite-run/scripts"))
import suite_lib as L  # noqa: E402


def _load(p: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def heal_state(run_dir: Path) -> Dict[str, Dict[str, Any]]:
    state: Dict[str, Dict[str, Any]] = {}
    for f in sorted((run_dir / "heal").glob("*.json")) if (run_dir / "heal").exists() else []:
        d = _load(f)
        if not d or "test_id" not in d:
            continue
        s = state.setdefault(d["test_id"], {"attempts": 0, "statuses": [], "last_sha": None, "last_attempt": 0})
        s["attempts"] += 1
        s["statuses"].append(d.get("status"))
        if (d.get("attempt") or 0) >= s["last_attempt"]:
            s["last_attempt"] = d.get("attempt") or 0
            s["last_sha"] = d.get("diff_sha256")
    return state


def decide(run_dir: Path, limits: Dict[str, Any]) -> Dict[str, Any]:
    run = _load(run_dir / "suite-run.json")
    if run is None:
        return {"action": "run"}
    if run.get("status") in ("blocked-environment", "blocked-empty"):
        if not (run_dir / "writeback.json").exists():
            return {"action": "writeback", "why": "run blocked: %s" % run.get("status")}
        if not (run_dir / "FINAL-REPORT.md").exists():
            return {"action": "report", "why": "run blocked: %s" % run.get("status")}
        return {"action": "done", "outcome": "blocked", "escalate": True}
    if run.get("status") == "green":
        if not (run_dir / "writeback.json").exists():
            return {"action": "writeback"}
        if not (run_dir / "FINAL-REPORT.md").exists():
            return {"action": "report"}
        return {"action": "done", "outcome": "green"}

    brief_p = run_dir / "triage-brief.json"
    reruns = sorted((run_dir / "reruns").glob("*.json")) if (run_dir / "reruns").exists() else []
    newest_rerun = max((r.stat().st_mtime for r in reruns), default=0)
    if not brief_p.exists() or brief_p.stat().st_mtime < newest_rerun:
        return {"action": "prep"}
    brief = _load(brief_p) or {}
    cands = brief.get("rerun_candidates") or []
    if cands:
        return {"action": "rerun", "tests": cands, "repeat": int(limits.get("flake_reruns", 2))}

    tri_p = run_dir / "triage.json"
    if not tri_p.exists():
        return {"action": "triage"}
    chk = subprocess.run([sys.executable, str(KIT / ".claude/skills/qa-suite-triage/scripts/check_triage.py"),
                          "--triage", str(tri_p), "--brief", str(brief_p)], capture_output=True, text=True)
    if chk.returncode != 0:
        try:
            problems = json.loads(chk.stdout).get("problems")
        except ValueError:
            problems = chk.stdout[-400:]
        return {"action": "triage", "why": "check_triage failed; fix triage.json", "problems": problems}
    tri = _load(tri_p) or {}

    if tri.get("next_action") == "heal":
        state = heal_state(run_dir)
        max_tests = int(limits.get("heal_max_tests", 3))
        max_attempts = int(limits.get("heal_max_attempts", 2))
        touched = [t for t in state if state[t]["attempts"] > 0]
        for f in tri.get("failures") or []:
            if not f.get("healable"):
                continue
            tid = f["test_id"]
            s = state.get(tid)
            if s is None:
                if len(touched) >= max_tests:
                    continue
                return {"action": "heal", "test_id": tid, "attempt": 1, "fix_hypothesis": f.get("fix_hypothesis"),
                        "cause": f.get("cause"), "brain_hits": f.get("brain_hits") or {}}
            done = any(x in ("healed", "proposed") for x in s["statuses"])
            if done or s["attempts"] >= max_attempts:
                continue
            return {"action": "heal", "test_id": tid, "attempt": s["last_attempt"] + 1,
                    "previous_sha": s["last_sha"], "previous_status": s["statuses"][-1],
                    "why": "the last attempt was %s; classify again and change the fix shape" % s["statuses"][-1]}

    if not (run_dir / "writeback.json").exists():
        return {"action": "writeback"}
    if not (run_dir / "FINAL-REPORT.md").exists():
        return {"action": "report"}
    return {"action": "done", "outcome": "red", "escalate": tri.get("next_action") == "escalate-environment"}


def preflight(kb_off: bool, config: Optional[str]) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    stack = L.load_stack(config)
    kb = L.KB("dry-run", project=os.environ.get("AGENT_KIT_PROJECT"))
    if not kb_off:
        st = kb.read("status")
        checks.append({"check": "brain", "ok": bool(st.get("ok") and st.get("reachable")),
                       "detail": st.get("brain") or st.get("error")})
        pz = kb.read("pause", "--status")
        checks.append({"check": "pause", "ok": pz.get("paused") is False,
                       "detail": "paused=%s" % pz.get("paused")})
    repo = stack.repo_dir()
    checks.append({"check": "repo", "ok": bool(repo and Path(repo).exists()), "detail": str(repo)})
    url = stack.get("app.url")
    if url:
        try:
            req = urllib.request.Request(url, method="GET", headers={"User-Agent": "e2e-preflight"})
            with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (configured app url)
                code = r.status
        except urllib.error.HTTPError as e:
            code = e.code
        except Exception as e:  # noqa: BLE001
            code = None
            checks.append({"check": "app", "ok": False, "detail": "unreachable: %s" % str(e)[:160]})
        if code is not None:
            checks.append({"check": "app", "ok": code < 500, "detail": "HTTP %s from %s" % (code, url)})
    if repo and Path(repo).exists():
        r = subprocess.run([sys.executable, str(KIT / ".claude/skills/qa-suite-run/scripts/suite_run.py"), "list",
                            "--cwd", str(repo), "--scratch", str(stack.evidence_root() / "_preflight")] +
                           (["--config", config] if config else []), capture_output=True, text=True)
        try:
            listed = json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            listed = {"ok": False, "error": (r.stderr or r.stdout)[-300:]}
        n = len(listed.get("tests") or [])
        checks.append({"check": "suite-lists", "ok": bool(listed.get("ok")) and n > 0,
                       "detail": "%d tests, %d re-run unsafe" % (n, sum(1 for t in listed.get("tests") or [] if not t["rerun_safe"]))
                       if listed.get("ok") else listed.get("error")})
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("next"); n.add_argument("--run-dir", required=True)
    p = sub.add_parser("preflight"); p.add_argument("--kb-off", action="store_true"); p.add_argument("--config")
    sub.add_parser("new-key")
    a = ap.parse_args(argv)
    if a.cmd == "new-key":
        print(json.dumps({"run_key": datetime.datetime.now().strftime("E2E-%Y%m%d-%H%M")}))
        return 0
    if a.cmd == "preflight":
        res = preflight(a.kb_off, a.config)
        print(json.dumps(res))
        return 0 if res["ok"] else 1
    limits = L.e2e_settings(None)["limits"]
    print(json.dumps(decide(Path(a.run_dir), limits), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
