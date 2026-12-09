#!/usr/bin/env python3
"""check_triage.py: prove a triage.json against the run it claims to triage.

    check_triage.py --triage <evid>/<key>/triage.json [--brief <evid>/<key>/triage-brief.json]

Checks, beyond the contract (validate.py already enforces QA-SUITE-TRIAGE-H1):
  T1 coverage   every red test in the brief has exactly one entry; no entry names a test the brief
                does not hold (an invented or duplicated classification is a lie the router acts on).
  T2 flaky      a test classified flaky has evidence: pre_class flaky-*, rerun_flipped true, or a
                re-run history containing a pass. A guess is not a flake.
  T3 pre-class  a deterministic environment pre-class may not become a test_bug or an app_bug, and a
                flaky pre-class may not be healed (heal a flake and the flake moves).
  T4 next       next_action agrees with the failures: heal iff some entry is healable;
                escalate-environment iff every entry is environment.

Exit 0 = proven · 1 = a check failed (stderr-free JSON names it) · 2 = usage.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

KIT = Path(__file__).resolve().parents[4]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--triage", required=True)
    ap.add_argument("--brief")
    a = ap.parse_args(argv)
    tpath = Path(a.triage)
    bpath = Path(a.brief) if a.brief else tpath.parent / "triage-brief.json"
    try:
        tri = json.loads(tpath.read_text())
        brief = json.loads(bpath.read_text())
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": "unreadable input: %s" % e}))
        return 2
    problems: List[Dict[str, Any]] = []
    v = subprocess.run([sys.executable, str(KIT / "contracts/validate.py"), str(KIT / "contracts/qa-suite-triage.json"),
                        str(tpath)], capture_output=True, text=True)
    if v.returncode != 0:
        problems.append({"check": "contract", "detail": v.stdout.strip()[-800:]})

    by_brief = {i["test_id"]: i for i in brief.get("failures") or []}
    entries = tri.get("failures") or []
    seen: Dict[str, int] = {}
    for e in entries:
        seen[e.get("test_id")] = seen.get(e.get("test_id"), 0) + 1
    for tid in by_brief:
        if seen.get(tid, 0) == 0:
            problems.append({"check": "T1", "test_id": tid, "detail": "red test not classified"})
    for tid, n in seen.items():
        if tid not in by_brief:
            problems.append({"check": "T1", "test_id": tid, "detail": "classified test is not red in this run"})
        elif n > 1:
            problems.append({"check": "T1", "test_id": tid, "detail": "classified %d times" % n})

    for e in entries:
        b = by_brief.get(e.get("test_id"))
        if not b:
            continue
        pre = b.get("pre_class") or ""
        if e.get("class") == "flaky":
            evidence = pre.startswith("flaky") or e.get("rerun_flipped") is True or "passed" in (b.get("reruns") or [])
            if not evidence:
                problems.append({"check": "T2", "test_id": e["test_id"],
                                 "detail": "flaky with no evidence (no flip, no known rate)"})
        if pre == "environment" and e.get("class") in ("test_bug", "app_bug"):
            problems.append({"check": "T3", "test_id": e["test_id"],
                             "detail": "environment signature matched; cannot be %s" % e.get("class")})
        if pre.startswith("flaky") and e.get("healable"):
            problems.append({"check": "T3", "test_id": e["test_id"], "detail": "a flake is never healed"})

    healable = any(e.get("healable") for e in entries)
    all_env = bool(entries) and all(e.get("class") == "environment" for e in entries)
    na = tri.get("next_action")
    if healable and na != "heal":
        problems.append({"check": "T4", "detail": "a failure is healable but next_action is %s" % na})
    if na == "heal" and not healable:
        problems.append({"check": "T4", "detail": "next_action heal with nothing healable"})
    if all_env and na != "escalate-environment":
        problems.append({"check": "T4", "detail": "every failure is environment; next_action must be escalate-environment"})
    if na == "escalate-environment" and not all_env:
        problems.append({"check": "T4", "detail": "escalate-environment while some failure is not environment"})

    print(json.dumps({"ok": not problems, "problems": problems, "classified": len(entries), "red": len(by_brief)}))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
