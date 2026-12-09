#!/usr/bin/env python3
"""suite_lib.py: shared helpers for the e2e suite loop (qa-suite-run, qa-suite-triage, qa-suite-heal,
qa-loop-e2e-suite). Stdlib only.

What lives here, and why in one place:
  * config: the stack.config `stack.e2e` block and the conventions `e2e` block, with defaults, so
    every script reads the same knobs the same way;
  * Playwright JSON parsing: a spec suite's report is nested (file suite > describe suites > specs >
    tests > results), and each consumer needs the same flat, stable test id;
  * the failure signature: the error text with the volatile parts (ANSI, numbers, timeouts, paths,
    hex ids) taken out, so the same failure shape recalls the same brain rows run after run;
  * a thin `kb` caller that never raises and records every call (dry runs print the plan).
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

KIT = Path(__file__).resolve().parents[4]
if str(KIT) not in sys.path:
    sys.path.insert(0, str(KIT))

# ------------------------------------------------------------------------------------- defaults
E2E_STACK_DEFAULTS: Dict[str, Any] = {
    "command": "npx playwright test",
    "list_command": None,  # default: <command> --list
}

E2E_CONVENTION_DEFAULTS: Dict[str, Any] = {
    # Scenario ids in titles, e.g. "C-10" or "TC-1234". The first capture group is the id.
    "scenario_id_regex": r"\b([A-Z]{1,3}-\d+)\b",
    # [{"pattern": "^C-", "area": "storefront"}] matched against each scenario id, first match wins;
    # with no match the area is the test file's first directory.
    "area_map": [],
    # Tests carrying any of these tags are never re-run inside one run (they create real records,
    # or a failed attempt counts against a lockout). Tags are compared without the leading "@".
    "rerun_unsafe_tags": [],
    # Other brain projects whose lessons describe the app under test.
    "recall_projects": [],
    # Error text that means the environment, not the test or the app, failed.
    "environment_signatures": [
        r"GuardError", r"net::ERR_", r"ECONNREFUSED", r"ENOTFOUND", r"EAI_AGAIN",
        r"\b50[234]\b.*(Bad Gateway|Service Unavailable|Gateway Time-?out)",
        r"browserType\.launch", r"Executable doesn't exist", r"Cannot find module",
    ],
    "heal": {
        # Only these paths may change. Everything else is a violation.
        "allowed_globs": ["tests/**", "fixtures/**", "pages/**", "page-objects/**", "helpers/**"],
        # Never touched, even inside allowed_globs (safety guards, gates, secrets).
        "protected_globs": [".env*", "playwright.config.*", "global-setup.*", "global-teardown.*"],
        # Changed (added or removed) lines matching any of these regexes are violations: guard code
        # that shares a file with helpers a heal may touch.
        "protected_lines": [],
        # Untracked things the heal worktree needs, symlinked from the repo.
        "worktree_links": ["node_modules", ".env"],
        # Added lines matching any of these are violations: [{"rule", "pattern", "why"}].
        "forbidden_added": [],
        # Added lines matching any of these are warnings in the report.
        "warn_added": [],
    },
}

DEFAULT_FORBIDDEN_ADDED = [
    {"rule": "skip-added", "pattern": r"\btest(\.describe)?\.(skip|fixme|only|fail)\b|\btestInfo\.(skip|fixme|fail)\(",
     "why": "a heal may not skip, fixme, focus or expect-fail a test"},
    {"rule": "soft-assert-added", "pattern": r"\bexpect\.soft\(",
     "why": "a soft assertion lets a failing check pass the test"},
    {"rule": "force-action", "pattern": r"force\s*:\s*true",
     "why": "force skips actionability checks and hides overlays that block a real user"},
    {"rule": "broad-locator", "pattern": r"""locator\(\s*['"`](body|html|\*|:root)['"`]\s*\)""",
     "why": "a locator on the whole page matches anything and asserts nothing"},
    {"rule": "catch-swallow", "pattern": r"\.catch\(\s*\(\s*\)\s*=>\s*(\{\s*\}|undefined|null|false|true)\s*\)",
     "why": "swallowing an error turns a failing step into a silent pass"},
]
DEFAULT_WARN_ADDED = [
    {"rule": "hard-wait", "pattern": r"waitForTimeout\(", "why": "a fixed sleep; prefer waiting on a state"},
    {"rule": "first-match", "pattern": r"\.(first|last)\(\)|\.nth\(", "why": "picks one of several matches; say why it is the right one"},
]

