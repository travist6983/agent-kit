#!/usr/bin/env python3
"""writeback: what a deep review leaves in the shared brain, planned then applied.

Only knowledge that makes the NEXT task on this repo easier goes in, and only once it is proven:
  * systemic patterns (`pattern: true`) that are `verified` and passed check_review.py
    -> lessons, kind `codebase`, status active, area = the first cite's top directory.
    A habit ("money is computed as float across app/billing") is what a later fixer, reviewer or
    feature loop needs to know before it touches that code. Single findings are not written:
    they get fixed and go stale; they live in findings.json and, when asked, in tickets.
  * metrics: deep_review_findings (count by severity), deep_review_tier1_full_ratio (the share
    of tier 1 areas read in full).
Unverified, likely or suspected findings never reach the brain. No loop blesses a proposed
lesson, so nothing is queued for a person.

DRY RUN BY DEFAULT: prints the plan (every kb call, argv and all) and changes nothing.
--apply runs the calls through the qa-kb CLI and reports each result; a failed call is reported,
never skipped silently. Refuses to plan when check_review.py does not pass.
Usage:
  writeback.py --repo <checkout> --findings <run>/findings.json --report <run>/codebase-review-<date>.md
               --project <name> [--notes <run>/notes.md] [--run-id ID] [--out plan.json]
               [--apply] [--kb <path to kb.py>]
Exit 0 planned or all applied, 1 a kb call failed or the review does not check, 2 bad usage.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", "..", "..", ".."))
DEFAULT_KB = os.path.join(ROOT, ".claude", "skills", "qa-kb", "scripts", "kb.py")
SOURCE = "dev-codebase-deep-review"
sys.path.insert(0, HERE)
import check_review  # noqa: E402


def area_of(f):
    path = (f.get("cites") or [{}])[0].get("path", "")
    return path.split("/")[0] if "/" in path else ""


def plan(a, doc):
    tags = ["--project", a.project] + (["--run-id", a.run_id] if a.run_id else [])
    calls, held = [], []
    for f in sorted(doc.get("findings", []), key=lambda f: f.get("id", "")):
        if not f.get("pattern"):
            continue
        if f.get("confidence") != "verified" or f.get("secret"):
            held.append(f["id"])
            continue
        locs = ", ".join("%s:%s" % (c["path"], c["line_start"]) for c in f["cites"][:3])
        text = "%s (%d places, e.g. %s). Fix: %s" % (f["title"].rstrip("."), f.get("instances", 1), locs, f["fix"])
        meta = {"finding_id": f["id"], "severity": f["severity"], "category": f["category"],
                "commit": doc.get("commit") or "", "date": doc.get("date"), "cites": f["cites"]}
        calls.append({"store": "lessons", "finding_id": f["id"], "status": "active",
                      "argv": ["write", "lessons", "--kind", "codebase", "--area", area_of(f),
                               "--text", text, "--status", "active", "--source", SOURCE,
                               "--metadata", json.dumps(meta, sort_keys=True)] + tags})
    meta = json.dumps({"commit": doc.get("commit") or "", "date": doc.get("date"), "scope": doc.get("scope")}, sort_keys=True)
    for sev in ("critical", "high", "medium", "low"):
        n = sum(1 for f in doc.get("findings", []) if f.get("severity") == sev)
        calls.append({"store": "metrics", "name": "deep_review_findings_%s" % sev,
                      "argv": ["metric", "--name", "deep_review_findings_%s" % sev, "--value", "%.1f" % n,
                               "--unit", "count", "--source", SOURCE, "--metadata", meta] + tags})
    t1 = [c for c in doc.get("coverage", []) if c.get("tier") == 1]
    if t1:
        r = round(sum(1 for c in t1 if c.get("depth") == "full") / len(t1), 4)
        calls.append({"store": "metrics", "name": "deep_review_tier1_full_ratio",
                      "argv": ["metric", "--name", "deep_review_tier1_full_ratio", "--value", repr(r),
                               "--unit", "ratio", "--source", SOURCE, "--metadata", meta] + tags})
    return {"project": a.project, "commit": doc.get("commit"), "calls": calls, "held": held,
            "summary": {"lessons": sum(1 for c in calls if c["store"] == "lessons"),
                        "metrics": sum(1 for c in calls if c["store"] == "metrics"),
                        "held": len(held)}}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--findings", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--notes")
    ap.add_argument("--project", required=True)
    ap.add_argument("--run-id")
    ap.add_argument("--out")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--kb", default=os.environ.get("KB_BIN") or DEFAULT_KB)
    a = ap.parse_args()
    try:
        doc = json.load(open(a.findings))
        report = open(a.report, encoding="utf-8").read()
        notes = open(a.notes, encoding="utf-8").read() if a.notes and os.path.exists(a.notes) else None
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": "unreadable input: %s" % e}))
        return 2
    errors, _ = check_review.check(a.repo, doc, report, notes)
    if errors:
        print(json.dumps({"ok": False, "error": "review does not check; run check_review.py", "errors": errors}))
        return 1
    p = plan(a, doc)
    p["mode"] = "apply" if a.apply else "dry-run"
    failed = 0
    if a.apply:
        for call in p["calls"]:
            r = subprocess.run([sys.executable, a.kb] + call["argv"], capture_output=True, text=True)
            call["exit"] = r.returncode
            call["result"] = (r.stdout or r.stderr).strip()[-400:]
            failed += r.returncode != 0
        p["failed"] = failed
    text = json.dumps(p, indent=2)
    if a.out:
        with open(a.out, "w") as fh:
            fh.write(text + "\n")
    print(text)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
