#!/usr/bin/env python3
"""heal_guard.py: may this diff heal a test? A deterministic check, run before anything is applied.

    heal_guard.py check --diff fix.patch [--conventions conventions.json | --config stack.config.json]
    git diff | heal_guard.py check --diff -

A heal exists to make a test right about a correct app (a moved selector, a slow render, stale
data). The easiest way to turn a red test green is to stop it testing anything, so every rule here
blocks one way of doing that:

  path            a changed file outside conventions e2e.heal.allowed_globs, or inside
                  protected_globs (safety guards, gates, config, secrets), or a deleted file
  assertion       an assertion's matcher text (`.toHaveText('$12.00')`, `.not.toBeVisible()`) that
                  was removed and does not come back unchanged, or fewer matchers than before:
                  expected values belong to a person, not to the healer
  test-removed    fewer test declarations than before in a file
  title-changed   a test title that disappears: titles carry scenario ids and are the brain's key
  protected-line  an added or removed line matching conventions e2e.heal.protected_lines (a guard
                  that shares a file with healable helpers)
  <forbidden>     an added line matching a forbidden pattern: skip / fixme / only / fail, soft
                  assertions, force: true, a whole-page locator, a swallowed error (suite_lib
                  defaults plus conventions e2e.heal.forbidden_added)

Added lines matching warn patterns (a fixed sleep, .first()/.nth()) pass but are reported.

Prints {ok, violations[], warnings[], files[]}. Exit 0 = may apply · 1 = refused · 2 = usage.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

KIT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(KIT / ".claude/skills/qa-suite-run/scripts"))
import suite_lib as L  # noqa: E402

MATCHER = re.compile(r"(\.not)?\.(to[A-Z]\w*)\(")
TEST_DECL = re.compile(r"""\btest(?:\.describe)?(?:\.(?:serial|parallel|skip|fixme|only|fail|slow))?\(\s*(['"`])(.*?)\1""")


def parse_diff(text: str) -> List[Dict[str, Any]]:
    files: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    new_line = 0
    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            cur = {"old": None, "new": None, "added": [], "removed": [], "deleted": False, "created": False}
            files.append(cur)
            continue
        if cur is None and raw.startswith("--- "):
            cur = {"old": None, "new": None, "added": [], "removed": [], "deleted": False, "created": False}
            files.append(cur)
        if cur is None:
            continue
        if raw.startswith("--- "):
            p = raw[4:].strip()
            cur["old"] = None if p == "/dev/null" else re.sub(r"^a/", "", p)
            continue
        if raw.startswith("+++ "):
            p = raw[4:].strip()
            cur["new"] = None if p == "/dev/null" else re.sub(r"^b/", "", p)
            cur["deleted"] = cur["new"] is None
            cur["created"] = cur["old"] is None
            continue
        if raw.startswith("deleted file mode"):
            cur["deleted"] = True
            continue
        if raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            new_line = int(m.group(1)) if m else 0
            continue
        if raw.startswith("+"):
            cur["added"].append((new_line, raw[1:]))
            new_line += 1
        elif raw.startswith("-"):
            cur["removed"].append(raw[1:])
        elif raw.startswith(" ") or raw == "":
            new_line += 1
    return files


def _matchers(line: str) -> List[str]:
    out = []
    for m in MATCHER.finditer(line):
        start = m.start()
        # matcher text: from `.to…(` / `.not.to…(` to the end of the statement on this line
        tail = line[start:].strip().rstrip(";").strip()
        out.append(re.sub(r"\s+", "", tail))
    return out


def check(diff_text: str, heal: Dict[str, Any]) -> Dict[str, Any]:
    violations: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    files = parse_diff(diff_text)
    names: List[str] = []
    if not files:
        violations.append({"rule": "empty", "why": "the diff changes nothing"})
    for f in files:
        path = f["new"] or f["old"] or ""
        names.append(path)
        if f["deleted"]:
            violations.append({"rule": "path", "file": path, "why": "a heal never deletes a file"})
        if not L.glob_match(path, heal.get("allowed_globs") or []):
            violations.append({"rule": "path", "file": path, "why": "outside e2e.heal.allowed_globs"})
        if L.glob_match(path, heal.get("protected_globs") or []):
            violations.append({"rule": "path", "file": path, "why": "protected (e2e.heal.protected_globs)"})
        added_text = [t for _, t in f["added"]]
        rem_m = [m for t in f["removed"] for m in _matchers(t)]
        add_m = [m for t in added_text for m in _matchers(t)]
        for m in rem_m:
            if m not in add_m:
                violations.append({"rule": "assertion", "file": path, "text": m,
                                   "why": "an assertion's expected value or matcher changed or was removed"})
        if len(add_m) < len(rem_m):
            violations.append({"rule": "assertion", "file": path,
                               "why": "fewer assertions than before (%d -> %d)" % (len(rem_m), len(add_m))})
        rem_t = [m.group(2) for t in f["removed"] for m in TEST_DECL.finditer(t)]
        add_t = [m.group(2) for t in added_text for m in TEST_DECL.finditer(t)]
        if len(add_t) < len(rem_t):
            violations.append({"rule": "test-removed", "file": path, "why": "fewer test declarations than before"})
        for title in rem_t:
            if title not in add_t:
                violations.append({"rule": "title-changed", "file": path, "text": title,
                                   "why": "test titles carry scenario ids and key the brain's history"})
        for text in f["removed"] + added_text:
            for pat in heal.get("protected_lines") or []:
                if re.search(pat, text):
                    violations.append({"rule": "protected-line", "file": path, "text": text.strip()[:200],
                                       "why": "this line is protected (e2e.heal.protected_lines): %s" % pat})
        for line_no, text in f["added"]:
            for rule in heal.get("forbidden_added") or []:
                if re.search(rule["pattern"], text):
                    violations.append({"rule": rule["rule"], "file": path, "line": line_no, "text": text.strip()[:200],
                                       "why": rule.get("why", "")})
            for rule in heal.get("warn_added") or []:
                if re.search(rule["pattern"], text):
                    warnings.append({"rule": rule["rule"], "file": path, "line": line_no, "text": text.strip()[:200],
                                     "why": rule.get("why", "")})
    return {"ok": not violations, "violations": violations, "warnings": warnings, "files": names}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--diff", required=True, help="a unified diff file, or - for stdin")
    c.add_argument("--config")
    c.add_argument("--conventions")
    c.add_argument("--no-config", action="store_true")
    a = ap.parse_args(argv)
    text = sys.stdin.read() if a.diff == "-" else Path(a.diff).read_text()
    stack = None if a.no_config or (a.conventions and not a.config) else L.load_stack(a.config)
    heal = L.e2e_settings(stack, a.conventions)["conventions"]["heal"]
    res = check(text, heal)
    res["diff_sha256"] = L.sha256(text)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