LOOP_LIMIT_DEFAULTS = {"heal_max_tests": 3, "heal_max_attempts": 2, "flake_reruns": 2}

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


# ------------------------------------------------------------------------------------- config
def load_stack(config_path: Optional[str] = None):
    from lib.adapters.config import load_config  # noqa: E402
    return load_config(config_path) if config_path else load_config()


def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (over or {}).items():
        if k.startswith("_comment"):
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def e2e_settings(stack=None, conventions_path: Optional[str] = None) -> Dict[str, Any]:
    """The merged `stack.e2e` + conventions `e2e` + loop-limits `e2e_suite_loop` settings."""
    stack_e2e: Dict[str, Any] = {}
    conv: Dict[str, Any] = {}
    limits: Dict[str, Any] = {}
    if stack is not None:
        stack_e2e = stack.get("stack.e2e") or {}
        cpath = conventions_path or stack.resolve(stack.get("stack.conventions_file"), ".claude/loops/conventions.json")
        if cpath and Path(cpath).exists():
            conv = (json.loads(Path(cpath).read_text()) or {}).get("e2e") or {}
    elif conventions_path and Path(conventions_path).exists():
        conv = (json.loads(Path(conventions_path).read_text()) or {}).get("e2e") or {}
    ll = KIT / ".claude/loops/loop-limits.json"
    if ll.exists():
        limits = (json.loads(ll.read_text()) or {}).get("e2e_suite_loop") or {}
    s = _merge(E2E_STACK_DEFAULTS, stack_e2e)
    if stack is not None and stack.get("stack.e2e.command"):
        s["command"] = stack.get("stack.e2e.command")  # honours LOOPS_CFG__STACK__E2E__COMMAND
    elif stack is None and os.environ.get("LOOPS_CFG__STACK__E2E__COMMAND"):
        s["command"] = os.environ["LOOPS_CFG__STACK__E2E__COMMAND"]  # same override name the config loader honours
    c = _merge(E2E_CONVENTION_DEFAULTS, conv)
    c["heal"]["forbidden_added"] = DEFAULT_FORBIDDEN_ADDED + list(c["heal"].get("forbidden_added") or [])
    c["heal"]["warn_added"] = DEFAULT_WARN_ADDED + list(c["heal"].get("warn_added") or [])
    return {"stack": s, "conventions": c, "limits": _merge(LOOP_LIMIT_DEFAULTS, limits)}


# ------------------------------------------------------------------------------------- text
def strip_ansi(text: Optional[str]) -> str:
    return ANSI.sub("", text or "")


def signature(message: str) -> str:
    """The stable shape of a failure: first meaningful lines, volatile parts replaced."""
    text = strip_ansi(message)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    keep: List[str] = []
    for l in lines:
        if l.startswith("at ") or l.startswith("Call log"):
            continue
        keep.append(l)
        if len(keep) >= 3:
            break
    s = " | ".join(keep)
    s = re.sub(r"(/[\w.\-]+)+/", "", s)              # paths
    s = re.sub(r"\b[0-9a-f]{8,}\b", "<hex>", s)        # ids, hashes
    s = re.sub(r"\d+(\.\d+)?\s*ms\b", "<n>ms", s)      # timeouts
    s = re.sub(r"\b\d+\b", "<n>", s)                   # numbers
    s = re.sub(r"\s+", " ", s).strip()
    return s[:300]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def glob_match(path: str, patterns: Iterable[str]) -> bool:
    p = path.lstrip("./")
    for pat in patterns:
        if fnmatch.fnmatch(p, pat) or fnmatch.fnmatch(os.path.basename(p), pat):
            return True
        if pat.endswith("/**") and (p == pat[:-3] or p.startswith(pat[:-2])):
            return True
    return False


