#!/usr/bin/env python3
"""writeback.py: write what this e2e run PROVED back to the brain. Dry run by default.

    writeback.py --run-dir <evid>/<run_key>            # print the plan, write writeback.json (applied:false)
    writeback.py --run-dir <evid>/<run_key> --apply    # do it; also files app-bug drafts + one notification

Flakiness data points are not here: suite_run.py writes one per executed attempt while it runs.
This step writes only what the later stages proved:

  fix_lessons   one per heal with status healed: symptom (the failure signature) → root cause →
                fix shape, area. This is what the next run's triage recalls before reading code.
  app_map       the heal's app_map_writes (new selector / route), only for a healed test;
                `confirm` for the app_map rows triage cited for a healed test (they were right).
  lessons       triage env_facts, as PROPOSED lessons of kind project-fact (a person blesses).
  quarantine    a test triage called flaky whose brain rate is at the R7 threshold over min_runs.
  metrics       e2e_pass_rate, e2e_failed, e2e_flaky, e2e_heal_attempts, e2e_healed,
                e2e_app_bugs, e2e_recall_hits (reds whose triage cited a brain row: the learning signal).
  tickets       --apply only: each app_bug's ticket_draft through the issue_tracker adapter, and one
                notification summarising the run (notifications adapter). Never a real tracker
                unless the stack config points the adapter at one.

Writes <run_dir>/writeback.json {applied, planned[], results[], receipts}. Exit 0 always on a
readable run dir (a failed write is recorded, not raised; the kb outbox replays it); 2 on usage.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

KIT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(KIT / ".claude/skills/qa-suite-run/scripts"))
import suite_lib as L  # noqa: E402

LOOP_ID = "qa-loop-e2e-suite"


def _load(p: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def plan(run_dir: Path, kb: L.KB) -> Dict[str, Any]:
    run = _load(run_dir / "suite-run.json") or {}
    tri = _load(run_dir / "triage.json") or {}
    heals = [d for d in (_load(f) for f in sorted((run_dir / "heal").glob("*.json"))) if d] \
        if (run_dir / "heal").exists() else []
    r7 = (_load(KIT / ".claude/loops/loop-limits.json") or {}).get("r7_flake_quarantine") or {}
    threshold, min_runs = float(r7.get("flake_rate_threshold", 0.3)), int(r7.get("min_runs", 5))
    items: List[Dict[str, Any]] = []
    healed = [h for h in heals if h.get("status") == "healed"]
    by_test = {f["test_id"]: f for f in tri.get("failures") or []}

    for h in healed:
        if h.get("symptom") and h.get("fix_shape"):
            items.append({"what": "fix_lesson", "test_id": h["test_id"],
                          "args": ["write", "fix_lessons", "--area", h.get("area") or "e2e", "--symptom", h["symptom"],
                                   "--root-cause", h.get("root_cause") or "", "--fix-shape", h["fix_shape"],
                                   "--source", "qa-suite-heal"]})
        for w in h.get("app_map_writes") or []:
            items.append({"what": "app_map", "test_id": h["test_id"],
                          "args": ["write", "app_map", "--kind", w["kind"], "--area", h.get("area") or "e2e",
                                   "--key", w["key"], "--value", json.dumps(w["value"]), "--source", "qa-suite-heal"]})
        for rid in ((by_test.get(h["test_id"]) or {}).get("brain_hits") or {}).get("app_map") or []:
            items.append({"what": "confirm", "test_id": h["test_id"],
                          "args": ["confirm", "app_map", "--id", str(rid), "--source", LOOP_ID]})

    for fact in tri.get("env_facts") or []:
        items.append({"what": "lesson", "args": ["write", "lesson", "--text", fact, "--kind", "project-fact",
                                                 "--source", "qa-suite-triage"]})

    for f in tri.get("failures") or []:
        if f.get("class") != "flaky":
            continue
        row = kb.flake_row(f["test_id"]) if kb.mode != "off" else None
        if row and not row.get("quarantined") and int(row.get("runs") or 0) >= min_runs \
                and float(row.get("flake_rate") or 0) >= threshold:
            items.append({"what": "quarantine", "test_id": f["test_id"],
                          "args": ["quarantine", "flakiness", "--spec", f["test_id"], "--on", "--source", LOOP_ID,
                                   "--reason", "flake_rate %.2f over %s runs (R7)" % (float(row["flake_rate"]), row["runs"])]})

    res = run.get("results") or {}
    total = int(res.get("total") or 0)
    recall_hits = sum(1 for f in tri.get("failures") or []
                      if any((f.get("brain_hits") or {}).get(k) for k in ("fix_lessons", "app_map", "lessons")))
    metrics = {
        "e2e_pass_rate": (float(res.get("passed") or 0) / total) if total else 0.0,
        "e2e_failed": res.get("failed") or 0,
        "e2e_flaky": sum(1 for f in tri.get("failures") or [] if f.get("class") == "flaky"),
        "e2e_heal_attempts": len(heals),
        "e2e_healed": len(healed),
        "e2e_app_bugs": sum(1 for f in tri.get("failures") or [] if f.get("class") == "app_bug"),
        "e2e_recall_hits": recall_hits,
    }
    for name, value in metrics.items():
        items.append({"what": "metric", "args": ["metric", "--name", name, "--value", str(value),
                                                 "--unit", "ratio" if name.endswith("rate") else "count",
                                                 "--loop-id", LOOP_ID, "--source", LOOP_ID,
                                                 "--metadata", json.dumps({"outcome": run.get("status")})]})
    drafts = [{"test_id": f["test_id"], **f["ticket_draft"]} for f in tri.get("failures") or []
              if f.get("class") == "app_bug" and f.get("ticket_draft")]
    return {"items": items, "metrics": metrics, "drafts": drafts, "run": run, "healed": healed, "triage": tri}


def _adapter(role: str, op: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    r = subprocess.run([sys.executable, str(KIT / "lib/adapters/cli.py"), role, op, "--json", json.dumps(payload)],
                       capture_output=True, text=True)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "error": (r.stderr or r.stdout)[-300:]}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--kb-off", action="store_true", help="plan without reading the brain (tests)")
    ap.add_argument("--no-tickets", action="store_true")
    ap.add_argument("--project", default=os.environ.get("AGENT_KIT_PROJECT"))
    a = ap.parse_args(argv)
    run_dir = Path(a.run_dir)
    if not (run_dir / "suite-run.json").exists():
        print(json.dumps({"ok": False, "error": "no suite-run.json in %s" % run_dir}))
        return 2
    run_key = run_dir.name
    mode = "off" if a.kb_off else ("write" if a.apply else "dry-run")
    kb = L.KB(mode, project=a.project, run_key=run_key)
    p = plan(run_dir, kb)
    results: List[Dict[str, Any]] = []
    receipts = 0
    if a.apply and not a.kb_off:
        for it in p["items"]:
            r = kb.write(*it["args"])
            ok = bool(r.get("ok"))
            receipts += 1 if r.get("receipt") else 0
            results.append({"what": it["what"], "ok": ok, "error": None if ok else r.get("error"),
                            "receipt": (r.get("receipt") or {}).get("id")})
    tickets: List[Dict[str, Any]] = []
    if a.apply and not a.no_tickets:
        for d in p["drafts"]:
            r = _adapter("issue_tracker", "create_ticket",
                         {"draft": {"title": d["title"], "body": d["body"], "type": "bug",
                                    "labels": ["e2e", "app-bug"], "source": LOOP_ID, "run_key": run_key}})
            tickets.append({"test_id": d["test_id"], "ok": bool(r.get("ok")),
                            "key": ((r.get("result") or {}).get("key") if isinstance(r.get("result"), dict) else None),
                            "error": r.get("error")})
        m = p["metrics"]
        msg = ("e2e run %s: %s, pass rate %.0f%%, %d healed of %d attempts, %d app bug(s), %d flaky. Report: %s"
               % (run_key, (p["run"].get("status") or "?"), 100 * m["e2e_pass_rate"], m["e2e_healed"],
                  m["e2e_heal_attempts"], m["e2e_app_bugs"], m["e2e_flaky"], run_dir / "FINAL-REPORT.md"))
        n = _adapter("notifications", "post", {"channel": "e2e", "message": msg})
        tickets.append({"notification": bool(n.get("ok")), "error": n.get("error")})
    out = {"applied": bool(a.apply and not a.kb_off), "run_key": run_key, "metrics": p["metrics"],
           "planned": [{"what": i["what"], "test_id": i.get("test_id"), "args": i["args"]} for i in p["items"]],
           "results": results, "receipts": receipts, "tickets": tickets}
    L.write_json(run_dir / "writeback.json", out)
    failed = [r for r in results if not r["ok"]]
    print(json.dumps({"ok": not failed, "applied": out["applied"], "planned": len(p["items"]),
                      "written": len(results) - len(failed), "failed": len(failed), "receipts": receipts,
                      "tickets": len([t for t in tickets if t.get("key")]), "out": str(run_dir / "writeback.json")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
