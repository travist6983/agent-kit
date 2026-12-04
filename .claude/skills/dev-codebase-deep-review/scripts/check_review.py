#!/usr/bin/env python3
"""Check a deep review (findings.json + the report) against the repo before anyone trusts it.

The contract checks shape. This checks what a script can check about truth and honesty:
  * every cite resolves at the reviewed commit: the file exists inside the repo, the lines are in
    range, and the cite's symbol sits on (or within three lines of) the range
    (qa-onboard-quiz/scripts/cites.py, the same check the onboarding loop uses)
  * the repo is still at the commit the review names, so no cite was checked against other code
  * finding ids are unique, and the report and findings.json name exactly the same ids
  * every critical and high finding carries `verified_by: independent` and a confidence that is
    not `suspected`, i.e. a fresh agent tried to knock it down and could not
  * a pattern finding says how many instances it rolls up
  * no secret value is copied: for every cited line of a `secret` finding, any quoted literal of
    eight or more characters on that line must not appear in the report or the notes
  * the report has every section of the template
  * coverage is honest: a tier 1 area that was not read in full is named in its notes, and a
    dimension graded from sampled-only coverage is marked provisional (warning, not error)

Usage: check_review.py --repo <checkout> --findings <run>/findings.json --report <run>/codebase-review-<date>.md
                       [--notes <run>/notes.md]
Stdout: one JSON line {ok, findings, errors:[...], warnings:[...]}. Exit 0 ok, 1 errors, 2 bad usage.
Each error names the finding id, so the review can be corrected once with the list.
"""
import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, ".claude", "skills", "qa-onboard-quiz", "scripts"))
import cites as C  # noqa: E402

SECTIONS = ["Bottom Line", "Scorecard", "System Map", "Critical and High Findings",
            "Medium and Low Findings", "Systemic Patterns", "Tests and Dependencies Snapshot",
            "Coverage Ledger", "Remediation Roadmap", "Open Questions"]
QUOTED = re.compile(r"""["']([^"'\s]{8,})["']|[=:]\s*([A-Za-z0-9+/_\-.]{16,})\s*$""")
FID = re.compile(r"\bF-[0-9]{2,3}\b")


def head(repo):
    p = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None


def secret_values(repo, cites):
    vals = set()
    for c in cites:
        lines = C.read_lines(repo, c.get("path", "")) or []
        s, e = c.get("line_start", 1), c.get("line_end", c.get("line_start", 1))
        for ln in lines[max(0, s - 1):e]:
            for m in QUOTED.finditer(ln):
                v = m.group(1) or m.group(2)
                if v:
                    vals.add(v)
    return vals


def check(repo, doc, report, notes):
    errors, warnings = [], []
    if doc.get("commit"):
        now = head(repo)
        if now and now != doc["commit"]:
            errors.append("commit: repo is at %s, review names %s; cites were not checked against the reviewed code" % (now[:12], doc["commit"][:12]))
    ids = [f.get("id") for f in doc.get("findings", [])]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        errors.append("duplicate finding ids: %s" % ", ".join(dup))
    for f in doc.get("findings", []):
        fid = f.get("id", "?")
        for i, c in enumerate(f.get("cites", [])):
            r = C.check_cite(repo, c)
            if r != "ok":
                errors.append("%s cite %d (%s:%s): %s" % (fid, i + 1, c.get("path"), c.get("line_start"), r))
        if f.get("severity") in ("critical", "high"):
            if f.get("verified_by") != "independent":
                errors.append("%s: %s finding without verified_by=independent" % (fid, f["severity"]))
            if f.get("confidence") == "suspected":
                errors.append("%s: %s finding is only suspected; downgrade it or verify it" % (fid, f["severity"]))
        if f.get("pattern") and not f.get("instances"):
            errors.append("%s: pattern finding without an instance count" % fid)
        if f.get("pattern") and f.get("instances", 0) > 1 and len(f.get("cites", [])) < min(3, f["instances"]):
            warnings.append("%s: pattern of %d instances cites fewer than 3 representative locations" % (fid, f["instances"]))
        if f.get("secret"):
            for v in secret_values(repo, f.get("cites", [])):
                for name, text in (("report", report), ("notes", notes or ""), ("findings.json", json.dumps(f))):
                    if v in text:
                        errors.append("%s: secret value from the cited line appears in the %s; remove it and say it needs rotating" % (fid, name))
    in_report = set(FID.findall(report))
    in_json = set(i for i in ids if i)
    if in_json - in_report:
        errors.append("findings missing from the report: %s" % ", ".join(sorted(in_json - in_report)))
    if in_report - in_json:
        errors.append("report names findings not in findings.json: %s" % ", ".join(sorted(in_report - in_json)))
    for s in SECTIONS:
        if not re.search(r"^#+\s*%s\b" % re.escape(s), report, re.M | re.I):
            errors.append("report is missing section: %s" % s)
    thin = {"sampled", "not-reviewed"}
    for a in doc.get("coverage", []):
        if a.get("tier") == 1 and a.get("depth") != "full" and not a.get("notes"):
            errors.append("coverage %s: tier 1 area read at depth %s with no note saying why" % (a.get("area"), a.get("depth")))
    if doc.get("coverage") and all(a.get("depth") in thin for a in doc["coverage"]):
        for g in doc.get("scorecard", []):
            if g.get("grade") != "n/a" and not g.get("provisional"):
                warnings.append("scorecard %s: every area was only sampled, so the grade should be provisional" % g.get("dimension"))
    return errors, warnings


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--findings", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--notes")
    a = ap.parse_args()
    try:
        doc = json.load(open(a.findings))
        report = open(a.report, encoding="utf-8").read()
        notes = open(a.notes, encoding="utf-8").read() if a.notes and os.path.exists(a.notes) else None
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "errors": ["unreadable input: %s" % e]}))
        return 2
    if not os.path.isdir(a.repo):
        print(json.dumps({"ok": False, "errors": ["repo not found: %s" % a.repo]}))
        return 2
    errors, warnings = check(a.repo, doc, report, notes)
    print(json.dumps({"ok": not errors, "findings": len(doc.get("findings", [])),
                      "errors": errors, "warnings": warnings}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