# ------------------------------------------------------------------------------------- playwright
def scenario_ids(title: str, regex: str) -> List[str]:
    seen: List[str] = []
    for m in re.finditer(regex, title):
        v = m.group(1) if m.groups() else m.group(0)
        if v not in seen:
            seen.append(v)
    return seen


def area_for(ids: List[str], file_: str, area_map: List[Dict[str, str]]) -> str:
    for sid in ids:
        for rule in area_map or []:
            if re.search(rule.get("pattern", "$^"), sid):
                return rule.get("area") or "e2e"
    parts = [p for p in file_.split("/") if p]
    return parts[0] if len(parts) > 1 else "e2e"


def _walk(suite: Dict[str, Any], titles: List[str], file_: str, out: List[Tuple[List[str], str, Dict[str, Any]]]):
    f = suite.get("file") or file_
    t = titles + ([suite["title"]] if suite.get("title") and suite.get("title") != f else [])
    for spec in suite.get("specs") or []:
        out.append((t, spec.get("file") or f, spec))
    for child in suite.get("suites") or []:
        _walk(child, t, f, out)


def _attachments(results: List[Dict[str, Any]]) -> Dict[str, str]:
    found: Dict[str, str] = {}
    for r in results:
        for a in r.get("attachments") or []:
            name, path = a.get("name"), a.get("path")
            if not path:
                continue
            key = {"screenshot": "screenshot", "trace": "trace", "video": "video",
                   "error-context": "error_context"}.get(name)
            if key:
                found[key] = path  # the last attempt's wins
    return found


def parse_playwright(report: Dict[str, Any], conv: Dict[str, Any]) -> Dict[str, Any]:
    """Flatten a Playwright JSON report into one row per test (repeats and retries folded)."""
    rows: List[Tuple[List[str], str, Dict[str, Any]]] = []
    for s in report.get("suites") or []:
        _walk(s, [], s.get("file") or s.get("title") or "", rows)
    unsafe = {t.lstrip("@") for t in conv.get("rerun_unsafe_tags") or []}
    tests: List[Dict[str, Any]] = []
    for titles, file_, spec in rows:
        title = spec.get("title") or ""
        test_id = " > ".join([file_] + titles + [title])
        tags = [t.lstrip("@") for t in spec.get("tags") or []]
        results: List[Dict[str, Any]] = []
        outcomes: List[str] = []
        for t in spec.get("tests") or []:
            results += t.get("results") or []
            outcomes.append(t.get("status") or "")
        statuses = [r.get("status") for r in results]
        if outcomes and all(o == "skipped" for o in outcomes):
            status = "skipped"
        elif "unexpected" in outcomes:
            # any repeat that ended unexpected; if another repeat passed, the test flipped
            status = "flaky" if ("expected" in outcomes or "flaky" in outcomes) else "failed"
        elif "flaky" in outcomes:
            status = "flaky"
        else:
            status = "passed"
        err = None
        for r in reversed(results):
            if r.get("status") in ("failed", "timedOut", "interrupted") and (r.get("error") or r.get("errors")):
                e = r.get("error") or (r.get("errors") or [{}])[0]
                loc = e.get("location") or {}
                err = {"message": strip_ansi(e.get("message"))[:1200],
                       "signature": signature(e.get("message") or ""),
                       "location": ("%s:%s" % (loc.get("file"), loc.get("line"))) if loc.get("file") else ""}
                break
        ids = scenario_ids(" ".join(titles + [title]), conv.get("scenario_id_regex") or r"$^")
        row = {
            "id": test_id, "file": file_, "line": spec.get("line") or 0, "title": title,
            "scenario_ids": ids, "area": area_for(ids, file_, conv.get("area_map") or []),
            "tags": tags, "status": status,
            "rerun_safe": not (set(tags) & unsafe),
            "attempts": len([s for s in statuses if s != "skipped"]),
            "attachments": _attachments(results),
            # one entry per executed attempt (repeats and retries): the brain's flakiness data points
            "_outcomes": ["passed" if r.get("status") == "passed" else "failed"
                          for r in results if r.get("status") not in ("skipped", None)],
        }
        if err and status in ("failed", "flaky"):
            row["error"] = err
        tests.append(row)
    executed = [t for t in tests if t["status"] != "skipped"]
    results = {
        "passed": sum(1 for t in tests if t["status"] == "passed"),
        "failed": sum(1 for t in tests if t["status"] == "failed"),
        "flaky": sum(1 for t in tests if t["status"] == "flaky"),
        "skipped": sum(1 for t in tests if t["status"] == "skipped"),
        "total": len(executed),
    }
    errors = [strip_ansi(e.get("message"))[:400] for e in report.get("errors") or [] if isinstance(e, dict)]
    return {"tests": tests, "results": results, "global_errors": errors,
            "root_dir": ((report.get("config") or {}).get("rootDir") or "")}


