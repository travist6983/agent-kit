#!/usr/bin/env python3
"""render_report.py: FINAL-REPORT.md for one e2e suite run, built only from the run's artifacts.

    render_report.py --run-dir <evid>/<run_key>

Sections: the verdict line; counts; every red test with its class, evidence and what happened to
it (healed on branch X, proposed patch, rejected and why, app bug draft, flaky, blocked); the heal
branch and how to review it; what the brain recalled and what was written back; quarantined tests
(never silently dropped); and the created-records note when re-run-unsafe tests ran.
qa-dream harvests this file as the run's prose evidence. No model, no brain calls.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def _load(p: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def render(run_dir: Path) -> str:
    run = _load(run_dir / "suite-run.json") or {}
    tri = _load(run_dir / "triage.json") or {}
    wb = _load(run_dir / "writeback.json") or {}
    heals = [d for d in (_load(f) for f in sorted((run_dir / "heal").glob("*.json"))) if d] \
        if (run_dir / "heal").exists() else []
    res = run.get("results") or {}
    key = run.get("run_key") or run_dir.name
    healed = [h for h in heals if h.get("status") == "healed"]
    lines: List[str] = []
    verdict = {"green": "Green", "red": "Red", "blocked-environment": "Blocked (environment)",
               "blocked-empty": "Blocked (no tests ran)"}.get(run.get("status"), run.get("status") or "?")
    lines.append("# E2E run %s: %s" % (key, verdict))
    lines.append("")
    lines.append("%d passed, %d failed, %d flaky, %d skipped (%d executed). Command: `%s`" % (
        res.get("passed", 0), res.get("failed", 0), res.get("flaky", 0), res.get("skipped", 0), res.get("total", 0),
        run.get("command", "")))
    if healed:
        b = healed[0].get("branch")
        lines.append("")
        lines.append("**%d test(s) healed on branch `%s`** (worktree `%s`). Nothing was merged or pushed: review with "
                     "`git log -p HEAD..%s` in the repo and merge if you agree." % (len(healed), b, healed[0].get("worktree"), b))
    for e in run.get("global_errors") or []:
        lines.append("")
        lines.append("Runner error: `%s`" % e[:300])

    by_test: Dict[str, List[Dict[str, Any]]] = {}
    for h in heals:
        by_test.setdefault(h["test_id"], []).append(h)
    if tri.get("failures"):
        lines += ["", "## Red tests", "", "| Test | Class | Confidence | What happened |", "|---|---|---|---|"]
        for f in tri["failures"]:
            hs = sorted(by_test.get(f["test_id"], []), key=lambda h: h.get("attempt", 0))
            if hs:
                last = hs[-1]
                what = "%s after %d attempt(s)" % (last["status"], len(hs))
                if last["status"] == "healed":
                    what += ", commit `%s`" % (last.get("commit") or "")[:10]
                elif last["status"] == "rejected":
                    what += ": " + "; ".join(sorted({v.get("rule", "?") for v in last["guard"].get("violations") or []}))
                elif last["status"] == "proposed":
                    what += ", patch `%s`" % last.get("diff_file")
            elif f.get("class") == "app_bug":
                tk = [t for t in wb.get("tickets") or [] if t.get("test_id") == f["test_id"] and t.get("key")]
                what = "app bug, ticket %s" % tk[0]["key"] if tk else "app bug, draft in triage.json"
            elif f.get("healable"):
                what = "healable, not attempted (cap reached)"
            else:
                what = f.get("not_healable_reason") or "not healed"
            lines.append("| %s | %s | %s | %s |" % (f["test_id"].replace("|", "/"), f["class"], f["confidence"],
                                                   what.replace("|", "/")))
        lines += ["", "### Evidence"]
        for f in tri["failures"]:
            lines.append("- **%s**: %s" % (f["test_id"], f.get("evidence", "").strip()))
            if f.get("fix_hypothesis"):
                lines.append("  - fix hypothesis: %s" % f["fix_hypothesis"])
    q = run.get("quarantined_failing") or []
    if q:
        lines += ["", "## Quarantined (failed, not gating)", ""] + ["- %s" % t for t in q]
    unsafe_ran = [t["id"] for t in run.get("tests") or [] if not t.get("rerun_safe", True) and t.get("status") != "skipped"]
    if unsafe_ran:
        lines += ["", "## Re-run-unsafe tests that ran", "",
                  "These create real records or count against a lockout, so the loop never re-ran them:"] + \
                 ["- %s (%s)" % (t["id"], t["status"]) for t in run.get("tests") or [] if t["id"] in unsafe_ran]
    hits = sum(1 for f in tri.get("failures") or []
               if any((f.get("brain_hits") or {}).get(k) for k in ("fix_lessons", "app_map", "lessons")))
    lines += ["", "## Brain", "",
              "- Flakiness data points written during the run: %s" % run.get("flakiness_writes", 0),
              "- Red tests where triage used a brain row: %d of %d" % (hits, len(tri.get("failures") or [])),
              "- Writeback: %s, %d item(s) planned, %d receipt(s)" % (
                  "applied" if wb.get("applied") else "not applied", len(wb.get("planned") or []), wb.get("receipts", 0))]
    kinds: Dict[str, int] = {}
    for p in wb.get("planned") or []:
        kinds[p["what"]] = kinds.get(p["what"], 0) + 1
    if kinds:
        lines.append("- Planned by kind: " + ", ".join("%s %d" % (k, v) for k, v in sorted(kinds.items())))
    for fact in tri.get("env_facts") or []:
        lines.append("- Environment fact proposed: %s" % fact)
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    a = ap.parse_args(argv)
    run_dir = Path(a.run_dir)
    if not (run_dir / "suite-run.json").exists():
        print(json.dumps({"ok": False, "error": "no suite-run.json"}))
        return 2
    out = run_dir / "FINAL-REPORT.md"
    out.write_text(render(run_dir))
    print(json.dumps({"ok": True, "out": str(out)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