def env_signature_hit(text: str, conv: Dict[str, Any]) -> Optional[str]:
    for pat in conv.get("environment_signatures") or []:
        if re.search(pat, text or ""):
            return pat
    return None


# ------------------------------------------------------------------------------------- kb
class KB:
    """Calls the `kb` CLI. mode: 'write' (real), 'dry-run' (plan only), 'off' (no calls, no plan).
    Reads always run unless mode is 'off'. Never raises: a failed call is recorded as ok:false."""

    def __init__(self, mode: str = "dry-run", project: Optional[str] = None, run_key: Optional[str] = None):
        self.mode = mode
        self.project = project
        self.run_key = run_key
        self.bin = os.environ.get("KB_BIN") or str(KIT / ".claude/skills/qa-kb/scripts/kb")
        self.calls: List[Dict[str, Any]] = []

    def _argv(self, args: List[str], project: Optional[str]) -> List[str]:
        p = project or self.project
        # kb's global --project (before the verb) is accepted by every verb, pause and confirm included
        return [self.bin] + (["--project", p] if p and "--project" not in args else []) + args

    def _run(self, argv: List[str]) -> Dict[str, Any]:
        try:
            env = dict(os.environ)
            if self.run_key:
                env["LOOP_TICKET"] = self.run_key  # every write's receipt carries the run key
            r = subprocess.run(argv, capture_output=True, text=True, timeout=90, env=env)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "kb call failed: %s" % e}
        out = (r.stdout or "").strip().splitlines()
        for line in reversed(out):
            line = line.strip()
            if line.startswith("{"):
                try:
                    return json.loads(line)
                except ValueError:
                    break
        return {"ok": False, "error": "kb printed no JSON (exit %s): %s" % (r.returncode, (r.stderr or "")[:200])}

    def read(self, *args: str, project: Optional[str] = None) -> Dict[str, Any]:
        if self.mode == "off":
            return {"ok": False, "error": "kb off"}
        res = self._run(self._argv(list(args), project))
        self.calls.append({"kind": "read", "args": list(args), "ok": bool(res.get("ok"))})
        return res

    def write(self, *args: str, project: Optional[str] = None) -> Dict[str, Any]:
        if self.mode == "off":
            return {"ok": False, "error": "kb off"}
        if self.mode == "dry-run":
            self.calls.append({"kind": "write", "args": list(args), "planned": True})
            return {"ok": True, "planned": True}
        res = self._run(self._argv(list(args), project))
        self.calls.append({"kind": "write", "args": list(args), "ok": bool(res.get("ok")),
                           "receipt": (res.get("receipt") or {}).get("id")})
        return res

    def flake_row(self, spec: str) -> Optional[Dict[str, Any]]:
        res = self.read("search", "flakiness", "--spec", spec)
        for row in res.get("results") or []:
            if row.get("spec") == spec:
                return row
        return None


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def emit(contract: str, out: Path, obj: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate against the contract and write through contracts/emit.py; nothing lands if invalid."""
    r = subprocess.run([sys.executable, str(KIT / "contracts/emit.py"), "--contract", str(KIT / "contracts" / contract),
                        "--out", str(out), "--from-json", "-"], input=json.dumps(obj), capture_output=True, text=True)
    return r.returncode == 0, (r.stderr or r.stdout).strip()
